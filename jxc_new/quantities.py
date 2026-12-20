"""库存数量按十进制相加减，继续兼容 SQLite REAL / PostgreSQL DOUBLE PRECISION。"""
from decimal import Decimal, localcontext
from math import isfinite

from fastapi import HTTPException


def qsum(values):
    """不按固定小数位截断。超过现有字段可无损表示范围时拒绝过账，避免吞掉微量增减。"""
    with localcontext() as ctx:
        # 浮点数的最短十进制表示从 5e-324 到约 1.8e308，覆盖极端量级混合相加。
        ctx.prec = 660
        value = Decimal(0)
        for amount in values:
            if not isfinite(amount):
                raise HTTPException(400, '库存数量必须为有限数字')
            value += Decimal(str(amount))
        result = float(value)
        if not isfinite(result) or Decimal(str(result)) != value:
            raise HTTPException(400, '合计数量超出当前库存字段的有效精度，请核对计量单位和数量')
        return result


def qadd(balance, change):
    return qsum((balance, change))
