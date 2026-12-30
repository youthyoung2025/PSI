"""Catalog checks for production, prices and serialized inventory."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest
from test_production_permissions import account
from test_stock_access import _before_write

DAY = date.today().isoformat()
PRODUCT = dict(code="OPEN", name="New", pym="N", unit="pc", sort="Parts")
OPENING = dict(PRODUCT, init_wid=1, init_qty=3, init_price=5)
PRODUCT_WEB = {"X-JXC-Client": "desktop-web"}
WAREHOUSE = dict(name="Secondary", code="W2", person="Lee", address="West", phone="0012", stop=1)
WH_PATH = "/api/warehouses"


def _wh_rows(client, headers=None):
    response = client.get(WH_PATH + "?review=1", headers=headers)
    response.raise_for_status()
    return {row["id"]: row for row in response.json()}


@pytest.mark.parametrize("denied", ["products", "menu:warehouses"])
def test_warehouse_maintenance_permissions_and_bill_lookup(app, denied):
    client, server = app
    _, user, _ = account(client, server, "buyer", {denied: False})
    client.post(WH_PATH, json=WAREHOUSE).raise_for_status()
    before = client.get(WH_PATH).json()
    assert client.get(WH_PATH + "?review=1", headers=user).status_code == 403
    assert client.post(WH_PATH, headers=user, json=dict(name="Other")).status_code == 403
    assert client.put(WH_PATH + "/2", headers=user, json=dict(name="Other")).status_code == 403
    assert client.delete(WH_PATH + "/2", headers=user).status_code == 403
    assert client.get(WH_PATH).json() == before
    choices = client.get(WH_PATH, headers=user)
    if denied == "products":
        assert choices.status_code == 403
    else:
        assert choices.json() == [{k: r[k] for k in ("id", "code", "name", "stop")} for r in before]
        client.post("/api/products", json=OPENING, headers=user).raise_for_status()
        assert client.post("/api/products", json=dict(OPENING, code="X", init_wid=2), headers=user).status_code == 400


def test_warehouse_edits_retain_contacts_stop_and_reject_wrong_target(app):
    client, _ = app
    client.post(WH_PATH, json=WAREHOUSE).raise_for_status()
    path = WH_PATH + "/2"
    client.put(path, json=dict(name=" Renamed ")).raise_for_status()
    changed = dict(WAREHOUSE, id=2, name="Renamed")
    before = client.get(WH_PATH).json()
    assert changed in before
    other, = [r for r in before if r["id"] == 1]
    for name in ("", "   ", "\t", "bad\x00", " " + other["name"] + " "):
        assert client.post(WH_PATH, json=dict(name=name)).status_code == 400
        assert client.put(path, json=dict(name=name)).status_code == 400
    for stop in (-1, 2):
        assert client.put(path, json=dict(WAREHOUSE, stop=stop)).status_code == 422
    for wid, code in [(999, 404), (0, 422), (2**63, 422)]:
        assert client.put(f"{WH_PATH}/{wid}", json=WAREHOUSE).status_code == code
        assert client.delete(f"{WH_PATH}/{wid}").status_code == code
    assert client.get(WH_PATH).json() == before
    client.put(path, json=dict(name="Renamed", phone="", stop=0)).raise_for_status()
    assert dict(changed, phone="", stop=0) in client.get(WH_PATH).json()


@pytest.mark.parametrize("action", ["create", "edit", "delete"])
@pytest.mark.parametrize("change,code", [("logout", 401), ("restore", 409), ("products", 403), ("menu:warehouses", 403)])
def test_warehouse_rechecks_login_epoch_and_permissions(app, monkeypatch, action, change, code):
    client, server = app
    uid, viewer, _ = account(client, server, "clerk")
    client.post(WH_PATH, json=WAREHOUSE).raise_for_status()
    before = client.get(WH_PATH).json()
    row = _wh_rows(client, viewer)[2]
    headers = {**viewer, "X-JXC-Client": "desktop-web", "X-JXC-Expected": row["expected"]}

    def invalidate(c):
        if change == "logout":
            c.execute("DELETE FROM auth_tokens WHERE username='clerk'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='replaced' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            c.execute("UPDATE users SET perms=? WHERE id=?", ('{"' + change + '":false}', uid))

    _before_write(server, monkeypatch, invalidate)
    if action == "create":
        response = client.post(WH_PATH, headers=viewer, json=dict(name="Third"))
    elif action == "edit":
        response = client.put(WH_PATH + "/2", headers=headers, json=dict(name="Changed"))
    else:
        response = client.delete(WH_PATH + "/2", headers=headers)
    assert response.status_code == code
    assert client.get(WH_PATH).json() == before


def test_warehouse_review_checks_entire_row_actor_and_epoch(app):
    client, server = app
    _, other, _ = account(client, server, "clerk")
    client.post(WH_PATH, json=WAREHOUSE).raise_for_status()
    path = WH_PATH + "/2"
    rows = _wh_rows(client)
    web = {"X-JXC-Client": "desktop-web"}
    original = {"X-JXC-Expected": rows[2]["expected"]}
    assert client.put(path, headers={**original, **other}, json=WAREHOUSE).status_code == 409
    assert client.delete(path, headers={"X-JXC-Expected": rows[1]["expected"]}).status_code == 409
    client.put(path, headers={**original, **web}, json=dict(WAREHOUSE, phone="003")).raise_for_status()
    after = client.get(WH_PATH).json()
    assert dict(WAREHOUSE, id=2, phone="003") in after
    for h in (web, original, {**web, **original}):
        assert client.put(path, headers=h, json=WAREHOUSE).status_code == 409
        assert client.delete(path, headers=h).status_code == 409
    current = {"X-JXC-Expected": _wh_rows(client)[2]["expected"]}
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        c.commit()
    assert client.delete(path, headers=current).status_code == 409
    assert client.get(WH_PATH).json() == after
    rows = _wh_rows(client)
    client.delete(path, headers={"X-JXC-Expected": rows[2]["expected"]}).raise_for_status()
    assert client.delete(WH_PATH + "/1", headers={"X-JXC-Expected": rows[1]["expected"]}).status_code == 400


@pytest.mark.parametrize("race", ["create", "rename", "edit", "delete"])
def test_warehouse_competing_writes(app, race):
    client, server = app
    _, other, _ = account(client, server, "clerk")
    client.post(WH_PATH, json=WAREHOUSE).raise_for_status()
    users = [{}, other]
    rows = [_wh_rows(client, h) for h in users]
    start = Barrier(2)

    def submit(i):
        wid = 1+i if race == "rename" else 2
        h = {**users[i], "X-JXC-Client": "desktop-web", "X-JXC-Expected": rows[i][wid]["expected"]}
        path = f"{WH_PATH}/{wid}"
        start.wait(timeout=15)
        if race == "create":
            return client.post(WH_PATH, headers=users[i], json=dict(name=" New " if i else "New")).status_code
        if race == "delete" and i:
            return client.delete(path, headers=h).status_code
        return client.put(path, headers=h, json=dict(name="New", phone=str(i))).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, [0, 1]))
    winner = results.index(200)
    deleted = race == "delete" and winner
    assert results[1-winner] == (400 if race in ("create", "rename") else 404 if deleted else 409)
    current = [r for r in client.get(WH_PATH).json() if r["name"] == "New"]
    assert len(current) == (0 if deleted else 1)
    if current and race != "create":
        assert current[0]["phone"] == str(winner)


def _product_list(client, headers=None):
    response = client.get("/api/products?review=1&kw=OPEN&page=1", headers=headers)
    response.raise_for_status()
    return response.json()["rows"]


def _product_headers(row, headers=None):
    return {**PRODUCT_WEB, **(headers or {}), "X-JXC-Expected": row["expected"]}


@pytest.mark.parametrize("action", ["update", "delete"])
def test_product_stale_browser_never_reopens_or_removes_changed_goods(app, action):
    client, server = app
    _, other, _ = account(client, server, "changer")
    pid = client.post("/api/products", json=dict(PRODUCT, price_sale=9.75)).json()["id"]
    url = f"/api/products/{pid}"
    old, = _product_list(client)
    fresh, = _product_list(client, other)
    client.put(url, json=dict(PRODUCT, name="Changed", price_sale=12.5, stop=1),
               headers=_product_headers(fresh, other)).raise_for_status()
    current, = client.get("/api/products?kw=OPEN").json()
    assert (current["name"], current["price_sale"], current["stop"]) == ("Changed", 12.5, 1)

    def submit(headers):
        if action == "update":
            return client.put(url, json=dict(old, name="Renamed"), headers=headers)
        return client.delete(url, headers=headers)

    for headers in [PRODUCT_WEB, {"X-JXC-Client": "mobile-web"}, _product_headers(old),
                    {"X-JXC-Expected": old["expected"]}, {"X-JXC-Expected": ""}]:
        response = submit(headers)
        assert response.status_code == 409 and "产品资料" in response.text
    assert client.get("/api/products?kw=OPEN").json() == [current]
    assert client.get("/api/products?kw=OPEN&for_bill=1").json() == []
    latest, = _product_list(client)
    headers = _product_headers(latest)
    if action == "update":
        client.put(url, json=dict(PRODUCT, name="Renamed"), headers=headers).raise_for_status()
        assert client.get("/api/products?kw=OPEN").json() == [dict(current, name="Renamed")]
        assert submit(headers).status_code == 409
    else:
        submit(headers).raise_for_status()
        assert submit(headers).status_code == 404
        assert client.get("/api/products?kw=OPEN").json() == []


def test_product_review_cache_operator_epoch_and_hidden_fields(app, monkeypatch):
    client, server = app
    monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
    _, other, _ = account(client, server, "changer")
    _, limited, _ = account(client, server, "buyer", {"menu:products": False})
    pid = client.post("/api/products", json=PRODUCT).json()["id"]
    path = f"/api/products/{pid}"
    for query in ["", "&page=1", "&for_bill=1", "&for_bill=1&page=1"]:
        result = client.get("/api/products?kw=OPEN" + query, headers=limited).json()
        row, = result["rows"] if "page" in query else result
        assert "expected" not in row
    assert client.get("/api/products?review=1&for_bill=1").status_code == 400
    first, = _product_list(client)
    second, = _product_list(client, other)
    assert first["expected"] != second["expected"]
    assert client.get("/api/products?review=1&kw=OPEN").json() == [first]
    assert client.get("/api/products?review=1&kw=OPEN&page=1", headers=limited).status_code == 403
    assert client.put(path, json=PRODUCT, headers=_product_headers(first, other)).status_code == 409
    another = client.post("/api/products", json=dict(PRODUCT, code="OTHER")).json()["id"]
    assert client.delete(f"/api/products/{another}", headers=_product_headers(first)).status_code == 409
    assert client.delete(path, headers=list(_product_headers(first).items()) +
                         [("X-JXC-Expected", first["expected"])]).status_code == 409
    client.put(path, json=dict(PRODUCT, safeqty=7), headers=_product_headers(first)).raise_for_status()
    assert client.delete(path, headers=_product_headers(first)).status_code == 409
    current, = _product_list(client)
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        c.commit()
    assert client.delete(path, headers=_product_headers(current)).status_code == 409
    assert _product_list(client)[0]["safeqty"] == 7


@pytest.mark.parametrize("action", ["update", "delete"])
def test_product_competing_full_forms(app, action):
    client, server = app
    _, other, _ = account(client, server, "changer")
    pid = client.post("/api/products", json=PRODUCT).json()["id"]
    users = [{}, other]
    views = [_product_list(client, h)[0] for h in users]
    start = Barrier(2)

    def save(i):
        path = f"/api/products/{pid}"
        headers = _product_headers(views[i], users[i])
        start.wait(timeout=15)
        if i and action == "delete":
            return client.delete(path, headers=headers).status_code
        return client.put(path, json=dict(views[i], price_sale=9+i, stop=i), headers=headers).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, [0, 1]))
    winner = results.index(200)
    deleted = action == "delete" and winner == 1
    assert results[1-winner] == (404 if deleted else 409)
    assert [(r["price_sale"], r["stop"]) for r in _product_list(client)] == ([] if deleted else [(9+winner, winner)])


@pytest.mark.parametrize("stale", [0, 1])
def test_product_swap_checks_both_rows_and_only_moves_sort_codes(app, stale):
    client, server = app
    _, limited, _ = account(client, server, "buyer", {"menu:products": False})
    for i in [0, 1]:
        client.post("/api/products", json=dict(PRODUCT, code="OPEN"+str(i), sortcode=str(i+1),
                                               price_sale=i+8, stop=i)).raise_for_status()
    url = "/api/products/swap"

    def refs(rows):
        return [dict(id=r["id"], expected=r["expected"]) for r in rows]

    rows = _product_list(client)
    pair = refs(rows)
    assert client.post(url, json=pair, headers=limited).status_code == 403
    assert client.post(url, json=[pair[0]]*2).status_code == 400
    for bad in [pair[:1], pair + pair[:1], [dict(pair[0], id=True), pair[1]], [pair[0], {"id": rows[1]["id"]}]]:
        assert client.post(url, json=bad).status_code == 422
    row = rows[stale]
    client.put("/api/products/"+str(row["id"]), json=dict(row, memo="new"),
               headers=_product_headers(row)).raise_for_status()
    updated = _product_list(client)
    assert client.post(url, json=pair).status_code == 409
    assert _product_list(client) == updated
    pair = refs(updated)
    client.post(url, json=pair[::-1], headers=PRODUCT_WEB).raise_for_status()
    assert client.post(url, json=pair).status_code == 409
    after = client.get("/api/products?kw=OPEN").json()
    for i, item in enumerate(after):
        before = dict(updated[1-i])
        before.pop("expected")
        assert item == dict(before, sortcode=str(i+1))


def test_product_swap_equal_sort_order_rolls_back(app):
    client, _ = app
    for i, code in enumerate(["01", "1"]):
        client.post("/api/products", json=dict(PRODUCT, code="OPEN"+str(i), sortcode=code)).raise_for_status()
    before = _product_list(client)
    body = [dict(id=r["id"], expected=r["expected"]) for r in before]
    assert client.post("/api/products/swap", json=body).status_code == 400
    assert _product_list(client) == before


@pytest.mark.parametrize("form", ["required", "legacy", "full"])
def test_product_update_preserves_omitted_fields_and_accepts_explicit_clears(app, form):
    client, _ = app
    client.post("/api/suppliers", json=dict(name="Supplier")).raise_for_status()
    hidden = dict(cas="REF", safeqty=7, price_member=8.3)
    optional = dict(price_in=6.25, price_sale=9.75, price_sale2=8.0000000001, barcode="0301", lowqty=3,
                    maxqty=30, stop=1, sortcode="8", supplier="Supplier", memo="keep", memo6="end", discont_yn=1)
    data = dict(PRODUCT, **hidden, **optional)
    product = client.post("/api/products", json=data).json()["id"]
    url = "/api/products/" + str(product)
    client.put("/api/suppliers/1", json=dict(stop=1)).raise_for_status()
    before, = client.get("/api/products?kw=OPEN").json()
    body = dict(PRODUCT, name="Renamed")
    if form != "required":
        body.update(optional)
    if form == "full":
        body.update(hidden)
    client.put(url, json=body).raise_for_status()
    assert client.get("/api/products?kw=OPEN").json() == [dict(before, name="Renamed")]
    assert client.get("/api/products?kw=OPEN&for_bill=1").json() == []
    clears = dict(stop=0, price_sale=0, lowqty=0, memo="", supplier="", barcode="")
    client.put(url, json=dict(PRODUCT, **clears)).raise_for_status()
    after, = client.get("/api/products?kw=OPEN").json()
    assert after == dict(before, **clears)
    choice, = client.get("/api/products?kw=OPEN&for_bill=1").json()
    assert (choice["id"], choice["price_in"], choice["price_sale"]) == (product, 6.25, 0)


def test_product_disjoint_edits_preserve_stock_and_each_other(app):
    client, server = app
    _, web, _ = account(client, server, "clerk")
    pid = client.post("/api/products", json=dict(OPENING, price_sale=9, memo="old")).json()["id"]
    stock = client.get("/api/stock2").json()
    start = Barrier(2)

    def save(i):
        change = dict(stop=1, memo="closed") if i else dict(price_sale=8.125)
        start.wait(timeout=15)
        return client.put(f"/api/products/{pid}", json=dict(PRODUCT, **change), headers=web if i else {}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(save, [0, 1])) == [200, 200]
    row, = client.get("/api/products?kw=OPEN").json()
    assert (row["price_sale"], row["stop"], row["memo"]) == (8.125, 1, "closed")
    assert client.get("/api/products?kw=OPEN&for_bill=1").json() == []
    with closing(server.db()) as c:
        current, = c.execute("SELECT qty,cost_amount FROM stock WHERE pid=?", (pid,))
        assert (current["qty"], current["cost_amount"]) == (3, 15)
        assert c.execute("SELECT count(*) FROM stock_moves WHERE pid=?", (pid,)).fetchone()[0] == 1
    client.put(f"/api/products/{pid}", json=dict(PRODUCT, stop=0)).raise_for_status()
    assert client.get("/api/stock2").json() == stock


@pytest.mark.parametrize("denied", ["products", "menu:products"])
def test_product_write_requires_both_module_and_menu(app, denied):
    client, server = app
    _, web, mobile = account(client, server, "clerk", {denied: False})
    for headers in [web, mobile]:
        assert client.post("/api/products", json=PRODUCT, headers=headers).status_code == 403
    pid = client.post("/api/products", json=PRODUCT).json()["id"]
    path = "/api/products/" + str(pid)
    assert client.put(path, json=dict(PRODUCT, name="changed"), headers=web).status_code == 403
    assert client.delete(path, headers=web).status_code == 403
    image = "/api/product_img/" + str(pid)
    client.post(image, json={"img": "data"}, headers={}).raise_for_status()
    assert client.get(image, headers=web).status_code == 403
    assert client.post(image, json={"img": ""}, headers=web).status_code == 403
    assert client.get(image).json() == {"img": "data"}
    data = dict(kind="products", rows=[dict(PRODUCT, code="OTHER")])
    assert client.post("/api/import", json=data, headers=web).status_code == 403
    assert client.get("/api/products?kw=OTHER").json() == []
    assert client.get("/api/products?kw=OPEN").json()[0]["name"] == "New"
    if denied == "menu:products":
        assert client.get("/api/products?for_bill=1&kw=OPEN", headers=web).json()[0]["id"] == pid


@pytest.mark.parametrize("denied", ["stock", "menu:stock", "mobile"])
def test_product_creation_is_separate_from_opening_stock(app, denied):
    client, server = app
    _, web, mobile = account(client, server, "clerk", {} if denied == "mobile" else {denied: False})
    for headers in ([mobile] if denied == "mobile" else [web, mobile]):
        assert client.post("/api/products", json=OPENING, headers=headers).status_code == 403
    headers = mobile if denied == "mobile" else web
    pid = client.post("/api/products", json=PRODUCT, headers=headers).json()["id"]
    with closing(server.db()) as c:
        for table in ("stock", "stock_moves", "inv_batches", "cost_layers"):
            assert not c.execute(f"SELECT 1 FROM {table} WHERE pid=?", (pid,)).fetchone()


@pytest.mark.parametrize("action,change,expected", [
    ("create", "stock", 403), ("create", "restore", 409), ("edit", "menu:products", 403),
    ("delete", "logout", 401), ("import", "menu:dataimport", 403), ("import", "products", 403),
    ("image", "menu:products", 403),
])
def test_product_write_rechecks_account_before_commit(app, monkeypatch, action, change, expected):
    client, server = app
    uid, web, _ = account(client, server, "clerk")
    pid = client.post("/api/products", json=dict(PRODUCT, code="OLD")).json()["id"]
    route = "/api/products/" + str(pid)
    before = client.get("/api/products").json()

    def invalidate(c):
        if change == "logout":
            c.execute("DELETE FROM auth_tokens WHERE username='clerk'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            c.execute("UPDATE users SET perms=? WHERE id=?", ('{"' + change + '":false}', uid))

    _before_write(server, monkeypatch, invalidate)
    if action == "create":
        result = client.post("/api/products", json=OPENING, headers=web)
    elif action == "import":
        result = client.post("/api/import", json=dict(kind="products", rows=[PRODUCT]), headers=web)
    elif action == "delete":
        result = client.delete(route, headers=web)
    elif action == "image":
        result = client.post("/api/product_img/" + str(pid), json={"img": "x"}, headers=web)
    else:
        result = client.put(route, json=PRODUCT, headers=web)
    assert result.status_code == expected
    assert client.get("/api/products").json() == before
    assert client.get("/api/product_img/" + str(pid)).json() == {"img": ""}


def test_product_opening_rejects_wrong_warehouse_and_invalid_values(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name,stop) VALUES ('Closed',1)")
        c.commit()
    for wid in (True, False, "1", 1.0, 1.1, -1, 2**63):
        assert client.post("/api/products", json=dict(OPENING, init_wid=wid)).status_code == 422
    for changes in (dict(init_wid=0), dict(init_wid=2), dict(init_wid=99), dict(init_price=-1),
                    dict(init_qty=-1), dict(init_qty=0)):
        assert client.post("/api/products", json=OPENING | changes).status_code == 400
    assert client.get("/api/products?kw=OPEN").json() == []
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (DAY[:7],))
        c.commit()
    assert client.post("/api/products", json=OPENING).status_code == 409
    pid = client.post("/api/products", json=dict(PRODUCT, init_wid=0)).json()["id"]
    route = "/api/products/" + str(pid)
    assert client.put(route, json=dict(OPENING, name="changed")).status_code == 400
    assert client.get("/api/products?kw=OPEN").json()[0]["name"] == "New"
    client.delete(route).raise_for_status()
    assert client.put(route, json=PRODUCT).status_code == 404


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_product_opening_tracks_operator_and_duplicate_submit(app, method):
    client, server = app
    client.post("/api/cost_method", json={"method": method}).raise_for_status()
    _, web, _ = account(client, server, "clerk")
    start = Barrier(2)

    def submit(headers):
        start.wait(timeout=20)
        return client.post("/api/products", headers=headers, json=OPENING)

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(submit, [web, {}]))
    assert sorted(r.status_code for r in outcomes) == [200, 400]
    winner, = [i for i, r in enumerate(outcomes) if r.is_success]
    pid = outcomes[winner].json()["id"]
    stock, = [r for r in client.get("/api/stock2").json() if r["pid"] == pid]
    assert (stock["qty"], stock["amount"]) == (3, 15)
    with closing(server.db()) as c:
        row, = c.execute("SELECT * FROM stock_moves WHERE pid=?", (pid,))
        assert (row["operator"], row["mdate"], row["billnum"]) == (("clerk", "admin")[winner], DAY, "QC" + str(pid))
        assert (row["wid"], row["qty"], row["price"], row["direction"]) == (1, 3, 5, 1)
        assert c.execute("SELECT COUNT(*) FROM inv_batches WHERE pid=?", (pid,)).fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM cost_layers WHERE pid=?", (pid,)).fetchone()[0] == int(method == "fifo")


def test_product_import_count_tracks_committed_rows(app):
    client, _ = app
    rows = [PRODUCT, dict(PRODUCT, price_in=10), dict(PRODUCT, code="EMPTY", name=" "),
            dict(PRODUCT, code="OTHER", price_in="", price_sale="6.25"), dict(PRODUCT, code="A")]
    r = client.post("/api/import", json=dict(kind="products", rows=rows))
    assert r.json() == dict(added=2, skipped=3)
    assert client.get("/api/products?kw=OPEN").json()[0]["price_in"] == 0
    assert client.get("/api/products?kw=OTHER").json()[0]["price_sale"] == 6.25
    rows = [dict(PRODUCT, code="ROLLBACK"), dict(PRODUCT, code="BAD", price_sale="1.00000000001")]
    assert client.post("/api/import", json=dict(kind="products", rows=rows)).status_code == 422
    assert client.get("/api/products?kw=ROLLBACK").json() == []


def test_csv_import_preserves_ordered_fields_quotes_and_export_format(app):
    client, _ = app
    path = "/api/import/csv"
    for text in [
        '\ufeff名称,编码,进价,售价\r\n螺钉,CSV-A,6.25,9.8',
        '编码,名称,规格,进价,售价\nCSV-B,"线夹,大号",12,6.25,9.8',
        'name,code,spec,price_sale,price_in\n"螺""母",CSV-C,"M4\n12",9.8,6.25',
        '产品编号,产品名称,拼音码,条形码,单位,规格,颜色,品牌,类别,默认供应商,库存下限,库存上限,预设进价,最高进价,'
        '最低售价,预设售价1,预设售价2,预设售价3,预设售价4,备注1\r\n'
        'CSV-D,护套,HT,00007,个,12,蓝,X,Y,Z,3,23,6.25,8,7,9.8,10,11,12,"a,b"',
    ]:
        data = dict(kind="products", text=text)
        assert client.post(path, json=data).json() == {"added": 1, "skipped": 0}
        assert client.post(path, json=data).json() == {"added": 0, "skipped": 1}
    rows = client.get("/api/products?kw=CSV-&order_by=code").json()
    assert [(r["code"], r["name"], r["spec"]) for r in rows] == [
        ("CSV-A", "螺钉", ""), ("CSV-B", "线夹,大号", "12"), ("CSV-C", '螺"母', "M4\n12"), ("CSV-D", "护套", "12")]
    assert all((r["price_in"], r["price_sale"]) == (6.25, 9.8) for r in rows)


def test_csv_import_invalid_file_never_posts_first_row(app):
    client, _ = app
    head = "编码,名称,进价\nCSV-A,套管,6.25\n"
    for text in ["", "编码,名称\n", "名称,进价\n产品,1", "编码,名称,code\nC,M,D", "编码,名称,进介\nC,M,1",
                 "客户名称,联系人\nC,D", head + 'CSV-B,"断行,1', head + "CSV-B,多,一列,1", head + "CSV-B,少",
                 head + "CSV-B,无效\x00,1", head + "CSV-B,破损\ufffd,1"]:
        r = client.post("/api/import/csv", json=dict(kind="products", text=text))
        assert r.status_code == 400, text
    for price in ("1.00000000001", "NaN", "true", "1e900"):
        r = client.post("/api/import/csv", json=dict(kind="products", text=head + "CSV-B,精度," + price))
        assert r.status_code == 422 and "第 3 行进价" in r.json()["detail"]
    assert client.get("/api/products?kw=CSV-").json() == []
    for data in (dict(kind="staff", text=head), dict(kind="products", text=head, rows=[])):
        assert client.post("/api/import/csv", json=data).status_code == 422


@pytest.mark.parametrize("kind", ["customers", "suppliers"])
def test_csv_import_partner_preserves_contact_and_rejects_wrong_catalog(app, kind):
    client, _ = app
    path = "/api/import/csv"
    label = "客户名称" if kind == "customers" else "供应商名称"
    other = "suppliers" if kind == "customers" else "customers"
    text = label + ',联系人,电话,地址\r\n"CSV,客户","A""B",00123,"广东\n深圳"'
    assert client.post(path, json=dict(kind=other, text=text)).status_code == 400
    assert client.post(path, json=dict(kind=kind, text="名称,编码\nCSV,1")).status_code == 400
    assert client.post(path, json=dict(kind=kind, text=text)).json() == {"added": 1, "skipped": 0}
    row, = [r for r in client.get("/api/" + kind).json() if r["name"] == "CSV,客户"]
    assert (row["person"], row["phone"], row["address"], row["money"]) == ('A"B', "00123", "广东\n深圳", 0)


@pytest.mark.parametrize("kind", ["customers", "suppliers", "products"])
def test_csv_import_uses_login_and_menu_checks(app, kind):
    client, server = app
    body = dict(kind=kind, text="编码,名称\nX,CSV" if kind == "products" else "名称\nCSV")
    for i, perm in enumerate([kind, "menu:" + kind, "menu:dataimport"]):
        _, web, _ = account(client, server, "deny" + str(i), {perm: False})
        assert client.post("/api/import/csv", json=body, headers=web).status_code == 403
    _, _, mobile = account(client, server, "phone")
    assert client.post("/api/import/csv", json=body, headers=mobile).status_code == 403
    assert not any(r["name"] == "CSV" for r in client.get("/api/" + kind).json())


@pytest.mark.parametrize("kind", ["customers", "suppliers"])
@pytest.mark.parametrize("change,expected", [("logout", 401), ("restore", 409), ("menu", 403), ("import", 403)])
@pytest.mark.parametrize("csv", [False, True])
def test_partner_import_rechecks_account(app, monkeypatch, kind, change, expected, csv):
    client, server = app
    uid, web, _ = account(client, server, "clerk")

    def invalidate(c):
        if change == "logout":
            c.execute("DELETE FROM auth_tokens WHERE username='clerk'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            key = "menu:dataimport" if change == "import" else "menu:" + kind
            c.execute("UPDATE users SET perms=? WHERE id=?", ('{"' + key + '":false}', uid))

    _before_write(server, monkeypatch, invalidate)
    body = dict(kind=kind, text="名称\nWrong") if csv else dict(kind=kind, rows=[dict(name="Wrong")])
    result = client.post("/api/import/csv" if csv else "/api/import", json=body, headers=web)
    assert result.status_code == expected
    assert not any(r["name"] == "Wrong" for r in client.get("/api/" + kind).json())


def test_csv_import_rechecks_customer_scope_before_writing(app, monkeypatch):
    client, server = app
    _, web, _ = account(client, server, "clerk")
    _before_write(server, monkeypatch, lambda c: c.execute(
        "INSERT INTO customer_auth(username,customer) VALUES ('clerk','C')"))
    body = dict(kind="customers", text="名称\nWrong")
    assert client.post("/api/import/csv", headers=web, json=body).status_code == 403
    assert not any(r["name"] == "Wrong" for r in client.get("/api/customers").json())


@pytest.mark.parametrize("path", ["bom", "bom_item"])
def test_bom_validates_both_products_and_quantities(app, path):
    client, server = app
    good = dict(pid=2, mid=1, qty=2)
    client.post("/api/bom_item", json=dict(good, version="V2", scrap=1)).raise_for_status()
    for change in (dict(pid=900), dict(mid=900), dict(mid=2), dict(qty=0), dict(qty=-2)):
        assert client.post("/api/" + path, json=good | change).status_code == 400
    assert client.post("/api/bom_item", json=dict(good, scrap=-1)).status_code == 400
    client.post("/api/bom", json=dict(good, qty=3)).raise_for_status()
    with closing(server.db()) as c:
        row, = c.execute("SELECT qty,version,scrap FROM boms")
        assert (row["qty"], row["version"], row["scrap"]) == (3, "V2", 1)
        c.execute("UPDATE products SET stop=1 WHERE id=1")
        c.commit()
    assert client.post("/api/" + path, json=good).status_code == 400
    plan = dict(pid=2, wid=1, mdate=DAY, qty=1)
    assert client.post("/api/matplan", json=plan).status_code == 400
    assert client.get("/api/matplan").json() == []


def test_bom_import_does_not_overwrite_valid_quantity_with_zero(app):
    client, _ = app
    rows = [dict(pcode="B", mcode="A", qty=q) for q in (2, 0, -1, "0")]
    result = client.post("/api/import", json=dict(kind="bom", rows=rows))
    assert result.json() == dict(added=1, skipped=3)
    assert client.get("/api/bom/2").json()[0]["qty"] == 2


def _bom_review(client, headers=None, pid=2):
    data = client.get(f"/api/bom/{pid}?review=1", headers=headers)
    data.raise_for_status()
    review = data.json()
    assert review["pid"] == pid and len(review["expected"]) == 64 and "job_epoch" not in review
    return review


def _bom_headers(review, user=None):
    return {**(user or {}), "X-JXC-Client": "desktop-web", "X-JXC-Expected": review["expected"]}


BOM = dict(pid=2, mid=1, qty=2)
BOM_IMPORT = dict(kind="bom", rows=[dict(pcode="B", mcode="A", qty=0.1)])


@pytest.mark.parametrize("denied", ["stock", "products", "menu:bom"])
def test_restricted_bom_cannot_remove_plan_requirement_or_change_demand(app, denied):
    client, server = app
    _, web, _ = account(client, server, "clerk", {denied: False})
    client.post("/api/bom", json=BOM).raise_for_status()
    before = _bom_review(client)
    for path in ("/api/bom/2", "/api/bom/2?review=1", "/api/bom_version/2"):
        assert client.get(path, headers=web).status_code == 403
    for path in ("/api/bom", "/api/bom_item"):
        assert client.post(path, json=dict(BOM, qty=0.1), headers=web).status_code == 403
    assert client.post("/api/import", json=BOM_IMPORT, headers=web).status_code == 403
    assert client.delete("/api/bom/" + str(before["rows"][0]["id"]), headers=web).status_code == 403
    assert _bom_review(client) == before
    receipt = dict(wid=1, mdate=DAY, items=[dict(pid=2, qty=3, price=5)])
    assert client.post("/api/production/in_batch", json=receipt).status_code == 409
    plan = client.post("/api/matplan", json=dict(mdate=DAY, wid=1, pid=2, qty=10)).json()["num"]
    with closing(server.db()) as c:
        assert c.execute("SELECT qty FROM material_plan_items WHERE num=?", (plan,)).fetchone()[0] == 20
        assert not c.execute("SELECT 1 FROM productions").fetchone()
        assert not c.execute("SELECT 1 FROM stock_moves").fetchone()


@pytest.mark.parametrize("action", ["bom", "bom_item", "delete", "import"])
@pytest.mark.parametrize("change,code", [("logout", 401), ("restore", 409), ("revoke", 403)])
def test_bom_checks_login_book_and_menus_in_transaction(app, monkeypatch, action, change, code):
    client, server = app
    uid, web, _ = account(client, server, "clerk")
    if action != "import":
        client.post("/api/bom", json=BOM).raise_for_status()
    before = _bom_review(client, web)

    def invalidate(c):
        if change == "logout":
            c.execute("DELETE FROM auth_tokens WHERE username='clerk'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            perms = '{"menu:dataimport":false}' if action == "import" else '{"menu:bom":false}'
            c.execute("UPDATE users SET perms=? WHERE id=?", (perms, uid))

    _before_write(server, monkeypatch, invalidate)
    headers = _bom_headers(before, web)
    if action == "delete":
        result = client.delete("/api/bom/" + str(before["rows"][0]["id"]), headers=headers)
    elif action == "import":
        result = client.post("/api/import", json=BOM_IMPORT, headers=web)
    else:
        result = client.post("/api/" + action, json=dict(BOM, qty=3), headers=headers)
    assert result.status_code == code
    assert _bom_review(client)["rows"] == before["rows"]


def test_bom_snapshot_tracks_recipe_not_inventory(app):
    client, server = app
    _, web, _ = account(client, server, "clerk", {"menu:stock": False, "menu:dataimport": False})
    blank = _bom_review(client)
    assert client.post("/api/import", json=BOM_IMPORT, headers=web).status_code == 403
    for h in ({"X-JXC-Client": "desktop-web"}, {"X-JXC-Expected": ""}, _bom_headers(blank, web),
              _bom_headers(_bom_review(client, pid=1))):
        assert client.post("/api/bom", json=BOM, headers=h).status_code == 409
    client.post("/api/bom", json=BOM, headers=_bom_headers(blank)).raise_for_status()
    current = _bom_review(client, web)
    assert current["warehouse"] is None and current["rows"][0]["stock_qty"] is None
    assert client.get("/api/bom/2", headers=web).json()[0]["stock_qty"] is None
    assert _bom_review(client)["rows"][0]["stock_qty"] == 10
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET qty=8 WHERE pid=1")
        c.commit()
    assert _bom_review(client, web) == current
    path = "/api/bom/" + str(current["rows"][0]["id"])
    update = dict(BOM, version="V2", scrap=2.25, substitute="alt")
    client.post("/api/bom_item", json=update, headers=_bom_headers(current, web)).raise_for_status()
    for h in (_bom_headers(current, web), {"X-JXC-Client": "desktop-web"}):
        assert client.post("/api/bom", json=dict(BOM, qty=1), headers=h).status_code == 409
        assert client.delete(path, headers=h).status_code == 409
    result = _bom_review(client, web)
    assert result["rows"][0]["scrap"] == 2.25
    assert result["rows"][0]["version"] == "V2"
    client.delete(path, headers=_bom_headers(result, web)).raise_for_status()
    assert client.delete(path, headers=_bom_headers(result, web)).status_code == 409
    assert _bom_review(client)["rows"] == []


def test_bom_import_skips_existing_empty_and_cyclic_components(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Assembly')")
        c.commit()
    client.post("/api/bom", json=BOM).raise_for_status()
    rows = [dict(pcode=p, mcode=m, qty=q) for p, m, q in
            [("B", "A", 4), ("C", "B", ""), ("C", "B", 3), ("C", "B", 5), ("A", "C", 6)]]
    assert client.post("/api/import", json=dict(kind="bom", rows=rows)).json() == dict(added=1, skipped=4)
    assert client.get("/api/bom/3").json()[0]["qty"] == 3
    assert client.get("/api/bom/2").json()[0]["qty"] == 2
    assert client.get("/api/bom/1").json() == []
    for path in ("/api/bom", "/api/bom_item"):
        result = client.post(path, json=dict(pid=1, mid=3, qty=6))
        assert result.status_code == 400 and "循环引用" in result.text


@pytest.mark.parametrize("race", ["cycle", "replace", "delete"])
def test_bom_concurrent_changes_only_one_wins(app, race):
    client, server = app
    _, web, _ = account(client, server, "clerk")
    if race == "delete":
        client.post("/api/bom", json=BOM).raise_for_status()
    views = [_bom_review(client), _bom_review(client, web, 1 if race == "cycle" else 2)]
    start = Barrier(2)

    def submit(i):
        h = _bom_headers(views[i], web if i else {})
        start.wait(timeout=20)
        if i and race == "delete":
            return client.delete("/api/bom/" + str(views[i]["rows"][0]["id"]), headers=h).status_code
        body = dict(pid=1, mid=2, qty=3) if i and race == "cycle" else dict(BOM, qty=4+i)
        return client.post("/api/bom", json=body, headers=h).status_code

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(submit, [0, 1]))
    assert sorted(outcomes) == [200, 400 if race == "cycle" else 409]
    winner = outcomes.index(200)
    expected = [] if winner and race == "delete" else [3 if winner and race == "cycle" else 4+winner]
    assert [r["qty"] for pid in (1, 2) for r in client.get(f"/api/bom/{pid}").json()] == expected


def test_reject_phantom_goods_in_auxiliary_records(app):
    client, server = app
    for path, data in [
        ("price_tiers", dict(pid=999, min_qty=1, price=9)),
        ("price_tiers", dict(pid=1, min_qty=0, price=9)),
        ("price_tiers", dict(pid=1, min_qty=1, price=-1)),
        ("custprice", dict(pid=999, customer="C", price=9)),
        ("custprice", dict(pid=1, customer="C", price=-1)),
        ("partno", dict(pid=999, customer="C", partno="A")),
        ("product_img/999", dict(img="x")),
        ("serials/in", dict(pid=999, wid=1, sns=["ABC"])),
        ("serials/in", dict(pid=1, wid=999, sns=["DEF"])),
        ("mrp/run", dict(pid=999, qty=1)),
    ]:
        assert client.post("/api/" + path, json=data).status_code == 400, path
    with closing(server.db()) as c:
        for table in ("price_tiers", "customer_prices", "customer_partno", "product_images", "serials", "mrp_runs"):
            assert not c.execute("SELECT 1 FROM " + table).fetchone(), table


def test_serials_count_only_one_concurrent_transition(app):
    client, _ = app

    def both(action):
        sync = Barrier(2)

        def submit(i):
            req = dict(pid=1, wid=1, sns=["B", "A"] if i else ["A", "B"], billnum=str(i))
            sync.wait(timeout=15)
            res = client.post("/api/serials/" + action, json=req)
            res.raise_for_status()
            return res.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(submit, (0, 1)))

    for action, skipped in (("in", "dup"), ("out", "not_in_stock")):
        result = both(action)
        assert sum(r["ok"] for r in result) == sum(r[skipped] for r in result) == 2
    assert client.post("/api/serials/out", json=dict(pid=1, wid=1, sns=["A", "missing"])).json() == dict(
        ok=0, miss=1, not_in_stock=1)


def _serial_review(client, pid=1, wid=1, headers=None):
    response = client.get("/api/serials", params=dict(pid=pid, wid=wid, review=1), headers=headers)
    response.raise_for_status()
    return response.json()


def _serial_records(server):
    with closing(server.db()) as c:
        return [[dict(r) for r in c.execute("SELECT * FROM " + table + " ORDER BY 1")]
                for table in ("serials", "stock", "stock_moves", "inv_batches")]


@pytest.mark.parametrize("action", ["in", "out"])
def test_serial_batch_scope_and_rollback(app, action):
    client, server = app
    web = {"X-JXC-Client": "desktop-web"}
    client.post("/api/warehouses", json=dict(name="Backup")).raise_for_status()
    for pid, wid, numbers in [(1, 1, ["A", "B", "X"]), (2, 1, ["Y"]), (1, 2, ["Z"])]:
        client.post("/api/serials/in", json=dict(pid=pid, wid=wid, sns=numbers)).raise_for_status()
    client.post("/api/serials/out", json=dict(pid=1, wid=1, sns=["X"])).raise_for_status()
    assert [r["sn"] for r in _serial_review(client, 1, 2)["rows"]] == ["Z"]
    assert _serial_review(client, 1, 2)["rows"][0]["warehouse"] == "Backup"
    url = "/api/serials/" + action
    before = _serial_records(server)
    good = "0" if action == "in" else "A"
    scope = dict(pid=1, wid=1, expected=_serial_review(client)["expected"])
    for sn in ["Y", "Z", "X", "B" if action == "in" else "missing"]:
        attempted = client.post(url, json=dict(scope, sns=[good, sn]), headers=web)
        assert attempted.status_code == 409 and "整批未处理" in attempted.text
        assert _serial_records(server) == before
    for sn in ("Y", "Z"):
        assert client.post(url, json=dict(pid=1, wid=1, sns=[good, sn])).status_code == 409
        assert _serial_records(server) == before
    for invalid in [[], [""], [" "], [good, " " + good]]:
        assert client.post(url, json=dict(scope, sns=invalid), headers=web).status_code in (400, 422)
    for bad in [dict(sns=[good]), dict(pid=1, sns=[good]), dict(wid=1, sns=[good]),
                dict(scope, wid=True, sns=[good]), dict(scope, expected="", sns=[good])]:
        assert client.post(url, json=bad).status_code == 422
    assert client.post(url, json=dict(pid=1, wid=1, sns=[good]), headers=web).status_code == 409
    assert _serial_records(server) == before
    result = client.post(url, json=dict(scope, sns=[" " + good + " "]), headers=web)
    assert result.json()["ok"] == 1
    saved = _serial_records(server)
    assert saved[1:] == before[1:]
    assert client.post(url, json=dict(scope, sns=[good]), headers=web).status_code == 409
    assert _serial_records(server) == saved


@pytest.mark.parametrize("denied", ["stock", "menu:stock", "menu:bizcenter", "products"])
def test_serial_workbench_checks_permissions(app, denied):
    client, server = app
    uid, web, _ = account(client, server, "operator", {denied: False})
    client.post("/api/serials/in", json=dict(pid=1, wid=1, sns=["A"])).raise_for_status()
    before = _serial_records(server)
    for url in ("/api/serials", "/api/serials?review=1&pid=1&wid=1", "/api/serials/summary"):
        assert client.get(url, headers=web).status_code == 403
    for action, sn in (("in", "B"), ("out", "A")):
        assert client.post("/api/serials/" + action, json=dict(pid=1, wid=1, sns=[sn]), headers=web).status_code == 403
    assert _serial_records(server) == before
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    assert _serial_review(client, headers=web)["rows"][0]["sn"] == "A"


@pytest.mark.parametrize("action", ["in", "out"])
@pytest.mark.parametrize("change,code", [
    ("logout", 401), ("restore", 409), ("revoked", 403), ("warehouse", 400), ("product", 400),
])
def test_serial_authentication_and_catalog_rechecked(app, monkeypatch, action, change, code):
    client, server = app
    uid, web, _ = account(client, server, "operator")
    client.post("/api/serials/in", json=dict(pid=1, wid=1, sns=["A"])).raise_for_status()
    before = _serial_records(server)
    expected = _serial_review(client, headers=web)["expected"]

    def invalidate(c):
        if change == "logout":
            c.execute("DELETE FROM auth_tokens WHERE username='operator'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif change == "revoked":
            c.execute("UPDATE users SET perms=? WHERE id=?", ('{"menu:stock":false}', uid))
        elif change == "warehouse":
            c.execute("UPDATE warehouses SET stop=1 WHERE id=1")
        else:
            c.execute("UPDATE products SET stop=1 WHERE id=1")

    _before_write(server, monkeypatch, invalidate)
    body = dict(pid=1, wid=1, sns=["A" if action == "out" else "B"], expected=expected)
    assert client.post("/api/serials/" + action, json=body, headers=web).status_code == code
    assert _serial_records(server) == before


def test_serial_review_and_competing_clerks(app):
    client, server = app
    _, other, _ = account(client, server, "operator")
    client.post("/api/warehouses", json=dict(name="Backup")).raise_for_status()
    client.post("/api/serials/in", json=dict(pid=1, wid=1, sns=["A", "B", "C"])).raise_for_status()
    url = "/api/serials/out"
    before = _serial_records(server)
    first = _serial_review(client)["expected"]
    for pid, wid, headers in [(1, 1, other), (2, 1, {}), (1, 2, {})]:
        result = client.post(url, headers=headers, json=dict(pid=pid, wid=wid, sns=["A"], expected=first))
        assert result.status_code == 409 and "已变化" in result.text
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='another' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        c.commit()
    assert client.post(url, json=dict(pid=1, wid=1, sns=["A"], expected=first)).status_code == 409
    assert _serial_records(server) == before
    headers = [{}, other]
    requests = [dict(pid=1, wid=1, sns=sns, expected=_serial_review(client, headers=h)["expected"])
                for h, sns in zip(headers, [["A", "C"], ["B", "C"]], strict=True)]
    start = Barrier(2)

    def submit(i):
        start.wait(timeout=15)
        return client.post(url, json=requests[i], headers=headers[i]).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, [0, 1]))
    assert sorted(results) == [200, 409]
    after = _serial_records(server)
    assert sorted(r["sn"] for r in after[0] if r["status"] == "已出") == requests[results.index(200)]["sns"]
    assert after[1:] == before[1:]


def test_production_catalog_queries_are_batched(app, monkeypatch):
    client, server = app
    with closing(server.db()) as c:
        c.executemany("INSERT INTO products(code,name,price_in) VALUES(?,?,?)",
                      [(str(i), "part", 2) for i in range(20)])
        c.commit()
        conn = type(c)
    execute = conn.execute
    reads = []

    def count(c, sql, params=()):
        if "FROM products " in sql or "FROM boms " in sql:
            reads.append(sql)
        return execute(c, sql, params)

    monkeypatch.setattr(conn, "execute", count)
    body = dict(wid=1, mdate=DAY, dept="3", items=[dict(pid=i, qty=2) for i in range(3, 23)])
    res = client.post("/api/production/in_batch", json=body)
    res.raise_for_status()
    assert res.json()["total"] == 80
    assert 1 <= len(reads) <= 2
    reads.clear()
    body.update(receiver="worker", items=[dict(pid=1, qty=0.1)] * 20)
    client.post("/api/production/out_batch", json=body).raise_for_status()
    assert len(reads) == 1
