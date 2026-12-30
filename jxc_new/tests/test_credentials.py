"""Password migration, authorization and session regression checks."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Barrier

import pytest
from conftest import TEST_PASSWORD
from test_production_permissions import account
from test_reset_integrity import reset_form
from test_stock_access import _before_write
from test_workflows import scalar, trade


def login(client, username, password):
    return client.post('/api/login', json=dict(username=username, password=password))


def test_password_length_limits(monkeypatch):
    import credential_store as credentials
    assert not credentials.valid_new(' 12345 ')
    assert credentials.valid_new('a' * 256)
    assert not credentials.valid_new('a' * 257)
    monkeypatch.setenv('JXC_ADMIN_PASSWORD', '12345')
    with pytest.raises(RuntimeError, match='6 至 256'):
        credentials.initial_password()
    monkeypatch.setenv('JXC_ADMIN_PASSWORD', 'abc123')
    assert credentials.initial_password() == 'abc123'


def test_six_character_operator_password(app):
    client, _ = app
    body = dict(username='sixchar')
    short = dict(body, password='12345')
    rejected = client.post('/api/users', json=short)
    assert rejected.status_code == 400 and '6 至 256' in rejected.json()['detail']
    client.post('/api/users', json=dict(body, password='726405')).raise_for_status()
    uid = next(u['id'] for u in client.get('/api/users').json() if u['username'] == body['username'])
    path = f'/api/users/{uid}'
    assert client.put(path, json=short).status_code == 400
    token = client.post('/api/login', json=dict(body, password='726405'),
                        headers={'X-JXC-Client': 'mobile-web'}).json()['token']
    headers = {'Authorization': 'Bearer ' + token}
    client.post('/api/changepassword', headers=headers, json=dict(old='726405', new='abc123')).raise_for_status()
    assert client.get('/api/mobile/workspace', headers=headers).status_code == 401
    assert login(client, 'sixchar', 'abc123').is_success
    client.put(path, json=dict(body, password='换个新密码了')).raise_for_status()
    assert login(client, 'sixchar', '换个新密码了').is_success


def test_bootstrap_password_and_migration(app, monkeypatch):
    client, server = app
    with closing(server.db()) as c:
        row = c.execute("SELECT password FROM users WHERE username='admin'").fetchone()
        assert row[0].startswith('$argon2id$')
        c.execute("INSERT INTO users(username,password) VALUES ('legacy',?)", ('old-custom-password',))
        c.execute("UPDATE users SET password='admin' WHERE username='admin'")
        c.commit()
    monkeypatch.delenv('JXC_ADMIN_PASSWORD')
    with pytest.raises(RuntimeError, match='JXC_ADMIN_PASSWORD'):
        server.init_db()
    monkeypatch.setenv('JXC_ADMIN_PASSWORD', 'Replacement-secret-42')
    server.init_db()
    monkeypatch.setenv('JXC_ADMIN_PASSWORD', 'Should-not-reset-42')
    server.init_db()
    assert login(client, 'admin', 'Replacement-secret-42').is_success
    assert not login(client, 'admin', 'admin').is_success
    assert login(client, 'legacy', 'old-custom-password').is_success
    with closing(server.db()) as c:
        assert all(r[0].startswith('$argon2id$') for r in c.execute('SELECT password FROM users'))


def test_mobile_change_clears_every_session(app):
    client, server = app
    response = client.post('/api/login', json=dict(username='admin', password=TEST_PASSWORD),
                           headers={'X-JXC-Client': 'mobile-web'})
    token = response.json()['token']
    h = {'Authorization': 'Bearer ' + token}
    with closing(server.db()) as c:
        assert not c.execute('SELECT 1 FROM auth_tokens WHERE token=?', (token,)).fetchone()
    assert client.post('/api/changepassword', headers=h, json=dict(old=TEST_PASSWORD, new='short')).status_code == 400
    assert client.post('/api/changepassword', headers=h, json=dict(old=TEST_PASSWORD, new='A new password 42')).is_success
    assert client.get('/api/users').status_code == 401
    assert client.get('/api/mobile/workspace', headers=h).status_code == 401
    assert not login(client, 'admin', TEST_PASSWORD).is_success
    assert login(client, 'admin', 'A new password 42').is_success


def test_operator_management(app):
    client, server = app
    body = dict(username='worker')
    assert client.post('/api/users', json=body).status_code == 400
    assert client.post('/api/users', json=dict(body, password='temporary pass 42')).is_success
    operator = next(r for r in client.get('/api/users').json() if r['username'] == 'worker')
    assert 'password' not in operator
    worker = login(client, 'worker', 'temporary pass 42').json()['token']
    h = {'Authorization': 'Bearer ' + worker}
    assert client.post('/api/users', json=dict(body, password='different pass 42'), headers=h).status_code == 403
    path = '/api/users/' + str(operator['id'])
    assert client.put(path, json=dict(body, realname='Worker')).is_success
    assert client.get('/api/customers', headers=h).is_success
    assert client.put(path, json=dict(body, password='replacement pass 42')).is_success
    assert client.get('/api/customers', headers=h).status_code == 401
    assert login(client, 'worker', 'replacement pass 42').is_success
    assert client.delete(path).is_success


def test_background_tasks_never_create_admin_tokens(app, monkeypatch):
    _, server = app
    import sys
    import tasks
    monkeypatch.setitem(sys.modules, 'server', server)
    monkeypatch.setattr(server, '_token_put', lambda *a, **kw: pytest.fail('unexpected login'))
    with pytest.raises(ValueError):
        tasks._collect('report2:shoufacun', {})
    with pytest.raises(ValueError):
        tasks.month_close_job('2025-03', 'admin')
    user = server._web_account('admin')
    kind = 'report2:shoufacun'
    tasks._collect(kind, dict(requested_by='admin', user_id=user['id'], scope=server._export_scope(user, kind),
                             epoch=user['job_epoch']))
    assert server._ctx_user.get() is None


def admin_state(server):
    with closing(server.db()) as c:
        rows = {name: [dict(r) for r in c.execute(f"SELECT * FROM {name} ORDER BY 1,2")]
                for name in ("customers", "customer_auth", "stock", "user_prefs", "settings")}
        rows["users"] = [dict(r) for r in c.execute(
            "SELECT id,username,realname,is_admin,perms,stop FROM users WHERE username<>'admin' ORDER BY id")]
        rows["settings"] = [r for r in rows["settings"] if r["key"] != server._backup_tasks.JOB_EPOCH_KEY]
    return rows


@pytest.mark.parametrize("change,code", [("logout", 401), ("restore", 409), ("demote", 403)])
@pytest.mark.parametrize("action", ["create", "update", "delete", "perms", "contacts", "backup", "reset"])
def test_admin_write_requires_current_role_and_session(trade, monkeypatch, change, code, action):
    client, server = trade
    uid = scalar(server, "SELECT id FROM users WHERE username='A'")
    path = f"/api/users/{uid}"
    method, url, data = {
        "create": ("POST", "/api/users", dict(username="operator", password="test-operator")),
        "update": ("PUT", path, dict(username="A", realname="renamed", stop=1)),
        "delete": ("DELETE", path, None),
        "perms": ("PUT", path + "/perms", dict(perms={"menu:sale": False})),
        "contacts": ("POST", "/api/custauth", dict(username="A", customers=["C"])),
        "backup": ("POST", "/api/backup/config", dict(hour=7, keep_days=30, max_files=12)),
        "reset": ("POST", "/api/init_data", reset_form()),
    }[action]
    if change == "demote":
        client.post("/api/users", json=dict(username="other", password="admin-test", is_admin=1)).raise_for_status()
    before = admin_state(server)

    def invalidate(c):
        if change == "demote":
            c.execute("UPDATE users SET is_admin=0 WHERE username='admin'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            c.execute("DELETE FROM auth_tokens WHERE username='admin'")

    _before_write(server, monkeypatch, invalidate)
    result = client.request(method, url, json=data)
    assert result.status_code == code, (action, result.status_code, admin_state(server) != before)
    assert admin_state(server) == before
    assert scalar(server, "SELECT qty FROM stock WHERE pid=1 AND wid=1") == 10


@pytest.mark.parametrize("route,body", [
    ("company", dict(name="Factory")), ("sysconfig", dict(kv={"sys_bill_rows": "15"})),
    ("userprefs", dict(kv={"ui_theme": "green"})), ("credit_mode", dict(mode="block")),
    ("customer_credit/1", dict(credit_limit=35)), ("changepassword", dict(old=TEST_PASSWORD, new="test-new-password")),
])
def test_settings_after_logout_are_not_applied(trade, monkeypatch, route, body):
    client, server = trade
    before = admin_state(server)
    _before_write(server, monkeypatch, lambda c: c.execute("DELETE FROM auth_tokens WHERE username='admin'"))
    result = client.post("/api/" + route, json=body)
    assert result.status_code == 401, (route, result.status_code)
    assert admin_state(server) == before
    assert login(client, "admin", TEST_PASSWORD).is_success


@pytest.mark.parametrize("route,body,menu", [
    ("company", dict(name="Factory"), "menu:company"),
    ("company", dict(name="Factory"), "products"),
    ("credit_mode", dict(mode="block"), "menu:bizcenter"),
    ("customer_credit/1", dict(credit_limit=35), "customers"),
])
def test_settings_recheck_current_menu(trade, monkeypatch, route, body, menu):
    client, server = trade
    uid, web, _ = account(client, server, "staff")
    before = admin_state(server)
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE users SET perms=? WHERE id=?", (json.dumps({menu: False}), uid)))
    url = "/api/" + route
    assert client.post(url, json=body, headers=web).status_code == 403
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    assert admin_state(server) == before
    client.post(url, json=body, headers=web).raise_for_status()
    assert admin_state(server) != before


def test_two_admins_cannot_demote_each_other_or_remove_the_survivor(app):
    client, server = app
    client.post("/api/users", json=dict(username="other", password="admin-test", is_admin=1)).raise_for_status()
    users = {r["username"]: r["id"] for r in client.get("/api/users").json()}
    logins = {"admin": client.headers["Authorization"],
              "other": "Bearer " + login(client, "other", "admin-test").json()["token"]}
    start = Barrier(2)

    def demote(actor):
        target = "other" if actor == "admin" else "admin"
        start.wait(timeout=20)
        return client.put(f"/api/users/{users[target]}", json=dict(username=target, is_admin=0),
                          headers={"Authorization": logins[actor]}).status_code

    with ThreadPoolExecutor(2) as pool:
        results = dict(zip(logins, pool.map(demote, logins), strict=True))
    assert sorted(results.values()) in ([200, 401], [200, 403])
    survivor, = [name for name, code in results.items() if code == 200]
    assert scalar(server, "SELECT count(*) FROM users WHERE is_admin=1 AND stop=0") == 1
    headers = {"Authorization": logins[survivor]}
    path = f"/api/users/{users[survivor]}"
    assert client.delete(path, headers=headers).status_code == 400
    assert client.put(path, headers=headers, json=dict(username=survivor, stop=1)).status_code == 400
    client.get("/api/users", headers=headers).raise_for_status()
