#!/bin/sh
# Modified in PSI 2.7.3-local (2026-12-16). See CHANGELOG.md.
# 容器入口只负责环境、数据库就绪与进程选择。所有表结构迁移都在 server 内完成。
set -eu
cd /app/jxc_new

if [ -n "${REDIS_PASSWORD:-}" ]; then
    REDIS_URL="$(python - <<'PY'
import os
from urllib.parse import quote

password = quote(os.environ['REDIS_PASSWORD'], safe='')
print(f'redis://:{password}@redis:6379/0')
PY
)"
    export REDIS_URL
    export RQ_REDIS_URL="$REDIS_URL"
fi

if [ -n "${JXC_DB_DSN:-}" ]; then
    python - <<'PY'
import os
import time
import psycopg2

passwords = [os.environ[key] for key in ('PGPASSWORD', 'REDIS_PASSWORD', 'JXC_ADMIN_PASSWORD') if os.environ.get(key)]
if len(passwords) != len(set(passwords)):
    raise SystemExit('数据库、Redis 和初始管理员必须使用不同的密码')
for attempt in range(60):
    try:
        conn = psycopg2.connect(os.environ['JXC_DB_DSN'], connect_timeout=3)
        conn.close()
        break
    except psycopg2.OperationalError:
        time.sleep(2)
else:
    raise SystemExit('PostgreSQL 连接超时，请核对数据库及环境配置')
PY
fi

case "${1:-app}" in
    app)
        export JXC_PROCESS_ROLE=app
        count=$(python capacity.py)
        export WORKERS="$count"
        echo "JXC Web workers: $WORKERS"
        exec uvicorn server:app --no-access-log --host 0.0.0.0 --port "${PORT:-8899}" --workers "$WORKERS" ;;
    worker) exec rq worker jxc ;;
    scheduler) exec python scheduler.py ;;
    *) exec "$@" ;;
esac
