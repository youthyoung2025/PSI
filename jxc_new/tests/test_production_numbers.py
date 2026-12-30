# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""Production numbering regressions. Always use a fresh, isolated database."""
from concurrent.futures import ThreadPoolExecutor
from conftest import TEST_PASSWORD, production_headers, production_review
from contextlib import closing
from datetime import date
from threading import Barrier

def post(client, path, **body):
    response = client.post("/api/" + path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def phone_auth(client):
    token = client.post('/api/login', headers={'X-JXC-Client':'mobile-web'},
                        json={'username':'admin','password':TEST_PASSWORD}).json()['token']
    return {'Authorization':'Bearer '+token}


def mobile(client, headers=None, receiver='A'):
    response = client.post('/api/production/out_batch',headers=headers or phone_auth(client),
                           json=dict(dept='3',receiver=receiver,wid=1,mdate=date.today().isoformat(),
                                     items=[{"pid": 1, "qty": 2}]))
    response.raise_for_status()
    return response.json()['num']


def issue(client, receiver='PC'):
    return post(client, "production/out_batch", dept="仓库部", receiver=receiver, wid=1,
                mdate=date.today().isoformat(), items=[{"pid": 1, "qty": 3}])["num"]


def assert_balanced(server, expected, moves):
    with closing(server.db()) as c:
        assert c.execute("SELECT qty FROM stock WHERE pid=1 AND wid=1").fetchone()[0] == expected
        rows = c.execute("SELECT billnum,qty,direction FROM stock_moves WHERE pid=1 AND wid=1")
        assert sorted((r[0], r[1], r[2]) for r in rows) == sorted((n, q, -1) for n, q in moves)


def test_mobile_then_pc_audit_and_reverse(app):
    client, server = app
    num = mobile(client)
    pc = issue(client)
    assert pc != num
    production_review(client, num).raise_for_status()
    production_review(client, pc).raise_for_status()
    assert_balanced(server, 5, [(num, 2), (pc, 3)])
    production_review(client, pc, "待审核").raise_for_status()
    assert_balanced(server, 8, [(num, 2)])


def test_delete_and_multiline_receipt(app):
    client, _ = app
    body = dict(wid=1, mdate=date.today().isoformat(), items=[{"pid": 2, "qty": 1}])
    first = post(client, "production/in_batch", **body)["num"]
    second = post(client, "production/in_batch", **body)["num"]
    url = f"/api/production/{first}"
    assert client.delete(url, headers=production_headers(client, url)).is_success
    third = post(client, "production/in_batch", **body)["num"]
    assert len({first, second, third}) == 3
    url = f"/api/production/{third}"
    assert client.delete(url, headers=production_headers(client, url)).is_success
    body["items"].append({"pid": 1, "qty": 4})
    fourth = post(client, "production/in_batch", **body)["num"]
    assert fourth not in (first, second, third)
    assert len(client.get(f"/api/production/{fourth}").json()["items"]) == 2
    single = post(client, "production/in", wid=1, mdate=body["mdate"], pid=2, qty=1)["num"]
    assert single.endswith("005")


def test_upgrade_with_pending_and_four_digit_numbers(app):
    client, server = app
    series = "SCQ" + date.today().strftime("%Y%m%d")
    with closing(server.db()) as c:
        c.execute("INSERT INTO productions(num) VALUES (?)", (series + "999",))
        c.execute("INSERT INTO material_requisitions(num) VALUES (?)", (series + "1000",))
        c.commit()
    assert issue(client) == series + "1001"
    assert mobile(client) == series + "1002"


def test_concurrent_mobile_and_pc(app):
    client, _ = app
    phone = phone_auth(client)
    start = Barrier(8)

    def submit(i):
        start.wait(timeout=15)
        return mobile(client, phone, f'A{i}') if i % 2 else issue(client, f'PC{i}')

    with ThreadPoolExecutor(max_workers=8) as pool:
        numbers = list(pool.map(submit, range(8)))
    assert len(set(numbers)) == 8
    assert all(n.startswith("SCQ") for n in numbers)


def test_audit_rollback_then_concurrent_retry(app):
    client, server = app
    num = mobile(client)
    url = f"/api/mobile/document/prod_out/{num}/audit"
    phone = production_headers(client, url, phone_auth(client))
    audit = {'status':'已审核'}
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET qty=1 WHERE pid=1")
        c.commit()
        assert client.post(url, json=audit, headers=phone).status_code == 400
        assert client.get(f"/api/production/{num}").json()["head"]["audit"] == "待审核"
        c.execute("UPDATE stock SET qty=10 WHERE pid=1")
        c.commit()
    start = Barrier(2)

    def submit(_):
        start.wait(timeout=15)
        return client.post(url, json=audit, headers=phone).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(submit, range(2)))
    assert codes == [200, 200]
    assert_balanced(server, 8, [(num, 2)])
    with closing(server.db()) as c:
        assert c.execute("SELECT COUNT(*) FROM productions WHERE num=?", (num,)).fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM production_audit_logs WHERE num=?", (num,)).fetchone()[0] == 1


def test_material_plan_and_single_issue(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO boms(pid,mid,qty) VALUES (2,1,1)")
        c.commit()
    today = date.today().isoformat()
    one = post(client, "production/out", wid=1, mdate=today, pid=1, qty=1)["num"]
    plan = post(client, "matplan", wid=1, mdate=today, pid=2, qty=1)["num"]
    duplicate = client.post('/api/matplan/toling', json=dict(num=plan, mdate=today))
    assert duplicate.status_code == 409 and one in duplicate.json()['detail']
    two = post(client, "matplan/toling", num=plan, mdate=today,
               duplicate_confirmation=duplicate.headers['X-JXC-Duplicate'])["num"]
    assert one.endswith("001") and two.endswith("002")
