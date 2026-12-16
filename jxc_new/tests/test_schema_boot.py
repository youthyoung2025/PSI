"""Run on the isolated SQLite and temporary PostgreSQL fixtures."""
from contextlib import closing

import pytest


def test_fresh_install_and_partial_v26_upgrade(app):
    client, server = app
    assert client.get('/api/products?kw=A').status_code == 200
    assert client.get('/api/warehouses').status_code == 200
    with closing(server.db()) as c:
        c.execute("UPDATE products SET sortcode='42' WHERE id=1")
        c.execute("UPDATE warehouses SET code='A1' WHERE id=1")
        c.execute("DELETE FROM schema_migrations WHERE version=27")
        c.execute("ALTER TABLE warehouses DROP COLUMN phone")
        c.execute("ALTER TABLE products DROP COLUMN discont_yn")
        c.commit()
    assert client.get('/api/health').status_code == 503
    assert 27 in server.migrations.apply_all()
    assert server.migrations.apply_all() == []
    assert client.get('/api/health').status_code == 200
    with closing(server.db()) as c:
        product = c.execute('SELECT sortcode,discont_yn FROM products WHERE id=1').fetchone()
        warehouse = c.execute('SELECT code,phone FROM warehouses WHERE id=1').fetchone()
        assert (product[0], product[1]) == ('42', 0)
        assert (warehouse[0], warehouse[1]) == ('A1', '')


def test_failed_migration_is_rolled_back(app, monkeypatch):
    _, server = app
    migrations = server.migrations
    bad = (99999, 'broken migration', ['CREATE TABLE boot_probe(id INTEGER)', 'ALTER TABLE no_such_table ADD COLUMN y TEXT'])
    monkeypatch.setattr(migrations, 'MIGRATIONS', [*migrations.MIGRATIONS, bad])
    with pytest.raises(Exception, match='no_such_table'):
        migrations.apply_all()
    with closing(server.db()) as c:
        assert 99999 not in migrations.applied_versions(c)
        assert not c.execute('PRAGMA table_info(boot_probe)').fetchall()
