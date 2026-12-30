"""账户变动、银行流水和月结共用的收支方向。调用方持有期间锁并负责提交。"""
import hashlib
import json

from fastapi import HTTPException

import partner_guard as partners
from amounts import money_sum


INFLOWS = {'收款单', '银行存款', '预收款', '银行收入', '随单收款'}
OUTFLOWS = {'付款单', '银行取款', '预付款', '银行支出', '随单付款'}
MOVEMENTS = INFLOWS | OUTFLOWS
FUNDS = {'预收款': 'c_prepaid', '预付款': 's_prepaid', '收入': 'income', '支出': 'expense'}
BANK = {'收款单': 'shoukuan', '付款单': 'fukuan', '银行转账': 'zhuanzhang'}


def require_menu(user, menu):
    if not user['is_admin'] and (user['perms'].get('bank') is False or
                                 user['perms'].get('menu:' + menu) is False):
        raise HTTPException(403, '没有该财务菜单权限')


def require_report(user, party, report):
    if party not in ('customer', 'supplier'):
        raise HTTPException(400, '未知的往来类型')
    menu = {'flow': 'c_flow', 'summary': 'c_sum', 'statement': 'c_flow'} if party == 'customer' else {
        'flow': 's_flow', 'summary': 's_sum', 'statement': 's_doc'}
    require_menu(user, menu[report])


def require(user, kind, verb='read'):
    if kind in ('银行存款', '银行取款'):
        return require_menu(user, 'bankaccess')
    key = FUNDS.get(kind) or BANK.get(kind)
    if not key:
        raise HTTPException(400, '未知资金单据类型')
    if not user['rights'].get(key, {}).get(verb):
        raise HTTPException(403, '没有该资金单据操作权限')


def document_filter(user, kind):
    # 单据按往来类型判断，不能把同名供应商、收支类别或银行账户当成客户。
    if kind in ('收款单', '预收款', '随单收款'):
        return partners.customer_filter(user, 'partner')
    return '1=1', ()


def positive(amount):
    if amount <= 0:
        raise HTTPException(400, '金额必须大于零')


def bank_entry(req, kind, user, *, partner_only=False):
    # 摘要和入库使用同一组字段。旧收付款接口只冲往来，空账户不能当成新版银行入账。
    account = '' if partner_only else req.account
    if not partner_only and not account.strip():
        raise HTTPException(400, '请选择账户')
    ie = kind in ('收入', '支出')
    return dict(mdate=req.mdate, btype='银行' + kind if ie else kind, account=account,
                account_to=req.account_to if kind == '银行转账' else '',
                partner=req.category if ie else req.partner, amount=req.amount, way=req.way,
                memo=kind + ':' + req.memo if ie else req.memo, operator=user['username'],
                keyman=getattr(req, 'keyman', ''))


_BANK_FIELDS = ('mdate', 'btype', 'account', 'account_to', 'partner', 'amount', 'way', 'memo', 'operator', 'keyman')


def _digest(row):
    payload = json.dumps([row[k] for k in _BANK_FIELDS], allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


# 回执、审核、删除和月结核对同一份原始字段。收支单还必须与同号银行流水一致。
_RECORDED = """SELECT r.payload_hash,r.billnum,b.*,
                (b.btype NOT IN ('银行收入','银行支出') OR
                 ('银行'||i.ietype=b.btype AND i.mdate=b.mdate AND i.category=b.partner AND i.account=b.account
                  AND i.amount=b.amount AND i.way=b.way AND i.ietype||':'||i.memo=b.memo AND i.keyman=b.keyman
                  AND i.operator=b.operator AND i.audit=b.audit)) AS consistent
               FROM trade_requests r LEFT JOIN bank_bills b ON b.num=r.billnum
               LEFT JOIN income_expense i ON i.num=r.billnum
               WHERE r.kind='bank' """


def _matches(row):
    return row['num'] and row['consistent'] and _digest(row) == row['payload_hash']


def receipt(c, user, kind, request_id, digest=None):
    require(user, kind, 'write')
    require(user, kind)
    expected = '银行' + kind if kind in ('收入', '支出') else kind
    row = c.execute(_RECORDED + 'AND r.user_id=? AND r.request_id=?', (user['id'], request_id)).fetchone()
    if not row:
        raise HTTPException(404, '暂未查到资金回执，请核对原单')
    if row['operator'] != user['username'] or row['btype'] != expected or not _matches(row):
        raise HTTPException(409, '资金原单已变更、已删除或类型不符，请先核对原单')
    if kind in ('收款单', '预收款'):
        partners.check_contact(c, user, row['partner'])
    if digest is not None and digest != row['payload_hash']:
        raise HTTPException(409, '该资金请求已保存且内容不同，请先核对原单')
    return dict(num=row['num'], btype=kind, amount=row['amount'], request_id=request_id, replayed=True)


def claim(c, user, kind, request_id, entry):
    digest = _digest(entry)
    claimed = c.execute("INSERT INTO trade_requests(user_id,kind,request_id,payload_hash) VALUES(?,'bank',?,?) "
                        "ON CONFLICT(user_id,kind,request_id) DO NOTHING", (user['id'], request_id, digest))
    if not claimed.rowcount:
        return receipt(c, user, kind, request_id, digest)


def record(c, user, kind, req, entry, num):
    if kind in ('收款单', '付款单', '预收款', '预付款'):
        table = 'customers' if kind in ('收款单', '预收款') else 'suppliers'
        settle = kind in ('收款单', '付款单')
        partners.entry(c, user, table, req.partner, required=settle, balance=settle)
        if settle:
            c.execute('UPDATE ' + table + ' SET money=jxc_sub(money,?) WHERE name=?', (req.amount, req.partner))
    if entry['account']:
        post(c, entry['btype'], req.amount, entry['account'], entry['account_to'])
    if kind in ('收入', '支出'):
        c.execute('INSERT INTO income_expense(num,mdate,ietype,category,account,amount,way,memo,operator,keyman,audit) '
                  'VALUES(?,?,?,?,?,?,?,?,?,?,?)', (num, req.mdate, kind, req.category, req.account, req.amount,
                                                     req.way, req.memo, user['username'], req.keyman, '待审核'))
    columns = ','.join(_BANK_FIELDS)
    marks = ','.join('?' for _ in _BANK_FIELDS)
    c.execute(f'INSERT INTO bank_bills(num,{columns}) VALUES(?,{marks})', (num, *(entry[k] for k in _BANK_FIELDS)))
    if req.request_id:
        c.execute("UPDATE trade_requests SET billnum=? WHERE user_id=? AND kind='bank' AND request_id=?",
                  (num, user['id'], req.request_id))


def verify_recorded(c, num, *, deleting=False):
    saved = c.execute(_RECORDED + 'AND r.billnum=?', (num,)).fetchone()
    if not saved:
        return  # 旧单没有回执，沿用原有的流水核对。
    if not _matches(saved):
        raise HTTPException(409, '资金流水与原回执不符，请先核对原单')
    if deleting:
        c.execute("UPDATE trade_requests SET billnum=NULL WHERE kind='bank' AND billnum=?", (num,))


def move(c, changes, *, reversing=()):
    # 两个方向的转账按同一顺序锁账户，避免并发透支和相互等待。
    for name in sorted(changes):
        row = c.execute('SELECT id,balance,stop FROM bank_accounts WHERE name=?' +
                        (' FOR UPDATE' if c._is_pg else ''), (name,)).fetchone()
        if not name.strip() or not row:
            raise HTTPException(400, f'账户「{name}」不存在')
        if row['stop'] and name not in reversing:
            raise HTTPException(400, f'账户「{name}」已停用')
        amount = changes[name]
        balance = money_sum(row['balance'], amount)
        if amount < 0 and balance < 0:
            raise HTTPException(400, f'账户「{name}」余额不足')
        if amount:
            c.execute('UPDATE bank_accounts SET balance=? WHERE id=?', (balance, row['id']))


def post(c, kind, amount, account, target='', *, reverse=False):
    if not reverse:
        positive(amount)
    delta = -amount if reverse else amount
    if kind == '银行转账':
        if not account or not target or account == target:
            raise HTTPException(400, '请选择不同的转出、转入账户')
        changes = {account: -delta, target: delta}
    elif kind in MOVEMENTS:
        changes = {account: delta if kind in INFLOWS else -delta}
    else:
        raise HTTPException(400, '未知资金变动类型')
    move(c, changes, reversing=changes if reverse else ())


TRADE_ENTRY = 'b.num AS bank_num,b.mdate AS bank_day,b.btype,b.account,b.account_to,b.partner,b.amount,b.way'


def check_trade_entry(head, entry, *, sale):
    """同号流水已存在时必须逐项匹配；旧单完全没有流水时仍列待核。"""
    kind, party = ('随单收款', 'customer') if sale else ('随单付款', 'supplier')
    if (entry['btype'] != kind or entry['account_to'] or not (entry['account'] or '').strip()
            or entry['account'] != head['pay_account'] or (head['paid'] or 0) <= 0 or entry['amount'] != head['paid']
            or entry['bank_day'] != head['mdate'] or entry['partner'] != head[party]
            or (entry['way'] or '') != (head['paytype'] or '')):
        raise HTTPException(409, '随单收付与原单不符，请核对银行流水：' + head['num'])


def trade_entry(c, head, *, sale):
    entry = c.execute(f'SELECT {TRADE_ENTRY} FROM bank_bills b WHERE b.num=?' +
                      (' FOR UPDATE' if c._is_pg else ''), (head['num'],)).fetchone()
    if entry:
        check_trade_entry(head, entry, sale=sale)
    return entry


def settle_trade(c, user, num, *, sale, req=None, old=None):
    """在购销事务末尾调整随单资金；同一账户只记新旧差额。"""
    paid = req.paid if req else 0
    has_payment = paid or (old and old['paid'])
    if has_payment:
        require(user, '收款单' if sale else '付款单', 'write')
    # 已收付被错误清零时仍可能有同号流水，不能直接删单留下孤立流水。
    recorded = trade_entry(c, old, sale=sale) if old else None
    if not has_payment:
        return
    kind = '随单收款' if sale else '随单付款'
    direction = 1 if sale else -1
    target = req.pay_account if paid else ''
    changes = {}
    reversing = set()
    if recorded:
        source = recorded['account']
        changes[source] = -direction * recorded['amount']
        if source != target or (paid == old['paid'] and req.mdate == old['mdate']):
            reversing.add(source)
    elif old and old['pay_account'] and old['paid'] and target:
        if (old['pay_account'], old['paid']) != (target, paid):
            raise HTTPException(409, '历史单据没有配套流水，请先核对并清除原随单收付')
        return
    if target:
        changes[target] = money_sum(changes.get(target, 0), direction * paid)
    move(c, changes, reversing=reversing)
    if not target:
        if changes:
            c.execute('DELETE FROM bank_bills WHERE num=?', (num,))
        return
    partner = req.customer if sale else req.supplier
    values = (req.mdate, target, partner, paid, req.paytype, req.memo, user['username'], req.keyman)
    if recorded:
        c.execute('UPDATE bank_bills SET mdate=?,account=?,partner=?,amount=?,way=?,memo=?,operator=?,keyman=? '
                  'WHERE num=?', (*values, num))
    else:
        c.execute('INSERT INTO bank_bills(mdate,account,partner,amount,way,memo,operator,keyman,num,btype) '
                  'VALUES(?,?,?,?,?,?,?,?,?,?)', (*values, num, kind))


def flow(c, account, d1, d2):
    # 与往来账一致，从实际余额倒推，保留期初导入差额。截止日后的变动也须回推。
    sql = "SELECT balance FROM bank_accounts"
    balances = c.execute(sql + ' WHERE name=?', (account,)) if account else c.execute(sql)
    balance = money_sum(*(r['balance'] for r in balances))
    sql = """SELECT num,mdate,account,account_to,btype,partner,way,amount,memo,operator
             FROM bank_bills WHERE account<>''"""
    args = []
    if account:
        sql += " AND (account=? OR (btype='银行转账' AND account_to=?))"
        args.extend([account, account])
    if d1:
        sql += ' AND mdate>=?'
        args.append(d1)
    rows = []
    for r in c.execute(sql + ' ORDER BY mdate DESC,num DESC', args):
        kind = r['btype']
        if kind == '银行转账':
            legs = [(r['account_to'], r['account'], True), (r['account'], r['account_to'], False)]
        elif kind in MOVEMENTS:
            legs = [(r['account'], r['partner'], kind in INFLOWS)]
        else:
            raise HTTPException(409, '请核对未识别的银行流水类型：' + r['num'])
        for name, partner, incoming in legs:
            if account and name != account:
                continue
            amount = r['amount'] or 0
            if not d2 or (r['mdate'] or '')[:10] <= d2:
                rows.append(dict(mdate=r['mdate'], account=name, btype=kind, num=r['num'],
                                 partner=partner or '', memo=r['memo'] or '', way=r['way'] or '',
                                 inflow=amount if incoming else 0, outflow=0 if incoming else amount,
                                 operator=r['operator'] or '', balance=balance))
            balance = money_sum(balance, -amount if incoming else amount)
    rows.reverse()
    return rows


def voucher_lines(c, period):
    # 同一总账科目内的账户互转不改变总额；随单收付和其他收支由各自原单生成。
    subjects = {
        '收款单': ('收到货款', '应收账款', '收款'), '付款单': ('支付货款', '应付账款', '付款'),
        '预收款': ('预收款', '预收账款', '预收款'), '预付款': ('预付款', '预付账款', '预付款'),
        '银行存款': ('银行存款', '存取款待核', '银行存款'), '银行取款': ('银行取款', '存取款待核', '银行取款'),
        '银行收入': ('其他收入', '其他业务收入', '收入'), '银行支出': ('费用支出', '管理费用', '支出'),
    }
    sql = """SELECT num,mdate,btype,amount,account FROM bank_bills
             WHERE btype IN ('收款单','付款单','预收款','预付款','银行存款','银行取款') AND substr(mdate,1,7)=?
             UNION ALL
             SELECT i.num,i.mdate,'银行'||i.ietype,i.amount,b.account FROM income_expense i
             LEFT JOIN bank_bills b ON b.num=i.num AND b.btype='银行'||i.ietype
               AND b.account=i.account AND b.amount=i.amount AND b.mdate=i.mdate
             WHERE substr(i.mdate,1,7)=? ORDER BY num"""
    for r in c.execute(sql, (period, period)):
        kind = r['btype']
        if kind not in subjects:
            raise HTTPException(409, '请核对未知收支类型：' + r['num'])
        label, other, source = subjects[kind]
        bank = '银行存款' if r['account'] else '未入账户收付待核'
        amount = r['amount'] or 0
        debit, credit = (bank, other) if (kind in INFLOWS) == (amount > 0) else (other, bank)
        yield (label + ' ' + r['num'], debit, credit, abs(amount), source, r['num'], r['mdate'])


def verify_vouchers(c, period):
    for row in c.execute(_RECORDED + 'AND (substr(b.mdate,1,7)=? OR substr(i.mdate,1,7)=?)', (period, period)):
        if not _matches(row):
            raise HTTPException(409, '资金流水与原回执不符，未结账，请核对单号：' + row['billnum'])
    # 逐单比较，避免两张方向相反的错单恰好抵消。账户互转在总账的净额为零。
    sql = """WITH posted AS (
                 SELECT srcnum,jxc_sum(CASE WHEN debit_acct='银行存款' THEN amount ELSE -amount END) AS net,
                        MAX(CASE WHEN source IN ('随单收款','随单付款') THEN source END) AS trade_kind
                 FROM vouchers WHERE period=? AND (debit_acct='银行存款' OR credit_acct='银行存款')
                 GROUP BY srcnum
             )
             SELECT b.num,b.btype,b.amount,COALESCE(p.net,0) AS posted,p.trade_kind
             FROM bank_bills b LEFT JOIN posted p ON p.srcnum=b.num
             WHERE substr(b.mdate,1,7)=? AND b.btype<>'银行转账'
               AND (b.account<>'' OR b.btype IN ('随单收款','随单付款'))"""
    for r in c.execute(sql, (period, period)):
        kind = r['btype']
        amount = r['amount'] or 0
        missing = kind in ('随单收款', '随单付款') and r['trade_kind'] != kind
        if missing or kind not in MOVEMENTS or r['posted'] != (amount if kind in INFLOWS else -amount):
            raise HTTPException(409, '银行流水与凭证不符，未结账，请核对单号：' + r['num'])
