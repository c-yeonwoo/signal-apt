"""공개 전 재현한 날짜·면적·금리 경계 사례."""
import pytest

from realty_signal import api, personal_layer
from realty_signal.ingest import applyhome


@pytest.mark.parametrize("day,status,event", [
    (10, "접수예정", 11), (11, "접수중", 11), (12, "접수예정", 14),
    (14, "접수중", 14), (15, "접수중", 15), (16, "발표대기", 22),
    (22, "당첨발표", 22), (23, "계약예정", 28), (28, "계약중", 28),
    (29, "계약중", 30), (30, "계약중", 30), (31, "완료", None),
])
def test_independent_subscription_windows(day, status, event):
    row = {"특공접수시작": "2026-12-11", "특공접수마감": "2026-12-11",
           "청약접수시작": "2026-12-14", "청약접수마감": "2026-12-15",
           "당첨발표": "2026-12-22", "계약시작": "2026-12-28", "계약종료": "2026-12-30"}
    assert api._presale_status(row, f"2026-12-{day}") == (status, f"2026-12-{event}" if event else None)


def test_unknown_contract_start_does_not_imply_open():
    assert api._presale_status({"당첨발표": "2026-12-22", "계약종료": "2026-12-30"},
                               "2026-12-23") == ("공고", None)


def test_presale_cannot_compare_supply_and_exclusive(monkeypatch):
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api, "_presale", lambda: [{"관리번호": "1", "지역평단가": 2755}])
    monkeypatch.setattr(applyhome, "_get", lambda *_: {"data": [
        {"SUPLY_AR": "112", "HOUSE_TY": "084A", "LTTOT_TOP_AMOUNT": "70,000"}]})
    res = api.presale_types("1")
    assert res["types"][0]["분양가"] == 70000
    assert res["types"][0].get("메리트") is None
    assert res.get("지역평단가") is None


@pytest.mark.parametrize("rate,expected", [(0.04, 0.04), (0.0401, 0.0401), (None, 0.048)])
def test_user_loan_rate_takes_priority(monkeypatch, rate, expected):
    monkeypatch.setattr(api, "_uid", lambda _: 1)
    monkeypatch.setattr(personal_layer, "macro_latest", lambda: {"대출금리": 4.8})
    result = api.loan_scenarios(None, capital=30000, income=5000, rate=rate)
    assert result["rate"] == pytest.approx(expected)


def test_disabled_mail_never_issues_or_returns_reset(monkeypatch):
    from realty_signal import auth, mailer
    from realty_signal.routes import auth as routes

    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(mailer, "smtp_configured", lambda: False)
    monkeypatch.setattr(auth, "request_password_reset", lambda _: pytest.fail("issued without mail"))
    response = routes.auth_forgot_password({"email": "synthetic@example.com"})
    assert response.status_code == 503 and b"reset_link" not in response.body


def test_server_expiry_and_reset_revoke_every_session(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from realty_signal import auth, db

    email = "synthetic@example.com"
    first, _ = auth.signup(email, "secret1", accept_tos=True)
    second, _ = auth.login(email, "secret1")
    other, _ = auth.signup("unrelated@example.com", "secret1", accept_tos=True)
    c = db.conn()
    with c:
        c.execute("UPDATE sessions SET ts=ts-? WHERE token=?", (db.SESSION_MAX_AGE, first))
    c.close()
    assert not auth.current_user(first) and auth.current_user(second)
    third, _ = auth.login(email, "secret1")
    old, _ = auth.request_password_reset(email)
    new, _ = auth.request_password_reset(email)
    assert auth.reset_password(old, "secret2")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: auth.reset_password(new, "secret3"), range(2)))
    assert results.count(None) == 1
    assert auth.current_user(other)
    assert not auth.current_user(second) and not auth.current_user(third)
    assert auth.login(email, "secret3")[0]


def test_privileged_identity_cannot_self_register_in_production(monkeypatch):
    from realty_signal import auth

    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("SIGNUP_OPEN", "1")
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "owner@example.com")
    monkeypatch.setenv("ADMIN_EMAILS", "operator@example.com")
    for email in ("owner@example.com", "Operator@example.com"):
        token, error = auth.signup(email, "secret1", accept_tos=True)
        assert token is None and error


def test_schema_initialized_once_per_db_and_retried_after_failure(monkeypatch):
    from realty_signal import db

    attempts = []
    migrate = db._migrate

    def counting(c):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("initialization failed")
        migrate(c)

    monkeypatch.setattr(db, "_migrate", counting)
    with pytest.raises(RuntimeError):
        db.conn()
    db.conn().close()
    db.conn().close()
    assert len(attempts) == 2


def test_api_browser_boundary_and_security_headers():
    from fastapi.testclient import TestClient

    client = TestClient(api.app)
    response = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    response = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "same-origin"})
    assert response.status_code == 200
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "no-store" in response.headers["cache-control"]
