"""共用资料导入格式。只按列名映射，避免错位后把规格或数量当作价格。"""
import csv
from io import StringIO

from fastapi import HTTPException

import amounts


_PRODUCT = {
    '编码': 'code', '产品编号': 'code', '商品编号': 'code', '名称': 'name', '商品名称': 'name', '产品名称': 'name',
    '拼音码': 'pym', '分类': 'sort', '类别': 'sort', '产品类别': 'sort', '规格': 'spec', '单位': 'unit',
    '计量单位': 'unit', '进价': 'price_in', '预设进价': 'price_in', '售价': 'price_sale', '预设售价1': 'price_sale',
}
_PARTNER = {'名称': 'name', '全称': 'allname', '联系人': 'person', '电话': 'phone', '手机': 'mobile', '地址': 'address'}
_LABELS = {
    'products': _PRODUCT,
    'customers': {**_PARTNER, '客户名称': 'name'},
    'suppliers': {**_PARTNER, '供应商名称': 'name'},
}
# 产品资料的完整导出还包含只展示、不导入的列。
_EXTRA = {'条形码', '颜色', '品牌', '仓位', '默认供应商', '库存下限', '库存上限', '最高进价',
          '最低售价', '预设售价2', '预设售价3', '预设售价4', '备注1'}


def _columns(kind, header, fields):
    columns = []
    for n, label in enumerate(header, 1):
        label = label.strip()
        if kind == 'products' and label in _EXTRA:
            columns.append(None)
            continue
        key = _LABELS[kind].get(label, label)
        if key not in fields or key in columns:
            raise HTTPException(400, f'第 {n} 列表头未识别或重复，请核对资料类型和列名')
        columns.append(key)
    if 'name' not in columns or (kind == 'products' and 'code' not in columns):
        raise HTTPException(400, '商品必须有编码和名称列，往来资料必须有名称列')
    return columns


def read_rows(kind, text, fields):
    if '\x00' in text or '\ufffd' in text:
        raise HTTPException(400, 'CSV 含无效字符，请使用 UTF-8 编码')
    reader = csv.reader(StringIO(text.removeprefix('\ufeff'), newline=''), strict=True)
    columns, rows = None, []
    try:
        for values in reader:
            if not any(v.strip() for v in values):
                continue
            if columns is None:
                columns = _columns(kind, values, fields)
                continue
            if len(values) != len(columns):
                raise HTTPException(400, f'第 {reader.line_num} 行列数与表头不一致，未导入')
            row = {k: v.strip() for k, v in zip(columns, values) if k}
            for key, label in (('price_in', '进价'), ('price_sale', '售价')):
                if key in row:
                    try:
                        amounts.check(row[key])
                    except amounts.AmountError as exc:
                        raise HTTPException(422, f'第 {reader.line_num} 行{label}有误：{exc}') from exc
            rows.append(row)
    except csv.Error as exc:
        raise HTTPException(400, f'第 {reader.line_num} 行 CSV 格式错误，请检查引号和字段长度') from exc
    if not rows:
        raise HTTPException(400, 'CSV 没有可导入的数据')
    return rows
