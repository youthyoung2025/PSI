"""Exercise the read-only checker against disposable databases only."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys

from test_workflows import DAY, line, post, scalar, trade


def cli(*args):
    script = Path(__file__).resolve().parents[2] / "tools" / "check_partners.py"
    return subprocess.run([sys.executable, "-B", "-X", "utf8", str(script), "--json", *args],
                          capture_output=True, encoding="utf-8", timeout=20)


def test_checker_reports_without_rewriting_history(trade, monkeypatch, pg):
    client, server = trade
    if pg:
        monkeypatch.setenv("JXC_DB_DSN", server.dbcompat.DSN)
    args = ["--pg"] if pg else ["--sqlite", server.dbcompat.SQLITE_PATH]
    for kind, name in (("sale_return", "C"), ("purchase_return", "S")):
        post(client, kind, partner=name, mdate=DAY, wid=1, items=[line(1)])
    clean = cli(*args)
    assert clean.returncode == 0 and json.loads(clean.stdout)["review"] == []
    with closing(server.db()) as c:
        c.execute("UPDATE customers SET stop=1,credit=20 WHERE name='C'")
        c.execute("UPDATE suppliers SET name='other' WHERE name='S'")
        c.execute("INSERT INTO customer_auth(username,customer) VALUES('private-user','private-customer')")
        c.commit()
    result = cli(*args)
    assert result.returncode == 1
    findings = {r["issue"]: r for r in json.loads(result.stdout)["review"]}
    assert len(findings) == 5
    assert findings["采购及退货缺少供应商资料"]["sample"].startswith("CT")
    assert findings["客户旧授信值与生效额度不同"]["count"] == 1
    assert "private-" not in result.stdout + result.stderr
    assert scalar(server, "SELECT money FROM customers") == -10
    assert scalar(server, "SELECT name FROM suppliers") == "other"
    assert scalar(server, "SELECT COUNT(*) FROM customer_auth") == 1


def test_checker_refuses_missing_files_and_does_not_log_bad_dsn(tmp_path, monkeypatch):
    path = tmp_path / "no-ledger.db"
    monkeypatch.setenv("JXC_DB_DSN", "never-disclose")
    for args in (["--sqlite", str(path)], ["--pg"]):
        result = cli(*args)
        assert result.returncode == 2 and "error" in json.loads(result.stdout)
        assert "never-disclose" not in result.stdout + result.stderr
    assert not path.exists()
