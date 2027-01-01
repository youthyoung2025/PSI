"""Partner records, prices and orders must reflect the role at the start of the read."""
from contextlib import closing

import pytest

from test_inventory_reads import data, denied
from test_order_integrity import make
from test_production_permissions import account
from test_production_reads import change_role
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke
from test_trade_session import books
from test_workflows import trade


PARTNERS = ("customers", "suppliers")
ORDERS = {"porder/purchase": "q_cg_order", "porder/sale": "q_xs_order", "quote": "q_xs_quote"}
ITEMS = ("custprice", "partno")
ADMIN = ("users", "custauth", "custauth?username=stock-clerk")
PRICE = "custprice/get?customer=C&pid=1"
PAIR = "?review=1&customer=C&pid=1"


@pytest.fixture
def reader(trade):
    client, server = trade
    _, web, phone = account(client, server, "stock-clerk")
    with closing(server.db()) as c:
        c.execute("INSERT INTO customers(name) VALUES ('D')")
        c.execute("INSERT INTO suppliers(name) VALUES ('C')")
        c.execute("INSERT INTO customer_prices(customer,pid,price) VALUES ('C',1,10),('D',1,7)")
        c.execute("INSERT INTO customer_partno(customer,pid,partno) VALUES ('C',1,'CP'),('D',1,'DP')")
        c.commit()
    return client, server, web, phone


def state(server):
    result = books(server)
    with closing(server.db()) as c:
        for table in ("customer_prices", "customer_partno"):
            result[table] = [dict(row) for row in c.execute(f"SELECT * FROM {table} ORDER BY id")]
    return result


def prepare(client, server, path, *, admin=False):
    if path in ADMIN or admin:
        with closing(server.db()) as c:
            c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','D')")
            c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
            c.commit()
    base = path.removesuffix("/detail")
    if base in ORDERS:
        _, order = make(client, base.split("/")[-1])
        return base + "/" + order["num"] if path != base else base
    return path


@pytest.mark.parametrize("path", [
    "customers", "suppliers?for_query=1", "export/customers", "export/suppliers", "custprice" + PAIR,
    PRICE, "partno?review=1", "users", "custauth", "porder/purchase", "porder/sale/detail", "quote/detail",
])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_current_session(reader, monkeypatch, path, case, code):
    client, server, web, phone = reader
    headers = phone if path in ("customers", "porder/purchase", "quote/detail") else web
    path = prepare(client, server, path)
    data(client, path, headers)
    before = state(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    denied(client, path, headers, code)
    assert state(server) == before


@pytest.mark.parametrize("path,key,mobile", [
    *((key + suffix, key, False) for key in PARTNERS for suffix in ("", "?for_query=1", "?for_bill=1")),
    *(("export/" + key, "menu:" + key, False) for key in PARTNERS),
    *((key + suffix, "menu:" + key, True) for key in PARTNERS for suffix in ("", "?for_query=1", "?for_bill=1")),
    *((key, "menu:" + key, False) for key in PARTNERS),
    *((key + suffix, "menu:" + key, False) for key in ITEMS for suffix in ("", "?review=1", PAIR)),
    *((key, "customers", False) for key in (*ITEMS, PRICE)),
    (PRICE, "menu:custprice", False),
    *((path + suffix, "menu:" + query, mobile) for path, query in ORDERS.items()
      for suffix in ("", "/detail") for mobile in (True, False)),
])
def test_current_permission(reader, monkeypatch, path, key, mobile):
    client, server, web, phone = reader
    headers = phone if mobile else web
    path = prepare(client, server, path)
    data(client, path, headers)
    before = state(server)
    _before_write(server, monkeypatch, _revoke(key))
    denied(client, path, headers)
    denied(client, path, headers)
    assert state(server) == before


@pytest.mark.parametrize("path", [*("export/" + key for key in PARTNERS), *PARTNERS, *ORDERS, *ITEMS])
@pytest.mark.parametrize("permission", ["export", "menu:export_all"])
def test_current_export(reader, monkeypatch, path, permission):
    client, server, web, _ = reader
    path = prepare(client, server, path)
    export = path if path.startswith("export/") else path + "?csv_export=1"
    normal = path.removeprefix("export/")
    original = data(client, normal, web)
    data(client, export, web)
    before = state(server)
    _before_write(server, monkeypatch, _revoke(permission))
    denied(client, export, web)
    assert data(client, normal, web) == original
    assert state(server) == before


@pytest.mark.parametrize("path", [
    *ADMIN, "customers", "customers?for_bill=1", "customers?for_query=1", "export/customers",
    *ITEMS, PRICE, "partno" + PAIR, "custprice" + PAIR, "quote", "quote/detail", "porder/sale", "porder/sale/detail",
])
def test_current_contact_on_demotion(reader, monkeypatch, path):
    client, server, web, phone = reader
    headers = phone if path in ("customers?for_bill=1", "quote", "porder/sale/detail") else web
    route = prepare(client, server, path, admin=True)
    data(client, route, headers)
    before = state(server)
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    if path in ADMIN or path.endswith(PAIR):
        denied(client, route, headers)
    elif path.endswith("/detail"):
        denied(client, route, headers, 404)
    elif path in ORDERS:
        assert client.get("/api/" + route, headers=headers).json() == []
    elif path == PRICE:
        assert data(client, route, web) == {"price": None}
    else:
        field = "customer" if path in ITEMS else "name"
        assert [r[field] for r in data(client, route, headers)] == ["D"]
    assert state(server) == before


@pytest.mark.parametrize("table,form", [("customers", "sale_order"), ("suppliers", "purchase_order")])
def test_picker_fields_and_independent_menus(reader, monkeypatch, table, form):
    client, server, web, phone = reader
    with closing(server.db()) as c:
        c.execute(f"UPDATE {table} SET stop=1 WHERE name='C'")
        c.commit()
    before = state(server)
    _before_write(server, monkeypatch, _revoke("menu:" + table))
    active, = data(client, table + "?for_bill=1", web)
    assert set(active) == {"name", "person", "mobile"} and active["name"] != "C"
    assert all(set(row) == {"name", "stop"} for row in data(client, table + "?for_query=1", web))
    assert {"name": "C", "stop": 1} in data(client, table + "?for_query=1", web)
    for suffix in ("", "?for_bill=1", "?for_query=1"):
        denied(client, table + suffix, phone)
    denied(client, table, web)
    assert data(client, "mobile/options/" + form, phone)["partners"] == [{"name": active["name"]}]
    assert state(server) == before


@pytest.mark.parametrize("path,entry", [
    ("quote", "quote"), ("porder/sale", "sale_order"), ("porder/purchase", "purchase_order"),
])
def test_query_independent_of_entry(reader, monkeypatch, path, entry):
    client, server, web, phone = reader
    detail = prepare(client, server, path + "/detail")
    before = state(server)
    change_role(server, monkeypatch, products=False, suppliers=False, customers=False, **{"menu:" + entry: False})
    for headers in (phone, web):
        head, = data(client, path, headers)
        assert data(client, detail, headers)["head"] == head
    assert state(server) == before


@pytest.mark.parametrize("path", ["quote", "porder/sale"])
def test_contact_change_and_empty_list(reader, monkeypatch, path):
    client, server, web, phone = reader
    detail = prepare(client, server, path + "/detail")
    with closing(server.db()) as c:
        c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','C')")
        c.commit()
    original = data(client, detail, web)
    before = state(server)
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE customer_auth SET customer='D' WHERE username='stock-clerk'"))
    denied(client, detail, phone, 404)
    for headers in (web, phone):
        assert [row["name"] for row in data(client, "customers", headers)] == ["D"]
        assert {row["name"] for row in data(client, "suppliers", headers)} == {"S", "C"}
    _before_write(server, monkeypatch, lambda c: c.execute("DELETE FROM customer_auth WHERE username='stock-clerk'"))
    assert data(client, detail, web) == original
    assert [row["name"] for row in data(client, "customers", phone)] == ["C", "D"]
    assert state(server) == before


def test_contact_snapshot_shared_by_menu_and_records(reader, monkeypatch):
    client, server, web, _ = reader
    with closing(server.db()) as c:
        c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','C')")
        c.commit()
    check = server.partners.check_menu

    def reassign(user, key):
        check(user, key)
        monkeypatch.setattr(server.partners, "check_menu", check)
        with closing(server.db()) as c:
            c.execute("UPDATE customer_auth SET customer='D' WHERE username='stock-clerk'")
            c.commit()

    monkeypatch.setattr(server.partners, "check_menu", reassign)
    for name in ("C", "D"):
        assert [r["name"] for r in data(client, "customers", web)] == [name]
