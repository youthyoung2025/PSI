"""Password migration, authorization and session regression checks."""
from contextlib import closing

import pytest
from conftest import TEST_PASSWORD


def login(client, username, password):
    return client.post('/api/login', json=dict(username=username, password=password))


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


def test_background_token_lifetime(app, monkeypatch):
    _, server = app
    import sys
    import tasks
    monkeypatch.setitem(sys.modules, 'server', server)
    with tasks._sys_token() as token:
        assert server.auth(token)['is_admin']
    assert server._token_get(token) is None
