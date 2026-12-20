# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""与 static/amounts.js 对齐。十进制计算在每次调用的最后一步才向零截断至十位小数。"""
import re
from math import isfinite
from decimal import Context, Decimal, ROUND_DOWN, localcontext

_LITERAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE]([+-]?[0-9]+))?")
# 三个最长 128 位、指数至多 324 的因子相乘后仍能精确保留前十位小数。
_CONTEXT = Context(prec=1500, rounding=ROUND_DOWN)
_ZERO = Decimal(0)
_QUANTUM = Decimal("1e-10")


class AmountError(ValueError):
    pass


def _decimal(value):
    if value is None:
        return _ZERO
    # 已解码的普通数值无需再次做字符串正则匹配，文本输入仍需完整校验。
    if type(value) is float and isfinite(value):
        return Decimal(str(value))
    if type(value) is int and value.bit_length() <= 63:
        return Decimal(value)
    if not isinstance(value, (int, float, str, Decimal)) or isinstance(value, bool):
        raise AmountError("金额参数必须是有限十进制数")
    if isinstance(value, int) and value.bit_length() > 426:
        raise AmountError("金额参数过长")
    text = str(value).strip()
    if not text:
        return _ZERO
    match = _LITERAL.fullmatch(text) if len(text) <= 128 else None
    if not match or abs(int(match[1] or 0)) > 324:
        raise AmountError("金额参数格式或指数超出范围")
    return Decimal(text)


def _number(value):
    if not value:
        return 0.0
    result = float(value)
    if Decimal(str(result)) != value:
        raise AmountError("数值无法无损保存，请减少整数位或小数位")
    return result


def _finish(value):
    return _number(value.quantize(_QUANTUM, rounding=ROUND_DOWN))


def check(value):
    """校验用户输入。允许小数尾零，拒绝需要截去非零数字或无法十进制往返的输入。"""
    with localcontext(_CONTEXT):
        number = _decimal(value)
        if number != number.quantize(_QUANTUM):
            raise AmountError("小数最多支持 10 位")
        return _number(number)


def cut(value):
    """仅供计算结果向零截断使用，用户输入请用 check 校验。"""
    with localcontext(_CONTEXT):
        return _finish(_decimal(value))


def ratio(a, b):
    with localcontext(_CONTEXT):
        divisor = _decimal(b)
        if not divisor:
            raise AmountError("除数不能为零")
        return _finish(_decimal(a) / divisor)


def line(qty, price, discount=100):
    """折扣按百分数传入，100 表示全价。"""
    with localcontext(_CONTEXT):
        return _finish(_decimal(qty) * _decimal(price) * _decimal(discount) / 100)


def money_sum(*values):
    """精确合计，可传负数。若要求逐行截断，先对每行调用 line。"""
    with localcontext(_CONTEXT):
        return _finish(sum(map(_decimal, values), _ZERO))


def net(total, freight=0, misc_fee=0, discount=0):
    """优惠是减免金额，与行折扣百分数不同。"""
    with localcontext(_CONTEXT):
        return _finish(_decimal(total) + _decimal(freight) + _decimal(misc_fee) - _decimal(discount))


def display_ratio(a, b, multiplier=1):
    """纯展示指标可用十进制文本返回大数，避免超长比率让整张看板不可读。"""
    with localcontext(_CONTEXT):
        divisor = _decimal(b)
        if not divisor:
            return 0
        value = (_decimal(a) * _decimal(multiplier) / divisor).quantize(_QUANTUM)
        try:
            return _number(value)
        except AmountError:
            return format(value, 'f').rstrip('0').rstrip('.')
