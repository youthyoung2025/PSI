"""Exercise job submission, permission changes, late execution and safe retries."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from test_production_permissions import account, body


MONTH = "2025-03"
REPORT = "report2:shoufacun"


@pytest.fixture
def queue(app, monkeypatch, tmp_path):
    client, server = app
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path / "exports"))
    job = SimpleNamespace(id="test", get_status=lambda **kw: "queued")

    def enqueue(func, *args, **kw):
        job.args, job.meta, job.func_name = args, kw["meta"], func
        return job

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    uid, web, _ = account(client, server, "reporter")
    return client, server, uid, web, job


def submit(client, web, action="export"):
    payload = dict(kind=REPORT) if action == "export" else dict(period=MONTH)
    response = client.post("/api/jobs/" + action, headers=web, json=payload)
    response.raise_for_status()
    return response.json()


@pytest.mark.parametrize("change", ["stop", "reports", "export"])
def test_queued_export_rechecks_account(queue, change):
    client, server, uid, web, job = queue
    submit(client, web)
    if change == "stop":
        client.put(f"/api/users/{uid}", json=dict(username="reporter", stop=1)).raise_for_status()
    else:
        client.put(f"/api/users/{uid}/perms", json=dict(perms={change: False})).raise_for_status()
    with pytest.raises((ValueError, HTTPException)):
        server._backup_tasks.export_excel(*job.args)
    assert not list(Path(server._backup_tasks.EXPORT_DIR).glob("*"))


@pytest.mark.parametrize("action", ["export", "month_close", "sync"])
def test_replacement_account_cannot_take_over_jobs(queue, monkeypatch, action):
    client, server, uid, web, job = queue
    if action == "sync":
        monkeypatch.setattr(server, "_rq_queue", lambda: None)
        url = "/api/jobs/" + submit(client, web)["job_id"]
        assert client.get(url + "/download", headers=web).status_code == 200
    else:
        submit(client, web, action)
    client.delete(f"/api/users/{uid}").raise_for_status()
    new_id, other, _ = account(client, server, "reporter")
    assert new_id != uid
    if action == "sync":
        assert client.get(url, headers=other).status_code == 404
        assert client.get(url + "/download", headers=other).status_code == 404
    else:
        task = server._backup_tasks.export_excel if action == "export" else server._backup_tasks.month_close_job
        with pytest.raises((HTTPException, ValueError)):
            task(*job.args)
        assert not server._job_visible(server._web_account("reporter"), job)
        assert client.get("/api/periods").json() == []


@pytest.mark.parametrize("previous", [False, True])
def test_old_job_cannot_reclose_reopened_period(queue, previous):
    client, server, _, web, job = queue

    def cycle():
        client.post("/api/month_close/" + MONTH).raise_for_status()
        client.post("/api/period_reopen/" + MONTH).raise_for_status()

    if previous:
        cycle()
    submit(client, web, "month_close")
    cycle()
    before = client.get("/api/periods").json()
    assert before[0]["status"] == "未结账"
    with pytest.raises(HTTPException) as error:
        server._backup_tasks.month_close_job(*job.args)
    assert error.value.status_code == 409
    assert client.get("/api/periods").json() == before
    submit(client, web, "month_close")
    assert server._backup_tasks.month_close_job(*job.args)["ok"] == 1


def test_replay_does_not_replace_posted_vouchers(queue):
    client, server, _, web, job = queue
    client.post("/api/purchase", json=dict(wid=1, supplier="S", mdate=MONTH + "-01",
                                          items=[dict(pid=2, qty=3, price=5)])).raise_for_status()
    submit(client, web, "month_close")
    task = server._backup_tasks.month_close_job
    assert task(*job.args)["vouchers"] > 0
    with closing(server.db()) as c:
        before = [dict(r) for r in c.execute("SELECT * FROM vouchers ORDER BY id")]
    with pytest.raises(HTTPException):
        task(*job.args)
    with closing(server.db()) as c:
        assert [dict(r) for r in c.execute("SELECT * FROM vouchers ORDER BY id")] == before
    assert client.post("/api/jobs/month_close", headers=web, json=dict(period=MONTH)).status_code == 400


@pytest.mark.parametrize("committed", [False, True])
def test_month_close_process_interruption_and_retry(queue, tmp_path, committed):
    client, server, _, web, job = queue
    client.post("/api/purchase", json=dict(wid=1, supplier="S", mdate=MONTH + "-01",
                                          items=[dict(pid=2, qty=3, price=5)])).raise_for_status()
    submit(client, web, "month_close")
    env = dict(os.environ, SQL_PATH=str(tmp_path / "test.db"), BACKUP_DIR=str(tmp_path / "backups"),
               EXPORT_DIR=str(tmp_path / "exports"), REDIS_URL="", JXC_SQLITE_REUSE="0",
               JXC_DB_DSN=server.dbcompat.DSN if server.dbcompat._PG else "")
    # 只退出这个子进程，跳过 Python 的连接清理，模拟工作进程未能向队列确认结果。
    code = """
import json, os, sys, dbcompat
dbcompat.SQLITE_PATH = os.environ["SQL_PATH"]
import server, tasks
args = json.loads(sys.argv[1])
commit = dbcompat.Conn.commit
def interrupt(c):
    row = c.execute("SELECT revision FROM periods WHERE period=?", (args[0],)).fetchone()
    assert row and row[0] == args[3] + 1
    assert c.execute("SELECT 1 FROM vouchers WHERE period=?", (args[0],)).fetchone()
    if sys.argv[2] == "after":
        commit(c)
    os._exit(87)
dbcompat.Conn.commit = interrupt
tasks.month_close_job(*args)
"""
    process = subprocess.run([sys.executable, "-B", "-c", code, json.dumps(job.args), "after" if committed else "before"],
                             cwd=Path(server.__file__).parent, env=env, timeout=60)
    assert process.returncode == 87

    def state():
        with closing(server.db()) as c:
            return ([dict(r) for r in c.execute("SELECT status,revision FROM periods WHERE period=?", (MONTH,))],
                    [dict(r) for r in c.execute("SELECT * FROM vouchers WHERE period=? ORDER BY id", (MONTH,))])

    task = server._backup_tasks.month_close_job
    if not committed:
        assert state() == ([], [])
        assert task(*job.args)["ok"] == 1
    periods, vouchers = state()
    assert periods == [dict(status="已结账", revision=1)]
    assert [(row["debit_acct"], row["credit_acct"], row["amount"]) for row in vouchers] == [
        ("库存商品", "应付账款", 15)]
    with pytest.raises(HTTPException) as error:
        task(*job.args)
    assert error.value.status_code == 400
    assert state() == (periods, vouchers)


def test_invalid_queue_configuration_never_closes_synchronously(app, monkeypatch):
    client, _ = app
    monkeypatch.setenv("REDIS_URL", "bad-config")
    response = client.post("/api/jobs/month_close", json=dict(period=MONTH))
    assert response.status_code == 503
    assert client.get("/api/periods").json() == []


def test_jobs_without_ledger_identity_cannot_run_or_be_claimed(queue):
    client, server, _, web, job = queue
    user = server._web_account("reporter")
    submit(client, web)
    job.meta.pop("epoch")
    job.args[1].pop("epoch")
    assert not server._job_visible(user, job)
    with pytest.raises(ValueError):
        server._backup_tasks.export_excel(*job.args)
    submit(client, web, "month_close")
    job.args = job.args[:4]
    with pytest.raises(HTTPException):
        server._check_job_access(user, job)
    with pytest.raises(ValueError):
        server._backup_tasks.month_close_job(*job.args)
    assert client.get("/api/periods").json() == []


def test_initialization_retires_jobs_only_when_data_is_cleared(queue, monkeypatch):
    client, server, _, web, job = queue
    with monkeypatch.context() as patch:
        patch.setattr(server, "_rq_queue", lambda: None)
        path = "/api/jobs/" + submit(client, web)["job_id"] + "/download"
    submit(client, web, "month_close")
    server._ensure_phase3()
    nothing = dict(confirm="RESET", clear_bills=0, clear_stock=0, clear_products=0, clear_partners=0)
    assert client.post("/api/init_data", json=nothing).json()["cleared"] == []
    assert client.get(path, headers=web).status_code == 200
    assert server._job_visible(server._web_account("reporter"), job)
    client.post("/api/init_data", json=dict(nothing, clear_bills=1, clear_stock=1)).raise_for_status()
    assert client.get(path, headers=web).status_code == 404
    assert not server._job_visible(server._web_account("reporter"), job)
    with pytest.raises(HTTPException) as stale:
        server._backup_tasks.month_close_job(*job.args)
    assert stale.value.status_code == 409
    assert client.get("/api/periods").json() == []
    submit(client, web, "month_close")
    assert server._backup_tasks.month_close_job(*job.args)["ok"] == 1


def test_export_rechecks_ledger_before_publishing(queue, monkeypatch):
    client, server, _, web, job = queue
    submit(client, web)
    tasks = server._backup_tasks
    monkeypatch.setattr(server.native_core, "library", lambda: None)
    save = tasks._save_excel

    def overlap(*args):
        save(*args)
        selection = dict(confirm="RESET", clear_bills=1, clear_stock=1, clear_products=0, clear_partners=0)
        client.post("/api/init_data", json=selection).raise_for_status()

    monkeypatch.setattr(tasks, "_save_excel", overlap)
    with pytest.raises(ValueError, match="账套"):
        tasks.export_excel(*job.args)
    assert not list(Path(tasks.EXPORT_DIR).iterdir())


def test_ledger_identity_is_not_a_user_setting(queue):
    client, server, _, web, _ = queue
    key = server._backup_tasks.JOB_EPOCH_KEY
    epoch = server._web_account("reporter")["job_epoch"]
    for headers in (web, {}):
        for url in ("/api/company", "/api/sysconfig"):
            assert key not in client.get(url, headers=headers).json()
        assert client.post("/api/sysconfig", headers=headers, json=dict(kv={key: "changed"})).status_code == 403
    assert server._web_account("reporter")["job_epoch"] == epoch


def test_failed_write_does_not_publish_or_leave_partial_file(queue, monkeypatch):
    client, server, _, web, job = queue
    submit(client, web)
    tasks = server._backup_tasks
    monkeypatch.setattr(server.native_core, "library", lambda: None)

    def fail(path, *args):
        Path(path).write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(tasks, "_save_excel", fail)
    with pytest.raises(OSError, match="disk full"):
        tasks.export_excel(*job.args)
    assert not list(Path(tasks.EXPORT_DIR).iterdir())


def test_same_tick_sync_exports_keep_each_makers_document(queue, monkeypatch):
    client, server, _, first, _ = queue
    _, second, _ = account(client, server, "other-maker")
    tasks = server._backup_tasks
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    monkeypatch.setattr(tasks, "time", SimpleNamespace(time_ns=lambda: 123456789))
    # 模拟两个进程各放行一次大导出，避免单进程限流让第二个请求等在屏障外。
    monkeypatch.setattr(server.app.state.gate, "large", asyncio.Semaphore(2))
    numbers = []
    for headers, receiver in ((first, "first"), (second, "second")):
        doc = client.post("/api/production/out_batch", headers=headers, json=body(receiver))
        doc.raise_for_status()
        numbers.append(doc.json()["num"])

    # 两个独立登录都生成完文件后，才允许各自把文件移入本人下载目录。
    generate = tasks.export_excel
    kind = "report2:production_out"
    ready = Barrier(2)

    def overlap(report, params):
        result = generate(report, params)
        ready.wait(timeout=15)
        return result

    monkeypatch.setattr(tasks, "export_excel", overlap)

    def download_path(headers):
        response = client.post("/api/jobs/export", headers=headers, json=dict(kind=kind))
        response.raise_for_status()
        return "/api/jobs/" + response.json()["job_id"] + "/download"

    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(download_path, (first, second)))
    assert paths[0] != paths[1]
    for url, number, owner, other in zip(paths, numbers, (first, second), (second, first), strict=True):
        assert client.get(url, headers=other).status_code == 404
        file = client.get(url, headers=owner)
        file.raise_for_status()
        with closing(openpyxl.load_workbook(BytesIO(file.content), read_only=True)) as book:
            header, row = book.active.values
            assert row[header.index("单号")] == number


def test_incomplete_job_cannot_serve_previous_file(queue, monkeypatch):
    client, server, _, web, job = queue
    submit(client, web)
    path = Path(server._backup_tasks.EXPORT_DIR) / "test.xlsx"
    path.parent.mkdir()
    path.write_bytes(b"old result")
    job.is_finished = False
    job.result = dict(file=str(path))
    monkeypatch.setattr(server, "_job_lookup", lambda *args: job)
    assert client.get("/api/jobs/test/download", headers=web).status_code == 404


def test_lost_ack_does_not_trigger_a_second_close(queue, monkeypatch):
    client, server, _, web, _ = queue
    accepted = []

    def enqueue(func, *args, **kw):
        accepted.append((kw["job_id"], args))
        raise TimeoutError

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    result = client.post("/api/jobs/month_close", headers=web, json=dict(period=MONTH))
    (jid, args), = accepted
    assert result.status_code == 503 and jid in result.json()["detail"]
    assert client.get("/api/periods").json() == []
    assert server._backup_tasks.month_close_job(*args)["ok"] == 1


def test_period_revision_upgrade_preserves_old_period(app):
    client, server = app
    client.post("/api/month_close/" + MONTH).raise_for_status()
    before = client.get("/api/periods").json()
    with closing(server.db()) as c:
        c.execute("ALTER TABLE periods DROP COLUMN revision")
        c.execute("DELETE FROM schema_migrations WHERE version=33")
        c.commit()
    assert client.get("/api/health").status_code == 503
    assert server.migrations.apply_all() == [33]
    assert server.migrations.apply_all() == []
    assert client.get("/api/periods").json() == before
    assert client.get("/api/health").status_code == 200
