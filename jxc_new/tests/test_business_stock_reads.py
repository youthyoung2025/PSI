"""Business center: authorize stock, production details and review values at read time."""
from contextlib import closing

import pytest

from conftest import production_review
from test_inventory_reads import ALL, denied, state
from test_production_permissions import account, body
from test_production_reads import RULE, TITLES, change_role, read
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk


SERIAL = ("serials?kw=SN&status=在库", "serials?pid=2&wid=1&review=1", "serials/summary")
TREE = "bom_tree/3?qty=3"
REVIEW = "cost/valuation?review=1"
MOVES = "batch_moves/{out}"
SENSITIVE = ("batches?pid=2&wid=1", MOVES, "cost/layers?pid=2&wid=1", REVIEW)
VIEWS = (*SENSITIVE, "cost_method", "cost/valuation", *SERIAL, TREE)


def produce(client, dept):
    numbers = {}
    for kind, qty in (("in", 2), ("out", 1)):
        payload = dict(body("Worker", dept), items=[dict(pid=2, qty=qty, price=7)])
        response = client.post(f"/api/production/{kind}_batch", json=payload)
        response.raise_for_status()
        num = numbers[kind] = response.json()["num"]
        production_review(client, num).raise_for_status()
    return numbers


@pytest.fixture
def center(app):
    client, server = app
    _, web, phone = account(client, server, "stock-clerk", {"production": ALL})
    client.post("/api/cost_method", json=dict(method="fifo")).raise_for_status()
    docs = produce(client, "2")
    client.post("/api/serials/in", json=dict(pid=2, wid=1, sns=["SN-01", "SN-02"])).raise_for_status()
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Assembly')")
        c.execute("INSERT INTO boms(pid,mid,qty) VALUES (3,1,2)")
        c.commit()
    return client, server, web, phone, docs


def snapshot(server):
    result = state(server)
    with closing(server.db()) as c:
        for table in ("serials", "boms"):
            result[table] = [dict(row) for row in c.execute("SELECT * FROM " + table + " ORDER BY 1")]
        result["method"] = server.cost_method_get(c)
    return result


def query(client, path, headers):
    return read(client, "/api/" + path, headers)


@pytest.mark.parametrize("path", VIEWS)
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_center_identity(center, monkeypatch, path, case, code):
    client, server, web, _, docs = center
    path = path.format(**docs)
    assert query(client, path, web)
    before = snapshot(server)
    _interrupt_clerk(server, monkeypatch, web, case)
    denied(client, path, web, code)
    assert snapshot(server) == before


@pytest.mark.parametrize("path,permission", [
    *((path, permission) for path in VIEWS for permission in ("stock", "menu:stock", "menu:bizcenter")),
    *((path, "products") for path in (*SERIAL, TREE)),
    (TREE, "menu:bom_query"),
])
def test_center_revoked(center, monkeypatch, path, permission):
    client, server, web, _, docs = center
    path = path.format(**docs)
    assert query(client, path, web)
    before = snapshot(server)
    change_role(server, monkeypatch, **{permission: False})
    denied(client, path, web)
    denied(client, path, web)
    assert snapshot(server) == before


@pytest.mark.parametrize("path", VIEWS)
@pytest.mark.parametrize("permission", ["export", "menu:export_all"])
def test_center_export_revoked(center, monkeypatch, path, permission):
    client, server, web, _, docs = center
    path = path.format(**docs)
    export = path + ("&" if "?" in path else "?") + "csv_export=1"
    original = query(client, export, web)
    assert original
    before = snapshot(server)
    change_role(server, monkeypatch, production=ALL, **{permission: False})
    denied(client, export, web)
    assert query(client, path, web) == original
    assert snapshot(server) == before


@pytest.mark.parametrize("path", SENSITIVE)
@pytest.mark.parametrize("scope", ["department", "self", "other_kind"])
def test_center_scope(center, monkeypatch, path, scope):
    client, server, web, _, first = center
    second = produce(client, "3")
    valuation = query(client, "cost/valuation", web)
    assert valuation["method"] == "fifo" and valuation["total"] == 14
    kind = "out" if path == MOVES else "in"
    route = path.format(**second)

    def numbers():
        result = query(client, route, web)
        if path == REVIEW:
            assert len(result.pop("expected")) == 64
            rows = result.pop("layers")
            assert result == valuation
        else:
            rows = result
        return [row["billnum"] for row in rows]

    assert numbers() == ([second["out"]] if path == MOVES else [second["in"], first["in"]])
    before = snapshot(server)
    if scope == "other_kind":
        policy = {"prod_in" if kind == "out" else "prod_out": RULE}
    else:
        policy = dict.fromkeys(TITLES, dict(RULE, scope=scope, department=2))
    change_role(server, monkeypatch, production=policy)
    expected = [first[kind]] if scope == "department" and path != MOVES else []
    assert numbers() == expected
    assert numbers() == expected
    own = query(client, MOVES.format(**first), web)
    assert bool(own) == (scope == "department" or (scope == "other_kind" and kind == "in"))
    assert query(client, "cost/valuation", web) == valuation
    assert snapshot(server) == before


def test_independent_menus_and_mobile(center, monkeypatch):
    client, server, web, phone, docs = center
    before = snapshot(server)
    change_role(server, monkeypatch, production=ALL, **{"menu:moves": False, "menu:products": False})
    for path in VIEWS:
        path = path.format(**docs)
        assert query(client, path, web)
        denied(client, path, phone)
    for headers in (web, phone):
        denied(client, "moves", headers)
        assert query(client, "stock", headers)
    assert snapshot(server) == before


@pytest.mark.parametrize("path", SENSITIVE)
def test_mixed_document_after_demotion(center, monkeypatch, path):
    client, server, web, _, docs = center
    kind = "out" if path == MOVES else "in"
    with closing(server.db()) as c:
        c.execute("INSERT INTO productions(num,ptype,dept,operator) "
                  "SELECT num,ptype,'3',operator FROM productions WHERE num=?", (docs[kind],))
        c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
        c.commit()

    def visible():
        result = query(client, path.format(**docs), web)
        return result["layers"] if path == REVIEW else result

    assert [r["billnum"] for r in visible()] == [docs[kind]]
    before = snapshot(server)
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    assert visible() == []
    assert snapshot(server) == before


@pytest.mark.parametrize("path,table", [("batches", "inv_batches"), ("cost/layers", "cost_layers")])
def test_filter_before_limit(center, monkeypatch, path, table):
    client, server, web, _, docs = center
    other = produce(client, "3")
    with closing(server.db()) as c:
        sql = f"INSERT INTO {table}(pid,wid,billnum,qty_remain) VALUES (2,1,?,1)"
        c.execute(sql, ("PURCHASE",))
        c.executemany(sql, [(other["in"],)] * 501)
        c.commit()
    assert len(query(client, path, web)) == 500
    change_role(server, monkeypatch, production={"prod_in": dict(RULE, scope="department", department=2)})
    assert [r["billnum"] for r in query(client, path, web)] == ["PURCHASE", docs["in"]]
    assert query(client, path + "?wid=2", web) == query(client, path + "?pid=1", web) == []
    if path == "batches":
        assert [r["billnum"] for r in query(client, path + "?only_remain=1", web)] == ["PURCHASE"]


def test_valuation_reads_one_snapshot(center, monkeypatch):
    client, server, web, _, _ = center
    payload = dict(body("Worker", "2"), items=[dict(pid=2, qty=3, price=7)])
    pending = client.post("/api/production/in_batch", json=payload)
    pending.raise_for_status()
    num = pending.json()["num"]
    original = query(client, REVIEW, web)
    valuation = server.transfer_cost.valuation

    def change_after_total(*args):
        monkeypatch.setattr(server.transfer_cost, "valuation", valuation)
        result = valuation(*args)
        production_review(client, num).raise_for_status()
        return result

    monkeypatch.setattr(server.transfer_cost, "valuation", change_after_total)
    assert query(client, REVIEW, web) == original
    fresh = query(client, REVIEW, web)
    assert fresh["total"] == 28 and [r["qty_remain"] for r in fresh["layers"]] == [3, 1]
    assert fresh["layers"][0]["billnum"] == num
    assert original["total"] == 7 and original["layers"][0]["qty_remain"] == 1
