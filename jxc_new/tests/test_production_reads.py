"""Production lists, detail and form permissions must match the acting login at read time."""
from contextlib import closing
import json

import pytest

from test_production_commit import business_state
from test_production_permissions import account, body
from test_production_reversal import audit, post
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk


LIST = "/api/productions"
POLICY = "/api/production_permissions"
COUNTS = "/api/production_pending"
QUEUE = "/api/mobile/queue?include_created=1"
TITLES = {"prod_out": "生产领料", "prod_in": "生产入库"}
RULE = dict(scope="all", create=False, audit=True, reverse=True)
READS = ["policy", "list", "phone-list", "detail", "phone-detail"]


@pytest.fixture
def reader(app):
    client, server = app
    _, web, phone = account(client, server, "stock-clerk", {"production": dict.fromkeys(TITLES, RULE)})
    return client, server, web, phone


def create(client, key="prod_out", dept="3"):
    payload = dict(body("Worker", dept), mdate="2024-11-30")
    if key == "prod_in":
        payload["items"] = [dict(pid=2, qty=2, price=5)]
    return post(client, "production/" + key.removeprefix("prod_") + "_batch", **payload)["num"]


def route(view, num, key="prod_out"):
    if view == "policy":
        return POLICY
    if view.endswith("list"):
        return f"{LIST}?ptype={TITLES[key]}&d1=2025-01-01&d2=2025-01-31&num={num.lower()}"
    return (f"/api/mobile/document/{key}/" if view == "phone-detail" else "/api/production/") + num


def change_role(server, monkeypatch, **perms):
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps(perms),)))


def read(client, url, headers):
    response = client.get(url, headers=headers)
    response.raise_for_status()
    return response.json()


@pytest.mark.parametrize("view", READS)
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_production_read_identity(reader, monkeypatch, view, case, code):
    client, server, web, phone = reader
    headers = phone if view.startswith("phone-") else web
    num = create(client)
    url = route(view, num)
    assert read(client, url, headers)
    before = business_state(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    result = client.get(url, headers=headers)
    assert business_state(server) == before
    assert result.status_code == code and set(result.json()) == {"detail"}, result.status_code
    assert num not in result.text
    if case in ("expired", "logout"):
        other = "detail" if headers is phone else "phone-detail"
        assert read(client, route(other, num), web if headers is phone else phone)["head"]["num"] == num


@pytest.mark.parametrize("view", [*READS, "counts"])
def test_production_module_removed(reader, monkeypatch, view):
    client, server, web, phone = reader
    headers = phone if view.startswith("phone-") else web
    num = create(client)
    url = COUNTS if view == "counts" else route(view, num)
    assert read(client, url, headers)
    before = business_state(server)
    change_role(server, monkeypatch, stock=False)
    result = client.get(url, headers=headers)
    fresh = client.get(url, headers=headers)
    assert business_state(server) == before
    assert result.status_code == fresh.status_code == 403
    assert set(result.json()) == {"detail"} and result.json() == fresh.json()


@pytest.mark.parametrize("view", READS)
@pytest.mark.parametrize("change", ["menu", "department"])
def test_production_read_scope(reader, monkeypatch, view, change):
    client, server, web, phone = reader
    headers = phone if view.startswith("phone-") else web
    num = create(client)
    audit(client, num)
    audit(client, num, "待审核")
    other = create(client, dept="2")
    url = route(view, num)
    assert read(client, url, headers)
    assert read(client, COUNTS, web)["prod_out"] == {"mine": 0, "review": 2}
    before = business_state(server)
    if change == "menu":
        change_role(server, monkeypatch, **{"menu:q_prod_out": False})
    else:
        change_role(server, monkeypatch, production={"prod_out": dict(RULE, scope="department", department=2)})
    result = client.get(url, headers=headers)
    fresh = client.get(url, headers=headers)
    assert business_state(server) == before
    assert result.status_code == fresh.status_code and result.json() == fresh.json()
    assert num not in result.text
    if view == "policy":
        assert result.json()["prod_out"]["read"] == (change == "department")
        assert result.json()["prod_out"]["create"] == (change == "menu")
    elif view.endswith("list") and change == "department":
        assert result.json() == []
    else:
        hidden = view == "detail" or change == "department"
        assert result.status_code == (404 if hidden else 403)
    pending = [r["count"] for r in read(client, QUEUE, phone) if r["key"] == "prod_out"]
    assert pending == ([] if change == "menu" else [1])
    if change == "department":
        for login in (web, phone):
            rows = read(client, LIST + "?ptype=生产领料&pending=1&d1=2025-01-01", login)
            assert [r["num"] for r in rows] == [other]


@pytest.mark.parametrize("view", READS)
@pytest.mark.parametrize("key,action", [("prod_out", "audit"), ("prod_in", "reverse")])
def test_production_read_actions(reader, monkeypatch, view, key, action):
    client, server, web, phone = reader
    headers = phone if view.startswith("phone-") else web
    num = create(client, key)
    audit(client, num)
    if action == "audit":
        audit(client, num, "待审核")
    url = route(view, num, key)
    if view.endswith("list") and action == "audit":
        url = LIST + "?ptype=生产领料&pending=1&d1=2025-01-01"
    original = read(client, url, headers)
    if view == "policy":
        assert original[key][action]
    elif view.endswith("list"):
        assert original[0]["actions"] == [action]
    else:
        assert original["head"]["actions"] == [action] and original["head"]["expected"]
    before = business_state(server)
    change_role(server, monkeypatch, production={key: {**RULE, action: False}})
    result = read(client, url, headers)
    assert business_state(server) == before
    assert result == read(client, url, headers)
    if view == "policy":
        assert not result[key][action]
    elif view.endswith("list"):
        if action == "audit":
            assert result == []
        else:
            assert result[0]["num"] == num and result[0]["actions"] == []
    else:
        assert result["head"]["actions"] == [] and "expected" not in result["head"]
        assert result["items"] == original["items"] and result["logs"] == original["logs"]
    assert read(client, COUNTS, web)[key].get("review", 0) == 0


def test_production_untyped_list_after_demotion(reader, monkeypatch):
    client, server, web, _ = reader
    num = create(client)
    other = create(client, "prod_in")
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1,perms=? WHERE username='stock-clerk'",
                  (json.dumps({"production": {"prod_in": RULE}}),))
        c.commit()
    assert {r["num"] for r in read(client, LIST, web)} == {num, other}
    before = business_state(server)
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    result = read(client, LIST, web)
    assert business_state(server) == before
    assert [r["num"] for r in result] == [other]
    assert result == read(client, LIST, web)


def test_production_list_department_name_uses_same_snapshot(reader, monkeypatch):
    client, server, web, _ = reader
    create(client)
    original = read(client, LIST, web)
    assert original[0]["dept"] == "仓库部"
    record = server.period_read.record

    def rename_after_read(row):
        result = record(row)
        monkeypatch.setattr(server.period_read, "record", record)
        with closing(server.db()) as other:
            other.execute("UPDATE departments SET name='Renamed' WHERE id=3")
            other.commit()
        return result

    before = business_state(server)
    monkeypatch.setattr(server.period_read, "record", rename_after_read)
    in_flight = read(client, LIST, web)
    assert read(client, LIST, web)[0]["dept"] == "Renamed"
    assert business_state(server) == before
    assert in_flight == original
