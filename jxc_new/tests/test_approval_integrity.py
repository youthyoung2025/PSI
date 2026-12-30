"""Trade review: match the original bill, approval round, step and account."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from fastapi import HTTPException

from test_production_permissions import account
from test_workflows import DAY, MONTH, edit_bill, identity, line, order, parallel, post, review, scalar, trade


@pytest.fixture(params=[("sale", "销售单"), ("purchase", "采购单")], ids=["sale", "purchase"])
def bill(trade, request):
    client, server = trade
    kind, label = request.param
    uid, maker, phone = account(client, server, "maker")
    body = order(kind, keyman="other")
    num = client.post("/api/" + kind, json=body, headers=maker).json()["num"]
    return client, server, kind, label, uid, maker, phone, f"{kind}/{num}", num


def detail(client, path, headers=None):
    response = client.get("/api/" + path, headers=headers)
    response.raise_for_status()
    return response.json()


def attempt(client, path, body, status=409, headers=None):
    response = client.post("/api/" + path + "/audit", headers=headers, json=body)
    assert response.status_code == status, response.text
    return response.json()


def ledger(server, kind):
    party = "customers" if kind == "sale" else "suppliers"
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT qty FROM stock WHERE pid=1 AND wid=1") == (9 if kind == "sale" else 11)
    assert scalar(server, "SELECT money FROM " + party) == 10


def start(client, label, path, maker, levels=1):
    post(client, "approval_flow/" + label,
         levels=[dict(level=i, approver=name) for i, name in enumerate(["A", "B"][:levels], 1)])
    assert review(client, path, headers=maker)["status"] == "审批中"
    return detail(client, path, maker)["review"]


def test_late_recall_is_not_a_reversal(bill):
    client, server, kind, label, _, maker, phone, path, num = bill
    old = start(client, label, path, maker)
    assert old == detail(client, path, phone)["review"]
    step, = detail(client, "approvals/pending", identity(client, "A"))
    client.post("/api/approve/" + num, headers=identity(client, "A"), json=step).raise_for_status()
    before = detail(client, path, phone)
    assert before["head"]["audit"] == "已审核" and before["head"]["auditor"] == "Alice"
    assert before["steps"][0]["status"] == "已审批"
    for invalid in [dict(status="待审核"), old, old | {"action": "reverse"}, before["review"] | {"action": "recall"}]:
        attempt(client, path, invalid, headers=phone)
    assert detail(client, path, phone) == before
    review(client, path, "reverse", maker)
    after = detail(client, path, maker)
    assert after["head"]["audit"] == "待审核" and after["head"]["auditor"] == "" and not after["steps"]
    assert [log["action"] for log in after["logs"]] == ["提交审批", "审批通过 L1", "反审"]
    ledger(server, kind)


def test_next_level_and_new_round_require_new_confirmation(bill):
    client, server, kind, label, _, maker, phone, path, num = bill
    a = identity(client, "A")
    first = start(client, label, path, maker, 2)
    step, = detail(client, "approvals/pending", a)
    client.post("/api/approve/" + num, headers=a, json=step).raise_for_status()
    second = detail(client, path, phone)
    assert second["review"]["action"] == "recall" and second["review"] != first
    attempt(client, path, first, headers=phone)
    assert detail(client, path, phone) == second
    review(client, path, "recall", phone)
    review(client, path, headers=maker)
    current = detail(client, path, phone)
    assert current["steps"][0]["id"] != step["id"]
    for old in (first, second["review"], dict(status="待审核")):
        attempt(client, path, old, headers=maker)
    assert detail(client, path, phone) == current
    assert [(r["action"], r["level"]) for r in current["logs"]] == [
        ("提交审批", 1), ("审批通过 L1", 1), ("撤回审批", 2), ("提交审批", 1)]
    assert scalar(server, "SELECT count(*) FROM system_log WHERE action=? AND detail=?", label + "撤回审批", num) == 1
    ledger(server, kind)


def test_recall_uses_login_not_real_name_or_handler(bill):
    client, server, kind, label, uid, maker, phone, path, num = bill
    other_id, pc, mobile = account(client, server, "other")
    old = start(client, label, path, maker)
    for who in (pc, mobile, identity(client, "A")):
        data = detail(client, path, who)
        assert data["head"]["operator"] == "maker" and data["head"]["keyman"] == "other"
        assert data["review"] is None
        attempt(client, path, old, 403, who)
    assert client.put(f"/api/users/{uid}", json={"username": "left"}).status_code == 409
    assert client.delete(f"/api/users/{uid}").status_code == 409
    # Simulate a legacy orphaned maker; the name cannot be inherited.
    with closing(server.db()) as c:
        c.execute(f"UPDATE {kind}_orders SET operator='legacy' WHERE num=?", (num,))
        c.commit()
    assert client.post("/api/users", json=dict(username="legacy", password="new-user-123")).status_code == 409
    assert client.put(f"/api/users/{other_id}", json={"username": "legacy"}).status_code == 409
    attempt(client, path, old, 403, phone)
    review(client, path, "recall")
    assert detail(client, path)["logs"][-1]["username"] == "admin"
    ledger(server, kind)


def test_direct_review_requires_current_bill_and_round(bill):
    client, server, kind, _, _, maker, phone, path, _ = bill
    first = detail(client, path, maker)["review"]
    for who in (maker, phone, {"X-JXC-Client": "desktop-web"}, None):
        for old in [dict(status="已审核"), dict(status="待审核"), dict(action="audit", status="已审核")]:
            assert "升级" in attempt(client, path, old, headers=who)["detail"]
    for bad in [dict(expected=""), dict(expected=None), dict(action="other"), dict(typo=first["expected"])]:
        attempt(client, path, first | bad, 422, phone)
    attempt(client, path, first | dict(status="待审核"), headers=phone)
    attempt(client, path, first)
    assert parallel(lambda: client.post("/api/" + path + "/audit", json=first, headers=phone)) == [200, 409]
    reverse = detail(client, path, phone)["review"]
    assert reverse["action"] == "reverse"
    review(client, path, "reverse", maker)
    attempt(client, path, first, headers=maker)
    review(client, path, headers=phone)
    attempt(client, path, reverse, headers=phone)
    data = detail(client, path, maker)
    assert data["head"]["audit"] == "已审核" and data["head"]["auditor"] == "同名"
    assert [log["action"] for log in data["logs"]] == ["已审核", "反审", "已审核"]
    ledger(server, kind)


def test_confirmations_do_not_follow_another_bill_edit_or_flow(bill):
    client, server, kind, label, _, maker, phone, path, _ = bill
    old = detail(client, path, maker)["review"]
    other = post(client, kind, **order(kind))["num"]
    attempt(client, kind + "/" + other, old, headers=maker)
    for params in ({}, {"for_bill": 1}):
        for row in client.get("/api/" + kind, params=params, headers=maker).json():
            assert not {"steps", "logs", "review", "expected", "changes"}.intersection(row)
    edit_bill(client, "/api/" + path, headers=maker, json=order(kind, line(2, 5))).raise_for_status()
    attempt(client, path, old, headers=phone)
    changed = detail(client, path, maker)["review"]
    post(client, "approval_flow/" + label, levels=[dict(level=1, approver="A")])
    attempt(client, path, changed, headers=maker)
    configured = detail(client, path, maker)["review"]
    post(client, "approval_flow/" + label, levels=[])
    attempt(client, path, configured, headers=maker)
    assert scalar(server, "SELECT count(*) FROM approval_logs") == 0
    assert review(client, path, headers=phone)["status"] == "已审核"


def test_close_reopen_and_restore_do_not_reactivate_old_recall(bill):
    client, server, kind, label, _, maker, phone, path, _ = bill
    before = start(client, label, path, maker)
    post(client, "month_close/" + MONTH)
    closed = detail(client, path, phone)
    assert closed["review"] is None and closed["steps"] and closed["logs"]
    assert "已结账" in attempt(client, path, before, headers=phone)["detail"]
    post(client, "period_reopen/" + MONTH)
    attempt(client, path, before, headers=maker)
    old = detail(client, path, phone)["review"]
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        c.commit()
    attempt(client, path, old, headers=phone)
    assert detail(client, path)["steps"] == closed["steps"]
    review(client, path, "recall", phone)
    ledger(server, kind)


@pytest.mark.parametrize("approve", [False, True])
def test_rights_rechecked_after_middleware(bill, monkeypatch, approve):
    client, server, kind, label, _, maker, _, path, num = bill
    body = start(client, label, path, maker)
    who = identity(client, "A") if approve else maker
    url = "/api/approve/" + num if approve else "/api/" + path + "/audit"
    if approve:
        body, = detail(client, "approvals/pending", who)
    original = server._lock_bill

    def revoke(c, btype, number):
        with closing(server.db()) as admin:
            admin.execute("UPDATE users SET perms=? WHERE username=?", ('{"' + kind + '":false}', "A" if approve else "maker"))
            admin.commit()
        return original(c, btype, number)

    monkeypatch.setattr(server, "_lock_bill", revoke)
    assert client.post(url, json=body, headers=who).status_code == 403
    current = detail(client, path)
    assert current["head"]["audit"] == "审批中" and len(current["logs"]) == 1
    assert current["steps"][0]["status"] == "待审批"
    ledger(server, kind)


def test_recall_competes_with_final_approval(bill):
    client, server, kind, label, _, maker, phone, path, num = bill
    recall = start(client, label, path, maker)
    a = identity(client, "A")
    step, = detail(client, "approvals/pending", a)
    gate = Barrier(2)

    def call(route, headers, body):
        gate.wait(15)
        return client.post("/api/" + route, headers=headers, json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancel = pool.submit(call, path + "/audit", phone, recall)
        approve = pool.submit(call, "approve/" + num, a, step)
        assert sorted((cancel.result(20), approve.result(20))) == [200, 409]
    data = detail(client, path, maker)
    assert not detail(client, "approvals/pending", a) and len(data["logs"]) == 2
    if approve.result() == 200:
        assert data["head"]["audit"] == "已审核" and data["steps"][0]["status"] == "已审批"
        assert data["logs"][-1]["action"] == "审批通过 L1"
    else:
        assert data["head"]["audit"] == "待审核" and not data["steps"]
        assert data["logs"][-1]["action"] == "撤回审批"
    ledger(server, kind)


def test_failed_log_keeps_approval_intact(bill, monkeypatch):
    client, server, kind, label, _, maker, phone, path, _ = bill
    body = start(client, label, path, maker)
    original = detail(client, path, maker)
    execute = server.dbcompat.Conn.execute

    def unavailable(c, sql, params=()):
        if sql.startswith("INSERT INTO system_log"):
            raise HTTPException(503, "log unavailable")
        return execute(c, sql, params)

    monkeypatch.setattr(server.dbcompat.Conn, "execute", unavailable)
    attempt(client, path, body, 503, phone)
    assert detail(client, path, maker) == original
    ledger(server, kind)


def test_returns_and_stocktake_have_no_trade_actions(trade):
    client, _ = trade
    for kind, partner in [("sale_return", "C"), ("purchase_return", "S"), ("check", "")]:
        num = post(client, kind, mdate=DAY, wid=1, items=[line(1)], partner=partner)["num"]
        data = detail(client, "purchase/" + num)
        assert not {"review", "steps", "logs", "changes"}.intersection(data)
        attempt(client, "purchase/" + num, {"status": "待审核"}, 400)
