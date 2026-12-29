#!/usr/bin/env python3
"""只读核对 PSI 往来资料。0 无提示，1 有待核记录，2 无法检查。不重算余额。"""
import argparse
import json
from pathlib import Path
import re
import sys

from check_stock import CheckError, rows, snapshot


# Return documents live in the other side's table. Use the same views as the ledger.
SOURCES = {
    'customers': [
        ('销售及退货', 'trade_sales', 'customer', 'num', ''),
        ('销售订单', 'sale_porders', 'customer', 'num', ''),
        ('报价单', 'quote_orders', 'customer', 'num', ''),
        ('收款及预收', 'bank_bills', 'partner', 'num', "btype IN ('收款单','随单收款','预收款')"),
        ('客户发票', 'invoices', 'partner', 'num', "itype='客户发票'"),
        ('客户授权', 'customer_auth', 'customer', 'id', ''),
        ('协议价', 'customer_prices', 'customer', 'id', ''),
        ('客户料号', 'customer_partno', 'customer', 'id', ''),
    ],
    'suppliers': [
        ('采购及退货', 'trade_purchases', 'supplier', 'num', ''),
        ('采购订单', 'purchase_porders', 'supplier', 'num', ''),
        ('付款及预付', 'bank_bills', 'partner', 'num', "btype IN ('付款单','随单付款','预付款')"),
        ('供应商发票', 'invoices', 'partner', 'num', "itype='供应商发票'"),
        ('默认供应商', 'products', 'supplier', 'id', "COALESCE(supplier,'')<>''"),
    ],
}


def inspect(conn, pg):
    findings = []

    def collect(label, sql):
        count, first = next(iter(rows(conn, sql, pg)))
        if count:
            sample = str(first) if re.fullmatch(r'[A-Za-z0-9_.-]{1,48}', str(first or '')) else ''
            findings.append(dict(issue=label, count=count, sample=sample))

    for table, label in (('customers', '客户'), ('suppliers', '供应商')):
        for title, source, field, ref, condition in SOURCES[table]:
            where = f' AND ({condition})' if condition else ''
            collect(f'{title}缺少{label}资料',
                    f'SELECT COUNT(*),MIN(r.{ref}) FROM {source} r LEFT JOIN {table} p '
                    f'ON p.name=r.{field} WHERE p.id IS NULL{where}')
        collect(f'{label}名称为空、含首尾空格或为占位符',
                f"SELECT COUNT(*),MIN(id) FROM {table} WHERE COALESCE(TRIM(name),'') IN ('','未选择','未指定') OR name<>TRIM(name)")
        collect(f'{label}余额为空或停用后仍有余额',
                f'SELECT COUNT(*),MIN(id) FROM {table} WHERE money IS NULL OR (stop<>0 AND money<>0)')
    collect('客户授权的操作员不存在',
            'SELECT COUNT(*),MIN(a.id) FROM customer_auth a LEFT JOIN users u ON u.username=a.username WHERE u.id IS NULL')
    collect('客户旧授信值与生效额度不同',
            'SELECT COUNT(*),MIN(id) FROM customers WHERE COALESCE(credit,0)<>0 AND credit<>COALESCE(credit_limit,0)')
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    backend = parser.add_mutually_exclusive_group(required=True)
    backend.add_argument('--sqlite', type=Path, help='显式指定待核对的 SQLite 副本')
    backend.add_argument('--pg', action='store_true', help='仅此模式读取 JXC_DB_DSN，使用只读事务')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    try:
        with snapshot(args.sqlite, args.pg) as conn:
            findings = inspect(conn, args.pg)
    except Exception as error:
        message = str(error) if isinstance(error, CheckError) else '无法读取往来资料，请检查连接、只读权限和 v32 或更高版本的表结构。'
        if args.json:
            print(json.dumps({'error': message}, ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({'review': findings}, ensure_ascii=False))
    else:
        print(f'往来资料只读核对：{len(findings)} 类待核事项，未修改数据。')
        for item in findings:
            print('{issue}：{count} 条，单号或记录 ID 示例：{sample}'.format(**item))
    return int(bool(findings))


if __name__ == '__main__':
    raise SystemExit(main())
