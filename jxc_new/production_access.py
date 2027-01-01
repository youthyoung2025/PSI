"""Production document permissions shared by desktop and mobile."""
from fastapi import HTTPException
import period_read

TYPES = {'prod_out': '生产领料', 'prod_in': '生产入库'}
KEYS = {v: k for k, v in TYPES.items()}
FLAGS = ('create', 'audit', 'reverse', 'self_audit')


def validate(c, rules):
    if not isinstance(rules, dict) or rules.keys() - TYPES.keys():
        raise HTTPException(400, '生产单据权限类型无效')
    for rule in rules.values():
        if (not isinstance(rule, dict) or
                rule.keys() - {'scope', 'department', 'edit', 'delete', *FLAGS} or
                rule.get('scope', 'self') not in ('self', 'department', 'all') or
                any(type(rule[k]) is not bool for k in FLAGS if k in rule) or
                any(rule.get(k, 'none') not in ('none', 'self', 'scope') for k in ('edit', 'delete'))):
            raise HTTPException(400, '生产单据权限设置无效')
        if rule.get('self_audit') and not rule.get('audit'):
            raise HTTPException(400, '请先授予审核权限')
        if rule.get('scope') == 'department':
            did = rule.get('department')
            if type(did) is not int or not c.execute('SELECT 1 FROM departments WHERE id=?', (did,)).fetchone():
                raise HTTPException(400, '请选择有效的授权部门')


def configure(c, user):
    """Resolve defaults without modifying stored permissions or existing documents."""
    rules = user['perms'].get('production', {})
    admin = bool(user['is_admin'])
    result = {}
    for key in TYPES:
        page = user['rights'].get(key, {})
        read, write = page.get('read', False), page.get('write', False)
        rule = {} if admin else rules.get(key, {})
        scope = 'all' if admin else rule.get('scope', 'self')
        departments = []
        if scope == 'department':
            did = rule.get('department')
            if type(did) is int:
                dept = c.execute('SELECT name FROM departments WHERE id=?', (did,)).fetchone()
                if dept:
                    departments = [str(did)]
                    if dept[0] and not dept[0].isdigit():
                        departments.append(dept[0])
            if not departments:
                read = write = False
        create = write and (admin or rule.get('create', True) is True)
        default = 'self' if create else 'none'
        def capability(action):
            return read and (admin or rule.get(action) is True)
        def change(action):
            if not read or (action == 'edit' and not admin and user['perms'].get('products') is False):
                return 'none'
            return 'scope' if admin else rule.get(action, default)
        result[key] = dict(scope=scope, departments=departments, read=read, create=create,
                           edit=change('edit'), delete=change('delete'), audit=capability('audit'),
                           reverse=capability('reverse'), self_audit=capability('self_audit'))
        if read or create:
            page.update(read=read, write=create)
        else:
            user['rights'].pop(key, None)
    user['production'] = result


def require_entry(user, key, dept, action='create'):
    rule = user['production'][key]
    if action == 'create' and not rule['create']:
        raise HTTPException(403, '没有该生产单据的新建权限')
    if rule['scope'] == 'department' and str(dept or '').strip() not in rule['departments']:
        raise HTTPException(403, '单据部门不在授权范围内')


def allowed(user, row, action='read'):
    rule = user['production'].get(KEYS.get(row['ptype']))
    if not rule or not rule['read']:
        return False
    own = row['operator'] == user['username']
    visible = (rule['scope'] == 'all' or (rule['scope'] == 'self' and own) or
               (rule['scope'] == 'department' and str(row['dept'] or '') in rule['departments']))
    if not visible:
        return False
    if action == 'read':
        return True
    if action in ('edit', 'delete'):
        return rule[action] == 'scope' or (rule[action] == 'self' and own)
    if action == 'audit':
        return rule['audit'] and (not own or rule['self_audit'])
    return action == 'reverse' and rule['reverse']


def document_allowed(user, rows, action='read'):
    mixed = len({(r['ptype'], r['operator'], r['dept']) for r in rows}) > 1
    return (not mixed or bool(user['is_admin'])) and all(allowed(user, row, action) for row in rows)


def require(user, rows, action, expected=None):
    if expected and any(row['ptype'] != TYPES[expected] for row in rows):
        raise HTTPException(404, '单据不存在或类型不匹配')
    if not document_allowed(user, rows, action):
        if action == 'read':
            raise HTTPException(404, '生产单不存在或无权查看')
        raise HTTPException(403, '当前账号无权对这张生产单执行此操作')


def actions(user, row):
    if row.get('mobile_posted') or row.get('period_closed'):
        return []
    choices = ('reverse',) if row['audit'] == '已审核' else ('edit', 'delete', 'audit')
    return [k for k in choices if allowed(user, row, k)]


def condition(user, key=None, pending=False, mine=False):
    """Filter before LIMIT, aggregation and export. The SQL alias is always pr."""
    parts, args = [], []
    for k, title in TYPES.items():
        rule = user['production'][k]
        if (key and key != k) or not rule['read'] or (pending and not rule['audit']):
            continue
        clause = ['pr.ptype=?']
        values = [title]
        if rule['scope'] == 'self':
            clause.append('pr.operator=?')
            values.append(user['username'])
        elif rule['scope'] == 'department':
            clause.append('pr.dept IN (' + ','.join('?' for _ in rule['departments']) + ')')
            values.extend(rule['departments'])
        elif rule['scope'] != 'all':
            continue
        if pending or mine:
            clause.extend([period_read.pending('pr') if pending else "pr.audit='待审核'",
                           'NOT EXISTS (SELECT 1 FROM material_requisitions mr WHERE mr.production_num=pr.num)'])
            if mine:
                clause.append('pr.operator=?')
                values.append(user['username'])
            if pending and not rule['self_audit']:
                clause.append("COALESCE(pr.operator,'')<>?")
                values.append(user['username'])
        parts.append('(' + ' AND '.join(clause) + ')')
        args.extend(values)
    condition = '(' + (' OR '.join(parts) or '1=0') + ')'
    if parts and (not user['is_admin'] or pending or mine):
        # A document must have one owner and department across all its lines.
        fields = ('ptype', 'operator', 'dept')
        if pending or mine:
            fields += ('audit', 'stock_applied', 'plan_num')
        if pending:
            fields += ('mdate', 'wid', 'inventory_tracked')
        consistent = ' AND '.join(f'(p2.{field}=pr.{field} OR (p2.{field} IS NULL AND pr.{field} IS NULL))'
                                  for field in fields)
        condition += (' AND NOT EXISTS (SELECT 1 FROM productions p2 WHERE p2.num=pr.num AND '
                      'NOT COALESCE((' + consistent + '),FALSE))')
    return condition, args


def pending_counts(c, user, include_created=True):
    counts = {}
    for key, rule in user['production'].items():
        if not rule['read']:
            continue
        counts[key] = {}
        for view, enabled in (('mine', include_created), ('review', rule['audit'])):
            if enabled:
                where, args = condition(user, key, pending=view == 'review', mine=view == 'mine')
                counts[key][view] = c.execute(
                    'SELECT COUNT(DISTINCT pr.num) FROM productions pr WHERE ' + where, args).fetchone()[0]
    return counts


def movement_condition(user, alias='sm'):
    if alias not in ('sm', 'b', 'l'):
        raise ValueError('未知库存表别名')
    if user['is_admin']:
        return '1=1', []
    scope, args = condition(user)
    return (f'(NOT EXISTS (SELECT 1 FROM productions pr WHERE pr.num={alias}.billnum) OR '
            f'EXISTS (SELECT 1 FROM productions pr WHERE pr.num={alias}.billnum AND ' + scope + '))', args)
