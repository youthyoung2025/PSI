"""在隔离的 v30 和 v31 库上验证库存核对工具，不读取实际业务库。"""
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"


@pytest.fixture
def checker(monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    import check_stock
    return check_stock


@pytest.fixture(params=[30, 31])
def ledger(request, tmp_path, pg, monkeypatch):
    version = request.param
    path = tmp_path / "库存 #1.db"
    if pg:
        import psycopg2
        name = "test_stock_" + uuid.uuid4().hex
        with closing(psycopg2.connect(pg.get_uri())) as admin:
            admin.autocommit = True
            admin.cursor().execute("CREATE DATABASE " + name)
        monkeypatch.setenv("JXC_DB_DSN", pg.get_uri(database=name))
        conn = psycopg2.connect(pg.get_uri(database=name))
    else:
        monkeypatch.setenv("JXC_DB_DSN", "invalid-do-not-connect")
        conn = sqlite3.connect(path)

    def write(sql):
        with closing(conn.cursor()) as cur:
            for statement in sql.split(";"):
                if statement.strip():
                    cur.execute(statement)
        conn.commit()

    amount = ", cost_amount DOUBLE PRECISION" if version == 31 else ""
    try:
        write(f"""
            CREATE TABLE schema_migrations(version INTEGER);
            INSERT INTO schema_migrations VALUES ({version});
            CREATE TABLE settings(key TEXT, value TEXT);
            INSERT INTO settings VALUES ('cost_method','fifo');
            CREATE TABLE products(id INTEGER, code TEXT, name TEXT);
            INSERT INTO products VALUES (1,'A','零件'), (2,'B','商品');
            CREATE TABLE warehouses(id INTEGER, name TEXT);
            INSERT INTO warehouses VALUES (1,'仓一'), (2,'仓二');
            CREATE TABLE stock(pid INTEGER, wid INTEGER, qty DOUBLE PRECISION, cost DOUBLE PRECISION{amount});
            CREATE TABLE stock_moves(pid INTEGER, wid INTEGER, btype TEXT);
            CREATE TABLE inv_batches(id INTEGER, pid INTEGER, wid INTEGER, qty_in DOUBLE PRECISION, qty_remain DOUBLE PRECISION);
            CREATE TABLE cost_layers(id INTEGER, pid INTEGER, wid INTEGER, qty_remain DOUBLE PRECISION, unit_cost DOUBLE PRECISION{amount});
            INSERT INTO stock(pid,wid,qty,cost) VALUES (1,1,4,2),(1,2,2,0.0000000001);
            INSERT INTO stock_moves VALUES (1,2,'期初库存');
            INSERT INTO inv_batches VALUES (1,1,1,4,3.9),(2,1,1,1,0.1);
            INSERT INTO cost_layers(id,pid,wid,qty_remain,unit_cost) VALUES (1,1,1,3,0.3333333333),(2,1,1,1,2.675)
        """)
        if version == 31:
            write("UPDATE stock SET cost_amount=8.0000000001 WHERE wid=1; UPDATE cost_layers SET cost_amount=1 WHERE id=1")
        yield version, path, write, (["--pg"] if pg else ["--sqlite", str(path)])
    finally:
        conn.close()
        if pg:
            with closing(psycopg2.connect(pg.get_uri())) as admin:
                admin.autocommit = True
                admin.cursor().execute("DROP DATABASE " + name)


def cli(*args):
    return subprocess.run([sys.executable, str(TOOLS / "check_stock.py"), *args], capture_output=True, text=True, timeout=15)


def test_document_review_on_both_v27_histories(checker, ledger):
    _, path, write, args = ledger
    write("""
        CREATE TABLE misc_stock(num TEXT,btype TEXT,audit TEXT,stock_applied INTEGER);
        INSERT INTO misc_stock VALUES ('DB1','调拨','待审核',1),('QTC1','其它出库','已审核',0),('PD1','盘点','待审核',1);
        CREATE TABLE sale_orders(num TEXT);
        INSERT INTO sale_orders VALUES ('CT1'),('XS1')
    """)
    report = json.loads(cli(*args, '--json').stdout)
    assert [r['num'] for r in report['documents']] == ['CT1','DB1','PD1','QTC1']
    write("""
        CREATE TABLE inventory_reversals(billnum TEXT);
        INSERT INTO inventory_reversals VALUES ('CT1'),('PD1');
        ALTER TABLE misc_stock ADD COLUMN transfer_state TEXT;
        UPDATE misc_stock SET transfer_state='state' WHERE num='DB1'
    """)
    report = json.loads(cli(*args, '--json').stdout)
    assert [r['num'] for r in report['documents']] == ['QTC1']


def test_read_only_totals(checker, ledger, pg):
    version, path, write, args = ledger
    before = None if pg else path.read_bytes()
    with checker.snapshot(path, bool(pg)) as conn, closing(conn.cursor()) as cur:
        if pg:
            cur.execute('SHOW transaction_read_only')
            assert cur.fetchone() == ('on',)
            cur.execute('SHOW transaction_isolation')
            assert cur.fetchone() == ('repeatable read',)
        else:
            cur.execute('PRAGMA query_only')
            assert cur.fetchone() == (1,)
    response = cli(*args, "--json")
    assert response.returncode == 0, response.stdout
    report = json.loads(response.stdout)
    assert report["version"] == version
    assert report["totals"] == {
        "layer_value": "3.675" if version == 31 else "3.6749999999",
        "moving_value": "8.0000000003" if version == 31 else "8.0000000002",
        "active_value": "3.6750000002" if version == 31 else "3.6750000001",
    }
    stock, opening = report["rows"]
    assert stock["status"] == "ok" and stock["batch_qty"] == "4"
    assert opening["status"] == "review" and opening["opening"] and opening["layer_gap"] == "2"
    assert opening["batch_gap"] == "2"
    assert "[正常]" in cli(*args, "--all").stdout
    if not pg:
        assert path.read_bytes() == before
    write("UPDATE settings SET value='moving'; INSERT INTO inv_batches VALUES (3,1,2,2,2)")
    report = checker.run(path, bool(pg))
    assert report["rows"][0]["status"] == "review"  # 停用的历史层
    assert report["rows"][1]["status"] == "ok"      # 移动加权不需要成本层
    assert report["totals"]["moving_value"] == report["totals"]["active_value"]


def test_abnormal_balances(ledger):
    version, _, write, args = ledger
    write("""
        UPDATE inv_batches SET qty_remain=5 WHERE id=1;
        INSERT INTO stock(pid,wid,qty,cost) VALUES (2,1,-1,4);
        INSERT INTO inv_batches VALUES (3,2,2,1,1),(4,2,1,1,-0.1);
        INSERT INTO cost_layers(id,pid,wid,qty_remain,unit_cost) VALUES (3,1,1,1,3),(4,1,2,-1,5),(5,1,2,0,5)
    """)
    if version == 31:
        write("UPDATE cost_layers SET cost_amount=2 WHERE id=5")
    response = cli(*args, "--json")
    assert response.returncode == 1
    report = json.loads(response.stdout)
    assert report["errors"] == 4
    errors = " ".join(issue for row in report["rows"] for issue in row["errors"])
    for symptom in ("库存数量为负数", "余量超过入库量", "批次余额超过库存", "FIFO 成本层余额超过库存",
                    "未找到对应的库存行", "批次 #4 余量为负数", "成本层 #4 余量为负数"):
        assert symptom in errors
    assert ("已耗尽但仍有金额" in errors) == (version == 31)


def test_missing_file_and_bad_dsn(tmp_path, monkeypatch):
    path = tmp_path / "missing.db"
    monkeypatch.setenv("JXC_DB_DSN", "bad-connection-secret")
    for args in (["--sqlite", str(path)], ["--pg"]):
        result = cli(*args, "--json")
        assert result.returncode == 2 and "error" in json.loads(result.stdout)
        assert "bad-connection-secret" not in result.stderr + result.stdout
    assert not path.exists()


def test_installed_schema(checker, app, pg, monkeypatch):
    import dbcompat
    if pg:
        monkeypatch.setenv("JXC_DB_DSN", dbcompat.DSN)
    report = checker.run(dbcompat.SQLITE_PATH, bool(pg))
    assert report["errors"] == 0
    assert report["rows"][0]["batch_gap"] == Decimal(10)


def test_duplicate_production_lines_require_matching_move_count(checker, app, pg, monkeypatch):
    import dbcompat
    from test_flows import issue, line, audit
    client, server = app
    if pg:
        monkeypatch.setenv("JXC_DB_DSN", dbcompat.DSN)
    num = issue(client, line(2), line(2))
    audit(client, num)
    assert not checker.run(dbcompat.SQLITE_PATH, bool(pg))['documents']
    with closing(server.db()) as c:
        c.execute("DELETE FROM stock_moves WHERE id=(SELECT MIN(id) FROM stock_moves WHERE billnum=?)", (num,))
        c.commit()
    documents = checker.run(dbcompat.SQLITE_PATH, bool(pg))['documents']
    assert any(d['num'] == num and '流水' in d['reason'] for d in documents)
