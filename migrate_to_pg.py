# Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md.
"""手工将可信的 JXC SQLite 文件导入空的 PostgreSQL 数据库。仅限停机迁移。"""
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'jxc_new'))
import dbcompat


def _copy_table(src, cur, table):
    name = sql.Identifier(table)
    rows = src.execute('SELECT * FROM "' + table.replace('"', '""') + '"')
    columns = [info[0] for info in rows.description]
    statement = sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(
        name, sql.SQL(',').join(map(sql.Identifier, columns)),
        sql.SQL(',').join(sql.Placeholder() for _ in columns),
    )
    count = 0
    while batch := rows.fetchmany(500):
        execute_batch(cur, statement, batch, page_size=200)
        count += len(batch)
    cur.execute(sql.SQL('SELECT count(*) FROM {}').format(name))
    if cur.fetchone()[0] != count:
        raise RuntimeError(f'行数校验失败：{table}')
    # SQLite AUTOINCREMENT 的已删除最大编号也不能被重新分配。
    cur.execute("""SELECT column_name FROM information_schema.columns
                   WHERE table_schema=current_schema() AND table_name=%s AND column_default LIKE 'nextval(%%'""", (table,))
    for (column,) in cur.fetchall():
        old = src.execute('SELECT seq FROM sqlite_sequence WHERE name=?', (table,)).fetchone()
        cur.execute(sql.SQL('SELECT max({}) FROM {}').format(sql.Identifier(column), name))
        high = max((old[0] if old else 0), cur.fetchone()[0] or 0)
        cur.execute('SELECT setval(pg_get_serial_sequence(%s,%s), %s, %s)',
                    (table, column, max(1, high), high > 0))
    return count


def migrate(source, dsn):
    if not source or not dsn:
        raise ValueError('请指定 SRC_SQLITE 和 JXC_DB_DSN，目标数据库须已创建且为空')
    uri = Path(source).resolve(strict=True).as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as src, closing(psycopg2.connect(dsn)) as pg:
        src.execute('BEGIN')
        schema = src.execute("""SELECT type,name,sql FROM sqlite_master
                                WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL
                                ORDER BY rowid""").fetchall()
        tables = {name: ddl for kind, name, ddl in schema if kind == 'table'}
        if not {'products', 'warehouses', 'users', 'stock'}.issubset(tables):
            raise ValueError('源文件缺少 JXC 基础表')
        if any(kind == 'trigger' for kind, _, _ in schema):
            raise ValueError('源文件含自定义触发器，需人工转换')
        with pg, pg.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(72872,0)')
            cur.execute('SELECT 1 FROM information_schema.tables WHERE table_schema=current_schema() LIMIT 1')
            if cur.fetchone():
                raise ValueError('目标数据库已有表，拒绝覆盖或合并')
            for ddl in tables.values():
                cur.execute(dbcompat.translate(ddl), ())
            count = sum(_copy_table(src, cur, table) for table in tables)
            # 包含 schema_migrations 的库不会重新执行历史迁移，必须一同导入视图与索引。
            for obj_type in ('index', 'view'):
                for kind, name, ddl in schema:
                    # SQLite 专用的列表排序表达式索引，业务表和数据仍完整迁移。
                    if kind == 'index' and name == 'idx_catalog_display':
                        continue
                    if kind == obj_type:
                        cur.execute(dbcompat.translate(ddl), ())
        return len(tables), count


if __name__ == '__main__':
    n, rows = migrate(os.getenv('SRC_SQLITE'), os.getenv('JXC_DB_DSN'))
    print(f'迁移完成，共 {n} 张表、{rows} 行。请启动服务升级数据库并对账。')
