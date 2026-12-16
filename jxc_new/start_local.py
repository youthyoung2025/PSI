"""Start a local-only JXC instance. No passwords are saved by this launcher."""
from contextlib import closing
import getpass
import os
from pathlib import Path
import sqlite3
import sys
import warnings

from credential_store import valid_new


def needs_password():
    """Inspect existing accounts without creating a missing SQLite file."""
    dsn = os.environ.get("JXC_DB_DSN", "").strip()
    if dsn:
        import psycopg2
        connection = psycopg2.connect(dsn, connect_timeout=5)
        table_query = "SELECT to_regclass('users')"
    else:
        path = Path(__file__).resolve().with_name("jxc_new.db")
        if not path.exists():
            return True
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        table_query = "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"
    with closing(connection), closing(connection.cursor()) as cursor:
        cursor.execute(table_query)
        table = cursor.fetchone()
        if not table or not table[0]:
            return True
        cursor.execute("SELECT 1 FROM users LIMIT 1")
        if not cursor.fetchone():
            return True
        cursor.execute("SELECT 1 FROM users WHERE username='admin' AND COALESCE(password,'') IN ('','admin','123456')")
        return bool(cursor.fetchone())


def configure_password():
    if valid_new(os.environ.get("JXC_ADMIN_PASSWORD", "")) or not needs_password():
        return
    if not sys.stdin.isatty():
        raise SystemExit("请在交互终端启动，或预先设置 JXC_ADMIN_PASSWORD（12 至 256 个字符）。")
    print("请为管理员 admin 设置密码（12 至 256 个字符）。输入时屏幕不显示字符。")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        while True:
            password = getpass.getpass("新密码 > ")
            if not valid_new(password):
                print("长度不符合要求，最少 12 个非首尾空白字符，最多 256 个字符。")
            elif password != getpass.getpass("再次输入 > "):
                print("两次输入不一致，请重新设置。")
            else:
                os.environ["JXC_ADMIN_PASSWORD"] = password
                return


def main():
    import uvicorn
    try:
        configure_password()
        import server
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        raise SystemExit("已取消。请使用支持隐藏密码输入的终端。") from None
    finally:
        os.environ.pop("JXC_ADMIN_PASSWORD", None)
    print("请在本机浏览器打开 http://127.0.0.1:8899")
    uvicorn.run(server.app, host="127.0.0.1", port=8899, access_log=False)


if __name__ == "__main__":
    main()
