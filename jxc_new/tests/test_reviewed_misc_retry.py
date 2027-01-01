"""A creation retry must never produce an extra document for the reviewer."""
from contextlib import closing

import pytest
from conftest import misc_headers
from test_issue_guard import concurrent
from test_mobile_web import mobile
from test_production_permissions import account
from test_production_reversal import stocks
from test_stock_access import APPROVE, REOPEN, snapshot
from test_transfer_cost import DAY, books, buy, post, values  # noqa: F401

KINDS = {"misc_in": ("QTR", "q_qt_in"), "misc_out": ("QTC", "q_qt_out")}
LOOKUP = "/receipt?request_id=review-1"


def document():
    return dict(mdate=DAY, wid=1, reason="送货", partner="单位甲", keyman="A", request_id="review-1",
                items=[dict(pid=2, qty=1, price=7, memo="甲"), dict(pid=2, qty=2, price=9, memo="乙")])


@pytest.mark.parametrize("method", ["moving", "fifo"])
@pytest.mark.parametrize("kind", KINDS)
def test_one_pending_document_and_posting_after_three_submissions(books, method, kind):
    client, server = books
    post(client, "cost_method", method=method)
    buy(client, 1, 4, 10, "A")
    buy(client, 1, 6, 20, "B")
    phone = mobile(client)
    path = "/api/misc/" + kind
    body = document()
    replies = concurrent(lambda: client.post(path, json=body),
                         lambda: client.post(path, json=body, headers=phone),
                         lambda: client.post(path, json=body))
    assert all(r.is_success for r in replies), [r.text for r in replies]
    assert (stocks(server)[2], values(client)["总仓库"]) == (10, 160)
    pending = client.get(path + "?pending=true", headers=phone).json()
    for row in pending:
        route = path + "/" + row["num"]
        client.post(route + "/audit", json=APPROVE, headers=misc_headers(client, route)).raise_for_status()
    expected = (13, 185) if kind == "misc_in" else (7, 130 if method == "fifo" else 112)
    assert (len(pending), stocks(server)[2], values(client)["总仓库"]) == (1, *expected)
    results = [r.json() for r in replies]
    saved, = [r for r in results if not r.get("replayed")]
    num = saved["num"]
    assert num.startswith(KINDS[kind][0]) and num == pending[0]["num"]
    assert saved == dict(body, kind=kind, num=num, plan_num="", total=25, ok=1, audit="待审核", expected=saved["expected"])
    assert results.count(dict(saved, replayed=True)) == 2
    state = snapshot(server)
    assert len([r for r in state["stock_moves"] if r["billnum"] == num]) == 2
    assert len(state["approval_logs"]) == 1
    approved = dict(saved, replayed=True, audit="已审核")
    assert client.get(path + LOOKUP, headers=phone).json() == approved
    assert client.post(path, json=body).json() == approved
    assert snapshot(server) == state
    route = path + "/" + num
    old = {"X-JXC-Expected": saved["expected"]}
    assert client.post(route + "/audit", json=REOPEN, headers=old).status_code == 409
    client.post(route + "/audit", json=REOPEN, headers=misc_headers(client, route)).raise_for_status()
    assert (stocks(server)[2], values(client)["总仓库"]) == (10, 160)
    before = snapshot(server)
    assert client.get(path + LOOKUP).json() == dict(saved, replayed=True)
    assert client.post(path, json=body, headers=phone).json() == dict(saved, replayed=True)
    assert client.post(route + "/audit", json=APPROVE, headers=old).status_code == 409
    assert snapshot(server) == before


@pytest.mark.parametrize("kind", KINDS)
def test_reviewed_misc_same_id_conflict_and_separate_batches(books, kind):
    client, server = books
    buy(client, 1, 10, 10, "A")
    path = "/api/misc/" + kind
    body = document()
    conflict = dict(body, partner="单位乙")
    replies = concurrent(lambda: client.post(path, json=body), lambda: client.post(path, json=conflict))
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = next(r.json() for r in replies if r.is_success)
    assert client.get(path + LOOKUP).json() == dict(winner, replayed=True)
    data = body if replies[0].is_success else conflict
    for change in (dict(items=body["items"][::-1]), dict(wid=2), dict(reason="调整"), dict(keyman="B")):
        assert client.post(path, json=dict(data, **change)).status_code == 409
    other = client.post(path, json=dict(data, request_id="review-2")).json()
    assert other["num"] != winner["num"]
    body.pop("request_id")
    legacy = [client.post(path, json=body).json() for _ in range(2)]
    assert all("request_id" not in r and r["expected"] for r in legacy)
    assert len({winner["num"], other["num"], *(r["num"] for r in legacy)}) == 4
    assert (stocks(server)[2], values(client)["总仓库"]) == (10, 100)


@pytest.mark.parametrize("kind", KINDS)
def test_reviewed_misc_only_maker_with_current_read_and_write_can_recover(books, kind):
    client, server = books
    buy(client, 1, 10, 10, "A")
    query = "menu:" + KINDS[kind][1]
    uid, web, phone = account(client, server, "writer", {query: False})
    path = "/api/misc/" + kind
    body = document()
    saved = client.post(path, json=body, headers=phone).json()
    assert saved["audit"] == "待审核" and "expected" not in saved
    assert client.get(path + LOOKUP).status_code == 404
    assert client.post(path, json=body).json()["num"] != saved["num"]
    before = snapshot(server)
    for permission in (query, "menu:" + kind, "stock", "products"):
        client.put(f"/api/users/{uid}/perms", json={"perms": {permission: False}}).raise_for_status()
        for headers in (web, phone):
            for result in (client.get(path + LOOKUP, headers=headers), client.post(path, headers=headers, json=body)):
                assert result.status_code == 403 and saved["num"] not in result.text
    client.put(f"/api/users/{uid}/perms", json={"perms": {}}).raise_for_status()
    assert client.get(path + LOOKUP, headers=phone).json() == dict(saved, replayed=True)
    assert client.post(path, json=body, headers=web).json() == dict(saved, replayed=True)
    assert snapshot(server) == before


@pytest.mark.parametrize("action", ["edit", "delete", "header", "line", "pending_moves", "missing_moves",
                                    "missing_reversal", "bad_state", "bad_expected"])
def test_reviewed_misc_rejects_changed_or_inconsistent_original(books, action):
    client, server = books
    path = "/api/misc/misc_in"
    body = document()
    saved = client.post(path, json=body).json()
    num = saved["num"]
    url = path + "/" + num
    headers = misc_headers(client, url)
    if action == "edit":
        client.put(url, headers=headers, json=body).raise_for_status()  # Even an identical edit replaces line IDs.
    elif action == "delete":
        client.delete(url, headers=headers).raise_for_status()
    else:
        if action in ("pending_moves", "missing_moves", "missing_reversal"):
            client.post(url + "/audit", headers=headers, json=APPROVE).raise_for_status()
        sql = {
            "header": "UPDATE misc_stock SET partner='changed' WHERE num=?",
            "line": "UPDATE misc_stock_items SET memo='changed' WHERE num=?",
            "pending_moves": "UPDATE misc_stock SET audit='待审核',stock_applied=0,inventory_tracked=0 WHERE num=?",
            "missing_moves": "DELETE FROM stock_moves WHERE billnum=?",
            "missing_reversal": "DELETE FROM inventory_reversals WHERE billnum=?",
            "bad_state": "UPDATE misc_stock SET audit='已审核' WHERE num=?",
            "bad_expected": "UPDATE trade_requests SET payload_hash=substr(payload_hash,1,130) WHERE billnum=?",
        }
        with closing(server.db()) as c:
            c.execute(sql[action], (num,))
            c.commit()
    before = snapshot(server)
    assert client.get(path + LOOKUP).status_code == 409
    assert client.post(path, json=body).status_code == 409
    assert snapshot(server) == before


def test_reviewed_misc_rollback_and_closed_period(books, monkeypatch):
    client, server = books
    path = "/api/misc/misc_out"
    body = document()
    assert client.post(path, json=body).status_code == 400
    assert client.get(path + LOOKUP).status_code == 404
    buy(client, 1, 10, 10, "A")
    before = snapshot(server)

    def fail(*args):
        raise server.HTTPException(503, "synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr(server, "_store_stock_request", fail)
        assert client.post(path, json=body).status_code == 503
    assert snapshot(server) == before
    assert client.get(path + LOOKUP).status_code == 404
    saved = client.post(path, json=body).json()
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (DAY[:7],))
        c.commit()
    before = snapshot(server)
    assert client.post(path, json=body).json() == dict(saved, replayed=True)
    assert client.get(path + LOOKUP).json() == dict(saved, replayed=True)
    assert client.post(path, json=dict(body, request_id="other")).status_code == 409
    assert snapshot(server) == before
