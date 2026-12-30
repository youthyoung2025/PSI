"""Shared configuration must not override privileged or operator-specific settings."""
from contextlib import closing

import pytest
from fastapi import HTTPException

from test_production_permissions import account


def save(client, headers=None, **values):
    return client.post("/api/sysconfig", headers=headers, json=dict(kv=values))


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
