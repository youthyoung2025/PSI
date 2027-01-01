"""BOM maintenance, cost and reverse lookups must agree with the current role."""
from contextlib import closing

import pytest

from test_catalog_guard import BOM, _bom_headers
from test_inventory_reads import denied, state
from test_production_permissions import account
from test_production_reads import change_role, read
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke
from test_workflows import DAY, line, post


REVIEW = "bom/2?review=1"
VERSIONS = "bom_version/2"
COST = "bom_cost/2"
COST_REVIEW = COST + "?review=1&kw=B"
KIT = COST_REVIEW + "&plan_qty=3"
MAINTENANCE = ("bom/2", REVIEW, VERSIONS)
QUERIES = ("bom_query?kw=B", COST, "bom_reverse?kw=A")
VIEWS = (*MAINTENANCE, *QUERIES)


@pytest.fixture
def reader(app):
    client, server = app
    _, web, phone = account(client, server, "stock-clerk")
    post(client, "bom_item", **BOM, version="V2", scrap=1.5, substitute="alt")
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_in=2.75 WHERE id=1")
        c.commit()
    return client, server, web, phone


def snapshot(server):
    result = state(server)
    with closing(server.db()) as c:
        result["boms"] = [dict(row) for row in c.execute("SELECT * FROM boms ORDER BY id")]
        result["mrp_runs"] = [dict(row) for row in c.execute("SELECT * FROM mrp_runs ORDER BY num")]
    return result


def fetch(client, path, headers):
    value = read(client, "/api/" + path, headers)
    assert value
    if path == REVIEW:
        assert len(value["expected"]) == 64 and value["rows"]
    if path == VERSIONS:
        assert value == [{"version": "V2"}]
    return value


@pytest.mark.parametrize("path", VIEWS)
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_bom_read_session(reader, monkeypatch, path, case, code):
    client, server, web, _ = reader
    fetch(client, path, web)
    before = snapshot(server)
    _interrupt_clerk(server, monkeypatch, web, case)
    denied(client, path, web, code)
    assert snapshot(server) == before


@pytest.mark.parametrize("path,key", [
    *((path, key) for path in MAINTENANCE for key in ("stock", "products", "menu:bom")),
    *((path, key) for path in QUERIES for key in ("products", "menu:bom_query")),
])
def test_bom_read_menu(reader, monkeypatch, path, key):
    client, server, web, _ = reader
    fetch(client, path, web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(key))
    denied(client, path, web)
    denied(client, path, web)
    assert snapshot(server) == before


@pytest.mark.parametrize("path", VIEWS)
@pytest.mark.parametrize("key", ["export", "menu:export_all"])
def test_bom_read_export(reader, monkeypatch, path, key):
    client, server, web, _ = reader
    export = path + ("&" if "?" in path else "?") + "csv_export=1"
    original = fetch(client, path, web)
    assert fetch(client, export, web) == original
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(key))
    denied(client, export, web)
    assert fetch(client, path, web) == original
    assert snapshot(server) == before


@pytest.mark.parametrize("path,key", [
    ("bom/2", "menu:stock"), (REVIEW, "menu:stock"), (COST, "menu:stock"), (COST, "stock"),
])
def test_bom_read_stock_only(reader, monkeypatch, path, key):
    client, server, web, _ = reader
    field = "stock" if path == COST else "stock_qty"
    original = fetch(client, path, web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(key))
    result = fetch(client, path, web)
    if path == REVIEW:
        assert original["warehouse"]
        original["warehouse"] = None
        rows = original["rows"]
    else:
        rows = original
    assert rows[0][field] == 10
    rows[0][field] = None
    assert result == original
    assert result == fetch(client, path, web)
    assert snapshot(server) == before


@pytest.mark.parametrize("key", ["menu:bom", "menu:bom_query", "menu:bizcenter"])
def test_independent_permissions(reader, monkeypatch, key):
    client, server, web, phone = reader
    before = snapshot(server)
    change_role(server, monkeypatch, **{key: False, "menu:products": False})
    for path in VIEWS:
        blocked = key == ("menu:bom" if path in MAINTENANCE else "menu:bom_query")
        if blocked:
            denied(client, path, web)
        else:
            fetch(client, path, web)
        denied(client, path, phone)
    if key == "menu:bom":
        fetch(client, "bom_tree/2", web)
    else:
        denied(client, "bom_tree/2", web)
    assert snapshot(server) == before


def test_versions_and_cost_do_not_rewrite_legacy_rows(reader):
    client, server, web, _ = reader
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name,price_in) VALUES ('C','Side',0.125),('D','Clip',0.75)")
        c.execute("INSERT INTO boms(pid,mid,qty,version) VALUES (2,3,0.25,NULL),(2,4,1.5,'V2')")
        c.commit()
    before = snapshot(server)
    assert read(client, "/api/" + VERSIONS, web) == [{"version": "V1"}, {"version": "V2"}]
    assert read(client, "/api/bom_version/1", web) == []
    item, = fetch(client, QUERIES[0], web)
    assert (item["mats"], item["bomcost"]) == (3, 6.65625)
    assert [r["amount"] for r in fetch(client, COST, web)] == [5.5, 0.03125, 1.125]
    assert [r["version"] for r in fetch(client, REVIEW, web)["rows"]] == ["V2", None, "V2"]
    assert snapshot(server) == before


def test_cost_plan_uses_one_snapshot(reader, monkeypatch):
    client, server, web, _ = reader
    original = fetch(client, KIT, web)
    assert original == dict(product=fetch(client, QUERIES[0], web)[0], rows=fetch(client, COST, web),
                            can_plan=True, plan=fetch(client, PLAN, web))
    query = server._bom_products

    def edit_after_lines(*args):
        monkeypatch.setattr(server, "_bom_products", query)
        post(client, "bom", **dict(BOM, qty=4))
        return query(*args)

    monkeypatch.setattr(server, "_bom_products", edit_after_lines)
    assert fetch(client, KIT, web) == original
    fresh = fetch(client, KIT, web)
    assert fresh["product"]["bomcost"] == fresh["rows"][0]["amount"] == 11
    assert fresh["plan"][0]["need"] == 12
    assert fetch(client, COST_REVIEW, web) == {k: v for k, v in fresh.items() if k != "plan"}
    assert snapshot(server)["mrp_runs"] == []


@pytest.mark.parametrize("key", ["menu:mrp", "menu:bom", "menu:stock", "stock", "menu:bom_query", "products"])
def test_cost_plan_current_permissions(reader, monkeypatch, key):
    client, server, web, phone = reader
    original = fetch(client, KIT, web)
    denied(client, KIT, phone)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(key))
    if key in ("menu:mrp", "menu:bom"):
        assert fetch(client, KIT, web) == original
    else:
        denied(client, KIT, web)
        if key in ("menu:stock", "stock"):
            cost = fetch(client, COST_REVIEW, web)
            assert not cost["can_plan"] and cost["rows"][0]["stock"] is None
        else:
            denied(client, COST_REVIEW, web)
    assert snapshot(server) == before


def test_kit_never_defaults_to_order_summary_or_finished_product(reader):
    client, server, web, _ = reader
    before = snapshot(server)
    for query in ("?plan_qty=3", "?review=1&plan_qty=0", "?review=1&plan_qty=-1"):
        denied(client, COST + query, web, 400)
    denied(client, KIT.replace("kw=B", "kw=missing"), web, 409)
    denied(client, "bom_cost/1?review=1&plan_qty=1", web, 409)
    assert read(client, "/api/bom_cost/1", web) == []
    assert snapshot(server) == before


@pytest.mark.parametrize("mid,qty", [(999, 1), (2, 1), (3, 0), (3, -1), (3, None), (None, 1)])
def test_cost_invalid_line_never_returns_partial_amount(reader, mid, qty):
    client, server, web, _ = reader
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name,price_in) VALUES ('C','Side',0)")
        c.execute("INSERT INTO boms(pid,mid,qty) VALUES (2,?,?),(3,1,0.5)", (mid, qty))
        c.commit()
    before = snapshot(server)
    broken, valid = fetch(client, "bom_query", web)
    assert broken["mats"] == 2 and broken["bomcost"] is None
    assert valid["mats"] == 1 and valid["bomcost"] == 1.375
    for path in (COST, COST_REVIEW, KIT):
        denied(client, path, web, 409)
    assert fetch(client, "bom_cost/3?review=1", web)["product"] == valid
    assert len(fetch(client, REVIEW, web)["rows"]) == 2
    assert snapshot(server) == before


def test_cost_zero_price_is_a_valid_line(reader):
    client, server, web, _ = reader
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_in=0 WHERE id=1")
        c.commit()
    before = snapshot(server)
    item, = fetch(client, QUERIES[0], web)
    data = fetch(client, KIT, web)
    assert item == data["product"] and item["bomcost"] == data["rows"][0]["amount"] == 0
    assert data["plan"][0]["need"] == 6
    assert snapshot(server) == before


@pytest.mark.parametrize("endpoint", ["bom", "bom_cost", "bom_version"])
def test_cost_invalid_product_id(reader, endpoint):
    client, server, web, _ = reader
    before = snapshot(server)
    for pid in (2**63, 0, -1):
        denied(client, f"{endpoint}/{pid}", web, 422)
    assert snapshot(server) == before


def test_stock_only_change_keeps_confirmation(reader, monkeypatch):
    client, server, web, _ = reader
    review = fetch(client, REVIEW, web)
    _before_write(server, monkeypatch, _revoke("menu:stock"))
    assert fetch(client, REVIEW, web)["expected"] == review["expected"]
    client.post("/api/bom", headers=_bom_headers(review, web), json=dict(BOM, qty=3)).raise_for_status()
    updated = fetch(client, REVIEW, web)
    assert updated["expected"] != review["expected"]
    assert updated["rows"] == [dict(review["rows"][0], qty=3, stock_qty=None)]
    assert client.post("/api/bom", headers=_bom_headers(review, web), json=BOM).status_code == 409


PLAN = "mrp?pid=2&qty=3"
ORDERS = "mrp?review=1"
HISTORY = "mrp/runs?review=1"
DETAIL = "mrp/runs/{num}"
MRP = (PLAN, ORDERS, HISTORY, DETAIL)


@pytest.fixture
def planner(reader):
    client, server, web, _ = reader
    post(client, "customers", name="C")
    post(client, "porder/sale", partner="C", wid=1, mdate=DAY, items=[line(6, pid=2)])
    saved = []
    for body in ({}, dict(pid=2, qty=3)):
        response = client.post("/api/mrp/run", headers=web, json=body)
        response.raise_for_status()
        saved.append(response.json())
    assert [r["rows"][0]["need"] for r in saved] == [12, 6]
    return client, server, web, *saved


@pytest.mark.parametrize("path", MRP)
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_mrp_read_session(planner, monkeypatch, path, case, code):
    client, server, web, orders, _ = planner
    path = path.format(**orders)
    fetch(client, path, web)
    before = snapshot(server)
    _interrupt_clerk(server, monkeypatch, web, case)
    denied(client, path, web, code)
    assert snapshot(server) == before


@pytest.mark.parametrize("path,key", [
    *((path, key) for path in MRP for key in ("products", "stock", "menu:stock")),
    (ORDERS, "menu:mrp"), (HISTORY, "menu:mrp_log"), (DETAIL, "menu:mrp_log"),
    (ORDERS, "menu:q_xs_order"), (DETAIL, "menu:q_xs_order"),
])
def test_mrp_read_menu(planner, monkeypatch, path, key):
    client, server, web, orders, _ = planner
    path = path.format(**orders)
    fetch(client, path, web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(key))
    denied(client, path, web, 404 if key == "menu:q_xs_order" and path.startswith("mrp/runs/") else 403)
    assert snapshot(server) == before


@pytest.mark.parametrize("path", MRP)
@pytest.mark.parametrize("key", ["export", "menu:export_all"])
def test_mrp_read_export(planner, monkeypatch, path, key):
    client, server, web, orders, _ = planner
    path = path.format(**orders)
    export = path + ("&" if "?" in path else "?") + "csv_export=1"
    original = fetch(client, path, web)
    assert fetch(client, export, web) == original
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(key))
    denied(client, export, web)
    assert fetch(client, path, web) == original
    assert snapshot(server) == before


@pytest.mark.parametrize("key", ["menu:mrp", "menu:q_xs_order"])
def test_mrp_read_history_scope(planner, monkeypatch, key):
    client, server, web, orders, manual = planner
    before = snapshot(server)
    original = fetch(client, HISTORY, web)
    assert not original["manual_only"] and len(original["rows"]) == 2
    assert all(row["expected"] for row in original["rows"])
    _before_write(server, monkeypatch, _revoke(key))
    result = fetch(client, HISTORY, web)
    if key == "menu:mrp":
        for row in original["rows"]:
            del row["expected"]
        assert result == original
        assert client.post("/api/mrp/run", headers=web, json=dict(pid=2, qty=3)).status_code == 403
        assert client.delete("/api/" + DETAIL.format(**manual), headers=web).status_code == 403
    else:
        assert result == dict(manual_only=True, rows=[r for r in original["rows"] if r["num"] == manual["num"]])
        denied(client, DETAIL.format(**orders), web, 404)
    assert fetch(client, PLAN, web) == manual["rows"]
    assert fetch(client, DETAIL.format(**manual), web)["result"] == manual["rows"]
    assert snapshot(server) == before
