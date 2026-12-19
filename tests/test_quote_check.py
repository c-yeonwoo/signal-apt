"""사용자 입력 호가와 관측 거래 비교는 근거 부족 시 보류한다."""

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from realty_signal import api
from realty_signal.services import quote_check
from realty_signal.time_kst import today_kst


def _detail(*, status="관측", n=4, identity="single_observed", asof=None):
    return {"identity_status": identity, "평형별": [{"전용㎡": 84.9,
            "비교거래": {"상태": status, "건수": n, "중앙값": 50000,
                     "최저": 45000, "최고": 55000, "거래월범위": "2026-08~2026-09",
                     "층별표본": [{"층": 10, "가격": 47000, "거래월": "2026-08"},
                               {"층": 11, "가격": 48000, "거래월": "2026-09"},
                               {"층": 13, "가격": 49000, "거래월": "2026-09"},
                               {"층": 20, "가격": 55000, "거래월": "2026-09"}],
                     "기준일": asof or today_kst().isoformat()}}]}


def test_quote_compares_only_separate_user_asking_against_observed_median():
    out = quote_check.assess(_detail(), asking=48000, exclusive_m2=84.9)
    assert out["상태"] == "관측비교"
    assert out["호가차액"] == -2000 and out["호가차이율"] == -4.0
    assert out["price_kind"] == "user_entered_asking" and out["표본수"] == 4
    assert "할인율" in " ".join(out["안내"])


def test_quote_holds_for_sparse_stale_unidentified_or_other_area():
    scenarios = [
        (_detail(status="표본적음", n=2), 84.9),
        (_detail(identity="unverified"), 84.9),
        (_detail(asof=(today_kst() - timedelta(days=8)).isoformat()), 84.9),
        (_detail(), 59.8),
    ]
    for detail, area in scenarios:
        out = quote_check.assess(detail, asking=48000, exclusive_m2=area)
        assert out["상태"] == "보류" and out["호가차액"] is None


def test_floor_band_uses_only_nearby_observed_floors_and_never_falls_back():
    near = quote_check.assess(_detail(), asking=46000, exclusive_m2=84.9, floor=11)
    assert near["상태"] == "관측비교" and near["중앙값"] == 48000
    assert near["표본수"] == 3 and near["입력층"] == 11
    far = quote_check.assess(_detail(), asking=46000, exclusive_m2=84.9, floor=20)
    assert far["상태"] == "보류" and far["중앙값"] is None
    assert far["표본수"] == 1 and far["호가차액"] is None


def test_quote_check_route_validates_input_and_does_not_write(monkeypatch):
    calls = []
    monkeypatch.setattr(api, "complex_detail", lambda *_: calls.append(1) or _detail())
    monkeypatch.setattr(api, "_uid", lambda *_: 1)
    monkeypatch.setattr(api.db, "kv_set", lambda *_: (_ for _ in ()).throw(AssertionError("quote was saved")))
    client = TestClient(api.app)
    url = "/api/complex/노원구/테스트/quote-check"
    ok = client.post(url, json={"asking": 48000, "exclusive_m2": 84.9})
    assert ok.status_code == 200 and ok.json()["호가차이율"] == -4.0
    bad = client.post(url, json={"asking": -1, "exclusive_m2": 84.9})
    assert bad.status_code == 422
    bad_floor = client.post(url, json={"asking": 48000, "exclusive_m2": 84.9, "floor": 10.5})
    assert bad_floor.status_code == 422
    assert calls == [1]  # 잘못된 입력은 원천 조회 전에 거른다


def test_quote_ui_requires_explicit_input_and_discloses_limitations():
    html = (Path(__file__).resolve().parents[1] / "src/realty_signal/web/index.html").read_text()
    assert 'id="cxQuoteAmount"' in html and 'id="cxQuoteBtn"' in html
    assert 'id="cxQuoteFloor"' in html
    assert "quote-check" in html and "method:'POST'" in html
    assert "차이가 곧 할인율이나 매수 권고는 아닙니다" in html


def test_comparison_reference_requires_current_single_identified_trade_sample(monkeypatch):
    from realty_signal.routes import complex as routes

    for detail, expected in [
        (_detail(), True), (_detail(n=2), False), (_detail(identity="unverified"), False),
        (_detail(asof=(today_kst() - timedelta(days=8)).isoformat()), False),
        (_detail(asof=(today_kst() + timedelta(days=1)).isoformat()), False),
        ({**_detail(), "degraded": True}, False),
        ({**_detail(), "exact_name": False}, False),
        ({**_detail(), "status": "stale"}, False),
    ]:
        monkeypatch.setattr(api, "complex_detail", lambda *_: detail)
        row = routes.complex_detail("노원구", "테스트")["평형별"][0]
        assert bool(row.get("reference_ready")) is expected
        assert "reference_ready" not in detail["평형별"][0]


def test_private_asking_feed_checks_access_before_inventory_and_never_caches(monkeypatch):
    import time
    from realty_signal.routes import deps
    from realty_signal.services import market_data

    calls = []
    now = time.time()
    example = {"단지명": "테스트 1단지", "유형": "일반매물", "지역코드": "11350",
               "지역식별상태": "matched", "총액": 48000, "source": "hanbang",
               "price_kind": "asking", "fetched_at": now,
               "ref": {"전용면적": 84.92, "층": "11", "hanbang_complex_id": "do-not-send"}}
    inventory = [example] + [{**example, **change} for change in [
        {"지역코드": "11140"}, {"지역식별상태": "held"}, {"단지명": "테스트10단지"},
        {"source_conflict": True}, {"stale": True}, {"refresh_failed": True},
        {"ref": {"전용면적": 84.92}}, {"source": "unknown"}, {"총액": True},
        {"유형": "경매"}, {"총액": -10}, {"총액": 3.14}, {"ref": {}},
        {"fetched_at": now - api._LISTING_PRICE_MAX_AGE - 1}, {"fetched_at": now + 3600},
    ]]
    def assembled(types, include_private):
        calls.append((types, include_private))
        return inventory, len(inventory)

    monkeypatch.setattr(api, "_assembled_listings", assembled)
    monkeypatch.setattr(api, "_uid", lambda *_: 1)
    monkeypatch.setattr(market_data, "current_region_identity", lambda ref: {
        "name": "노원구", "code": "1135000000"} if ref == "kb:1135000000" else None)
    client = TestClient(api.app)
    endpoint = "/api/complex/노원구/테스트1단지/asking?region_ref=kb:1135000000"
    monkeypatch.setattr(deps, "personal_listings_allowed", lambda *_: False)
    denied = client.get(endpoint)
    assert denied.json() == {"status": "personal_only", "items": []}
    assert "no-store" in denied.headers["cache-control"]
    monkeypatch.setattr(deps, "personal_listings_allowed", lambda *_: True)
    assert client.get(endpoint.replace("노원구", "다른구")).json()["status"] == "unverified"
    assert client.get(endpoint.replace("11350", "11000")).json()["status"] == "unverified"
    assert not calls
    response = client.get(endpoint)
    assert calls == [({"일반매물", "급매", "찐매물"}, True)]
    assert "no-store" in response.headers["cache-control"] and "do-not-send" not in response.text
    item, = response.json()["items"]
    assert (item["asking"], item["area_group"], item["exclusive_m2"], item["floor"]) == (48000, 84.9, 84.92, 11)
    suffix = endpoint.replace("테스트1단지/", "테스트1단지아파트/")
    assert client.get(suffix).json()["items"] == []
    example.update(동="상계동", price_comparison={"match_method": "project_history"})
    assert client.get(suffix).json()["items"] == [item]
    assert not client.get(suffix.replace("1단지", "2단지")).json()["items"]
    assert not client.get(suffix.replace("아파트", "아파트GATE4")).json()["items"]
    for change in ({"동": "중계동"}, {"ref": {**example["ref"], "hanbang_complex_id": "other"}}):
        inventory.append({**example, "단지명": "테스트1단지아파트", **change})
        assert client.get(suffix).json()["items"] == []
        assert client.get(endpoint).json()["items"] == []
        inventory.pop()
    inventory.append({**example, "ref": {**example["ref"], "hanbang_complex_id": "another"}})
    assert client.get(endpoint).json()["items"] == []


def test_district_asks_require_personal_access_current_identity_and_correct_area(monkeypatch):
    import time
    from realty_signal.routes import deps
    from realty_signal.services import listing_refresh, market_data

    now, calls = time.time(), []
    offer = {"단지명": "가단지", "지역": "노원구", "동": "상계동", "지역코드": "11350",
             "지역식별상태": "matched", "유형": "일반매물", "source": "hanbang", "총액": 48000,
             "price_kind": "asking", "fetched_at": now, "ref": {"전용면적": 84.92, "hanbang_id": "secret"}}
    other = {**offer, "총액": 31000, "ref": {"전용면적": 58.59, "hanbang_id": "secret2", "층": 2}}
    rows = [offer, other] + [{**offer, **patch} for patch in (
        {"지역": "다른구"}, {"지역코드": "11140"}, {"지역식별상태": "ambiguous"}, {"단지명": ""},
        {"source_conflict": True}, {"stale": True}, {"refresh_failed": True}, {"degraded": True},
        {"총액": True}, {"price_kind": "minimum"}, {"ref": {"전용면적": 84}}, {"유형": "경매"},
        {"fetched_at": now - api._LISTING_PRICE_MAX_AGE - 1}, {"fetched_at": now + 60})]
    monkeypatch.setattr(api, "_uid", lambda *_: 1)
    monkeypatch.setattr(api, "_assembled_listings", lambda types, include_private:
                        (calls.append(include_private) or rows, len(rows)))
    monkeypatch.setattr(listing_refresh, "schedule", lambda *a, **kw: calls.append("refresh"))
    monkeypatch.setattr(market_data, "current_region_identity", lambda ref: {
        "name": "노원구", "code": "1135000000"} if ref == "kb:1135000000" else None)
    client = TestClient(api.app)
    path = "/api/region-asks/kb:1135000000"
    monkeypatch.setattr(deps, "personal_listings_allowed", lambda *_: False)
    assert client.get(path).json()["status"] == "personal_only"
    monkeypatch.setattr(deps, "personal_listings_allowed", lambda *_: True)
    assert client.get(path + "?area=99").json()["items"] == []
    assert client.get(path.replace("11350", "11000")).json()["items"] == []
    assert calls == []
    for area, value in ((84, 48000), (59, 31000)):
        response = client.get(path, params={"area": area})
        assert "no-store" in response.headers["cache-control"] and "secret" not in response.text
        assert response.json()["region_id"] == "kb:1135000000" and response.json()["area"] == area
        item, = response.json()["items"]
        assert item["asking"] == value and item["name"] == "가단지"
    assert calls == ["refresh", True, "refresh", True]
