"""Read-only period state. Writes must still lock and check the original dates."""


def closed(alias='doc'):
    if alias not in ('doc', 'pr', 'm', 'ms'):
        raise ValueError('未知单据表别名')
    return ("EXISTS (SELECT 1 FROM periods p_closed WHERE p_closed.status='已结账' "
            f"AND p_closed.period=substr({alias}.mdate,1,7))")


def column(alias='doc'):
    return closed(alias) + ' AS period_closed'


def pending(alias='doc'):
    return f"{alias}.audit='待审核' AND NOT " + closed(alias)


def record(row):
    result = dict(row)
    # SQLite returns 0/1 for EXISTS; both clients expect a JSON boolean.
    result['period_closed'] = bool(result['period_closed'])
    return result
