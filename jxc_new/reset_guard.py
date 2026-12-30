"""Check the entire initialization selection before deleting any records."""
import sqlite3

from fastapi import HTTPException


_TRADE = ('sale_orders', 'purchase_orders')
_STOCK_DOCS = (*_TRADE, 'productions', 'misc_stock')
_FUNDS = ('bank_bills', 'income_expense')
_BILLS = ('sale_items', 'sale_orders', 'sale_porder_items', 'sale_porders',
          'purchase_items', 'purchase_orders', 'purchase_porder_items', 'purchase_porders',
          'quote_order_items', 'quote_orders', 'material_plan_items', 'material_plans',
          'misc_stock_items', 'misc_stock', 'invoices', 'productions', 'order_links')
_HISTORY = ('inventory_reversals', 'batch_moves', 'cost_moves', 'inv_batches', 'cost_layers', 'stock_moves')
_STOCK = (*_HISTORY, 'stock')
_PRODUCTS = ('customer_prices', 'boms', 'products')
_PARTNERS = ('customers', 'suppliers')
_PRODUCT_LINKS = ('price_tiers', 'customer_partno', 'product_images', 'mrp_runs', 'material_requisition_items')
_LOCK_TABLES = sorted({*_BILLS, *_STOCK, *_FUNDS, *_PRODUCTS, *_PARTNERS, *_PRODUCT_LINKS,
                       'customer_auth', 'serials', 'material_requisitions', 'periods', 'vouchers',
                       'bill_approvals', 'stock_moves_daily', 'users'})
_BUSY = '账套正在使用，请停写并重新核对后操作'


def lock(c):
    # 仅初始化需要立即独占，不能等在途业务提交后再把新单清空。
    if not c._is_pg:
        c.execute('PRAGMA busy_timeout=0')
        try:
            c.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if getattr(exc, 'sqlite_errorcode', None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise HTTPException(409, _BUSY) from None
            raise
        return
    if not c.execute('SELECT pg_try_advisory_xact_lock(72872,0)').fetchone()[0]:
        raise HTTPException(409, _BUSY)
    try:
        c.execute('LOCK TABLE ' + ','.join(_LOCK_TABLES) + ' IN EXCLUSIVE MODE NOWAIT')
    except Exception as exc:
        if getattr(exc, 'pgcode', None) == '55P03':
            raise HTTPException(409, _BUSY) from None
        raise


def _any(c, tables):
    sql = ' UNION ALL '.join('SELECT 1 FROM ' + t for t in tables)
    return c.execute(sql + ' LIMIT 1').fetchone() is not None


def _check(c, req):
    if c.execute("SELECT 1 FROM periods WHERE status='已结账' LIMIT 1").fetchone() or _any(c, ('vouchers',)):
        raise HTTPException(409, '已有结账期间或凭证，不能初始化，请保留原账套')
    if req.clear_bills:
        if _any(c, ('bill_approvals',)) or c.execute(
                "SELECT 1 FROM sale_orders WHERE audit='审批中' UNION ALL "
                "SELECT 1 FROM purchase_orders WHERE audit='审批中' LIMIT 1").fetchone():
            raise HTTPException(409, '存在关联审批记录，不能清空单据')
        if _any(c, _FUNDS):
            raise HTTPException(409, '已有资金或收支单据，清空会导致账户余额与流水不符')
        if _any(c, ('material_requisitions',)):
            raise HTTPException(409, '已有历史领料关联，不能清空单据')
    if req.clear_partners or (req.clear_bills and _any(c, _TRADE)):
        if c.execute('SELECT 1 FROM customers WHERE money IS NULL OR money<>0 UNION ALL '
                     'SELECT 1 FROM suppliers WHERE money IS NULL OR money<>0 LIMIT 1').fetchone():
            raise HTTPException(409, '往来余额未清，不能清空往来单位或关联单据')
    if req.clear_stock and not req.clear_bills and _any(c, _STOCK_DOCS):
        raise HTTPException(409, '仍有库存关联单据，不能单独清空库存')
    if req.clear_bills and not req.clear_stock and _any(c, _STOCK_DOCS):
        if _any(c, (*_TRADE, *_HISTORY)) or c.execute(
                "SELECT 1 FROM productions WHERE COALESCE(stock_applied,1)<>0 OR audit='已审核' UNION ALL "
                "SELECT 1 FROM misc_stock WHERE COALESCE(stock_applied,1)<>0 OR audit='已审核' LIMIT 1").fetchone():
            raise HTTPException(409, '仍有库存过账记录，不能单独清空单据')
    if req.clear_stock and _any(c, ('serials', 'stock_moves_daily')):
        raise HTTPException(409, '存在序列号或库存日汇总记录，不能单独清空库存')
    if req.clear_products:
        if ((not req.clear_stock and _any(c, _STOCK)) or (not req.clear_bills and _any(c, _BILLS))
                or _any(c, (*_PRODUCT_LINKS, 'serials', 'stock_moves_daily'))):
            raise HTTPException(409, '商品仍有关联库存、单据或资料，不能清空商品')
    if req.clear_partners:
        if (_any(c, ('customer_auth', 'customer_partno', 'bank_bills'))
                or (not req.clear_products and (_any(c, ('customer_prices',)) or
                    c.execute("SELECT 1 FROM products WHERE COALESCE(supplier,'')<>'' LIMIT 1").fetchone()))
                or (not req.clear_bills and _any(c, (*_TRADE, 'sale_porders', 'purchase_porders', 'quote_orders', 'invoices')))):
            raise HTTPException(409, '往来单位仍有关联授权、单据或商品资料，不能清空')


def clear(c, req):
    groups = [(req.clear_bills, '全部单据', _BILLS), (req.clear_stock, '库存', _STOCK),
              (req.clear_products, '商品资料', _PRODUCTS), (req.clear_partners, '客户/供应商', _PARTNERS)]
    if not any(enabled for enabled, _, _ in groups):
        return []
    _check(c, req)
    cleared = []
    for enabled, label, tables in groups:
        if enabled:
            for table in tables:
                c.execute('DELETE FROM ' + table)
            cleared.append(label)
    return cleared
