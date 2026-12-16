#!/bin/sh
# jxc_new 容器入口: 等待PG -> 首次自动建表迁移 -> 启动服务
set -e

echo "[entrypoint] JXC_DB_DSN=${JXC_DB_DSN:-<空, 使用SQLite>}"

if [ -n "$JXC_DB_DSN" ]; then
  echo "[entrypoint] 等待 PostgreSQL ..."
  python - <<'PY'
import os, time, sys
import psycopg2
dsn = os.environ.get('JXC_DB_DSN', '')
ok = False
for i in range(60):
    try:
        c = psycopg2.connect(dsn); c.close(); ok = True; break
    except Exception as e:
        time.sleep(2)
if not ok:
    print('[entrypoint] 数据库连接超时'); sys.exit(1)
print('[entrypoint] PG 就绪')
PY

  echo "[entrypoint] 检查 schema ..."
  python - <<'PY'
import os, sys, subprocess
import psycopg2
dsn = os.environ.get('JXC_DB_DSN', '')
c = psycopg2.connect(dsn); cur = c.cursor()
cur.execute("SELECT to_regclass('public.products')")
exists = cur.fetchone()[0] is not None
c.close()
if not exists:
    print('[entrypoint] 首次启动: 从内置 SQLite 初始化并迁移 ...')
    subprocess.check_call([sys.executable, '/app/migrate_to_pg.py'])
else:
    print('[entrypoint] schema 已存在, 跳过迁移')
PY
fi

# 修复代码包 schema 缺失列（幂等，PostgreSQL 模式）
if [ -n "$JXC_DB_DSN" ]; then
  echo "[entrypoint] 应用 schema 补丁 ..."
  python - <<'PY'
import os, psycopg2
dsn = os.environ.get('JXC_DB_DSN','')
stmts = [
  "ALTER TABLE products ADD COLUMN IF NOT EXISTS sortcode TEXT DEFAULT '0'",
  "ALTER TABLE products ADD COLUMN IF NOT EXISTS discont_yn INTEGER DEFAULT 0",
  "ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS code TEXT DEFAULT ''",
  "ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS person TEXT DEFAULT ''",
  "ALTER TABLE warehouses ADD COLUMN IF NOT EXISTS phone TEXT DEFAULT ''",
]
try:
    c = psycopg2.connect(dsn); cur = c.cursor()
    for st in stmts:
        cur.execute(st)
    c.commit(); c.close()
    print('[entrypoint] schema 补丁完成')
except Exception as e:
    print('[entrypoint] schema 补丁跳过:', e)
PY
fi

echo "[entrypoint] 启动 uvicorn :${PORT:-8899}"

exec uvicorn server:app --app-dir /app/jxc_new --host 0.0.0.0 --port "${PORT:-8899}" --workers "${WORKERS:-2}"
