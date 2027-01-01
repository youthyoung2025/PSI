"""Files and job metadata must not use the account from before a queue lookup."""
from contextlib import closing
from io import BytesIO
import sys
from types import SimpleNamespace

import openpyxl
import pytest

from test_production_permissions import account
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke
from test_workflows import order, post, trade


@pytest.fixture
def reporting(trade, monkeypatch, tmp_path):
    client, server = trade
    _, web, _ = account(client, server, "stock-clerk")
    post(client, "sale", **order("sale"))
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path / "exports"))
    return client, server, web


def report(client, headers):
    result = client.post("/api/jobs/export", headers=headers, json=dict(kind="finance_summary", ftype="customer"))
    result.raise_for_status()
    return "/api/jobs/" + result.json()["job_id"]


def workbook(client, url, headers):
    result = client.get(url + "/download", headers=headers)
    result.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as book:
        header, row = book.active.values
        assert (row[header.index("partner")], row[header.index("owed")]) == ("C", 10)


@pytest.mark.parametrize("suffix", ["", "/download"])
@pytest.mark.parametrize("case,code", [*IDENTITY_CHANGES, ("export", 403), ("summary", 404)])
def test_local_finance_job_rechecks_login_and_permissions(reporting, monkeypatch, suffix, case, code):
    client, server, web = reporting
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    url = report(client, web)
    assert client.get(url, headers=web).json()["status"] == "finished"
    workbook(client, url, web)
    if case in ("export", "summary"):
        _before_write(server, monkeypatch, _revoke("export" if case == "export" else "menu:c_sum"))
    else:
        _interrupt_clerk(server, monkeypatch, web, case)
    result = client.get(url + suffix, headers=web)
    assert result.status_code == code, result.status_code
    assert set(result.json()) == {"detail"}
    assert "content-disposition" not in result.headers


@pytest.fixture
def queued_report(reporting, monkeypatch):
    import rq
    from rq.job import Job

    client, server, web = reporting
    job = SimpleNamespace(is_finished=True, is_failed=False, enqueued_at=None, get_status=lambda **kw: "finished")

    def enqueue(func, *args, **kw):
        job.id, job.func_name, job.meta, job.args = kw["job_id"], func, kw["meta"], args
        return job

    queue = SimpleNamespace(connection=object(), enqueue=enqueue, get_job_ids=lambda **kw: [job.id])
    monkeypatch.setattr(server, "_rq_queue", lambda: queue)
    url = report(client, web)
    monkeypatch.setattr(rq, "get_current_job", lambda: job)
    job.result = server._backup_tasks.export_excel(*job.args)
    monkeypatch.setattr(Job, "fetch", staticmethod(lambda *args, **kw: job))
    assert client.get("/api/jobs", headers=web).json()[0]["job_id"] == job.id
    assert client.get(url, headers=web).json()["status"] == "finished"
    workbook(client, url, web)
    return client, server, web, job, queue, {"list": "/api/jobs", "status": url, "download": url + "/download"}


@pytest.mark.parametrize("endpoint", ["list", "status", "download"])
@pytest.mark.parametrize("permission", ["menu:c_sum", "export", "logout", "restore"])
def test_finance_job_revoked_while_fetching_queue(queued_report, monkeypatch, endpoint, permission):
    from rq.job import Job

    client, server, web, job, queue, paths = queued_report

    def fetch(job_id, connection):
        assert job_id == job.id and connection is queue.connection
        with closing(server.db()) as c:
            if permission == "logout":
                token = server.credentials.token_key(web["Authorization"].removeprefix("Bearer "))
                assert c.execute("DELETE FROM auth_tokens WHERE token=?", (token,)).rowcount == 1
            elif permission == "restore":
                key = server._backup_tasks.JOB_EPOCH_KEY
                assert c.execute("UPDATE settings SET value='restored' WHERE key=?", (key,)).rowcount == 1
            else:
                _revoke(permission)(c)
            c.commit()
        return job

    monkeypatch.setattr(Job, "fetch", staticmethod(fetch))
    result = client.get(paths[endpoint], headers=web)
    if endpoint == "list" and permission in ("export", "menu:c_sum"):
        assert result.status_code == 200 and result.json() == []
    else:
        assert result.status_code == {"logout": 401, "restore": 409}.get(permission, 403), result.status_code
        assert set(result.json()) == {"detail"}
        assert "content-disposition" not in result.headers


@pytest.mark.parametrize("endpoint", ["status", "download"])
def test_finance_job_revoked_while_loading_result(queued_report, monkeypatch, endpoint):
    from rq.job import Job

    client, server, web, job, _, paths = queued_report

    class SlowResult:
        def __getattr__(self, name):
            if name == "result":
                with closing(server.db()) as c:
                    _revoke("export")(c)
                    c.commit()
            return getattr(job, name)

    monkeypatch.setattr(Job, "fetch", staticmethod(lambda *args, **kw: SlowResult()))
    result = client.get(paths[endpoint], headers=web)
    assert result.status_code == 403, result.status_code
    assert set(result.json()) == {"detail"}
    assert "content-disposition" not in result.headers


@pytest.mark.parametrize("permission", ["menu:c_sum", "export"])
def test_job_rechecks_before_submission(reporting, monkeypatch, permission):
    client, server, web = reporting
    submitted = []

    def enqueue(*args, **kw):
        submitted.append(kw["job_id"])
        return SimpleNamespace(id=kw["job_id"])

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.post("/api/jobs/export", headers=web, json=dict(kind="finance_summary", ftype="customer"))
    assert result.status_code == 403, result.status_code
    assert not submitted
