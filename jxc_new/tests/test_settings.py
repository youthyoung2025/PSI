"""Shared configuration must not override privileged or operator-specific settings."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Barrier

import pytest
from fastapi import HTTPException

from test_production_permissions import account
from test_stock_access import _before_write


def save(client, headers=None, **values):
    return client.post("/api/sysconfig", headers=headers, json=dict(kv=values))


@pytest.mark.parametrize("denied", ["stock", "menu:stock", "menu:bizcenter", "customers"])
def test_business_settings_and_stock_detail_follow_current_menus(app, denied):
    client, server = app
    uid, web, _ = account(client, server, "operator", {denied: False})
    cost = 200 if denied == "customers" else 403
    credit = 403 if denied in ("menu:bizcenter", "customers") else 200
    for url in ("cost_method", "cost/valuation", "cost/valuation?review=1", "cost/layers",
                "batches", "batches?only_remain=1", "batch_moves/unknown"):
        assert client.get("/api/" + url, headers=web).status_code == cost, url
    for url in ("credit_mode", "credit_mode?review=1", "customers_credit"):
        assert client.get("/api/" + url, headers=web).status_code == credit
    assert save(client, web, cost_method="moving").status_code == cost
    assert save(client, web, credit_mode="warn").status_code == credit
    assert client.post("/api/cost_method", headers=web, json=dict(method="fifo")).status_code == cost
    assert client.post("/api/credit_mode", headers=web, json=dict(mode="block")).status_code == credit
    assert client.get("/api/cost_method").json() == {"method": "fifo" if cost == 200 else "moving"}
    assert client.get("/api/credit_mode").json() == {"mode": "block" if credit == 200 else "warn"}
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    client.get("/api/cost/valuation?review=1", headers=web).raise_for_status()
    client.get("/api/credit_mode?review=1", headers=web).raise_for_status()


@pytest.mark.parametrize("change,code", [
    ("logout", 401), ("restore", 409), ("stock", 403), ("menu:stock", 403), ("menu:bizcenter", 403),
])
def test_cost_change_rechecks_operator_before_writing(app, monkeypatch, change, code):
    client, server = app
    uid, web, _ = account(client, server, "operator")
    reviewed = client.get("/api/cost/valuation?review=1", headers=web).json()

    def invalidate(c):
        if change == "logout":
            c.execute("DELETE FROM auth_tokens WHERE username='operator'")
        elif change == "restore":
            c.execute("UPDATE settings SET value='another' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            c.execute("UPDATE users SET perms=? WHERE id=?", (json.dumps({change: False}), uid))

    _before_write(server, monkeypatch, invalidate)
    result = client.post("/api/cost_method", headers=web, json=dict(method="fifo", expected=reviewed["expected"]))
    assert result.status_code == code
    assert client.get("/api/cost_method").json() == {"method": "moving"}
    assert client.get("/api/cost/valuation").json()["total"] == reviewed["total"]


@pytest.mark.parametrize("key,view,field,old,new", [
    ("cost_method", "cost/valuation", "method", "moving", "fifo"),
    ("credit_mode", "credit_mode", "mode", "warn", "block"),
])
def test_business_review_binds_setting_actor_and_book(app, key, view, field, old, new):
    client, server = app
    _, other, _ = account(client, server, "operator")
    headers = {"X-JXC-Client": "desktop-web"}
    url = "/api/" + key

    def read(route=view):
        result = client.get("/api/" + route + "?review=1", headers=headers)
        result.raise_for_status()
        assert "job_epoch" not in result.json()
        return result.json()["expected"]

    stale = read()
    other_setting = read("credit_mode" if key == "cost_method" else "cost/valuation")
    payload = {field: new}
    assert client.post(url, headers=headers, json=payload).status_code == 409
    for invalid in ({"expected": ""}, {"expected": None}, {"expected": "invalid"}, {"expectd": stale}):
        assert client.post(url, json={**payload, **invalid}).status_code == 422
    assert client.post(url, json=dict(payload, expected=other_setting)).status_code == 409
    assert client.post(url, json=dict(payload, expected=stale), headers=other).status_code == 409
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        c.commit()
    assert client.post(url, json=dict(payload, expected=stale), headers=headers).status_code == 409
    assert client.get(url).json() == {field: old}
    fresh = read()
    client.post(url, json=dict(payload, expected=fresh), headers=headers).raise_for_status()
    assert client.post(url, json={field: old, "expected": fresh}, headers=headers).status_code == 409
    assert client.get(url).json() == {field: new}
    client.post(url, json={field: old, "expected": read()}, headers=headers).raise_for_status()
    assert client.get(url).json() == {field: old}


@pytest.mark.parametrize("key,view,field,choices", [
    ("cost_method", "cost/valuation", "method", ["fifo", "fifo"]),
    ("credit_mode", "credit_mode", "mode", ["off", "block"]),
])
def test_simultaneous_mode_change_only_one_commit(app, key, view, field, choices):
    client, server = app
    _, web, _ = account(client, server, "operator")
    url = "/api/" + key
    with closing(server.db()) as c:
        c.execute("DELETE FROM settings WHERE key=?", (key,))
        c.commit()
    headers = [{}, web]
    stamps = [client.get("/api/" + view + "?review=1", headers=h).json()["expected"] for h in headers]
    start = Barrier(2)

    def submit(i):
        start.wait(timeout=20)
        return client.post(url, headers=headers[i], json={field: choices[i], "expected": stamps[i]}).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(submit, [0, 1]))
    assert sorted(statuses) == [200, 409]
    assert client.get(url).json() == {field: choices[statuses.index(200)]}


def test_generic_settings_cannot_change_backup_retention(app):
    client, server = app
    _, clerk, _ = account(client, server, "clerk")
    policy = dict(hour=5, keep_days=30, max_files=12)
    path = "/api/backup/config"
    client.post(path, json=policy).raise_for_status()
    assert client.post(path, headers=clerk, json=dict(keep_days=1)).status_code == 403
    for headers in (clerk, None):
        attempt = save(client, headers, express_list="X", backup_keep_days=1, backup_max_files=1, backup_hour=0)
        assert (attempt.status_code, client.get(path).json()) == (403, policy)
        assert "express_list" not in client.get("/api/sysconfig").json()
    assert server._backup_tasks.get_backup_config(strict=True) == policy


def test_settings_return_only_the_current_forms_fields(app):
    client, server = app
    _, clerk, _ = account(client, server, "clerk")
    client.post("/api/company", json=dict(name="Factory")).raise_for_status()
    client.post("/api/tblcfg", json=dict(page="sale", cfg='{"col":"sample"}')).raise_for_status()
    save(client, sms_key="test-key", sms_secret="sample-only", sms_provider="test", sys_bill_rows=8).raise_for_status()
    company = client.get("/api/company", headers=clerk).json()
    public = client.get("/api/sysconfig", headers=clerk).json()
    assert company["company_name"] == "Factory"
    assert all(key.startswith("company_") for key in company)
    assert public == {"sys_bill_rows": "8"}
    assert "sms_secret" not in client.get("/api/sysconfig").json()
    assert client.get("/api/sysconfig?section=sms", headers=clerk).status_code == 403
    assert client.get("/api/sysconfig?section=sms").json()["sms_secret"] == "sample-only"
    for values in (dict(sms_secret="changed"), dict(company_name="Other"),
                   dict(tblcfg_sale_admin="{}"), dict(unknown_field=1)):
        assert save(client, clerk, **values).status_code == 403
    assert client.get("/api/company").json()["company_name"] == "Factory"
    assert client.get("/api/tblcfg?page=sale").json()["cfg"] == {"col": "sample"}


def test_settings_follow_menu_and_module_permissions(app):
    client, server = app
    disabled = {"menu:" + key: False for key in ("company", "general", "personal", "express", "sms", "dashboard")}
    uid, clerk, _ = account(client, server, "clerk", disabled)
    data = dict(express_list="X", sys_bill_rows=3, dash_goal_sale="12", ui_theme="blue")
    save(client, **data).raise_for_status()
    assert client.get("/api/sysconfig", headers=clerk).json() == {}
    assert client.post("/api/company", headers=clerk, json=dict(name="Other")).status_code == 403
    for name, value in data.items():
        assert save(client, clerk, **{name: value}).status_code == 403
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"reports": False})).raise_for_status()
    assert save(client, clerk, dash_goal_profit=1).status_code == 403
    assert "dash_goal_sale" not in client.get("/api/sysconfig", headers=clerk).json()
    save(client, clerk, express_list="Y", sys_print_copies=2).raise_for_status()
    assert client.get("/api/sysconfig").json()["express_list"] == "Y"


def test_personal_defaults_do_not_change_another_operators_warehouse(app):
    client, server = app
    _, first, _ = account(client, server, "clerk")
    _, other, _ = account(client, server, "second")
    with closing(server.db()) as c:
        c.execute("INSERT INTO settings(key,value) VALUES('ui_default_wid','1')")
        c.commit()
    assert client.get("/api/sysconfig", headers=first).json()["ui_default_wid"] == "1"
    save(client, first, ui_default_wid=2, ui_theme="green", ui_home_tabs='["stock"]').raise_for_status()
    for headers in (other, None):
        assert client.get("/api/sysconfig", headers=headers).json() == {"ui_default_wid": "1"}
    mine = client.get("/api/sysconfig", headers=first).json()
    assert mine == dict(ui_default_wid="2", ui_theme="green", ui_home_tabs='["stock"]')
    assert client.get("/api/userprefs", headers=first).json()["ui_home_tabs"] == '["stock"]'
    client.post("/api/userprefs", headers=first, json=dict(kv={"ui_theme": "blue", "backup_hour": 0})).raise_for_status()
    current = client.get("/api/sysconfig", headers=first).json()
    assert current["ui_theme"] == "blue" and "backup_hour" not in current


@pytest.mark.parametrize("change", ["rename", "delete"])
def test_preferences_stay_with_their_operator(app, change):
    client, server = app
    uid, web, _ = account(client, server, "former")
    old = server._web_account("former")
    url = f"/api/users/{uid}"
    client.post("/api/userprefs", headers=web, json=dict(kv=dict(ui_home_tabs='["sale"]'))).raise_for_status()
    if change == "rename":
        client.put(url, json=dict(username="renamed")).raise_for_status()
        token = client.post("/api/login", json=dict(username="renamed", password="admin")).json()["token"]
        current = client.get("/api/userprefs", headers={"Authorization": "Bearer " + token}).json()
        assert current.get("ui_home_tabs") == '["sale"]'
    else:
        client.delete(url).raise_for_status()
    client.post("/api/users", json=dict(username="former", password="new-pass")).raise_for_status()
    token = client.post("/api/login", json=dict(username="former", password="new-pass")).json()["token"]
    replacement = {"Authorization": "Bearer " + token}
    assert "ui_home_tabs" not in client.get("/api/userprefs", headers=replacement).json()
    # The original request passed middleware just before the old account was replaced.
    context = server._ctx_user.set(old)
    try:
        with pytest.raises(HTTPException) as stale:
            server.sysconfig_set(server.SysConfigReq(kv={"ui_default_wid": 3}))
        assert stale.value.status_code == 403
    finally:
        server._ctx_user.reset(context)
    assert "ui_default_wid" not in client.get("/api/sysconfig", headers=replacement).json()


def test_orphaned_preferences_are_not_assigned_to_a_new_account(app):
    client, server = app
    uid, web, _ = account(client, server, "current")
    with closing(server.db()) as c:
        c.execute("INSERT INTO user_prefs VALUES('departed','ui_default_wid','5')")
        c.commit()
    assert client.post("/api/users", json=dict(username="departed", password="new-pass")).status_code == 409
    assert client.put(f"/api/users/{uid}", json=dict(username="departed")).status_code == 409
    assert client.get("/api/userprefs", headers=web).json() == {}
    assert not any(row["username"] == "departed" for row in client.get("/api/users").json())
    with closing(server.db()) as c:
        assert c.execute("SELECT pvalue FROM user_prefs WHERE username='departed'").fetchone()[0] == "5"


@pytest.mark.parametrize("value", ["NaN", "bad", "1e600", "0.00000000001"])
def test_invalid_shared_goals_leave_dashboard_available(app, value):
    client, server = app
    save(client, dash_goal_sale="9.25", dash_goal_profit=-2).raise_for_status()
    assert save(client, dash_goal_sale="3", dash_goal_profit=value).status_code == 422
    assert client.get("/api/dashboard2").json()["goal_sale"] == 9.25
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value=? WHERE key='dash_goal_profit'", (value,))
        c.commit()
    dashboard = client.get("/api/dashboard2").json()
    assert dashboard["goal_profit"] == 0 and dashboard["goal_sale"] == 9.25
    with closing(server.db()) as c:
        assert c.execute("SELECT value FROM settings WHERE key='dash_goal_profit'").fetchone()[0] == value
