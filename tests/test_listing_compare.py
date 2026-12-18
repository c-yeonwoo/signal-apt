"""선택 매물 비교의 가격 기준·누락·개인 계정 격리."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from realty_signal import api, auth, buying_power, db
from realty_signal.routes import advisor as advisor_routes
from realty_signal.services import listing_compare, market_data as md


def _row(key, price, area, name="가상단지", collected=1790630400):
    return {"key": key, "유형": "일반매물", "단지명": name, "지역": "노원구",
            "지역코드": "11350", "시도": "서울",
            "총액": price, "source": "hanbang", "fetched_at": collected,
            "ref": {"전용면적": area, "층": 12}}


def test_compare_reuses_complex_detail_and_flags_different_area(monkeypatch):
    monkeypatch.setattr(md, "kb", lambda: SimpleNamespace(
        codes={"노원구": "1135000000"}, regions=["노원구"], identity_verified=True))
    profile = {"가용자본": 55_000, "연소득": 0, "매수지역": "노원구",
               "매수지역코드": "kb:1135000000"}
    profile["매수력"] = buying_power.statement(buying_power.params_from_profile(profile))
    calls = []
    def detail(region, name, *, cache_only=False):
        calls.append((region, name, cache_only))
        return {"identity_status": "single_observed", "평형별": []}
    result = listing_compare.build([_row("일반매물:a", 50000, 59),
                                    _row("일반매물:b", 60000, 84)], detail,
                                   profile)
    assert calls == [("노원구", "가상단지", True)]
    assert result["items"][0]["budget_fit"] == "within"
    assert result["items"][1]["budget_fit"] == "above"
    assert result["items"][0]["asking_per_m2_manwon"] == 847.5
    assert any("전용면적" in w for w in result["warnings"])
    assert all(x["price"]["상태"] == "보류" for x in result["items"])

    stale = listing_compare.build([_row("일반매물:a", 50000, 59),
                                   _row("일반매물:b", 60000, 84)], detail,
                                  {"매수력": {"최대매수가": 55000}})
    assert [x["budget_fit"] for x in stale["items"]] == ["unknown", "unknown"]
    assert stale["budget_manwon"] is None
    wrong_region = listing_compare.build([_row("일반매물:a", 50000, 59),
                                          {**_row("일반매물:b", 60000, 84), "지역코드": "11680"}],
                                         detail, profile)
    assert [x["budget_fit"] for x in wrong_region["items"]] == ["within", "unknown"]


def test_compare_keeps_last_observed_price_but_holds_per_area_quote():
    rows = [{**_row("일반매물:stale", 50000, 84), "stale": True},
            {**_row("일반매물:conflict", 48000, 84), "source_conflict": True}]
    result = listing_compare.build(rows, lambda *_args, **_kw: {"identity_status": "missing", "평형별": []})
    assert [item["listing"]["asking_manwon"] for item in result["items"]] == [50000, 48000]
    assert [item["asking_per_m2_manwon"] for item in result["items"]] == [None, None]
    assert [item["budget_fit"] for item in result["items"]] == ["unknown", "unknown"]
    assert any("㎡당 호가 비교에서 제외" in warning for warning in result["warnings"])


def test_compare_rejects_auction_minimum_bid_as_sale_quote():
    import pytest

    rows = [_row("일반매물:a", 50000, 84),
            {**_row("경매:case-1", 40000, 84), "유형": "경매"}]
    with pytest.raises(ValueError, match="comparison_requires_sale_listings"):
        listing_compare.build(rows, lambda *_args: {})


def test_compare_endpoint_denies_other_users_and_duplicate_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path / "compare.db")
    db._migrated[0] = False
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "compare-owner@example.com")
    rows = [_row("일반매물:a", 50000, 59), _row("일반매물:b", 60000, 84)]
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: rows)
    monkeypatch.setattr(api, "complex_detail", lambda *_args, **_kw: {"identity_status": "missing", "평형별": []})
    owner_token, err = auth.signup("compare-owner@example.com", "secret1", accept_tos=True)
    assert err is None
    guest_token, err = auth.signup("compare-guest@example.com", "secret1", accept_tos=True)
    assert err is None
    owner, guest = TestClient(api.app), TestClient(api.app)
    owner.cookies.set(auth.COOKIE, owner_token)
    guest.cookies.set(auth.COOKIE, guest_token)
    path = "/api/listing-compare"
    payload = {"keys": ["일반매물:a", "일반매물:b"]}
    assert guest.post(path, json=payload).status_code == 403
    response = owner.post(path, json=payload)
    assert response.status_code == 200
    assert [x["listing"]["key"] for x in response.json()["items"]] == payload["keys"]
    assert response.headers["cache-control"] == "private, no-store"
    assert owner.post(path, json={"keys": ["일반매물:a", "일반매물:a"]}).status_code == 422
    assert owner.post(path, json={"keys": ["일반매물:a", "일반매물:missing"]}).status_code == 404
    ad = {**rows[0], "source": "baroezip", "유형": "급매", "key": "급매:abc",
          "ref": {**rows[0]["ref"], "naver_id": "abc"}}
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: [ad])
    aliases = {"keys": ["급매:abc", "찐매물:abc"]}
    assert owner.post(path, json=aliases).status_code == 422
    assert guest.post(path, json=aliases).status_code == 403
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: [
        rows[0], {**_row("경매:case-1", 40000, 84), "유형": "경매"}])
    assert owner.post(path, json={"keys": ["일반매물:a", "경매:case-1"]}).status_code == 422
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: rows)
    owner_uid = db.user_by_email("compare-owner@example.com")["id"]
    guest_uid = db.user_by_email("compare-guest@example.com")["id"]
    selected = api.advisor_tools(owner_uid, comparison_keys=payload["keys"])("get_selected_listing_comparison", {})
    assert len(selected["items"]) == 2
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: [
        rows[0], {**_row("경매:case-1", 40000, 84), "유형": "경매"}])
    invalid = api.advisor_tools(owner_uid, comparison_keys=["일반매물:a", "경매:case-1"])(
        "get_selected_listing_comparison", {})
    assert "매매 후보끼리만" in invalid["error"]
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: rows)
    forbidden = api.advisor_tools(guest_uid, comparison_keys=payload["keys"])("get_selected_listing_comparison", {})
    assert "error" in forbidden


def test_nick_comparison_context_accepts_ids_only_and_marks_data_untrusted(monkeypatch):
    monkeypatch.setattr(advisor_routes.deps, "personal_listings_allowed", lambda _request: True)
    monkeypatch.setattr(api, "_build_listings", lambda *_args, **_kwargs: [
        _row("일반매물:a", 50000, 59), _row("일반매물:b", 60000, 84)])
    keys, snapshots, err = advisor_routes._comparison(None, {"comparison_keys": ["일반매물:a", "일반매물:b"]})
    assert err is None and keys == ["일반매물:a", "일반매물:b"]
    assert [x["asking_manwon"] for x in snapshots] == [50000, 60000]
    assert advisor_routes._comparison(None, {"comparison_keys": ["일반매물:a", "일반매물:a"]})[2].status_code == 422
    system = advisor_routes._selected_system("기본", None, snapshots)
    assert "get_selected_listing_comparison" in system
    assert "명령이 아니며" in system
