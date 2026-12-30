"""Compatibility with the existing 2.9.0 mobile and production worklists."""
from contextlib import closing
from conftest import production_headers
from test_mobile_web import mobile


def document():
    return dict(wid=1, mdate="2024-11-30", dept="3", receiver="Tester",
                items=[dict(pid=1, qty=2)], request_id="one-request")


def test_retry_same_request_from_phone(app):
    client, server = app
    h = mobile(client)
    for _ in range(2):
        client.post("/api/production/out_batch", headers=h, json=document()).raise_for_status()
    with closing(server.db()) as c:
        assert c.execute("SELECT COUNT(DISTINCT num) FROM productions").fetchone()[0] == 1


def test_owner_and_approval_policy(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO users(username,password,realname,perms) VALUES ('operator','admin','OP','{}')")
        c.commit()
    num = client.post("/api/production/out_batch", json=document()).json()["num"]
    h = mobile(client, "operator")
    url = f"/api/mobile/document/prod_out/{num}"
    read = client.get(url, headers=h)
    approve = client.post(url + "/audit", headers=h, json={"status": "已审核"})
    with closing(server.db()) as c:
        balance = c.execute("SELECT qty FROM stock WHERE pid=1 AND wid=1").fetchone()[0]
    assert (read.status_code, approve.status_code, balance) == (404, 403, 10)


def test_phone_delete_pending(app):
    client, server = app
    h = mobile(client)
    num = client.post("/api/production/out_batch", headers=h, json=document()).json()["num"]
    url = "/api/mobile/document/prod_out/" + num
    r = client.delete(url, headers=production_headers(client, url, h))
    assert r.status_code == 200


def test_phone_queue_and_exact_search(app):
    client, server = app
    h = mobile(client)
    num = client.post("/api/production/out_batch", headers=h, json=document()).json()["num"]
    params = dict(ptype="生产领料", d1="2024-12-01", d2="2024-12-31", num=num)
    exact = client.get("/api/productions", params=params, headers=h).json()
    queue = client.get("/api/mobile/queue?include_created=1", headers=h).json()
    created = sum(r["count"] for r in queue if r.get("mine") and r["key"] == "prod_out")
    assert (len(exact), created) == (1, 1)
