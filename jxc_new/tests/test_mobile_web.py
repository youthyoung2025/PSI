# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""Exercise the mobile web session against the same databases as the desktop endpoints."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from conftest import TEST_PASSWORD
from contextlib import closing
from datetime import date
from threading import Barrier


def mobile(client, username="admin"):
    response = client.post("/api/login", json=dict(username=username, password=TEST_PASSWORD if username == "admin" else "admin"),
                           headers={"X-JXC-Client": "mobile-web"})
    token = response.json()["token"]
    assert token.startswith("mw.")
    return {"Authorization": "Bearer " + token}


def test_admin_workspace_returns_boolean_permissions(app):
    client, server = app
    rights = client.get("/api/mobile/workspace", headers=mobile(client)).json()["rights"]
    assert set(rights) == set(server.mobile_access.PAGES)
    for key, access in rights.items():
        assert access["read"] is True, key
        assert access["write"] is (key not in server.mobile_access.READ_ONLY), key
    assert rights["c_sum"]["statement"] is True
    assert rights["s_sum"]["statement"] is True


def test_access_refresh_and_logout(app):
    client, server = app
    assert "/static/mobile/app.js" in client.get("/m").text
    assert client.get("/api/mobile/workspace").status_code == 403
    with closing(server.db()) as c:
        c.execute("INSERT INTO users(username,password,perms) VALUES ('test','admin',?)",
                  (json.dumps({"sale": False, "menu:purchase": False, "menu:q_c_rec": False,
                               "menu:fukuan": False, "menu:c_flow": False, "stock": False}),))
        c.commit()
    client.headers.update(mobile(client, "test"))
    rights = client.get("/api/mobile/workspace").json()["rights"]
    assert "sale" not in rights and "req" not in rights
    assert "prod_out" not in rights
    assert rights["purchase"]["read"] is True
    assert rights["purchase"]["write"] is False
    assert rights["c_sum"]["statement"] is False
    assert client.get("/api/purchase").status_code == 200
    for path in ("porder/sale", "mobile/requisition-heads", "mobile/options/purchase",
                 "purchase?numfilter=XT", "production/1", "bank/bills?btype=收款单",
                 "finance/statement?kind=customer&partner=C", "users", "products?token=x"):
        assert client.get("/api/"+path).status_code == 403, path
    for path in ("purchase", "porder/purchase/tobill", "bank/bill", "quote/tosale"):
        assert client.post("/api/"+path, json={"btype": "付款单"}).status_code == 403
    with closing(server.db()) as c:
        c.execute("UPDATE users SET perms='{}' WHERE username='test'")
        c.commit()
    assert client.get("/api/porder/sale").status_code == 200
    assert client.post("/api/logout").is_success
    assert client.get("/api/mobile/workspace").status_code == 401


def test_mobile_order_approval_and_statement(app):
    client, _ = app
    client.post("/api/approval_flow/销售单", json=dict(levels=[dict(level=1, approver="admin")])).raise_for_status()
    client.headers.update(mobile(client))
    assert client.post("/api/customers", json={"name": "C"}).is_success
    assert client.get("/api/mobile/options/sale").json()["partners"] == [{"name":"C"}]
    assert client.get("/api/mobile/options/sale/products?kw=Material&wid=1").json()[0]["available"] == 10
    day = date.today().isoformat()
    order = client.post("/api/porder/sale", json=dict(partner="C", wid=1, mdate=day,
                       items=[dict(pid=1,qty=2,price=12)])).json()["num"]
    assert client.get("/api/mobile/queue").json() == [dict(key="sale_order", status="待出库", count=1)]
    num = client.post("/api/porder/sale/tobill", json=dict(num=order,mdate=day)).json()["billnum"]
    assert client.post(f"/api/sale/{num}/audit",json={"status":"已审核"}).json()["status"] == "审批中"
    assert not client.get("/api/mobile/queue").json()
    task = client.get("/api/mobile/workspace").json()["tasks"][0]
    assert task["num"] == num
    assert client.post(f"/api/approve/{num}", json=task).json()["audit"] == "已审核"
    assert not client.get("/api/mobile/workspace").json()["tasks"]
    assert client.post("/api/bank/bill",json=dict(mdate=day,account="现金账户",amount=24,
                                                partner="C",btype="收款单")).is_success
    assert client.get("/api/finance/statement?kind=customer&partner=C").json()["summary"]["total_owed"] == 0


def test_requisition_routes_removed(app):
    client, server = app
    assert not any(r.path.startswith(('/api/mobile/requisition', '/api/mobile/roles')) for r in server.app.routes)
    for path in ('requisitions','requisition-heads','roles','requisitions/OLD','requisitions/OLD/post'):
        assert client.get('/api/mobile/'+path).status_code == 404
        assert client.post('/api/mobile/'+path,json={}).status_code == 404
    client.headers.update(mobile(client))
    assert 'req' not in client.get('/api/mobile/workspace').json()['rights']
    assert client.post('/api/mobile/requisitions',json={}).status_code == 403
    assert client.get('/api/mobile/options/req').status_code == 403
    home = client.get('/')
    assert home.status_code == 200
    bundles = re.findall(r'src="(/static/dist/app\.[0-9a-f]{8}\.js(?:\?v=[\w.-]+)?)"', home.text)
    assert len(bundles) == 1
    for path in ('/', '/m', '/static/mobile/app.js', '/static/mobile/business.js', bundles[0]):
        response = home if path == '/' else client.get(path)
        assert response.status_code == 200 and response.content, path
        text = response.text
        for term in ('领料申请','移动领料角色','mobile/requisitions','mobileRolesPage','workshop-approve'):
            assert term not in text


def test_direct_issue_cross_device(app):
    client, server = app
    phone=mobile(client)
    with closing(server.db()) as c:
        c.execute("INSERT INTO staff(name,dept_id,stop) VALUES ('A',3,0),('B',3,1)")
        c.commit()
    opts=client.get('/api/mobile/options/prod_out',headers=phone).json()
    assert opts['staff']==[dict(name='A',dept_id=3)]
    data=dict(wid=1,mdate=date.today().isoformat(),dept='3',receiver='A',items=[dict(pid=1,qty=3)])
    for key in ('receiver','dept'):
        assert client.post('/api/production/out_batch',headers=phone,json={**data,key:''}).status_code==400
    num=client.post('/api/production/out_batch',headers=phone,json=data).json()['num']
    assert num.startswith('SCQ')
    assert client.get('/api/production/'+num).json()['head']['dept']=='仓库部'
    assert client.get('/api/mobile/queue',headers=phone).json()==[dict(key='prod_out',status='待审核',count=1)]
    assert not client.get('/api/mobile/workspace',headers=phone).json()['tasks']
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock WHERE pid=1').fetchone()[0]==10
    audit={'status':'已审核'}
    assert client.post(f'/api/production/{num}/audit',json=audit).is_success
    detail=client.get('/api/mobile/document/prod_out/'+num,headers=phone).json()
    assert detail['head']['audit']=='已审核' and detail['head']['receiver']=='A'
    assert not detail['head']['mobile_posted']
    warning=client.post('/api/production/out_batch',json=data)
    assert warning.status_code==409 and num in warning.json()['detail']
    data['duplicate_confirmation']=warning.headers['X-JXC-Duplicate']
    num=client.post('/api/production/out_batch',json=data).json()['num']
    assert client.post(f'/api/mobile/document/prod_in/{num}/audit',headers=phone,json=audit).status_code==404
    assert client.post(f'/api/mobile/document/prod_out/{num}/audit',headers=phone,json=audit).is_success
    assert not client.get('/api/mobile/queue',headers=phone).json()
    assert client.get('/api/production/'+num).json()['head']['audit']=='已审核'
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock WHERE pid=1').fetchone()[0]==4
        assert c.execute('SELECT COUNT(*) FROM stock_moves').fetchone()[0]==2
        assert c.execute('SELECT COUNT(*) FROM material_requisitions').fetchone()[0]==0


def test_direct_issue_menu_permissions(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO users(username,password,perms) VALUES ('viewer','admin',?)",
                  (json.dumps({'menu:prod_out':False,'menu:q_mobile_req':True}),))
        c.commit()
    data=dict(wid=1,mdate=date.today().isoformat(),dept='3',receiver='A',items=[dict(pid=1,qty=3)])
    num=client.post('/api/production/out_batch',json=data).json()['num']
    client.headers.update(mobile(client,'viewer'))
    assert client.get('/api/mobile/workspace').json()['rights']['prod_out']==dict(read=True,write=False)
    # An unconfigured operator can only view documents they created.
    assert client.get('/api/mobile/document/prod_out/'+num).status_code == 404
    assert client.post('/api/production/out_batch',json=data).status_code==403
    assert client.get('/api/mobile/options/prod_out').status_code==403
    assert client.post(f'/api/mobile/document/prod_out/{num}/audit',json={'status':'已审核'}).status_code==403
    assert client.delete(f'/api/mobile/document/prod_out/{num}').status_code==403
    assert not client.get('/api/mobile/queue').json()
    with closing(server.db()) as c:
        c.execute("UPDATE users SET perms=? WHERE username='viewer'",(json.dumps({'menu:q_prod_out':False}),))
        c.commit()
    assert client.get('/api/mobile/workspace').json()['rights']['prod_out']==dict(read=False,write=True)
    assert client.get('/api/mobile/document/prod_out/'+num).status_code==403
    assert client.post(f'/api/mobile/document/prod_out/{num}/audit',json={'status':'已审核'}).status_code==403
    assert client.delete(f'/api/mobile/document/prod_out/{num}').status_code==403
    assert client.post('/api/production/out_batch',json={**data,'receiver':'B'}).is_success


def test_quote_conversion_is_atomic(app):
    client, server = app
    client.headers.update(mobile(client))
    day = date.today().isoformat()
    def quote(n):
        return client.post("/api/quote",json=dict(wid=1,customer="C",mdate=day,
                           items=[dict(pid=1,qty=n,price=10)])).json()["num"]
    num = quote(2)
    barrier = Barrier(2)
    def convert(_):
        barrier.wait(timeout=10)
        return client.post("/api/quote/tosale", json=dict(num=num,mdate=day)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(convert,range(2))) == [200,409]
    bad = quote(9)
    assert client.post("/api/quote/tosale", json=dict(num=bad,mdate=day)).status_code == 400
    with closing(server.db()) as c:
        assert c.execute("SELECT COUNT(*) FROM sale_orders").fetchone()[0] == 1
        assert c.execute("SELECT qty FROM stock WHERE pid=1 AND wid=1").fetchone()[0] == 8
        assert c.execute("SELECT status FROM quote_orders WHERE num=?",(bad,)).fetchone()[0] == "待下单"
