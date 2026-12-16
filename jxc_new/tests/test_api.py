# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""Run API smoke tests on isolated per-test databases only."""
from conftest import TEST_PASSWORD


def _login(client):
    r = client.post('/api/login', json={'username': 'admin', 'password': TEST_PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()['token']


def test_health(app):
    client, _ = app
    r = client.get('/api/health')
    assert r.status_code == 200
    d = r.json()
    assert d['status'] in ('ok', 'degraded') and 'engine' in d

def test_metrics_format(app):
    client, _ = app
    r = client.get('/api/metrics')
    assert r.status_code == 200
    assert 'jxc_requests_total' in r.text

def test_login_and_me_endpoints(app):
    client, _ = app
    t = _login(client)
    assert len(t) >= 16
    for p in ['/api/engine', '/api/products', '/api/customers', '/api/suppliers', '/api/warehouses', '/api/categories']:
        r = client.get(p, headers={'Authorization': 'Bearer ' + t})
        assert r.status_code == 200, f'{p} -> {r.status_code} {r.text[:200]}'

def test_auth_required(app):
    client, _ = app
    client.headers.pop('Authorization', None)
    r = client.get('/api/products')
    assert r.status_code in (401, 403)

def test_reports_and_finance(app):
    client, _ = app
    t = _login(client)
    for p in ['/api/report2/purchase_in', '/api/report2/shoufacun', '/api/finance/summary2?kind=supplier',
              '/api/finance/bills?kind=supplier', '/api/bom_query', '/api/miscq?bname=%E8%B0%83%E6%8B%A8']:
        r = client.get(p, headers={'Authorization': 'Bearer ' + t})
        assert r.status_code == 200, f'{p} -> {r.status_code} {r.text[:200]}'

def test_b_phase_endpoints(app):
    client, _ = app
    t = _login(client)
    for p in ['/api/cost_method', '/api/cost/valuation', '/api/credit_mode', '/api/customers_credit',
              '/api/approvals/pending', '/api/periods', '/api/serials', '/api/price_tiers', '/api/batches']:
        r = client.get(p, headers={'Authorization': 'Bearer ' + t})
        assert r.status_code == 200, f'{p} -> {r.status_code} {r.text[:200]}'

def test_logout_invalidates_token(app):
    client, _ = app
    r = client.post('/api/login', json={'username': 'admin', 'password': TEST_PASSWORD})
    tok = r.json()['token']
    h = {'Authorization': 'Bearer ' + tok}
    assert client.get('/api/products', headers=h).status_code == 200
    assert client.post('/api/logout', headers=h).status_code == 200
    assert client.get('/api/products', headers=h).status_code in (401, 403)
