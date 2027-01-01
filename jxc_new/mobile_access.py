# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""Menu and API scope of the mobile web session."""
import re

# Key, module, query menu. The entry menu uses the key unless it is read-only.
PAGES = {
    'purchase_order': ('purchase', 'q_cg_order'), 'purchase': ('purchase', 'q_cg_in'),
    'purchase_return': ('purchase', 'q_cg_ret'), 'quote': ('sale', 'q_xs_quote'),
    'sale_order': ('sale', 'q_xs_order'), 'sale': ('sale', 'q_xs_out'),
    'sale_return': ('sale', 'q_xs_ret'),
    'prod_in': ('stock', 'q_prod_in'), 'prod_out': ('stock', 'q_prod_out'),
    'scrt': ('stock', 'q_sc_ret'), 'misc_in': ('stock', 'q_qt_in'),
    'misc_out': ('stock', 'q_qt_out'), 'check': ('stock', 'r2_pandian'),
    'transfer': ('stock', 'r2_diaobo'), 'baoyi': ('stock', 'r2_baoyi'),
    'baosun': ('stock', 'r2_baosun'), 'stock': ('stock', 'stock'), 'moves': ('stock', 'moves'),
    'shoukuan': ('bank', 'q_c_rec'), 'fukuan': ('bank', 'q_s_pay'),
    'c_inv': ('bank', 'q_c_inv'), 's_inv': ('bank', 'q_s_inv'),
    'c_sum': ('bank', 'c_sum'), 's_sum': ('bank', 's_sum'),
    'c_prepaid': ('bank', 'c_prepaid'), 's_prepaid': ('bank', 's_prepaid'),
    'income': ('bank', 'income'), 'expense': ('bank', 'expense'),
    'zhuanzhang': ('bank', 'zhuanzhang'),
    'customers': ('customers', 'customers'), 'suppliers': ('suppliers', 'suppliers'),
    'products': ('products', 'products'),
}
READ_ONLY = {'stock', 'moves', 'c_sum', 's_sum'}
DELETE_IMPACT = {
    **dict.fromkeys(('prod_out', 'prod_in', 'misc_in', 'misc_out'), '此单尚未执行库存，删除不会改变库存。'),
    'purchase': '删除将撤销本单的库存变动和往来账款，并解除关联订单的转单状态。',
    'sale': '删除将撤销本单的库存变动和往来账款，并恢复关联订单或报价单的待转状态。',
    **dict.fromkeys(('check', 'transfer'), '删除将撤销本单已经执行的库存变动。'),
    **dict.fromkeys(('income', 'expense', 'c_prepaid', 's_prepaid'), '删除将撤销本单的资金记录及账户余额变动。'),
}
CUSTOMER = {'sale', 'sale_order', 'sale_return', 'quote', 'shoukuan', 'c_inv', 'c_prepaid'}
SUPPLIER = {'purchase', 'purchase_order', 'purchase_return', 'fukuan', 's_inv', 's_prepaid'}
LINES = {k for k, (mod, _) in PAGES.items() if mod in ('purchase', 'sale', 'stock') and k not in READ_ONLY}
ACCOUNTS = {'shoukuan', 'fukuan', 'income', 'expense', 'c_prepaid', 's_prepaid', 'zhuanzhang'}
TYPED_POSTS = {
    '/api/bank/bill': ('btype', {'收款单': 'shoukuan', '付款单': 'fukuan', '银行转账': 'zhuanzhang'}),
    '/api/fundbill': ('btype', {'预收款': 'c_prepaid', '预付款': 's_prepaid'}),
    '/api/invoices': ('itype', {'客户发票': 'c_inv', '供应商发票': 's_inv'}),
    '/api/income_expense': ('ietype', {'收入': 'income', '支出': 'expense'}),
    '/api/approve': ('btype', {'采购单': 'purchase', '销售单': 'sale'}),
}


def rights(admin, perms):
    # users.is_admin is an integer. Mobile clients expect JSON booleans.
    is_admin = admin == 1

    def enabled(name):
        return is_admin or perms.get(name) is not False

    out = {}
    for key, (module, query) in PAGES.items():
        if not enabled(module):
            continue
        # Desktop r2_ queries belong to the reports module; new stock entries do not.
        read = enabled('menu:' + query) and (not query.startswith('r2_') or enabled('reports'))
        write = key not in READ_ONLY and enabled('menu:' + key)
        if key in LINES and not enabled('products'):
            write = False
        if (key in CUSTOMER and not enabled('customers')) or (key in SUPPLIER and not enabled('suppliers')):
            write = False
        if read or write:
            out[key] = {'read': read, 'write': write}
            if key in ('s_sum', 'c_sum'):
                out[key]['statement'] = enabled('menu:s_doc' if key == 's_sum' else 'menu:c_flow')
    return out


ORDER_PATHS = {
    '/api/quote': ('quote', 'tosale', 'sale'),
    '/api/porder/sale': ('sale_order', 'tobill', 'sale'),
    '/api/porder/purchase': ('purchase_order', 'tobill', 'purchase'),
}


def trade_query_key(path, query):
    """The purchase endpoint also serves both returns, but never a stock count."""
    base, detail, number = path.removeprefix('/api/').partition('/')
    if '/' in number:
        return None
    if base == 'sale':
        return 'sale'
    if base == 'purchase':
        if detail and number.startswith('PD'):
            return ''  # No trade permission grants access to a stock count.
        code = number[:2] if detail else query.get('numfilter')
        return {'CT': 'purchase_return', 'XT': 'sale_return'}.get(code, 'purchase')
    return None


def order_allowed(pages, method, path):
    """Shared desktop/mobile policy. Conversion consumes an existing source document."""
    base, _, suffix = path.rpartition('/')
    if path in ORDER_PATHS:
        base, suffix = path, ''
    if base not in ORDER_PATHS:
        return False
    key, action, target = ORDER_PATHS[base]
    source = pages.get(key, {})
    if method == 'GET':
        return source.get('read', False) and (suffix != 'receipt' or source.get('write', False))
    if method == 'POST' and not suffix:
        return source.get('write', False)
    if not (source.get('read') and source.get('write')):
        return False
    if method == 'DELETE':
        return bool(suffix)
    return method == 'POST' and suffix == action and pages.get(target, {}).get('write', False)


def _editable(pages, key, production):
    return bool(production and key in production and pages.get(key, {}).get('read')
                and production[key]['edit'] in ('self', 'scope'))


def can_fill_form(pages, key, production):
    return pages.get(key, {}).get('write', False) or _editable(pages, key, production)


def allowed(pages, method, path, query, body, production=None):
    def can(key, verb='read'):
        return pages.get(key, {}).get(verb, False)

    if not path.startswith('/api/') or 'token' in query:
        return False
    if path.startswith(('/api/quote', '/api/porder/')):
        return method in ('GET', 'POST') and order_allowed(pages, method, path)
    route = path[5:]
    if method == 'PUT' and re.fullmatch('mobile/document/[a-z_]+/[^/]+', route):
        return _editable(pages, route.split('/')[2], production)
    if method == 'DELETE' and re.fullmatch('mobile/document/[a-z_]+/[^/]+', route):
        key = route.split('/')[2]
        if production and key in production:
            return can(key) and production[key]['delete'] in ('self', 'scope')
        return key in DELETE_IMPACT and can(key) and can(key, 'write')
    if method == 'GET':
        if route in ('mobile/workspace', 'mobile/queue'):
            return True
        if route == 'production/in-receipt':
            return can('prod_in') and can('prod_in', 'write')
        if route in ('transfer/receipt', 'check/receipt'):
            key = route.split('/')[0]
            return can(key) and can(key, 'write')
        if re.fullmatch('misc/(misc_in|misc_out|scrt|baoyi|baosun)/receipt', route):
            key = route.split('/')[1]
            return can(key) and can(key, 'write')
        if route in ('order-receipt/purchase', 'order-receipt/sale', 'order-receipt/quote'):
            source = route.split('/')[1]
            key = 'quote' if source == 'quote' else source + '_order'
            target = 'purchase' if source == 'purchase' else 'sale'
            return can(key) and can(key, 'write') and can(target) and can(target, 'write')
        if route in ('trade-receipt/sale', 'trade-receipt/purchase', 'trade-receipt/sale_return', 'trade-receipt/purchase_return'):
            key = route.split('/')[1]
            return can(key) and can(key, 'write')
        if route == 'bank/receipt':
            return any(can(key) and can(key, 'write') for key in (
                TYPED_POSTS[endpoint][1].get(query.get('btype'))
                for endpoint in ('/api/bank/bill', '/api/fundbill', '/api/income_expense')))
        if route == 'invoices/receipt':
            key = TYPED_POSTS['/api/invoices'][1].get(query.get('itype'))
            return can(key) and can(key, 'write')
        if route.startswith('mobile/options/'):
            key = route[15:].split('/')[0]
            return can_fill_form(pages, key, production)
        trade = trade_query_key(path, query)
        if trade is not None:
            return can(trade)
        if route in ('products', 'suppliers', 'customers', 'stock', 'moves'):
            return can(route)
        if route in ('finance/summary2', 'finance/statement'):
            key = {'customer': 'c_sum', 'supplier': 's_sum'}.get(query.get('kind'))
            return can(key) and (not route.endswith('/statement') or can(key, 'statement'))
        if route == 'productions':
            return can({'生产入库': 'prod_in', '生产领料': 'prod_out'}.get(query.get('ptype')))
        if route == 'miscq':
            return can({'调拨': 'transfer', '盘点': 'check'}.get(query.get('bname')))
        if route == 'bank/bills' or path in TYPED_POSTS:
            field, types = TYPED_POSTS['/api/bank/bill' if route == 'bank/bills' else path]
            return route not in ('bank/bill', 'approve') and can(types.get(query.get(field)))
        if re.fullmatch('(approvals|approval/logs)/[^/]+', route) and not route.endswith('/pending'):
            return can({'XS': 'sale', 'CG': 'purchase'}.get(route.split('/')[-1][:2]))
        if re.fullmatch('misc/(misc_in|misc_out|baoyi|baosun|scrt)', route):
            return can(route.split('/')[1])
    if method == 'POST':
        if route in ('logout', 'changepassword'):
            return True
        if route in ('products', 'customers', 'suppliers', 'check', 'transfer',
                     'purchase', 'sale', 'purchase_return', 'sale_return'):
            return can(route, 'write')
        if route.startswith('approve/'):
            return can(TYPED_POSTS['/api/approve'][1].get(str(body.get('btype'))))
        if path in TYPED_POSTS:
            field, types = TYPED_POSTS[path]
            return can(types.get(str(body.get(field))), 'write')
        if route == 'production/in_batch':
            return can('prod_in', 'write')
        if route == 'production/out_batch':
            return can('prod_out', 'write')
        if re.fullmatch('misc/(misc_in|misc_out|baoyi|baosun|scrt)', route):
            return can(route.split('/')[1], 'write')
        if re.fullmatch('(sale|purchase)/[^/]+/audit', route):
            key = route.split('/')[0]
            return can(key) and can(key, 'write')
    # Shared detail and audit routes have to be checked against the stored type.
    if method in ('GET', 'POST') and re.fullmatch('mobile/document/[a-z_]+/[^/]+(/audit)?', route):
        key = route.split('/')[2]
        if production and key in production and method == 'POST':
            return can(key) and (production[key]['audit'] or production[key]['reverse'])
        return can(key) and (method == 'GET' or can(key, 'write'))
    return False
