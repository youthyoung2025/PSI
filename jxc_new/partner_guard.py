"""Guard the name-based links between master data, trade documents and balances."""
from fastapi import HTTPException


def customer_filter(user, column='name'):
    if user.get('is_admin'):
        return '1=1', ()
    return ('(NOT EXISTS (SELECT 1 FROM customer_auth WHERE username=?)'
            f' OR {column} IN (SELECT customer FROM customer_auth WHERE username=?))',
            (user['username'], user['username']))


def can_contact(c, user, name):
    if user.get('is_admin'):
        return True
    where, args = customer_filter(user)
    return bool(c.execute(f'SELECT 1 FROM (SELECT ? AS name) candidate WHERE {where}', (name, *args)).fetchone())


def check_contact(c, user, name):
    if not can_contact(c, user, name):
        raise HTTPException(403, '该客户不在可接洽名单内')


def restricted(c, user):
    return not user['is_admin'] and bool(c.execute(
        'SELECT 1 FROM customer_auth WHERE username=? LIMIT 1', (user['username'],)).fetchone())


def check_menu(user, key):
    module = 'suppliers' if key == 'suppliers' else 'customers'
    if not user['is_admin'] and (user['perms'].get(module) is False or
                                 user['perms'].get('menu:' + key) is False):
        raise HTTPException(403, '没有该资料的操作权限')


def check_document(user, key, *, read=False):
    rights = user['rights'].get(key, {})
    if not rights.get('write') or (read and not rights.get('read')):
        raise HTTPException(403, '没有该单据的操作权限')


def lock_reversal(c, user, table, name, replacement=None):
    # A stopped or legacy account can still be reversed. Lock both sides of a
    # reassignment in the same order before taking stock or bank locks.
    if table == 'customers':
        check_contact(c, user, name)
        if replacement and replacement != name:
            check_contact(c, user, replacement)
    if c._is_pg:
        if replacement and replacement != name and not user.get('registered_partners'):
            lock_names(c, table, exclusive=False)
        c.execute(f'SELECT id FROM {table} WHERE name IN (?,?) ORDER BY id FOR UPDATE',
                  (name, replacement or name)).fetchall()


def valid_name(name):
    if not name or not name.strip() or name.strip() in ('未选择', '未指定'):
        raise HTTPException(400, '请填写有效的客户或供应商名称')
    if name.strip() != name:
        raise HTTPException(400, '名称首尾不能包含空白，请核对往来单位')


def lock_names(c, table, *, exclusive=True):
    # Row locks alone do not protect names that have not been registered yet.
    if c._is_pg:
        lock = 'pg_advisory_xact_lock' if exclusive else 'pg_advisory_xact_lock_shared'
        c.execute(f'SELECT {lock}(72873,?)', (1 if table == 'customers' else 2,))
    elif not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')


def entry(c, user, table, name, *, required=False, balance=False):
    """Lock before posting. Old integrations can still supply a free-text trade name."""
    if not c._is_pg and not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    if table == 'customers':
        check_contact(c, user, name)
    valid_name(name)
    fields = 'money,credit_limit,stop' if table == 'customers' else 'money,stop'
    sql = f'SELECT {fields} FROM {table} WHERE name=?'
    if c._is_pg:
        sql += ' FOR UPDATE' if balance else ' FOR SHARE'
    row = c.execute(sql, (name,)).fetchone()
    if not row and (required or user.get('registered_partners')):
        raise HTTPException(400, '往来单位不存在，请刷新后重新选择')
    if not row and c._is_pg:
        lock_names(c, table, exclusive=False)
        row = c.execute(sql, (name,)).fetchone()
    if row and row['stop']:
        raise HTTPException(400, '往来单位已停用，请重新选择')
    return row


def locked_profile(c, user, table, pid):
    where, args = customer_filter(user) if table == 'customers' else ('1=1', ())
    if not c._is_pg and not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    sql = f'SELECT name,money FROM {table} WHERE id=? AND {where}'
    row = c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (pid, *args)).fetchone()
    if not row:
        raise HTTPException(404, '往来单位不存在或未授权')
    return row


# The trade views normalize returns stored in the opposite document table.
_REFERENCES = {
    'customers': (
        'SELECT customer AS name FROM trade_sales',
        'SELECT customer FROM sale_porders',
        'SELECT customer FROM quote_orders',
        'SELECT customer FROM customer_auth',
        'SELECT customer FROM customer_prices',
        'SELECT customer FROM customer_partno',
        "SELECT partner FROM invoices WHERE itype='客户发票'",
        "SELECT partner FROM bank_bills WHERE btype IN ('收款单','预收款','随单收款')",
    ),
    'suppliers': (
        'SELECT supplier AS name FROM trade_purchases',
        'SELECT supplier FROM purchase_porders',
        "SELECT partner FROM invoices WHERE itype='供应商发票'",
        "SELECT partner FROM bank_bills WHERE btype IN ('付款单','预付款','随单付款')",
    ),
}


def referenced(c, table, names, *, include_defaults=True, include_existing=False):
    queries = _REFERENCES[table]
    if include_existing:
        queries += (f'SELECT name FROM {table}',)
    if table == 'suppliers' and include_defaults:
        queries += ('SELECT supplier FROM products',)
    sql = ' UNION ALL '.join(queries)
    found = set()
    names = list(dict.fromkeys(names))
    for start in range(0, len(names), 400):
        batch = names[start:start + 400]
        marks = ','.join('?' for _ in batch)
        found.update(row[0] for row in c.execute(
            f'SELECT DISTINCT name FROM ({sql}) refs WHERE name IN ({marks})', batch))
    return found


def require_unused(c, table, row):
    if row['money'] != 0:
        raise HTTPException(409, '往来余额未清，不能改名或删除，请改为停用')
    if referenced(c, table, [row['name']]):
        raise HTTPException(409, '已有关联单据、授权或资料，不能改名或删除，请改为停用')


def check_new_name(c, user, table, name, *, creating=False):
    valid_name(name)
    if table == 'customers':
        check_contact(c, user, name)
    if c.execute(f'SELECT 1 FROM {table} WHERE name=?', (name,)).fetchone():
        raise HTTPException(400, '名称已存在')
    if referenced(c, table, [name], include_defaults=not creating):
        raise HTTPException(409, '此名称已有历史记录，请先核对往来资料')


def import_rows(c, table, rows):
    """Deduplicate and check names in batches, never replacing a live balance."""
    pending = {}
    for row in rows:
        name = row[0].strip() if isinstance(row[0], str) else ''
        if not name or name in ('未选择', '未指定') or name in pending:
            continue
        pending[name] = (name, *row[1:])
    lock_names(c, table)
    for name in referenced(c, table, pending, include_defaults=False, include_existing=True):
        del pending[name]
    if pending:
        c.executemany(f'INSERT INTO {table}(name,allname,person,phone,mobile,address,money) '
                      'VALUES(?,?,?,?,?,?,?)', list(pending.values()))
    return len(pending)
