"""Password migration, authorization and session regression checks."""
from contextlib import closing

import pytest
from conftest import TEST_PASSWORD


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
