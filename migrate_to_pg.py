# -*- coding: utf-8 -*-
"""SQLite → PostgreSQL 迁移: 建表(翻译DDL)+拷贝数据+序列校正"""
import os, re, sqlite3, sys
sys.path.insert(0, ('/app/jxc_new' if __import__('os').path.isdir('/app/jxc_new') else r'D:\deepseek\jxc_new'))
import dbcompat
import psycopg2
from psycopg2.extras import execute_batch

import os as _os
SQLITE = _os.environ.get('SRC_SQLITE') or (r'D:\deepseek\jxc_new\jxc_new.db' if _os.path.exists(r'D:\deepseek\jxc_new\jxc_new.db') else '/app/jxc_new/jxc_new.db')
DSN = _os.environ.get('JXC_DB_DSN') or 'host=127.0.0.1 port=5433 dbname=jxc user=postgres'

def main():
    # 1) 确保库存在
    try:
        import re as _re
        adm_dsn = _re.sub(r'dbname=[^ ]+', 'dbname=postgres', DSN)
        adm = psycopg2.connect(adm_dsn)
        adm.autocommit = True
        cur = adm.cursor()
        cur.execute("SELECT 1 FROM pg_database WHERE datname='jxc'")
        if not cur.fetchone():
            cur.execute('CREATE DATABASE jxc ENCODING \'UTF8\'')
            print('创建数据库 jxc')
        cur.close(); adm.close()
    except Exception as e:
        print('建库失败:', e); return

    src = sqlite3.connect(SQLITE); src.row_factory = sqlite3.Row
    pg = psycopg2.connect(DSN); pg.autocommit = False
    cur = pg.cursor()

    tables = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    print('表数量:', len(tables))

    # 2) 建表
    for t in tables:
        ddl = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
        pddl = dbcompat.translate(ddl)
        pddl = re.sub(r'^CREATE TABLE\s+', 'CREATE TABLE IF NOT EXISTS ', pddl, flags=re.I)
        try:
            cur.execute(pddl)
        except Exception as e:
            print('建表失败', t, ':', str(e)[:160]); pg.rollback(); return
    print('建表完成')

    # 3) 拷贝数据
    total = 0
    for t in tables:
        cols_info = src.execute('PRAGMA table_info(%s)' % t).fetchall()
        cols = [c[1] for c in cols_info]
        icol = set(t)
        rows = src.execute('SELECT * FROM %s' % t).fetchall()
        if not rows:
            print('  %-22s 0 行' % t); continue
        collist = ', '.join('"%s"' % c for c in cols)
        ph = ', '.join(['%s'] * len(cols))
        sql = 'INSERT INTO "%s" (%s) VALUES (%s) ON CONFLICT DO NOTHING' % (t, collist, ph)
        data = []
        for r in rows:
            vals = []
            for c in cols:
                v = r[c]
                vals.append(v)
            data.append(tuple(vals))
        try:
            execute_batch(cur, sql, data, page_size=200)
        except Exception as e:
            print('  拷贝失败', t, ':', str(e)[:200]); pg.rollback(); return
        total += len(rows)
        print('  %-22s %d 行' % (t, len(rows)))
    pg.commit()
    print('数据拷贝完成, 总行数:', total)

    # 4) 序列校正
    for t in tables:
        cols_info = src.execute('PRAGMA table_info(%s)' % t).fetchall()
        # 找整数主键
        pk = [c for c in cols_info if c[5] and (c[2] or '').upper().startswith('INT')]
        for c in pk:
            colname = c[1]
            try:
                cur.execute('SELECT setval(pg_get_serial_sequence(\'%s\',\'%s\'), COALESCE((SELECT MAX("%s") FROM "%s"),1))' % (t, colname, colname, t))
            except Exception:
                pg.rollback()
    pg.commit()
    cur.close(); pg.close(); src.close()
    print('序列校正完成 ✓')
    # 5) 统计
    print('--- 校验 ---')
    pg = psycopg2.connect(DSN); cur = pg.cursor()
    for t in ['products', 'customers', 'suppliers', 'stock', 'purchase_orders', 'sale_orders']:
        try:
            cur.execute('SELECT COUNT(*) FROM "%s"' % t)
            print('  %-18s %s' % (t, cur.fetchone()[0]))
        except Exception as e:
            print('  %-18s ERR' % t)
    cur.close(); pg.close()

if __name__ == '__main__':
    main()
