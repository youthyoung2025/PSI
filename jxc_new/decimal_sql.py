# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
"""SQLite 与 PostgreSQL 在十进制域执行汇总、乘除与余额更新。

旧库保留原列类型。进入计算前取能还原数值的最短十进制串，结果必须能
通过 JSON、Python 及数据库无损往返。过大时失败，不能先舍入再入账。
"""
from decimal import Context, Decimal, ROUND_DOWN
import amounts
import native_core

_SAFE_INT = 2**53 - 1


class _Sum:
    """整数批量收发只作整数加法，出现小数时再构造十进制上下文。"""
    def __init__(self):
        self.total = None
        self.ctx = None

    def step(self, x):
        if x is None:
            return
        if self.ctx is None:
            if isinstance(x, int) or (isinstance(x, float) and abs(x) <= _SAFE_INT and x.is_integer()):
                self.total = (self.total or 0) + int(x)
                return
            self.ctx = Context(prec=660, rounding=ROUND_DOWN)
            self.total = Decimal(self.total or 0)
        self.total = self.ctx.add(self.total, Decimal(str(x)))

    def finalize(self):
        if self.total is None:
            return None
        if self.ctx is None and abs(self.total) <= _SAFE_INT:
            return float(self.total)
        return amounts.cut(self.total)


def _non_null(fn):
    return lambda a, b: None if a is None or b is None else fn(a, b)


def _legacy_total(text):
    # The first item is the unrounded subtotal. Round only once at the end.
    ctx = Context(prec=660, rounding=ROUND_DOWN)
    total = Decimal(0)
    for value in text.split(','):
        total = ctx.add(total, Decimal(value))
    return amounts.cut(total)


def register(conn):
    ops = (
        ('add', amounts.money_sum),
        ('sub', lambda a, b: amounts.money_sum(a, -b)),
        ('mul', amounts.line),
        ('div', amounts.ratio),
    )
    if native_core.library() is not None:
        for name, fn in ops:
            conn.create_function('jxc_py_' + name, 2, _non_null(fn), deterministic=True)
        conn.create_function('jxc_py_total', 1, _legacy_total, deterministic=True)
        if native_core.install(conn):
            return
    conn.create_aggregate('jxc_sum', 1, _Sum)
    for name, fn in ops:
        conn.create_function('jxc_' + name, 2, _non_null(fn), deterministic=True)


def install_pg(c):
    # 聚合和函数随同业务表在当前 schema 创建。SQLite 导入 PG 可能已带版本号。
    if c.execute("SELECT to_regprocedure('jxc_sum(double precision)')").fetchone()[0]:
        return
    c.execute("""
        CREATE FUNCTION jxc_finish(numeric) RETURNS double precision
        LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
        DECLARE n numeric := trunc($1, 10);
                f double precision := n::double precision;
        BEGIN
            IF f::text::numeric != n OR n::text IN ('NaN','Infinity','-Infinity') THEN
                RAISE EXCEPTION '数值超出可无损保存范围' USING ERRCODE='JXC10';
            END IF;
            RETURN f;
        END
        $$""")
    for name, op in [('jxc_add','+'), ('jxc_sub','-'), ('jxc_mul','*'), ('jxc_div','/')]:
        left, right = '$1::text::numeric', '$2::text::numeric'
        # 用整数商截断，避免 PostgreSQL 除法舍入恰好跨过第十位。
        expr = f'div({left} * 10000000000, {right}) * 0.0000000001' if op == '/' else f'{left} {op} {right}'
        c.execute(f"""CREATE FUNCTION {name}(double precision, double precision) RETURNS double precision
                      LANGUAGE SQL IMMUTABLE STRICT PARALLEL SAFE AS $$SELECT jxc_finish({expr})$$""")
    c.execute("""CREATE FUNCTION jxc_acc(numeric, double precision) RETURNS numeric
                 LANGUAGE SQL IMMUTABLE PARALLEL SAFE AS $$
                 SELECT CASE WHEN $2 IS NULL THEN $1 ELSE COALESCE($1,0)+$2::text::numeric END$$""")
    c.execute("""CREATE AGGREGATE jxc_sum(double precision)
                 (SFUNC=jxc_acc, STYPE=numeric, FINALFUNC=jxc_finish, COMBINEFUNC=numeric_add, PARALLEL=SAFE)""")
