"""Opt-in RQ integration: PSI_TEST_REDIS_SERVER points to a local redis-server executable."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time

import openpyxl
import pytest
from test_jobs import MONTH, submit
from test_production_permissions import account


@pytest.fixture
def redis_url(tmp_path):
    executable = os.getenv("PSI_TEST_REDIS_SERVER")
    if not executable:
        pytest.skip("set PSI_TEST_REDIS_SERVER for an isolated Redis worker test")
    import redis
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = secrets.token_hex(24)
    url = f"redis://:{password}@127.0.0.1:{port}/0"
    command = [str(Path(executable).resolve()), "--bind", "127.0.0.1", "--port", str(port),
               "--requirepass", password, "--appendonly", "no", "--save", ""]
    with subprocess.Popen(command, cwd=tmp_path) as process:
        try:
            conn = redis.Redis.from_url(url, socket_connect_timeout=1)
            for _ in range(100):
                assert process.poll() is None, "private redis-server stopped"
                try:
                    if conn.ping():
                        break
                except redis.ConnectionError:
                    time.sleep(0.05)
            else:
                pytest.fail("private redis-server did not start")
            yield url
        finally:
            process.terminate()
            process.wait(timeout=10)


@pytest.fixture
def worker(app, tmp_path, monkeypatch, redis_url):
    _, server = app
    export_dir = tmp_path / "exports"
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(export_dir))
    queue = server._rq_queue()
    env = dict(os.environ, SQL_PATH=str(tmp_path / "test.db"), BACKUP_DIR=str(tmp_path / "backups"),
               EXPORT_DIR=str(export_dir), JXC_DB_DSN=server.dbcompat.DSN if server.dbcompat._PG else "")

    def run_worker(limit=0):
        # Set SQLite's path before importing the application, even when testing PostgreSQL.
        code = """
import os, dbcompat, redis, rq
dbcompat.SQLITE_PATH = os.environ['SQL_PATH']
connection = redis.Redis.from_url(os.environ['REDIS_URL'])
rq.SimpleWorker(['jxc'], connection=connection).work(burst=True, logging_level='ERROR',
                                                     max_jobs=int(os.environ['TEST_JOB_LIMIT']) or None)
"""
        subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(server.__file__).parent,
                       env=dict(env, TEST_JOB_LIMIT=str(limit)), check=True, timeout=60)

    return queue, run_worker, export_dir


def test_independent_workers_can_post_a_period_only_once(app, worker):
    client, server = app
    queue, run_worker, _ = worker
    client.post("/api/purchase", json=dict(wid=1, supplier="S", mdate=MONTH + "-01",
                                          items=[dict(pid=2, qty=3, price=5)])).raise_for_status()
    ids = [submit(client, {}, "month_close")["job_id"] for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run_worker, (1, 1)))
    jobs = [queue.fetch_job(jid) for jid in ids]
    assert len({j.worker_name for j in jobs}) == 2
    assert sum(j.is_finished for j in jobs) == sum(j.is_failed for j in jobs) == 1
    with closing(server.db()) as c:
        assert c.execute("SELECT revision FROM periods WHERE period=?", (MONTH,)).fetchone()[0] == 1
        assert [row[0] for row in c.execute("SELECT amount FROM vouchers WHERE period=?", (MONTH,))] == [15]


def test_worker_rechecks_rights_on_failure_retry_and_download(app, worker):
    client, server = app
    uid, web, _ = account(client, server, "worker-test")
    queue, run_worker, export_dir = worker

    def grant(perms):
        client.put(f"/api/users/{uid}/perms", json=dict(perms=perms)).raise_for_status()

    export = submit(client, web)["job_id"]
    month = submit(client, web, "month_close")["job_id"]
    url = "/api/jobs/" + export
    assert {j["job_id"] for j in client.get("/api/jobs", headers=web).json()} == {export, month}
    grant(dict(reports=False, bank=False))
    assert client.get("/api/jobs", headers=web).json() == []
    for jid in (export, month):
        assert client.get("/api/jobs/" + jid, headers=web).status_code == 403
    run_worker()
    assert not list(export_dir.glob("*"))
    assert client.get("/api/periods").json() == []
    grant({})
    for jid in (export, month):
        job = queue.fetch_job(jid)
        assert job.is_failed
        assert client.get("/api/jobs/" + jid, headers=web).json()["status"] == "failed"
        job.requeue()
    assert client.get(url + "/download", headers=web).status_code == 404
    run_worker()
    for jid in (export, month):
        assert queue.fetch_job(jid).is_finished
        response = client.get("/api/jobs/" + jid, headers=web).json()
        assert response["status"] == "finished" and "file" not in response["result"]
    assert client.get("/api/periods").json()[0]["status"] == "已结账"
    with closing(openpyxl.load_workbook(BytesIO(client.get(url + "/download", headers=web).content),
                                        read_only=True)) as workbook:
        header, *rows = workbook.active.values
        assert [(r[header.index("编码")], r[header.index("期末结存")]) for r in rows] == [("A", 10), ("B", 0)]
    grant(dict(export=False))
    assert client.get(url + "/download", headers=web).status_code == 403
    grant({})
    old = queue.fetch_job(month)
    client.post("/api/period_reopen/" + MONTH).raise_for_status()
    replay = queue.enqueue(old.func_name, *old.args, meta=old.meta)
    run_worker()
    assert queue.fetch_job(replay.id).is_failed
    assert client.get("/api/periods").json()[0]["status"] == "未结账"


def test_restored_database_rejects_previous_exports_and_month_close(app, worker, monkeypatch, tmp_path):
    client, server = app
    if not server.dbcompat._PG or not all(shutil.which(exe) for exe in ("pg_dump", "psql")):
        pytest.skip("requires disposable PostgreSQL and client tools")
    queue, run_worker, export_dir = worker
    monkeypatch.setenv("JXC_DB_DSN", server.dbcompat.DSN)
    root = tmp_path / "backups"
    monkeypatch.setattr(server._backup_tasks, "BACKUP_DIR", str(root))
    monkeypatch.setattr(server, "BACKUP_DIR", str(root))
    _, web, _ = account(client, server, "worker-restore")
    name = client.post("/api/backup").json()["file"]
    client.post("/api/purchase", json=dict(wid=1, supplier="S", mdate=MONTH + "-01",
                                          items=[dict(pid=2, qty=3, price=5)])).raise_for_status()

    def stock(jid):
        response = client.get("/api/jobs/" + jid + "/download", headers=web)
        response.raise_for_status()
        with closing(openpyxl.load_workbook(BytesIO(response.content), read_only=True)) as book:
            header, *rows = book.active.values
            return {r[header.index("编码")]: r[header.index("期末结存")] for r in rows}

    ready = submit(client, web)["job_id"]
    run_worker()
    assert stock(ready) == {"A": 10, "B": 3}
    pending = submit(client, web)["job_id"]
    close = submit(client, web, "month_close")["job_id"]
    restored = client.post("/api/backup/restore", data={"confirm": "RESTORE"},
                           files={"file": (name, (root / name).read_bytes())})
    restored.raise_for_status()
    login = client.post("/api/login", json=dict(username="worker-restore", password="admin"))
    web = {"Authorization": "Bearer " + login.json()["token"]}
    listed = client.get("/api/jobs", headers=web).json()
    statuses = [client.get("/api/jobs/" + key, headers=web).status_code
                for key in (ready, ready + "/download", pending, close)]
    run_worker()
    failed = [queue.fetch_job(jid).is_failed for jid in (pending, close)]
    periods = client.get("/api/periods", headers=web).json()
    assert (len(listed), statuses, failed, periods) == (0, [404] * 4, [True, True], [])
    assert not (export_dir / (pending + ".xlsx")).exists()
    assert client.get("/api/vouchers", headers=web).json() == []

    fresh = submit(client, web)["job_id"]
    new_close = submit(client, web, "month_close")["job_id"]
    run_worker()
    assert stock(fresh) == {"A": 10, "B": 0}
    assert queue.fetch_job(new_close).is_finished
    assert client.get("/api/periods", headers=web).json()[0]["status"] == "已结账"
