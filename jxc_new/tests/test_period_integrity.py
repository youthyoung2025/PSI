"""Month-end review, concurrent reversal and stale confirmations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from test_mobile_web import mobile
from test_production_permissions import account, grant
from conftest import production_headers
from test_workflows import MONTH, identity, line, order, parallel, post, review, scalar, trade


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


def work(client, phone):
    response = client.get("/api/mobile/queue?include_created=1", headers=phone)
    response.raise_for_status()
    return {(r["key"], r.get("mine", False)): r["count"] for r in response.json()}


@pytest.mark.parametrize("kind,title", [("out", "生产领料"), ("in", "生产入库")])
@pytest.mark.parametrize("approved", [False, True])
def test_closed_production_history_vs_actionable_review(trade, kind, title, approved):
    client, server = trade
    key = "prod_" + kind
    uid, maker, owner_phone = account(client, server, "creator")
    rid, reviewer, phone = account(client, server, "auditor")
    grant(client, uid, key, dict(scope="self", create=True, edit="self", delete="self"))
    grant(client, rid, key, dict(scope="department", department=3, audit=True, reverse=True))

    def make(month):
        data = dict(mdate=month + "-02", dept="3", receiver="receiver", wid=1, items=[line(1), line(1)])
        response = client.post("/api/production/" + kind + "_batch", headers=maker, json=data)
        response.raise_for_status()
        return response.json()["num"]

    def records(who, **kw):
        params = dict(ptype=title, d1=MONTH + "-01", d2=MONTH + "-28", **kw)
        result = client.get("/api/productions", params=params, headers=who)
        result.raise_for_status()
        return result.json()

    closed, active = make(OTHER), make(MONTH)
    path = "/api/mobile/document/" + key + "/" + closed
    if approved:
        client.post(path + "/audit", headers=production_headers(client, path, phone), json=dict(status="已审核")).raise_for_status()
    qty = scalar(server, "SELECT qty FROM stock WHERE wid=1")
    post(client, "month_close/" + OTHER)
    assert work(client, phone) == {(key, False): 1}
    assert work(client, owner_phone) == {(key, True): 1 if approved else 2}
    assert client.get("/api/production_pending", headers=reviewer).json()[key] == dict(mine=0, review=1)
    for actor in (phone, reviewer):
        assert [r["num"] for r in records(actor, pending=1)] == [active, active]
        assert not records(actor, pending=1, num=closed)
    for actor in (maker, owner_phone):
        assert {r["num"] for r in records(actor, mine=1)} == ({active} if approved else {closed, active})
        assert {r["num"] for r in records(actor, awaiting=1)} == ({active} if approved else {closed, active})
        old = records(actor, num=closed.lower())
        assert len(old) == 2 and all(r["period_closed"] is True and r["actions"] == [] for r in old)
    for who, url in [(reviewer, "/api/production/" + closed), (phone, path)]:
        head = client.get(url, headers=who).json()["head"]
        assert head["period_closed"] is True and head["actions"] == []
        assert head["audit"] == ("已审核" if approved else "待审核")
    body = dict(status="待审核" if approved else "已审核")
    assert client.post(path + "/audit", headers=phone, json=body).status_code == 409
    assert scalar(server, "SELECT qty FROM stock WHERE wid=1") == qty
    post(client, "period_reopen/" + OTHER)
    head = client.get(path, headers=phone).json()["head"]
    assert not head["period_closed"] and ("reverse" if approved else "audit") in head["actions"]
    client.post(path + "/audit", headers=production_headers(client, path, phone), json=body).raise_for_status()
    assert work(client, phone) == {(key, False): 2 if approved else 1}


@pytest.mark.parametrize("kind,title", [("purchase", "采购单"), ("sale", "销售单")])
def test_closed_approval_pauses_without_restarting_flow(trade, kind, title):
    client, server = trade
    _, assigned, phone = account(client, server, "checker")
    post(client, "approval_flow/" + title, levels=[dict(level=1, approver="admin"), dict(level=2, approver="checker")])
    num = post(client, kind, **order(kind, mdate=OTHER + "-01"))["num"]
    review(client, f"{kind}/{num}")
    path = "/api/approve/" + num
    first, = client.get("/api/approvals/pending").json()
    client.post(path, json=first).raise_for_status()
    pending = "/api/approvals/pending"
    step, = client.get(pending, headers=assigned).json()
    assert step["level"] == 2
    history = client.get("/api/approvals/" + num).json()
    post(client, "month_close/" + OTHER)
    assert client.get(pending, headers=assigned).json() == []
    assert client.get("/api/mobile/workspace", headers=phone).json()["tasks"] == []
    assert client.get("/api/approvals/" + num).json() == history
    assert client.get(f"/api/{kind}/{num}", headers=phone).json()["head"]["period_closed"] is True
    assert client.post(path, json=step, headers=assigned).status_code == 409
    post(client, "period_reopen/" + OTHER)
    assert client.get(pending, headers=assigned).json() == [step]
    assert client.get("/api/mobile/workspace", headers=phone).json()["tasks"][0]["id"] == step["id"]
    assert client.post(path, json=step, headers=assigned).json()["audit"] == "已审核"
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1


@pytest.mark.parametrize("key,query", [
    ("sale", "sale"), ("purchase", "purchase"),
    ("misc_in", "misc/misc_in"), ("misc_out", "misc/misc_out"),
    ("transfer", "miscq?bname=调拨"), ("check", "miscq?bname=盘点"),
    ("income", "income_expense?ietype=收入"), ("expense", "income_expense?ietype=支出"),
    ("c_prepaid", "fundbill?btype=预收款"), ("s_prepaid", "fundbill?btype=预付款"),
])
def test_shared_review_count_matches_open_documents_only(trade, key, query):
    client, server = trade
    phone = mobile(client)
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=50 WHERE name='现金账户'")
        c.commit()

    def make(month):
        day = month + "-02"
        if key in ("sale", "purchase"):
            return post(client, key, **order(key, mdate=day))["num"]
        if key in ("income", "expense"):
            return post(client, "income_expense", mdate=day, account="现金账户", amount=2,
                        ietype="收入" if key == "income" else "支出")["num"]
        if key.endswith("_prepaid"):
            return post(client, "fundbill", mdate=day, account="现金账户", amount=2, partner="C" if key == "c_prepaid" else "S",
                        btype="预收款" if key == "c_prepaid" else "预付款")["num"]
        if key == "transfer":
            return post(client, key, mdate=day, wid_from=1, wid_to=2, items=[line(1)])["num"]
        return post(client, query.split("?")[0] if key != "check" else key, mdate=day, wid=1, items=[line(1)])["num"]

    closed, active = make(OTHER), make(MONTH)
    path = "/api/" + query
    pending = path + ("&" if "?" in query else "?") + "pending=1"
    assert work(client, phone)[key, False] == 2
    post(client, "month_close/" + OTHER)
    assert work(client, phone)[key, False] == 1
    assert [r["num"] for r in client.get(pending, headers=phone).json()] == [active]
    rows = client.get(path, headers=phone).json()
    assert {r["num"]: r["period_closed"] for r in rows} == {closed: True, active: False}
    assert all(r["audit"] == "待审核" for r in rows)
    if key in ("income", "expense"):
        assert {r["num"] for r in client.get(path.replace("expense?", "expense_q?")).json() if r["period_closed"]} == {closed}
    elif key == "misc_in":
        assert {r["num"] for r in client.get(path + "/items").json() if r["period_closed"]} == {closed}
    if key in ("misc_in", "misc_out", "check", "transfer", "sale", "purchase"):
        detail = ("/api/" + key if key in ("sale", "purchase") else "/api/mobile/document/" + key) + "/" + closed
        assert client.get(detail, headers=phone).json()["head"]["period_closed"] is True
    def audit(num):
        base = "/api/" + key if key in ("sale", "purchase") else "/api/mobile/document/" + key
        body = {"status": "已审核"}
        headers = phone
        if key in ("sale", "purchase"):
            body = client.get(base + "/" + num, headers=phone).json()["review"] or body
        elif key in ("misc_in", "misc_out", "check", "transfer"):
            from conftest import misc_headers
            headers = misc_headers(client, base + "/" + num, phone)
        return client.post(base + "/" + num + "/audit", json=body, headers=headers)
    assert audit(closed).status_code == 409
    audit(active).raise_for_status()
    assert (key, False) not in work(client, phone)
    assert not client.get(pending, headers=phone).json()
    post(client, "period_reopen/" + OTHER)
    assert work(client, phone)[key, False] == 1
    assert [r["num"] for r in client.get(pending, headers=phone).json()] == [closed]
    audit(closed).raise_for_status()


@pytest.mark.parametrize("kind", ["sale", "purchase", "quote"])
def test_source_month_does_not_lock_order_queue_or_conversion(trade, kind):
    client, _ = trade
    phone = mobile(client)
    path = "quote" if kind == "quote" else "porder/" + kind
    party = {"customer": "C"} if kind == "quote" else {"partner": "C" if kind == "sale" else "S"}
    num = post(client, path, mdate=OTHER + "-02", wid=1, items=[line(1)], **party)["num"]
    post(client, "month_close/" + OTHER)
    key = "quote" if kind == "quote" else kind + "_order"
    assert work(client, phone)[key, False] == 1
    result = post(client, path + ("/tosale" if kind == "quote" else "/tobill"), num=num, mdate=MONTH + "-01")
    assert result["billnum"]
    assert (key, False) not in work(client, phone)


def test_reopen_respects_current_customer_and_review_permissions(trade):
    client, server = trade
    uid, pc, phone = account(client, server, "seller")
    post(client, "customers", name="D")
    post(client, "approval_flow/销售单", levels=[dict(level=1, approver="seller")])
    first = post(client, "sale", **order("sale"))["num"]
    review(client, f"sale/{first}")
    second = post(client, "sale", **order("sale"))["num"]
    other = post(client, "sale", **order("sale", customer="D"))["num"]
    step, = client.get("/api/approvals/pending", headers=pc).json()
    post(client, "month_close/" + MONTH)
    post(client, "custauth", username="seller", customers=["D"])
    post(client, "period_reopen/" + MONTH)
    assert client.get("/api/approvals/pending", headers=pc).json() == []
    assert client.get("/api/mobile/workspace", headers=phone).json()["tasks"] == []
    assert client.post("/api/approve/" + first, headers=phone, json=step).status_code == 403
    assert work(client, phone)["sale", False] == 1
    for actor in (phone, pc):
        assert [r["num"] for r in client.get("/api/sale?pending=1", headers=actor).json()] == [other]
    post(client, "custauth", username="seller", customers=["C"])
    assert client.get("/api/approvals/pending", headers=pc).json() == [step]
    assert [r["num"] for r in client.get("/api/sale?pending=1", headers=phone).json()] == [second]
    client.put(f"/api/users/{uid}/perms", json={"perms": {"menu:sale": False}}).raise_for_status()
    assert ("sale", False) not in work(client, phone)
    assert client.get("/api/sale?pending=1", headers=phone).json() == []
    assert {r["num"] for r in client.get("/api/sale", headers=phone).json()} == {first, second}


def test_shared_pending_is_not_cut_off_by_history_limit(trade):
    client, server = trade
    phone = mobile(client)
    path = "misc/misc_in"
    num = post(client, path, mdate=MONTH + "-01", wid=1, items=[line(1)])["num"]
    post(client, "month_close/" + OTHER)
    with closing(server.db()) as c:
        c.execute("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<5000)
            INSERT INTO misc_stock(num,mdate,btype,audit,makedate)
            SELECT 'old-' || i,?,'其它入库','待审核','2099-01-01' FROM n""", (OTHER + "-02",))
        c.commit()
    assert work(client, phone)["misc_in", False] == 1
    assert [r["num"] for r in client.get("/api/" + path + "?pending=1", headers=phone).json()] == [num]
    post(client, "period_reopen/" + OTHER)
    assert work(client, phone)["misc_in", False] == 5001
    assert len(client.get("/api/" + path + "?pending=1", headers=phone).json()) == 5001


@pytest.mark.parametrize("column,value", [("mdate", OTHER + "-01"), ("wid", 2), ("inventory_tracked", 1)])
def test_pending_never_offers_partial_production_document(trade, column, value):
    client, server = trade
    phone = mobile(client)
    num = post(client, "production/in_batch", mdate=MONTH + "-01", wid=1, items=[line(1), line(1)])["num"]
    with closing(server.db()) as c:
        c.execute(f"UPDATE productions SET {column}=? WHERE id=(SELECT MAX(id) FROM productions WHERE num=?)", (value, num))
        c.commit()
    post(client, "month_close/" + OTHER)
    assert ("prod_in", False) not in work(client, phone)
    query = "/api/productions?ptype=生产入库"
    assert client.get(query + "&pending=1", headers=phone).json() == []
    assert len(client.get(query + "&num=" + num, headers=phone).json()) == 2
    assert client.post(f"/api/production/{num}/audit", json={"status": "已审核"}).status_code == 409
    if column == "mdate":
        head = client.get("/api/production/" + num).json()["head"]
        assert head["period_closed"] is True and head["actions"] == []
