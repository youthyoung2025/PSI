# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""Production tests use a new database per test, with process locking disabled."""
import importlib.util
import os
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


TEST_PASSWORD = "Admin-test-Only-2026"


def adjustment_headers(client, body, headers=None):
    params = {key: body[key] for key in ("pid", "wid")}
    response = client.get("/api/stock/adjust", params=params, headers=headers)
    response.raise_for_status()
    return {**(headers or {}), "X-JXC-Expected": response.json()["expected"]}


def count_body(client, body, headers=None):
    response = client.get("/api/check/options", params={"wid": body["wid"]}, headers=headers)
    response.raise_for_status()
    stamps = {r["id"]: r["count_version"] for r in response.json()}
    return dict(body, items=[dict(it, count_version=stamps[it["pid"]]) for it in body["items"]])


def production_headers(client, url, headers=None):
    """Read as the acting operator; keep this result for stale and concurrent requests."""
    response = client.get(url.removesuffix('/audit'), headers=headers)
    response.raise_for_status()
    return {**(headers or {}), 'X-JXC-Expected': response.json()['head']['expected']}


def production_review(client, num, status='已审核', headers=None):
    url = '/api/production/' + num
    return client.post(url + '/audit', headers=production_headers(client, url, headers), json={'status': status})


def misc_headers(client, url, headers=None):
    """Confirm a stock document using the version seen by the acting user."""
    response = client.get(url.removesuffix('/audit'), headers=headers)
    response.raise_for_status()
    head = response.json()['head']
    if head['btype'] not in ('其它入库', '其它出库', '调拨', '盘点', '生产退料', '报溢', '报损') or head['period_closed']:
        return headers or {}
    return {**(headers or {}), 'X-JXC-Expected': head['expected']}


@pytest.fixture(scope="session")
def pg(tmp_path_factory):
    if os.environ.get("JXC_TEST_TEMP_PG") != "1":
        yield None
        return
    from pgserver import get_server
    with get_server(tmp_path_factory.mktemp("pg")) as instance:
        yield instance


@pytest.fixture
def app(tmp_path, monkeypatch, pg):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.setenv("JXC_ADMIN_PASSWORD", TEST_PASSWORD)
    monkeypatch.setenv("JXC_DB_LOCK", "0")
    monkeypatch.setenv("JXC_DB_DSN", "")
    monkeypatch.setenv("REDIS_URL", "")
    import dbcompat
    import redisx
    monkeypatch.setattr(redisx, "_r", None)
    monkeypatch.setattr(dbcompat, "_PG", pg is not None)
    monkeypatch.setattr(dbcompat, "SQLITE_PATH", str(tmp_path / "test.db"))
    if pg:
        import psycopg2
        import uuid
        name = "jxc_test_" + uuid.uuid4().hex
        with closing(psycopg2.connect(pg.get_uri())) as admin:
            admin.autocommit = True
            admin.cursor().execute("CREATE DATABASE " + name)
        monkeypatch.setattr(dbcompat, "psycopg2", psycopg2, raising=False)
        monkeypatch.setattr(dbcompat, "_POOL", None)
        monkeypatch.setattr(dbcompat, "DSN", pg.get_uri(database=name))
    spec = importlib.util.spec_from_file_location("production_test_app", root / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('A','Material'),('B','Product')")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,1,10)")
        c.commit()
    with TestClient(server.app) as client:
        token = client.post("/api/login", json={"username": "admin", "password": TEST_PASSWORD}).json()["token"]
        client.headers.update({"Authorization": "Bearer " + token})
        yield client, server
    # Release only this fixture's disposable database before the next case.
    if pg:
        with closing(psycopg2.connect(pg.get_uri())) as admin:
            admin.autocommit = True
            admin.cursor().execute("DROP DATABASE " + name + " WITH (FORCE)")
