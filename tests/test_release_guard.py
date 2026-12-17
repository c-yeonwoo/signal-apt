"""Release checks against a disposable DB. No external calls or real mail."""
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from realty_signal import api, auth, config, db, jobs, mailer
from realty_signal.services import access_guard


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
