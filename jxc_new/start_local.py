# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
# Modified in PSI 2.7.3-local (2026-12-16). See CHANGELOG.md.
"""Start a loopback-only (default) or explicitly selected private LAN instance. No passwords are saved by this launcher."""
from contextlib import closing
import getpass
import ipaddress
import os
from pathlib import Path
import sqlite3
import sys
import warnings


def requirements():
    """Keep optional server packages for deployments explicitly using Redis or PostgreSQL."""
    full = any(os.getenv(name, "").strip() for name in ("JXC_DB_DSN", "REDIS_URL"))
    lines = Path(__file__).with_name("requirements.txt").read_text(encoding="utf-8-sig").splitlines()
    result = ["packaging>=23"]
    for line in lines:
        spec = line.split("#", 1)[0].strip()
        if not spec:
            continue
        if not full:
            if spec.lower().startswith(("psycopg2-binary", "redis", "rq", "apscheduler")):
                continue
            spec = spec.replace("uvicorn[standard]", "uvicorn")
        result.append(spec)
    return result


def dependencies_ready(specs):
    # Read version metadata instead of importing the whole application twice.
    from importlib.metadata import PackageNotFoundError, version
    try:
        from packaging.requirements import Requirement
        for spec in specs:
            requirement = Requirement(spec)
            if not requirement.specifier.contains(version(requirement.name), prereleases=True):
                return False
            # uvicorn[standard] has Windows-specific optional runtime dependencies.
            if requirement.extras:
                from importlib.metadata import requires
                for item in requires(requirement.name) or ():
                    dep = Requirement(item)
                    if dep.marker is None or any(dep.marker.evaluate({"extra": e}) for e in requirement.extras):
                        if not dep.specifier.contains(version(dep.name), prereleases=True):
                            return False
        return True
    except (ImportError, PackageNotFoundError):
        return False


def ensure_dependencies():
    specs = requirements()
    if dependencies_ready(specs):
        return
    if sys.prefix == sys.base_prefix:
        raise SystemExit("请先创建 Python 虚拟环境，或双击启动服务端.bat。")
    import subprocess
    safe_env = os.environ.copy()
    for key in ("JXC_ADMIN_PASSWORD", "JXC_DB_DSN", "PGPASSWORD", "REDIS_URL", "REDIS_PASSWORD"):
        safe_env.pop(key, None)
    print("正在安装或更新本机运行依赖…", flush=True)
    result = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *specs], env=safe_env)
    if result.returncode:
        raise SystemExit("安装未完成，请检查网络或 Python 版本后重试。")
    from importlib import invalidate_caches
    invalidate_caches()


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
    from credential_store import LENGTH_HINT, valid_new
    if valid_new(os.environ.get("JXC_ADMIN_PASSWORD", "")) or not needs_password():
        return
    if not sys.stdin.isatty():
        raise SystemExit(f"请在交互终端启动，或预先设置 JXC_ADMIN_PASSWORD（{LENGTH_HINT}）。")
    print(f"请为管理员 admin 设置密码（{LENGTH_HINT}）。输入时屏幕不显示字符。")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        while True:
            password = getpass.getpass("新密码 > ")
            if not valid_new(password):
                print(f"密码要求 {LENGTH_HINT}，首尾空白不计入最小长度。")
            elif password != getpass.getpass("再次输入 > "):
                print("两次输入不一致，请重新设置。")
            else:
                os.environ["JXC_ADMIN_PASSWORD"] = password
                return


def listen_address(lan=False):
    if not lan:
        return "127.0.0.1"
    address = os.environ.get("JXC_LAN_IP", "").strip()
    if not address and sys.stdin.isatty():
        print("仅用于可信内网。请使用 ipconfig 查看本机内网 IPv4 地址。不要做公网端口映射。")
        address = input("内网 IPv4 地址 > ").strip()
    try:
        ip = ipaddress.IPv4Address(address)
        if any(ip in ipaddress.IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            return str(ip)
    except ipaddress.AddressValueError:
        pass
    raise SystemExit("请填写本机的私有 IPv4 地址，须属于 10.x.x.x、172.16 至 172.31 或 192.168.x.x 网段。")


def tls_options():
    cert, key = (os.environ.get(var, "").strip() for var in ("JXC_TLS_CERT", "JXC_TLS_KEY"))
    if not cert and not key:
        return {}
    if not (Path(cert).is_file() and Path(key).is_file()):
        raise SystemExit("请将 JXC_TLS_CERT 和 JXC_TLS_KEY 同时指向有效的证书及私钥文件。")
    return {"ssl_certfile": cert, "ssl_keyfile": key}


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("请安装 Python 3.11 或更高版本并使用兼容的虚拟环境。")
    if "--install-if-needed" in sys.argv[1:]:
        ensure_dependencies()
    import uvicorn
    host = listen_address("--lan" in sys.argv[1:])
    tls = tls_options()
    if host != "127.0.0.1" and not tls:
        print("警告：当前为明文 HTTP，仅供隔离内网试用。正式业务请使用 HTTPS 或受保护的隧道。", flush=True)
    os.environ["JXC_LOCAL_MODE"] = "1"
    os.environ["JXC_PROCESS_ROLE"] = "app"
    local_sqlite = not os.environ.get("JXC_DB_DSN", "").strip()
    if local_sqlite:
        os.environ.setdefault("JXC_SQLITE_REUSE", "1")
        if host != "127.0.0.1":
            os.environ.setdefault("JXC_SQLITE_SYNC", "FULL")
    try:
        configure_password()
        import server
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        raise SystemExit("已取消。请使用支持隐藏密码输入的终端。") from None
    finally:
        os.environ.pop("JXC_ADMIN_PASSWORD", None)
    if local_sqlite:
        machine = server.detect()
        profile = server.plan(os.environ, machine)
        print(f"可用逻辑处理器 {machine.cpus}，内存 {machine.memory_mib} MiB，资源方案 {profile.profile}。", flush=True)
        native = server.native_core.status()
        sql_mode = "Go" if native["sqlite"] else "Python Decimal"
        sheet_mode = "Go" if native["library"] else "openpyxl"
        slots = server._posting.slots
        commit = f"最多 {slots} 单合并提交" if slots else "逐单提交"
        print(f"SQLite 计算 {sql_mode}，Excel 导出 {sheet_mode}，购销单{commit}。", flush=True)
    scheme = "https" if tls else "http"
    print(f"浏览器访问地址 {scheme}://{host}:8899/", flush=True)
    import local_maintenance
    try:
        with local_maintenance.running():
            uvicorn.run(server.app, host=host, port=8899, access_log=False, **tls)
    finally:
        if local_sqlite:
            getattr(server.dbcompat, "close_sqlite_pool", lambda: None)()


if __name__ == "__main__":
    main()
