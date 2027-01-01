"""Catalog, inventory and movement reads must use the account bound to their snapshot."""
from contextlib import closing
from io import BytesIO
from itertools import zip_longest

import openpyxl
import pytest

from conftest import production_review
from test_production_commit import business_state
from test_production_permissions import account, body
from test_production_reads import RULE, TITLES, change_role
from test_stock_access import IDENTITY_CHANGES, _interrupt_clerk
from test_workflows import line, order, post


ALL = dict.fromkeys(TITLES, RULE)
PHONE = ("products", "products?for_bill=1", "stock", "stock?for_bill=1", "moves?preview=1")
CATALOG = ("products", "products?page=1", "products?for_bill=1", "products?review=1&page=1",
           "product_img/1", "export/products")
STOCK = ("stock", "stock?wid=1&for_bill=1", "stock2", "stock_history", "export/stock")
MOVES = ("moves", "moves?preview=1", "export/moves")


@pytest.fixture
def reader(app):
    client, server = app
    _, web, phone = account(client, server, "stock-clerk", {"production": ALL})
    post(client, "suppliers", name="S")
    post(client, "purchase", **order("purchase", line(1, 5, pid=2), mdate="2024-01-02"))
    with closing(server.db()) as c:
        c.execute("UPDATE products SET memo='Internal', supplier='Supplier',barcode='00012',"
                  "price_in=5,price_sale=7,color='Green',brand='Brand' WHERE id=1")
        c.execute("UPDATE products SET stop=1 WHERE id=2")
        c.execute("INSERT INTO product_images(pid,img) VALUES(1,'image1')")
        c.commit()
    return client, server, web, phone


def data(client, path, headers):
    response = client.get("/api/" + path, headers=headers)
    response.raise_for_status()
    if path.startswith("export/"):
        with closing(openpyxl.load_workbook(BytesIO(response.content), read_only=True)) as book:
            header, *rows = book.active.values
            assert header and rows
            assert all(len(r) <= len(header) for r in rows)
            return [dict(zip_longest(header, r)) for r in rows]
    result = response.json()
    if isinstance(result, dict) and "rows" in result:
        result = result["rows"]
    assert result
    return result


def denied(client, path, headers, code=403):
    response = client.get("/api/" + path, headers=headers)
    assert response.status_code == code, response.status_code
    assert set(response.json()) == {"detail"} and "content-disposition" not in response.headers


def state(server):
    result = business_state(server)
    with closing(server.db()) as c:
        for table in ("products", "product_images", "warehouses"):
            result[table] = [dict(row) for row in c.execute(f"SELECT * FROM {table} ORDER BY 1")]
    return result


@pytest.mark.parametrize("path", [
    "products?review=1&page=1", "products?for_bill=1", "product_img/1", "export/products",
    "stock", "stock2", "stock_history", "export/stock", "moves?preview=1", "export/moves",
])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_inventory_login(reader, monkeypatch, path, case, code):
    client, server, web, phone = reader
    headers = phone if path in PHONE else web
    data(client, path, headers)
    before = state(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    denied(client, path, headers, code)
    assert state(server) == before


@pytest.mark.parametrize("path,permission", [
    *((path, "products") for path in CATALOG),
    *((path, "menu:products") for path in CATALOG[3:]),
    *((path, permission) for path in STOCK for permission in ("menu:stock", "stock")),
    *((path, permission) for path in MOVES for permission in ("menu:moves", "stock")),
])
def test_inventory_access_revoked(reader, monkeypatch, path, permission):
    client, server, web, _ = reader
    data(client, path, web)
    before = state(server)
    change_role(server, monkeypatch, **{permission: False})
    denied(client, path, web)
    denied(client, path, web)
    assert state(server) == before


@pytest.mark.parametrize("path", PHONE)
def test_mobile_list_menu_revoked(reader, monkeypatch, path):
    client, server, _, phone = reader
    data(client, path, phone)
    before = state(server)
    change_role(server, monkeypatch, **{"menu:" + path.split("?")[0]: False})
    denied(client, path, phone)
    denied(client, path, phone)
    assert state(server) == before


@pytest.mark.parametrize("path", [
    "products", "products?page=1", "products?for_bill=1", "stock", "stock2", "moves?preview=1",
    "export/stock", "export/products", "export/moves",
])
@pytest.mark.parametrize("permission", ["export", "menu:export_all"])
def test_only_export_revoked(reader, monkeypatch, path, permission):
    client, server, web, _ = reader
    if path.startswith("export/"):
        view, download = path.split("/")[1], path
    else:
        view, download = path, path + ("&" if "?" in path else "?") + "csv_export=1"
    rows = data(client, view, web)
    data(client, download, web)
    before = state(server)
    change_role(server, monkeypatch, **{permission: False})
    denied(client, download, web)
    assert data(client, view, web) == rows
    assert state(server) == before


@pytest.mark.parametrize("query", ["", "?page=1", "?page=5&page_size=1"])
def test_catalog_without_menu_only_gets_active_picker_fields(reader, monkeypatch, query):
    client, server, web, phone = reader
    path = "products" + query
    assert any(r["memo"] == "Internal" for r in data(client, "products", web))
    before = state(server)
    change_role(server, monkeypatch, **{"menu:products": False})
    result = client.get("/api/" + path, headers=web)
    result.raise_for_status()
    payload = result.json()
    rows = payload["rows"] if query else payload
    assert [r["id"] for r in rows] == [1]
    if query:
        assert (payload["total"], payload["page"]) == (1, 1)
    choice, = data(client, "products?for_bill=1", web)
    assert choice["barcode"] == "00012" and choice["price_in"] == 5 and choice["price_sale"] == 7
    assert set(choice) == {"id", "code", "name", "pym", "barcode", "spec", "unit", "price_in", "price_sale"}
    assert rows == [dict(choice, color="Green", brand="Brand")]
    for blocked in ("export/products", "products?csv_export=1", "products?review=1", "product_img/1"):
        denied(client, blocked, web)
    denied(client, "products", phone)
    assert data(client, "mobile/options/prod_out/products?wid=1", phone)[0]["id"] == 1
    assert state(server) == before


@pytest.mark.parametrize("key", TITLES)
@pytest.mark.parametrize("view", ["desktop", "mobile", "preview", "xlsx"])
def test_movement_scope_rechecked_before_filtering(reader, monkeypatch, key, view):
    client, server, web, phone = reader
    headers = phone if view == "mobile" else web
    path = {"preview": "moves?preview=1", "xlsx": "export/moves"}.get(view, "moves")
    purchase, = data(client, path, headers)
    assert purchase["btype"] == "采购入库"
    visible = purchase["billnum"]
    docs = []
    for dept in ("2", "3"):
        payload = body("Worker", dept)
        if key == "prod_in":
            payload["items"] = [dict(pid=1, qty=2, price=5)]
        result = client.post("/api/production/" + key[5:] + "_batch", json=payload)
        result.raise_for_status()
        num = result.json()["num"]
        reviewed = production_review(client, num)
        assert reviewed.is_success, reviewed.text
        docs.append(num)
    assert [r["billnum"] for r in data(client, path, headers)] == [docs[1], docs[0], visible]
    before = state(server)
    change_role(server, monkeypatch, production={key: dict(RULE, scope="department", department=2)})
    assert [r["billnum"] for r in data(client, path, headers)] == [docs[0], visible]
    assert client.get("/api/moves", params={"kw": docs[1]}, headers=headers).json() == []
    assert [r["billnum"] for r in data(client, "export/moves", web)] == [docs[0], visible]
    assert state(server) == before


@pytest.mark.parametrize("closed,allowed", [("moves", "stock"), ("stock", "moves")])
def test_independent_inventory_menus(reader, monkeypatch, closed, allowed):
    client, server, web, phone = reader
    before = state(server)
    original = data(client, allowed, web)
    change_role(server, monkeypatch, **{"menu:" + closed: False})
    for headers in (web, phone):
        assert data(client, allowed, headers) == original
        denied(client, closed, headers)
    assert data(client, "export/" + allowed, web)
    denied(client, "export/" + closed, web)
    assert state(server) == before


def test_hidden_products_search_and_csv(reader, monkeypatch):
    client, server, web, _ = reader
    before = state(server)
    search = "products?kw=Product&page=2&page_size=1"
    assert [row["id"] for row in data(client, search, web)] == [2]
    change_role(server, monkeypatch, **{"menu:products": False})
    denied(client, search + "&csv_export=1", web)
    result = client.get("/api/" + search, headers=web)
    result.raise_for_status()
    assert result.json() == {"rows": [], "total": 0, "page": 1}
    assert state(server) == before
