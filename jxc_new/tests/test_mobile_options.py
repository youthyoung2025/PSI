"""Mobile form lookups must use the same permissions as a fresh request."""
from contextlib import closing
import json

import pytest

from test_mobile_web import mobile
from test_production_permissions import account
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke, snapshot


BASE = "/api/mobile/options/"
PRODUCTS = "/products?wid=1&kw=scan-A"


@pytest.fixture
def picker(app):
    client, server = app
    _, web, phone = account(client, server, "stock-clerk")
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_in=4,price_sale=11,barcode='scan-A' WHERE id=1")
        c.execute("INSERT INTO staff(dept_id,name) VALUES (2,'Second'),(3,'Third')")
        c.execute("INSERT INTO customers(name) VALUES ('C'),('D')")
        c.execute("INSERT INTO suppliers(name) VALUES ('S')")
        c.commit()
    return client, server, web, phone


@pytest.mark.parametrize("path", ["prod_out", "sale" + PRODUCTS])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_mobile_choices_recheck_login_and_book(picker, monkeypatch, path, case, code):
    client, server, web, phone = picker
    url = BASE + path
    assert client.get(url, headers=web).status_code == 403
    other = mobile(client, "stock-clerk")
    original = client.get(url, headers=phone)
    original.raise_for_status()
    before = snapshot(server)
    _interrupt_clerk(server, monkeypatch, phone, case)
    result = client.get(url, headers=phone)
    assert snapshot(server) == before
    assert result.status_code == code and set(result.json()) == {"detail"}, result.text
    if case in ("logout", "expired"):
        assert client.get(url, headers=other).json() == original.json()


@pytest.mark.parametrize("key,price", [
    ("prod_out", 4), ("prod_in", 4), ("scrt", 4), ("transfer", 0), ("misc_in", 4), ("misc_out", 4),
    ("baoyi", 4), ("baosun", 4), ("purchase", 4), ("purchase_order", 4), ("purchase_return", 4),
    ("sale", 11), ("sale_order", 11), ("sale_return", 11), ("quote", 11),
])
def test_mobile_choices_hide_only_stock_after_revocation(picker, monkeypatch, key, price):
    client, server, _, phone = picker
    url = BASE + key + PRODUCTS
    before = snapshot(server)
    original, = client.get(url, headers=phone).json()
    assert (original["id"], original["available"], original["price"]) == (1, 10, price)
    _before_write(server, monkeypatch, _revoke("menu:stock"))
    result = client.get(url, headers=phone)
    assert snapshot(server) == before
    assert result.json() == [dict(original, available=None)]
    assert result.json() == client.get(url, headers=phone).json()


@pytest.mark.parametrize("path,permission", [
    ("prod_out", "stock"), ("prod_in" + PRODUCTS, "menu:prod_in"), ("prod_out" + PRODUCTS, "products"),
    ("sale", "menu:sale"), ("sale" + PRODUCTS, "customers"), ("purchase", "purchase"),
    ("purchase" + PRODUCTS, "suppliers"), ("transfer" + PRODUCTS, "menu:transfer"), ("check", "menu:check"),
    ("shoukuan", "bank"), ("fukuan", "menu:fukuan"), ("c_inv", "customers"),
])
def test_mobile_choices_recheck_entry_permission(picker, monkeypatch, path, permission):
    client, server, _, phone = picker
    url = BASE + path
    before = snapshot(server)
    original = client.get(url, headers=phone)
    original.raise_for_status()
    assert original.json()
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.get(url, headers=phone)
    assert snapshot(server) == before
    assert result.status_code == 403 and set(result.json()) == {"detail"}, result.text
    assert client.get(url, headers=phone).status_code == 403


def _production_rule(c, key, **rule):
    perms = {"production": {key: rule}}
    assert c.execute("UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps(perms),)).rowcount == 1


@pytest.mark.parametrize("key,edit", [("prod_out", "self"), ("prod_in", "scope")])
@pytest.mark.parametrize("suffix", ["", PRODUCTS])
def test_mobile_choices_respect_edit_without_create(picker, monkeypatch, key, edit, suffix):
    client, server, _, phone = picker
    url = BASE + key + suffix
    with closing(server.db()) as c:
        _production_rule(c, key, create=False, edit=edit)
        c.commit()
    rights = client.get("/api/mobile/workspace", headers=phone).json()["rights"][key]
    assert rights == {"read": True, "write": False}
    client.get(url, headers=phone).raise_for_status()
    before = snapshot(server)
    _before_write(server, monkeypatch, lambda c: _production_rule(c, key, create=False, edit="none"))
    result = client.get(url, headers=phone)
    assert snapshot(server) == before
    assert result.status_code == 403 and set(result.json()) == {"detail"}, result.text


@pytest.mark.parametrize("key", ["prod_out", "prod_in"])
def test_mobile_choices_follow_current_department(picker, monkeypatch, key):
    client, server, _, phone = picker
    url = BASE + key
    assert {2, 3} <= {d["id"] for d in client.get(url, headers=phone).json()["departments"]}
    before = snapshot(server)
    _before_write(server, monkeypatch, lambda c: _production_rule(
        c, key, scope="department", department=3, create=False, edit="scope"))
    result = client.get(url, headers=phone).json()
    assert snapshot(server) == before
    assert [d["id"] for d in result["departments"]] == [3]
    if key == "prod_out":
        assert result["staff"] == [{"dept_id": 3, "name": "Third"}]
    assert result == client.get(url, headers=phone).json()


@pytest.mark.parametrize("key", ["sale", "shoukuan", "c_inv"])
def test_mobile_choices_apply_customer_scope_after_admin_revocation(picker, monkeypatch, key):
    client, server, _, phone = picker
    url = BASE + key
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
        c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','D')")
        c.commit()
    assert client.get(url, headers=phone).json()["partners"] == [{"name": "C"}, {"name": "D"}]
    before = snapshot(server)
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    result = client.get(url, headers=phone).json()
    assert snapshot(server) == before
    assert result["partners"] == [{"name": "D"}]
    assert result == client.get(url, headers=phone).json()
