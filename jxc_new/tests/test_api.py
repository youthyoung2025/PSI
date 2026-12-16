# -*- coding: utf-8 -*-
"""API 冒烟集成测试 (只读, 可安全重复运行)
运行: pytest -q
环境: 默认用 SQLite(jxc_new.db); 设置 JXC_DB_DSN 可对 PostgreSQL 测试
"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
import server

client = TestClient(server.app)
_token = None

def _login():
    global _token
    if _token:
        return _token
    r = client.post('/api/login', json={'username': 'admin', 'password': 'admin'})
    assert r.status_code == 200, r.text
    _token = r.json()['token']
    return _token

def auth():
    return {'Authorization': 'Bearer ' + _login()}

def test_health():
    r = client.get('/api/health')
    assert r.status_code == 200
    d = r.json()
    assert d['status'] in ('ok', 'degraded') and 'engine' in d

def test_metrics_format():
    r = client.get('/api/metrics')
    assert r.status_code == 200
    assert 'jxc_requests_total' in r.text

def test_login_and_me_endpoints():
    t = _login()
    assert len(t) >= 16
    for p in ['/api/engine', '/api/products', '/api/customers', '/api/suppliers', '/api/warehouses', '/api/categories']:
        r = client.get(p, headers=auth())
        assert r.status_code == 200, f'{p} -> {r.status_code} {r.text[:200]}'

def test_auth_required():
    r = client.get('/api/products')
    assert r.status_code in (401, 403)

def test_reports_and_finance():
    for p in ['/api/report2/purchase_in', '/api/report2/shoufacun', '/api/finance/summary2?kind=supplier',
              '/api/finance/bills?kind=supplier', '/api/bom_query', '/api/miscq?bname=%E8%B0%83%E6%8B%A8']:
        r = client.get(p, headers=auth())
        assert r.status_code == 200, f'{p} -> {r.status_code} {r.text[:200]}'

def test_b_phase_endpoints():
    for p in ['/api/cost_method', '/api/cost/valuation', '/api/credit_mode', '/api/customers_credit',
              '/api/approvals/pending', '/api/periods', '/api/serials', '/api/price_tiers', '/api/batches']:
        r = client.get(p, headers=auth())
        assert r.status_code == 200, f'{p} -> {r.status_code} {r.text[:200]}'

def test_logout_invalidates_token():
    r = client.post('/api/login', json={'username': 'admin', 'password': 'admin'})
    tok = r.json()['token']
    h = {'Authorization': 'Bearer ' + tok}
    assert client.get('/api/products', headers=h).status_code == 200
    assert client.post('/api/logout', headers=h).status_code == 200
    assert client.get('/api/products', headers=h).status_code in (401, 403)
