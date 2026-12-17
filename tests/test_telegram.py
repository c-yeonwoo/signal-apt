"""텔레그램 연결 흐름 — 딥링크 코드 발급 → /start 폴링 → chat_id 저장."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from realty_signal import api, auth, db, telegram


@pytest.fixture
def uid(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path / "app.db")
    db._migrated[0] = False
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test:token")
    monkeypatch.delenv("INVITE_CODES", raising=False)
    monkeypatch.delenv("STUDENT_ALLOWLIST", raising=False)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    token, err = auth.signup("brief@test.io", "secret1", accept_tos=True)
    assert err is None
    return db.session_user(token)["id"]


def _fake_calls(monkeypatch, updates: list[dict]):
    """getUpdates 응답을 주입하고 sendMessage 호출을 수집."""
    sent: list[tuple] = []

    def call(method, payload=None, timeout=15):
        if method == "getUpdates":
            return {"ok": True, "result": updates}
        if method == "getMe":
            return {"ok": True, "result": {"username": "signalapt_bot"}}
        if method == "sendMessage":
            sent.append((payload["chat_id"], payload["text"]))
            return {"ok": True, "result": {}}
        return {"ok": True, "result": {}}

    monkeypatch.setattr(telegram, "_call", call)
    return sent


def _start(code: str, chat_id: int = 777, update_id: int = 1) -> dict:
    return {"update_id": update_id,
            "message": {"chat": {"id": chat_id, "type": "private"}, "from": {"username": "nick"},
                        "text": f"/start {code}"}}


def test_link_code_binds_chat_id(uid, monkeypatch):
    _fake_calls(monkeypatch, [])
    link = telegram.issue_link_code(uid)
    assert link["url"].endswith(link["code"])
    sent = _fake_calls(monkeypatch, [_start(link["code"])])
    stats = telegram.poll_updates()
    assert stats["linked"] == 1
    assert telegram.chat_id_of(db.profile_get(uid)) == 777
    assert sent and "연결됐습니다" in sent[0][1]


def test_profile_save_after_link_does_not_disconnect_or_spoof(uid, monkeypatch):
    stale_profile = db.profile_get(uid)
    token, err = auth.login("brief@test.io", "secret1")
    assert err is None
    client = TestClient(api.app)
    client.cookies.set(auth.COOKIE, token)

    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    _fake_calls(monkeypatch, [_start(code)])
    assert telegram.poll_updates()["linked"] == 1

    # A profile opened before /start does not include telegram. Saving it must
    # preserve the newer server-side link and the signup consent metadata.
    stale_profile["거주지"] = "별내동"
    response = client.put("/api/profile", json=stale_profile)
    assert response.status_code == 200
    db._migrated[0] = False  # reopen the DB as a fresh process would
    profile = client.get("/api/auth/me").json()["profile"]
    assert profile["거주지"] == "별내동"
    assert profile["tos_version"] == "2026-07"
    assert "telegram" not in profile
    assert "telegram" not in client.get("/api/profile").json()
    assert telegram.chat_id_of(db.profile_get(uid)) == 777
    assert client.get("/api/telegram/status").json()["linked"] is True

    response = client.put("/api/profile", json={"거주지": "강남구", "telegram": {"chat_id": 999}})
    assert response.status_code == 200
    assert telegram.chat_id_of(db.profile_get(uid)) == 777

    assert telegram.unlink(uid)
    response = client.put("/api/profile", json=profile)
    assert response.status_code == 200
    assert client.get("/api/telegram/status").json()["linked"] is False


def test_profile_save_requires_login(uid):
    response = TestClient(api.app).put("/api/profile", json={"telegram": {"chat_id": 999}})
    assert response.status_code == 401
    assert telegram.chat_id_of(db.profile_get(uid)) is None


def test_group_chat_cannot_receive_personal_alerts(uid, monkeypatch):
    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    message = _start(code)
    message["message"]["chat"]["type"] = "group"
    _fake_calls(monkeypatch, [message])
    assert telegram.poll_updates()["linked"] == 0
    assert telegram.chat_id_of(db.profile_get(uid)) is None


def test_expired_code_does_not_link(uid, monkeypatch):
    _fake_calls(monkeypatch, [_start("deadbeef")])
    stats = telegram.poll_updates()
    assert stats["linked"] == 0
    assert telegram.chat_id_of(db.profile_get(uid)) is None


def test_code_is_single_use(uid, monkeypatch):
    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    _fake_calls(monkeypatch, [_start(code)])
    telegram.poll_updates()
    telegram.unlink(uid)
    _fake_calls(monkeypatch, [_start(code, update_id=2)])
    assert telegram.poll_updates()["linked"] == 0


def test_offset_advances_so_updates_are_not_reprocessed(uid, monkeypatch):
    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    _fake_calls(monkeypatch, [_start(code, update_id=41)])
    telegram.poll_updates()
    assert db.kv_get(telegram.OFFSET_KEY) == 42


def test_stop_unlinks(uid, monkeypatch):
    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    _fake_calls(monkeypatch, [_start(code)])
    telegram.poll_updates()
    _fake_calls(monkeypatch, [{"update_id": 9, "message": {"chat": {"id": 777, "type": "private"}, "text": "/stop"}}])
    stats = telegram.poll_updates()
    assert stats["stopped"] == 1
    assert telegram.chat_id_of(db.profile_get(uid)) is None


def test_users_with_telegram_lists_linked_only(uid, monkeypatch):
    tok, _ = auth.signup("plain@test.io", "secret1", accept_tos=True)
    db.profile_set(db.session_user(tok)["id"], {"telegram": {"chat_id": -999}})
    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    _fake_calls(monkeypatch, [_start(code)])
    telegram.poll_updates()
    rows = db.users_with_telegram()
    assert [r["id"] for r in rows] == [uid]
    assert rows[0]["chat_id"] == 777
    assert telegram.chat_id_of({"telegram": {"chat_id": -999}}) is None


def test_send_message_truncates(uid, monkeypatch):
    sent = _fake_calls(monkeypatch, [])
    assert telegram.send_message(777, "가" * 5000)
    assert len(sent[0][1]) <= telegram.MAX_LEN + 10


def test_unavailable_without_token(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert not telegram.available()
    assert telegram.poll_updates() == {"linked": 0, "stopped": 0, "seen": 0}


def test_only_latest_link_and_one_account_per_chat(uid, monkeypatch):
    _fake_calls(monkeypatch, [])
    old = telegram.issue_link_code(uid)["code"]
    new = telegram.issue_link_code(uid)["code"]
    assert not telegram._consume_link(old, 121, {})
    assert telegram._consume_link(new, 121, {})
    other = db.user_create("other@example.test", "hash")
    assert not telegram._consume_link(telegram.issue_link_code(other)["code"], 121, {})
    assert telegram.chat_id_of(db.profile_get(other)) is None
    assert not telegram._consume_link(telegram.issue_link_code(uid)["code"], 232, {})
    assert telegram.chat_id_of(db.profile_get(uid)) == 121
    code = telegram.issue_link_code(uid)["code"]
    assert telegram.unlink(uid)
    assert not telegram._consume_link(code, 232, {})
    assert telegram._consume_link(telegram.issue_link_code(uid)["code"], 232, {})
    assert not telegram.unlink(uid, expected_chat=121)
    assert telegram.chat_id_of(db.profile_get(uid)) == 232


def test_link_is_consumed_atomically_and_only_stored_as_digest(uid, monkeypatch):
    from contextlib import closing
    from concurrent.futures import ThreadPoolExecutor
    _fake_calls(monkeypatch, [])
    code = telegram.issue_link_code(uid)["code"]
    with closing(db.conn()) as c:
        assert code not in repr(c.execute("SELECT * FROM telegram_link_codes").fetchall())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda cid: telegram._consume_link(code, cid, {}), range(1, 5)))
    assert sum(results) == 1
    assert telegram.chat_id_of(db.profile_get(uid)) == results.index(True) + 1
