"""Validate catalog references in the same transaction as the document write."""
from fastapi import HTTPException


def _write_transaction(c):
    if not c._is_pg and not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')


def warehouses(c, *ids):
    _write_transaction(c)
    ids = sorted(set(ids))
    marks = ','.join('?' for _ in ids)
    sql = f'SELECT id FROM warehouses WHERE id IN ({marks}) AND COALESCE(stop,0)=0 ORDER BY id'
    rows = c.execute(sql + (' FOR SHARE' if c._is_pg else ''), ids).fetchall()
    if len(rows) != len(ids):
        raise HTTPException(400, '仓库不存在或已停用')


def products(c, pids, *, active=True, exclusive=False, check_bom=False, update_price=False):
    _write_transaction(c)
    ids = sorted(set(pids))
    found = {}
    # Most callers only need to prevent deletion. Price-tier replacement also needs
    # to serialize concurrent writers because legacy tier rows have no unique key.
    lock = ' FOR UPDATE' if exclusive else ' FOR KEY SHARE'
    if update_price and not exclusive:
        # 进价由各仓共用。先按商品顺序串行化改价，仍允许其他业务引用商品。
        lock = ' FOR NO KEY UPDATE'
    bom = ',EXISTS(SELECT 1 FROM boms WHERE pid=products.id) AS has_bom' if check_bom else ''
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        marks = ','.join('?' for _ in chunk)
        sql = f'SELECT id,code,name,price_sale,price_in,stop{bom} FROM products WHERE id IN ({marks}) ORDER BY id'
        for row in c.execute(sql + (lock if c._is_pg else ''), chunk):
            if active and row['stop']:
                raise HTTPException(400, f"商品 {row['code']} 已停用")
            found[row['id']] = row
    if len(found) != len(ids):
        raise HTTPException(400, '商品不存在，请刷新后重新选择')
    return found


def save_bom(c, pid, mid, qty, *, version=None, scrap=0, substitute=''):
    if pid == mid:
        raise HTTPException(400, '成品与材料相同')
    if qty <= 0 or scrap < 0:
        raise HTTPException(400, 'BOM 用量必须大于零，损耗不能为负数')
    products(c, [pid, mid])
    # UNION 去重，让存在历史循环的账套也能终止查询并逐条修复。
    if c.execute('WITH RECURSIVE parts(id) AS (SELECT mid FROM boms WHERE pid=? '
                 'UNION SELECT b.mid FROM boms b JOIN parts p ON b.pid=p.id) '
                 'SELECT 1 FROM parts WHERE id=? LIMIT 1', (mid, pid)).fetchone():
        raise HTTPException(400, 'BOM 循环引用：材料已直接或间接包含该成品')
    if version is None:
        c.execute('INSERT INTO boms(pid,mid,qty) VALUES(?,?,?) '
                  'ON CONFLICT(pid,mid) DO UPDATE SET qty=excluded.qty', (pid, mid, qty))
    else:
        c.execute('INSERT INTO boms(pid,mid,qty,version,scrap,substitute) VALUES(?,?,?,?,?,?) '
                  'ON CONFLICT(pid,mid) DO UPDATE SET qty=excluded.qty, version=excluded.version, '
                  'scrap=excluded.scrap, substitute=excluded.substitute',
                  (pid, mid, qty, version, scrap, substitute))


_PRODUCT_REFS = (
    'stock_moves', 'productions', 'misc_stock_items', 'sale_items', 'purchase_items',
    'sale_porder_items', 'purchase_porder_items', 'quote_order_items', 'boms',
    'material_plans', 'material_plan_items', 'material_requisition_items', 'mrp_runs',
    'serials', 'inv_batches', 'cost_layers', 'batch_moves', 'cost_moves',
    'price_tiers', 'customer_prices', 'customer_partno',
)
_WAREHOUSE_REFS = (
    'stock_moves', 'productions', 'misc_stock', 'sale_orders', 'purchase_orders',
    'sale_porders', 'purchase_porders', 'quote_orders', 'material_plans',
    'serials', 'inv_batches', 'cost_layers', 'cost_moves',
)


def _check_unused(c, column, key, label, tables, extra):
    if c.execute(f'SELECT 1 FROM stock WHERE {column}=? AND '
                 '(qty IS NULL OR qty<>0 OR COALESCE(cost_amount,0)<>0) LIMIT 1', (key,)).fetchone():
        raise HTTPException(400, f'该{label}仍有库存或结存金额，不能删除')
    refs = [(table, column) for table in tables] + extra
    sql = ' UNION ALL '.join(f'SELECT 1 FROM {table} WHERE {field}=?' for table, field in refs)
    if c.execute(sql + ' LIMIT 1', (key,) * len(refs)).fetchone():
        raise HTTPException(400, f'该{label}已有单据、流水或资料引用，请改为停用')


def lock_product(c, pid):
    _write_transaction(c)
    sql = 'SELECT * FROM products WHERE id=?'
    row = c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (pid,)).fetchone()
    if not row:
        raise HTTPException(404, '商品不存在，请刷新产品资料')
    return row


def delete_locked_product(c, row):
    pid = row['id']
    _check_unused(c, 'pid', pid, '商品', _PRODUCT_REFS, [('boms', 'mid')])
    c.execute('DELETE FROM stock WHERE pid=?', (pid,))
    c.execute('DELETE FROM product_images WHERE pid=?', (pid,))
    c.execute('DELETE FROM products WHERE id=?', (pid,))


def lock_warehouse_deletion(c, wid):
    _write_transaction(c)
    # Lock in a stable order, so two simultaneous deletions cannot remove the last warehouse.
    sql = 'SELECT * FROM warehouses ORDER BY id'
    rows = {r['id']: r for r in c.execute(sql + (' FOR UPDATE' if c._is_pg else ''))}
    if wid not in rows:
        raise HTTPException(404, '仓库不存在')
    if len(rows) <= 1:
        raise HTTPException(400, '至少保留一个仓库')
    return rows[wid]


def delete_locked_warehouse(c, row):
    wid = row['id']
    _check_unused(c, 'wid', wid, '仓库', _WAREHOUSE_REFS,
                  [('misc_stock', 'wid_from'), ('misc_stock', 'wid_to'),
                   ('material_requisitions', 'warehouse_id'), ('mobile_user_roles', 'warehouse_id')])
    c.execute('DELETE FROM stock WHERE wid=?', (wid,))
    c.execute('DELETE FROM warehouses WHERE id=?', (wid,))
