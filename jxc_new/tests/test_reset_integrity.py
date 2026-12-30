"""Initialization must not separate balances, documents and prior accounting periods."""
from contextlib import closing

import pytest

from test_workflows import DAY, MONTH, order, post, scalar, trade


def reset_form(**selection):
    return dict(confirm="RESET", clear_bills=1, clear_stock=1, clear_products=0, clear_partners=0) | selection


def reset(client, **selection):
    return client.post("/api/init_data", json=reset_form(**selection))


def state(server):
    tables = ("sale_orders", "purchase_orders", "stock", "stock_moves", "inv_batches", "vouchers",
              "periods", "bank_bills", "bank_accounts", "customers", "suppliers", "products", "customer_auth",
              "customer_prices", "productions", "bill_approvals", "settings")
    with closing(server.db()) as c:
        return {table: [dict(row) for row in c.execute(f"SELECT * FROM {table} ORDER BY 1,2")] for table in tables}


@pytest.mark.parametrize("case", ["closed", "balance", "bank", "approval", "stock", "products", "partners"])
def test_reset_rejects_conflicts_without_changing_the_ledger(trade, case):
    client, server = trade
    options = {}
    if case == "closed":
        post(client, "sale", **order("sale"))
        assert post(client, "month_close/" + MONTH)["vouchers"] > 0
    elif case == "balance":
        post(client, "purchase", **order("purchase"))
        assert scalar(server, "SELECT money FROM suppliers WHERE name='S'") == 10
    elif case == "bank":
        post(client, "sale", **order("sale", paid=10, pay_account="现金账户"))
        assert scalar(server, "SELECT balance FROM bank_accounts WHERE name='现金账户'") == 10
    elif case == "approval":
        post(client, "approval_flow/销售单", levels=[dict(level=1, approver="A")])
        num = post(client, "sale", **order("sale"))["num"]
        assert post(client, f"sale/{num}/audit", status="已审核")["status"] == "审批中"
    elif case == "stock":
        post(client, "purchase", **order("purchase"))
        options = dict(clear_stock=1, clear_bills=0)
    elif case == "products":
        options = dict(clear_stock=0, clear_bills=0, clear_products=1)
    else:
        post(client, "custauth", username="A", customers=["C"])
        options = dict(clear_partners=1)
    before = state(server)
    response = reset(client, **options)
    after = state(server)
    changed = sorted(t for t in before if before[t] != after[t])
    assert (response.status_code, changed) == (409, [])
    if case == "closed":
        assert "结账" in response.text
    if case == "approval":
        assert "审批" in response.text


def test_reset_bills_preserves_price_agreements_and_unselected_stock(trade):
    client, server = trade
    post(client, "custprice", customer="C", pid=1, price=8)
    post(client, "production/out_batch", mdate=DAY, wid=1, dept="3", receiver="A", items=[dict(pid=1, qty=2)])
    assert reset(client, clear_stock=0).json()["cleared"] == ["全部单据"]
    assert scalar(server, "SELECT count(*) FROM productions") == 0
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT count(*) FROM customer_prices") == 1


def test_invalid_reset_flags_never_clear_data(trade):
    client, server = trade
    before = state(server)
    assert reset(client, clear_stock=-1).status_code == 422
    assert reset(client, clear_products=2).status_code == 422
    assert state(server) == before


def test_reset_requires_explicit_selection_without_unknown_fields(trade):
    client, server = trade
    post(client, "production/out_batch", mdate=DAY, wid=1, dept="3", receiver="A", items=[dict(pid=1, qty=2)])
    before = state(server)
    fields = reset_form()
    requests = [dict(confirm="RESET"), reset_form(clear_stok=0), reset_form(clear_stock=True),
                reset_form(clear_bills=1.0), reset_form(clear_partners="0")]
    requests.extend({k: v for k, v in fields.items() if k != omitted} for omitted in fields)
    for body in requests:
        response = client.post("/api/init_data", json=body)
        after = state(server)
        assert (response.status_code, sorted(t for t in before if before[t] != after[t])) == (422, []), body


def test_reset_refuses_busy_ledger(trade):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET qty=9 WHERE pid=1")
        assert reset(client).status_code == 409
        c.commit()
    assert scalar(server, "SELECT qty FROM stock") == 9


def test_reset_needs_admin_even_if_old_menu_was_enabled(trade):
    client, server = trade
    token = post(client, "login", username="A", password="test")["token"]
    response = client.post("/api/init_data", headers={"Authorization": "Bearer " + token}, json=reset_form())
    assert response.status_code == 403
    assert scalar(server, "SELECT qty FROM stock") == 10


def test_selected_product_reset_includes_agreements_but_preserves_partner_profiles(trade):
    client, server = trade
    post(client, "custprice", customer="C", pid=1, price=8)
    assert reset(client, clear_products=1).json()["cleared"] == ["全部单据", "库存", "商品资料"]
    for table in ("customer_prices", "products", "stock"):
        assert scalar(server, "SELECT COUNT(*) FROM " + table) == 0
    assert scalar(server, "SELECT name FROM customers") == "C"
