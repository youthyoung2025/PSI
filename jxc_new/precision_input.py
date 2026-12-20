# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
"""校验 JSON 原始数字和模型收到的文本，避免先经二进制转换后再检查精度。"""
import json
from decimal import Decimal
from math import isfinite
from typing import Annotated
from pydantic import BeforeValidator
from amounts import check, AmountError


def _checked(value):
    if value is None or isinstance(value, str) and not value.strip():
        raise AmountError('数量或金额不能为空')
    return check(value)


Number = Annotated[float, BeforeValidator(_checked)]


def _literal(text):
    # json.loads 默认会把原始数字先转成 float，届时可能看不到第 11 位。
    _checked(text)
    return None


async def validate_json(request):
    if request.method not in ('POST', 'PUT', 'PATCH'):
        return
    mime = request.headers.get('content-type', '').partition(';')[0].strip().lower()
    if mime and mime != 'application/json' and not mime.endswith('+json'):
        return
    body = await request.body()
    if body:
        try:
            json.loads(body, parse_float=_literal, parse_constant=_literal)
        except AmountError:
            raise
        except (ValueError, RecursionError):
            raise AmountError('请求中的 JSON 格式无效') from None


def excel_number(value):
    """Return decimal spelling and whether Excel needs to store it as text."""
    if type(value) is int:
        if value.bit_length() > 108850:
            raise ValueError('整数超出 Excel 单元格长度')
        text = str(value)
        return text, len(text) > 15 + (value < 0)
    if type(value) is float:
        if not isfinite(value):
            raise ValueError('不能导出非有限数')
        text = str(value)
        if len(text) <= 15 and (value == 0 or 1e-307 <= abs(value) < 1e308):
            return text, False
        value = Decimal(text)
    if not value.is_finite():
        raise ValueError('不能导出非有限数')
    parts = value.as_tuple()
    if abs(value.adjusted()) > 32767 or parts.exponent < -32767:
        raise ValueError('小数超出 Excel 单元格长度')
    # 大数、极小数与 15 位以上的有效数字以十进制文本写入，避免 Excel 重新舍入。
    return format(value, 'f'), len(parts.digits) > 15 or not -307 <= value.adjusted() <= 307


def excel_value(value):
    if type(value) in (float, int, Decimal):
        text, as_text = excel_number(value)
        if as_text:
            return text
    return value


def excel_cell(ws, value):
    """Keep formula-like user input and Excel error literals as ordinary strings."""
    value = excel_value(value)
    if (isinstance(value, str) and value.startswith(('=', '#'))
            or isinstance(value, bytes) and value.startswith((b'=', b'#'))):
        from openpyxl.cell import WriteOnlyCell
        cell = WriteOnlyCell(ws, value=value)
        cell.data_type = 's'
        return cell
    return value
