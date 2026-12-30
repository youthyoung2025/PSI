"""Month-end review, concurrent reversal and stale confirmations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from test_workflows import MONTH, identity, line, order, parallel, post, trade


WEB = {"X-JXC-Client": "desktop-web"}
CLOSE = "/api/month_close/" + MONTH
REOPEN = "/api/period_reopen/" + MONTH
VIEW = "/api/periods/" + MONTH
OTHER = "2020-05" if MONTH != "2020-05" else "2020-06"


def state(server):
    with closing(server.db()) as c:
        return ([dict(r) for r in c.execute("SELECT * FROM periods ORDER BY period")],
                [dict(r) for r in c.execute("SELECT * FROM vouchers ORDER BY id")])


def view(client, period=MONTH, **kwargs):
    response = client.get("/api/periods/" + period, **kwargs)
    assert response.is_success, response.text
    return response.json()


def change(client, path, review, status=200, headers=WEB):
    response = client.post(path, headers=headers, json={"expected": review["expected"]})
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("previous", [False, True])
def test_reopen_requires_a_closed_month_even_for_legacy_callers(app, previous):
    client, server = app
    if previous:
        client.post(CLOSE).raise_for_status()
        client.post(REOPEN).raise_for_status()
    before = state(server)
    response = client.post(REOPEN)
    assert state(server) == before
    assert response.status_code == 409


@pytest.mark.parametrize("path", [CLOSE, REOPEN])
def test_do_not_discard_vouchers_in_an_open_period(app, path):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO vouchers(period,vno,debit_acct,credit_acct,amount) VALUES(?,?,?,?,?)",
                  (MONTH, "old", "库存商品", "应付账款", 22))
        c.commit()
    before = state(server)
    response = client.post(path, json={})
    assert state(server) == before
    assert response.status_code == 409
    assert view(client)["vouchers"] == before[1]


@pytest.mark.parametrize("reopen", [False, True])
def test_old_browser_cannot_submit_without_review(trade, reopen):
    client, server = trade
    post(client, "purchase", **order("purchase"))
    if reopen:
        client.post(CLOSE).raise_for_status()
        client.post(REOPEN).raise_for_status()
        post(client, "purchase", **order("purchase", line(2)))
        client.post(CLOSE).raise_for_status()
        assert len(state(server)[1]) == 2
    before = state(server)
    response = client.post(REOPEN if reopen else CLOSE, headers=WEB, json={})
    assert state(server) == before
    assert response.status_code == 409


def test_only_one_concurrent_reopen_advances_revision(trade):
    client, server = trade
    post(client, "purchase", **order("purchase"))
    client.post(CLOSE).raise_for_status()
    assert parallel(lambda: client.post(REOPEN)) == [200, 409]
    periods, vouchers = state(server)
    assert not vouchers
    assert periods == [dict(period=MONTH, status="未结账", revision=2, closed_at=None)]
    with closing(server.db()) as c:
        logs = list(c.execute("SELECT username,action,detail FROM system_log WHERE action IN ('期末结账','反结账') ORDER BY id"))
    assert [(r["username"], r["action"]) for r in logs] == [("admin", "期末结账"), ("admin", "反结账")]
    assert all(MONTH in r["detail"] and "1 张" in r["detail"] for r in logs)


@pytest.mark.parametrize("path", [CLOSE, REOPEN])
def test_logging_failure_rolls_back_period_and_vouchers(trade, path, monkeypatch):
    client, server = trade
    post(client, "purchase", **order("purchase"))
    if path == REOPEN:
        client.post(CLOSE).raise_for_status()
    before = state(server)
    execute = server.dbcompat.Conn.execute

    def interrupt(c, sql, params=()):
        if sql.startswith("INSERT INTO system_log"):
            raise HTTPException(503, "log unavailable")
        return execute(c, sql, params)

    with monkeypatch.context() as patch:
        patch.setattr(server.dbcompat.Conn, "execute", interrupt)
        assert client.post(path).status_code == 503
    assert state(server) == before
    client.post(path).raise_for_status()


def test_review_is_one_snapshot_even_if_reopened_between_reads(trade, monkeypatch):
    client, server = trade
    post(client, "purchase", **order("purchase"))
    client.post(CLOSE).raise_for_status()
    before = view(client)
    reached, resume = Event(), Event()
    original = server._period_vouchers

    def delayed(c, period):
        reached.set()
        assert resume.wait(15)
        return original(c, period)

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        patch.setattr(server, "_period_vouchers", delayed)
        reader = pool.submit(view, client)
        try:
            assert reached.wait(15)
            change(client, REOPEN, before)
        finally:
            resume.set()
        assert reader.result(timeout=15) == before
    assert view(client)["status"] == "未结账"


def test_review_round_trip_preserves_other_month_and_matches_ledger(trade):
    client, server = trade
    post(client, "purchase", **order("purchase", line(1, "10.1234567891")))
    post(client, "purchase", **order("purchase", mdate=OTHER + "-01"))
    old = view(client)
    assert old["period"] == MONTH and old["status"] == "未结账" and old["closed_at"] is None
    assert not old["vouchers"] and not old["ledger"]["rows"]
    assert state(server) == ([], [])
    change(client, "/api/month_close/" + OTHER, view(client, OTHER))
    other = view(client, OTHER)
    assert change(client, CLOSE, old)["vouchers"] == 1
    current = view(client)
    assert current["period"] == MONTH and current["status"] == "已结账" and current["closed_at"]
    assert current["ledger"] == client.get("/api/ledger/" + MONTH).json()
    assert current["ledger"]["total_debit"] == 10.1234567891
    assert current["vouchers"] == client.get("/api/vouchers", params={"period": MONTH}).json()
    change(client, REOPEN, current)
    latest = view(client)
    assert latest["status"] == "未结账" and latest["closed_at"] is None and not latest["vouchers"]
    assert not latest["ledger"]["rows"] and latest["expected"] != old["expected"]
    assert view(client, OTHER) == other


@pytest.mark.parametrize("reopen", [False, True])
def test_old_confirmation_cannot_repeat_a_completed_cycle(trade, reopen):
    client, server = trade
    post(client, "purchase", **order("purchase"))
    if reopen:
        client.post(CLOSE).raise_for_status()
    old = view(client)
    action = REOPEN if reopen else CLOSE
    change(client, action, old)
    if reopen:
        post(client, "purchase", **order("purchase", line(3)))
    client.post(CLOSE if reopen else REOPEN).raise_for_status()
    before = state(server)
    assert len(before[1]) == (2 if reopen else 0)
    change(client, action, old, 409)
    assert state(server) == before
    change(client, action, view(client))


@pytest.mark.parametrize("change_kind", ["month", "operator", "restore"])
def test_confirmation_is_bound_to_month_operator_and_database(trade, change_kind):
    client, server = trade
    client.post(CLOSE).raise_for_status()
    client.post("/api/month_close/" + OTHER).raise_for_status()
    review = view(client, OTHER if change_kind == "month" else MONTH)
    headers = WEB | identity(client, "A") if change_kind == "operator" else WEB
    if change_kind == "restore":
        with closing(server.db()) as c:
            epoch = server._setting_get(c, server._backup_tasks.JOB_EPOCH_KEY)
            assert epoch and epoch not in str(review)
            c.execute("UPDATE settings SET value='new-book' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
            c.commit()
    before = state(server)
    change(client, REOPEN, review, 409, headers)
    assert state(server) == before
    change(client, REOPEN, view(client, headers=headers), headers=headers)


@pytest.mark.parametrize("payload", [{"expected": ""}, {"expected": None}, {"expect": "0" * 64}])
def test_invalid_review_does_not_fall_back_to_unconditional_reopen(app, payload):
    client, server = app
    client.post(CLOSE).raise_for_status()
    before = state(server)
    response = client.post(REOPEN, json=payload)
    assert state(server) == before
    assert response.status_code in (409, 422)


@pytest.mark.parametrize("denied", ["bank", "menu:bizcenter"])
def test_review_requires_same_authorization_as_posting(trade, denied):
    client, server = trade
    clerk = identity(client, "A")
    with closing(server.db()) as c:
        c.execute("UPDATE users SET perms=? WHERE username='A'", (json.dumps({denied: False}),))
        c.commit()
    assert client.get(VIEW, headers=clerk).status_code == 403
    assert client.get("/api/periods/2025-13").status_code == 400


@pytest.mark.parametrize("denied", ["bank", "menu:bizcenter", "menu:syslog"])
def test_period_activity_requires_log_and_finance_permissions(trade, denied):
    client, server = trade
    clerk = identity(client, "A")
    client.post(CLOSE).raise_for_status()
    client.post(REOPEN).raise_for_status()
    with closing(server.db()) as c:
        c.execute("UPDATE users SET perms=? WHERE username='A'", (json.dumps({denied: False}),))
        c.commit()
    for action in ("期末结账", "反结账", ""):
        query = dict(action=action)
        assert client.get("/api/syslog", params=query).json()
        response = client.get("/api/syslog", params=query, headers=clerk)
        if denied == "menu:syslog":
            assert response.status_code == 403
        else:
            assert bool(response.json()) == (not action)
            assert all(r["action"] == "登录" for r in response.json())


@pytest.mark.parametrize("queued", [False, True])
def test_job_submission_rechecks_review_before_enqueue_or_sync(app, queued, monkeypatch):
    client, server = app
    jobs = []

    def enqueue(name, *args, **kwargs):
        jobs.append(args)
        return SimpleNamespace(id="test", get_status=lambda **kw: "queued")

    queue = SimpleNamespace(enqueue=enqueue) if queued else None
    monkeypatch.setattr(server, "_rq_queue", lambda: queue)
    old = view(client)
    client.post(CLOSE).raise_for_status()
    client.post(REOPEN).raise_for_status()
    before = state(server)
    path = "/api/jobs/month_close"
    assert client.post(path, json=dict(period=MONTH, expected=old["expected"])).status_code == 409
    assert state(server) == before and not jobs
    current = view(client)
    client.post(path, json=dict(period=MONTH, expected=current["expected"])).raise_for_status()
    if queued:
        assert len(jobs) == 1 and jobs[0][3] == 2 and state(server) == before
    else:
        assert view(client)["status"] == "已结账"
