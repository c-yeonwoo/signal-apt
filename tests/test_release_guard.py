"""Release checks against a disposable DB. No external calls or real mail."""
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from realty_signal import api, auth, config, db, jobs, mailer
from realty_signal.services import access_guard


def test_stale_tab_cannot_access_or_change_replacement_account():
    first = db.user_create("first@example.test", "hash")
    second = db.user_create("second@example.test", "hash")
    db.session_create("first-cookie", first)
    db.session_create("second-cookie", second)
    client = TestClient(api.app)
    client.cookies.set(auth.COOKIE, "first-cookie")
    scope = client.get("/api/auth/me").json()["session_scope"]
    assert scope and "cookie" not in scope
    headers = {"X-Signal-Session": scope}
    assert client.put("/api/profile", json={"거주지": "A"}, headers=headers).status_code == 200
    client.cookies.set(auth.COOKIE, "second-cookie")
    assert client.get("/api/auth/me").json()["session_scope"] != scope
    assert client.get("/api/profile", headers=headers).status_code == 401
    assert client.put("/api/profile", json={"거주지": "B"}, headers=headers).status_code == 401
    assert client.post("/api/auth/logout", headers=headers).status_code == 401
    assert client.get("/api/profile").json() == {}
    assert db.profile_get(first)["거주지"] == "A"
    client.cookies.clear()
    assert client.get("/api/profile", headers=headers).status_code == 401


def test_public_gate_matches_configuration_without_disclosing_identities(monkeypatch):
    client = TestClient(api.app)
    monkeypatch.setenv("APP_ENV", "prod")
    for key in ("SIGNUP_OPEN", "STUDENT_ALLOWLIST", "INVITE_CODES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.test")
    assert not config.personal_listing_allowed("admin@example.test")
    response = client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json() == {"auth": False, "signup": "closed", "public_history": False, "recovery": False}
    monkeypatch.setenv("INVITE_CODES", "invite-one")
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("SMTP_FROM", "noreply@example.test")
    assert client.get("/api/auth/me").json() == {"auth": False, "signup": "invite", "public_history": False, "recovery": True}
    monkeypatch.setenv("SIGNUP_OPEN", "1")
    assert client.get("/api/auth/me").json()["signup"] == "open"


def test_browser_origin_and_rejection_headers(monkeypatch):
    monkeypatch.setattr(config, "is_prod", lambda: True)
    client = TestClient(api.app, base_url="http://service.test")
    for headers in [{"origin": "null"}, {"origin": "http://service.test"},
                    {"origin": "https://other.test"}, {"sec-fetch-site": "same-site"}]:
        res = client.post("/api/auth/logout", headers=headers)
        assert res.status_code == 403
        assert "no-store" in res.headers["cache-control"]
        assert res.headers["x-content-type-options"] == "nosniff"
    assert client.post("/api/auth/logout", headers={"origin": "https://service.test"}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    res = client.get("/api/operations")
    assert res.status_code == 401 and "no-store" in res.headers["cache-control"]


def test_auth_budget_parallel_and_expiry():
    db.conn().close()
    email, peer = "buyer@example.test", "192.0.2.18"

    def attempt(now):
        return access_guard.reserve("login", peer, email, now=now)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, [100] * 14))
    assert results.count(0) == 10 and results.count(300) == 4
    assert attempt(399) == 1
    assert attempt(400) == 0
    with closing(db.conn()) as c:
        counters = c.execute("SELECT k,attempts FROM auth_budget").fetchall()
        assert len(counters) == 2
        assert all(len(key) == 32 and count == 1 for key, count in counters)
        assert peer not in repr(counters) and email not in repr(counters)


def test_recovery_throttle_precedes_delivery_and_normalizes_email(monkeypatch):
    client = TestClient(api.app)
    sent = []
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setattr(mailer, "smtp_configured", lambda: True)
    monkeypatch.setattr(mailer, "send_email", lambda *args: sent.append(args[0]))
    db.user_create("buyer@example.test", "hash")
    path = "/api/auth/forgot-password"
    for _ in range(3):
        assert client.post(path, json={"email": "buyer@example.test"}).status_code == 200
    res = client.post(path, json={"email": " BUYER@EXAMPLE.TEST "})
    assert res.status_code == 429 and 0 < int(res.headers["retry-after"]) <= 900
    assert len(sent) == 3
    assert client.post(path, json={"email": "nobody@example.test"}).status_code == 200
    assert client.post("/api/auth/login", json={"pw": []}).status_code == 400
    assert client.post("/api/auth/signup", json={"accept_tos": "false"}).status_code == 400


def test_legacy_session_first_use_and_idle_expiry():
    uid = db.user_create("buyer@example.test", "hash")
    now = int(time.time())
    with closing(db.conn()) as c, c:
        c.execute("INSERT INTO sessions(token,uid,ts) VALUES('old',?,?)", (uid, now - 10 * 86400))
    assert db.session_user("old")["id"] == uid
    with closing(db.conn()) as c, c:
        assert c.execute("SELECT last_used FROM sessions").fetchone()[0] >= now
        c.execute("UPDATE sessions SET last_used=?", (now - db.SESSION_IDLE_AGE,))
    assert db.session_user("old") is None


def test_password_change_during_login_never_issues_old_session(monkeypatch):
    email = "buyer@example.test"
    uid = db.user_create(email, "old")
    def reset_between_read_and_insert(pw, stored):
        assert stored == "old"
        db.user_set_pwhash(uid, "new")
        return True
    monkeypatch.setattr(auth, "verify_pw", reset_between_read_and_insert)
    assert auth.login(email, "pw")[0] is None
    with closing(db.conn()) as c:
        assert not c.execute("SELECT 1 FROM sessions").fetchone()


def test_retries_and_expired_leases_remain_visible_without_exception_text():
    def fail():
        raise sqlite3.OperationalError("database is locked: secret")
    assert jobs.run("kb", fail, interval=60, retry=0)["error"] == "DatabaseBusy"
    jobs.run("kb", lambda: None, interval=60)
    assert jobs.run("kb", fail, interval=60)["status"] == "not_due_or_running"
    assert jobs._claim("backup", "old", 1)
    with closing(db.conn()) as c, c:
        c.execute("UPDATE jobs SET lease_until=0 WHERE name='backup'")
    assert jobs.recent()["items"][0]["interrupted"] == 1
    jobs.run("backup", lambda: None, interval=60)
    snapshot = jobs.recent()
    assert "secret" not in str(snapshot)
    backup, kb = snapshot["items"]
    assert backup["interrupted"] == backup["complete"] == 1
    assert kb["failed"] == kb["busy"] == kb["complete"] == 1
    assert kb["last_outcome"] == "complete" and kb["last_failure"]
    with closing(db.conn()) as c, c:
        c.execute("UPDATE job_runs SET started=started-8*86400")
    assert not jobs.recent()["items"]


def test_interrupt_is_not_counted_as_success():
    def interrupted():
        raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        jobs.run("kb", interrupted, interval=60)
    assert jobs.recent()["items"][0]["last_outcome"] == "interrupted"


@pytest.mark.parametrize("phase", ["_claim", "_finish"])
def test_job_state_retry_does_not_replay_callback(monkeypatch, caplog, phase):
    original = getattr(jobs, phase)
    calls, executions = [], []

    def once_locked(*args, **kwargs):
        calls.append(phase)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked: secret")
        return original(*args, **kwargs)

    monkeypatch.setattr(jobs, phase, once_locked)
    assert jobs.run("localities", lambda: executions.append(1), interval=60)["status"] == "complete"
    assert len(calls) == 2 and executions == [1]
    assert jobs.recent()["items"][0]["complete"] == 1
    assert "DatabaseBusy" in caplog.text and "secret" not in caplog.text


def test_state_retry_is_bounded_and_never_retries_unrelated_errors():
    calls = []

    def locked():
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        jobs._state_change("source", "claim", locked)
    assert len(calls) == 3

    def broken():
        calls.append(1)
        raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(sqlite3.OperationalError):
        jobs._state_change("source", "claim", broken)
    assert len(calls) == 4


def test_late_finish_cannot_clear_new_owner_or_overwrite_interruption():
    assert jobs._claim("source", "previous", 60)
    with closing(db.conn()) as c, c:
        c.execute("UPDATE jobs SET lease_until=0 WHERE name='source'")
    assert jobs._claim("source", "next", 60)
    jobs._finish("source", "previous", "complete", None, 3600, 60)
    record = jobs.recent()["items"][0]
    assert record["running"] == record["interrupted"] == 1 and record["complete"] == 0
    assert not jobs._claim("source", "third", 60)


def test_legacy_profile_and_report_exclude_connection_details():
    from realty_signal import ai_report
    uid = db.user_create("buyer@example.test", "hash")
    db.session_create("testcookie", uid)
    client = TestClient(api.app)
    client.cookies.set(auth.COOKIE, "testcookie")
    legacy = {"telegram": {"chat_id": 777}, "invite_code": "private-demo", "가용자본": 32000,
              "직장": "example", "직장좌표": [37, 127], "메모": "private text", "tos_version": "v1"}
    db.profile_set(uid, legacy)
    for profile in (client.get("/api/profile").json(), client.get("/api/auth/me").json()["profile"]):
        assert "telegram" not in profile and "invite_code" not in profile
        assert profile["가용자본"] == 32000 and profile["tos_version"] == "v1"
    assert ai_report.profile_inputs(legacy) == {"가용자본": 32000}
    assert not ai_report.profile_inputs({"가용자본": {"nested": "private"}})
    assert db.profile_get(uid) == legacy


def test_legacy_events_never_persist_assets_or_personal_notes():
    for name in ("report_open", "profile_complete", "listing_detail_open"):
        assert db.event_log(1, name, {"capital": 99123, "income": 7890, "region": "노원구",
                                      "kind": "급매", "name": "private", "memo": {"test": 1}})
    with closing(db.conn()) as c:
        rows = dict(c.execute("SELECT name,props FROM events"))
    assert rows["report_open"] == rows["profile_complete"] == "{}"
    assert json.loads(rows["listing_detail_open"]) == {"region": "노원구", "kind": "급매"}


def test_strategy_uses_private_post_and_rejects_foreign_identity(monkeypatch):
    uid = db.user_create("buyer@example.test", "hash")
    db.session_create("testcookie", uid)
    client = TestClient(api.app)
    assert client.post("/api/conclusion", json={}).status_code == 401
    client.cookies.set(auth.COOKIE, "testcookie")
    monkeypatch.setattr(api, "conclusion", lambda request, **kwargs: kwargs)
    monkeypatch.setattr(api, "tradeup", lambda *args, **kwargs: {"args": args})
    result = client.post("/api/conclusion", json={"capital": 35000, "rate": 0, "ltv": 0})
    assert "no-store" in result.headers["cache-control"]
    assert result.json()["rate"] == result.json()["ltv"] == 0
    trade = {"current_region": "노원구", "current_value": 56000, "ltv": 0, "extra_cash": 7500}
    assert client.post("/api/tradeup", json=trade).json()["args"][:5] == ["노원구", 56000, 0, 7500, 0]
    assert client.post("/api/tradeup", json={**trade, "uid": 2}).status_code == 422
    assert client.post("/api/conclusion", json={"rate": 3.5}).status_code == 422


def test_revoke_all_only_affects_the_authenticated_account(monkeypatch):
    from realty_signal import telegram
    monkeypatch.setattr(telegram, "bot_username", lambda: None)
    a = db.user_create("a@example.test", "hash")
    b = db.user_create("b@example.test", "hash")
    db.profile_set(a, {"telegram": {"chat_id": 123}})
    for uid, key in ((a, "a1"), (a, "a2"), (b, "b1")):
        assert db.session_create(key, uid)
    reset, _ = auth.request_password_reset("a@example.test")
    first = telegram.issue_link_code(a)["code"]
    other = telegram.issue_link_code(b)["code"]
    client = TestClient(api.app)
    route = "/api/account/logout-all"
    assert client.post(route).status_code == 401
    client.cookies.set(auth.COOKIE, "a1")
    assert client.post(route, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    assert client.post(route, json={"uid": b}).status_code == 200
    assert not db.session_user("a1") and not db.session_user("a2")
    assert db.session_user("b1")["id"] == b
    assert auth.reset_password(reset, "newpassword") is not None
    assert not telegram._consume_link(first, 123, {})
    assert telegram._consume_link(other, 456, {})
    assert telegram.chat_id_of(db.profile_get(a)) == 123


def test_expired_credentials_are_destroyed_without_purging_active_records():
    a = db.user_create("active@example.test", "hash")
    now = int(time.time())
    db.session_create("ok", a)
    with closing(db.conn()) as c, c:
        c.execute("INSERT INTO sessions VALUES('expired',?,?,?)", (a, now-800000, now-700000))
        c.execute("INSERT INTO telegram_link_codes VALUES(?,?,?)", (a, "old", now-1))
        c.execute("INSERT INTO kv VALUES('pwreset:v2:1','{}',?)", (now-3601,))
        c.execute("INSERT INTO kv VALUES('pwreset:v2:2','{}',?)", (now,))
        c.execute("INSERT INTO kv VALUES('tg_link:test','1',?)", (now,))
    db.expire_credentials()
    with closing(db.conn()) as c:
        assert c.execute("SELECT token FROM sessions").fetchall() == [("ok",)]
        assert not c.execute("SELECT * FROM telegram_link_codes").fetchall()
    assert db.kv_get("pwreset:v2:1") is None and db.kv_get("pwreset:v2:2") == {}
    assert db.kv_get("tg_link:test") is None


def test_release_inventory_is_aggregate_only(monkeypatch, caplog):
    from realty_signal.services import market_data
    monkeypatch.setattr(api.store, "load", market_data.kb)
    uid = db.user_create("private@example.test", "hash")
    db.profile_set(uid, {"거주지": "private-home"})
    db.fav_add(uid, "region", "private-district", "private-label")
    api._release_inventory()
    assert "region audit asof=" in caplog.text and "issued audit asof=" in caplog.text
    assert "private" not in caplog.text


def test_production_inventory_permissions_across_routes_and_saved_data(monkeypatch):
    from realty_signal import briefing
    from realty_signal.services import listing_refresh, report_snapshots_v2, property_analysis

    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "owner@example.test")
    monkeypatch.setenv("ADMIN_EMAILS", "other@example.test")
    client = TestClient(api.app, base_url="https://service.test")
    assert client.get("/api/backtest").status_code == 401
    uid = db.user_create("other@example.test", "hash")
    db.session_create("member", uid)
    client.cookies.set(auth.COOKIE, "member")
    assert client.get("/api/auth/me").json()["auction_access"] is False
    for path in ("/api/auction/listings", "/api/auction/calc/example", "/api/auction/plan/example",
                 "/api/auction/rights/example", "/api/listing-analysis?key=경매:old"):
        assert client.get(path).status_code == 403, path
    assert client.post("/api/auction/scenario/test", json={}).status_code == 403
    assert client.post("/api/listing-watch", json={"key":"경매:old"}).status_code == 403
    assert briefing._personal_auction_alerts(uid) == []
    with pytest.raises(PermissionError):
        property_analysis.resolve("경매:old", private_allowed=False)
    db.listing_watch_add(uid, {"key":"경매:old", "유형":"경매", "단지명":"저장된 단지"})
    assert client.get("/api/listing-watch").json()["items"] == []
    report_snapshots_v2.save(uid, {"type":"listing", "subject":{"kind":"경매", "key":"경매:old"},
                                   "report_id":"saved"})
    assert report_snapshots_v2.list_for(uid, private_allowed=False) == []
    assert report_snapshots_v2.get(uid, "saved", private_allowed=False) is None
    assert report_snapshots_v2.get(uid, "saved", private_allowed=True) is not None
    def inventory(types, allowed):
        assert not allowed and types == {"청약"}
        return [], 0
    monkeypatch.setattr(api, "_assembled_listings", inventory)
    monkeypatch.setattr(listing_refresh, "schedule", lambda *a, **kw: None)
    data = client.get("/api/listings/all?compact=1&view=card&types=경매,급매,청약,일반매물,찐매물")
    assert data.status_code == 200 and data.json()["meta"]["private_access"] is False
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "other@example.test")
    assert client.get("/api/auth/me").json()["auction_access"] is True
    assert client.get("/api/auction/calc/non-existent").status_code == 404
