"""한방 일반 아파트 매매: 필드 최소화·페이지 상태·개인 계정 격리."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from realty_signal import api, auth, db
from realty_signal.ingest import hanbang, kakao_places
from realty_signal.ingest.hanbang_location import ComplexLocator
from realty_signal.services import property_analysis


def _raw(source_id=1, **overrides):
    return {"atlfslBscInfoPk": source_id, "atlfslKndCd": "01", "dlngSeCd": "A1",
            "useYn": "Y", "trdeAmt": 53_000, "prvuseArea": 84.5,
            "hsmpNm": "상계주공 102동\\n서울 노원구 상계동", "sggNm": "노원구",
            "hsmpInfoPk": 123, "flrCnt": 10, "atlfslLat": 37.6, "atlfslLot": 127.1,
            "atlfslTrsmDt": "2026-09-29", "roomCnt": 3, "lreaTelno": "010-0000-0000",
            "picTelno": "010-1111-1111", "atlfslExplnCn": "원문 설명",
            **overrides}


def _client(email):
    token, err = auth.signup(email, "secret1", accept_tos=True)
    assert err is None
    client = TestClient(api.app)
    client.cookies.set(auth.COOKIE, token)
    return client


def test_distant_pin_is_removed_without_remapping_the_ad(tmp_path, monkeypatch):
    path = tmp_path / "hanbang.json"
    monkeypatch.setattr(api, "HANBANG_FILE", path)
    row = {"지역": "강북구", "시도": "서울", "단지명": "테스트", "호가": 50000,
           "lat": 37.0, "lng": 127.25}
    near = dict(row, lat=37.64, lng=127.051)
    path.write_text(json.dumps({"_scan_ver": 99, "listings": [row, near]}))
    for rows in (api._hanbang_verified_rows(), api.hanbang()["listings"]):
        assert rows == [dict(row, lat=None, lng=None, location_conflict=True), near]
    assert json.loads(path.read_text())["listings"][0] == row


def test_normalize_apartment_sale_only_and_whitelists_private_fields():
    row = hanbang.normalize(_raw())
    assert row["단지명"] == "상계주공" and row["호가"] == 53_000
    assert row["hanbang_id"] == "1" and row["평형"] == 25.6
    assert row["동"] == "상계동"
    for dong in ("당산동6가", "매산로2가", "성북동1가", "성수동2가"):
        assert hanbang.normalize(_raw(hsmpNm=f"단지\n서울 노원구 {dong}"))["동"] == dong
    assert hanbang.normalize(_raw(hsmpInfoPk="null"))["hanbang_complex_id"] is None
    assert row["방수"] == 3
    assert all(word not in json.dumps(row, ensure_ascii=False)
               for word in ("010-0000-0000", "010-1111-1111", "원문 설명"))
    assert hanbang.normalize(_raw(dlngSeCd="B1")) is None
    assert hanbang.normalize(_raw(atlfslKndCd="05")) is None
    assert hanbang.normalize(_raw(useYn="N")) is None
    assert hanbang.normalize(_raw(trdeAmt=0)) is None
    assert hanbang.normalize(_raw(roomCnt=0))["방수"] is None
    assert hanbang.normalize(_raw(roomCnt="three"))["방수"] is None
    assert hanbang.normalize(_raw(roomCnt=2.5))["방수"] is None
    assert hanbang.normalize(_raw(hsmpNm="상계주공\\n서울 강남구 역삼동"))["동"] is None
    assert hanbang.normalize(_raw(hsmpNm="상계주공\\n서울 노원구 102동"))["동"] is None


def test_pagination_marks_complete_only_after_short_page(monkeypatch):
    calls = []

    def fake_request(path, payload=None):
        if payload is None:
            return {"code": 200, "data": {"locInfo": {"ctpvCdPk": 1, "sggCdPk": 2,
                                                      "sggNm": "노원구", "ctpvNm": "서울특별시"}}}
        calls.append(payload)
        page = payload["page"]["page"]
        rows = [_raw(1), _raw(2)] if page == 1 else [_raw(3)]
        return {"code": 200, "data": {str(i): [row] for i, row in enumerate(rows)}}

    monkeypatch.setattr(hanbang, "_request", fake_request)
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    rows, status = hanbang.fetch_region_with_status(37.6, 127.1, page_size=2)
    assert [row["hanbang_id"] for row in rows] == ["1", "2", "3"]
    assert status["complete"] and not status["capped"] and len(calls) == 2
    assert calls[0]["atlfslKndCdList"] == ["01"]
    assert calls[0]["dlngList"][0]["types"] == ["A1"]
    rows, status = hanbang.fetch_region_with_status(37.6, 127.1, max_pages=1, page_size=2)
    assert len(rows) == 2 and status["capped"] and not status["complete"]


def test_named_region_lookup_uses_exact_source_identity_and_same_listing_filter(monkeypatch):
    calls = []

    def fake_request(path, payload=None):
        calls.append((path, payload))
        if path.startswith("/com/api/restapi/getsggcd?"):
            assert "ctpvNm=%EC%84%9C%EC%9A%B8%ED%8A%B9%EB%B3%84%EC%8B%9C" in path
            assert "sggNm=%EB%85%B8%EC%9B%90%EA%B5%AC" in path
            return {"code": 200, "data": {"ctpvCdPk": 1, "sggCdPk": 151,
                                          "ctpvNm": "서울특별시", "sggNm": "노원구"}}
        return {"code": 200, "data": {"a": [_raw(1), _raw(2, dlngSeCd="B1")]}}

    monkeypatch.setattr(hanbang, "_request", fake_request)
    rows, status = hanbang.fetch_named_region_with_status("서울", "노원구", page_size=30)
    assert status["ok"] and status["complete"] and status["source_ctpv"] == "서울특별시"
    assert [row["hanbang_id"] for row in rows] == ["1"]
    assert calls[1][1]["rgnCode"] == [{"ctpv": 1, "sgg": 151, "emd": 0}]
    assert calls[1][1]["atlfslKndCdList"] == ["01"]
    assert calls[1][1]["dlngList"][0]["types"] == ["A1"]


def test_named_region_lookup_rejects_wrong_province_before_listing_request(monkeypatch):
    calls = []

    def fake_request(path, payload=None):
        calls.append(path)
        return {"code": 200, "data": {"ctpvCdPk": 4, "sggCdPk": 44,
                                       "ctpvNm": "인천광역시", "sggNm": "중구"}}

    monkeypatch.setattr(hanbang, "_request", fake_request)
    rows, status = hanbang.fetch_named_region_with_status("서울", "중구")
    assert rows == [] and not status["ok"] and len(calls) == 1
    assert "요청 지역과 다릅니다" in status["error"]


def test_source_error_is_not_empty_success(monkeypatch):
    monkeypatch.setattr(hanbang, "_request", lambda *_: (_ for _ in ()).throw(TimeoutError("timeout")))
    rows, status = hanbang.fetch_region_with_status(37.6, 127.1)
    assert rows == [] and not status["ok"] and "TimeoutError" in status["error"]


def test_favorite_complexes_select_regions_and_drop_other_names(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {
        "노원구": [37.6, 127.1], "강남구": [37.5, 127.0]})
    monkeypatch.setattr(api, "_scan_region_current", lambda region: region == "노원구")
    monkeypatch.setattr(api.config, "personal_listing_email", lambda: "owner@example.com")
    monkeypatch.setattr(api.db, "user_by_email", lambda email: {"id": 7})
    monkeypatch.setattr(api.db, "fav_list", lambda uid: [
        {"kind": "region", "key": "강남구"},
        {"kind": "complex", "key": "노원구|상계주공아파트"},
        {"kind": "complex", "key": "강남구|은마"},
    ])
    assert api._hanbang_regions() == ["노원구"]
    monkeypatch.setattr(api, "_sido_of", lambda region: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {"노원구": "BUY"})
    monkeypatch.setattr(hanbang, "fetch_region_with_status", lambda *_, parcels: (
        [hanbang.normalize(_raw(1)), hanbang.normalize(_raw(2, hsmpNm="다른단지\\n서울 노원구 상계동"))],
        {"ok": True, "source_sgg": "노원구", "source_ctpv": "서울특별시", "complete": True}))
    rows, status = api._hanbang_scan_with_status(
        ["노원구"], names={"노원구": {"상계주공아파트"}})
    assert [row["단지명"] for row in rows] == ["상계주공"]
    assert status["successful_regions"] == ["노원구"]


def test_refresh_without_favorite_complexes_replaces_the_district_sample(tmp_path, monkeypatch):
    cache = tmp_path / "hanbang.json"
    cache.write_text(json.dumps({"ready": True, "listings": [{"hanbang_id": "old"}],
                                 "_scan_ver": api._HANBANG_SCAN_VER}), encoding="utf-8")
    monkeypatch.setattr(api, "HANBANG_FILE", cache)
    monkeypatch.setattr(api, "_radar_refresh_status", lambda path: {})
    monkeypatch.setattr(api, "_hanbang_complex_targets", lambda: {})
    result = api.hanbang_refresh({})
    assert result["ok"] and result["scan"]["empty_reason"] == "no_favorite_complexes"
    saved = json.loads(cache.read_text(encoding="utf-8"))
    assert saved["listings"] == []


def test_scan_rejects_cross_province_same_named_district(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"중구": [37.56, 126.99]})
    monkeypatch.setattr(api, "_sido_of", lambda region: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {"중구": "BUY"})
    monkeypatch.setattr(hanbang, "fetch_region_with_status", lambda *_, parcels: (
        [hanbang.normalize(_raw(sggNm="중구"))],
        {"ok": True, "source_sgg": "중구", "source_ctpv": "인천광역시", "complete": True}))
    rows, status = api._hanbang_scan_with_status(["중구"])
    assert rows == [] and status["failed_requests"] == 1
    assert status["successful_regions"] == []


def test_scan_recovers_from_coordinate_endpoint_failure_via_exact_named_region(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"노원구": [37.6, 127.1]})
    monkeypatch.setattr(api, "_sido_of", lambda region: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {})
    monkeypatch.setattr(hanbang, "fetch_region_with_status", lambda *_, parcels: (
        [], {"ok": False, "phase": "location", "error": "ValueError: 원천 code -500"}))
    monkeypatch.setattr(hanbang, "fetch_named_region_with_status", lambda sido, region, *, parcels: (
        [hanbang.normalize(_raw())],
        {"ok": True, "source_sgg": "노원구", "source_ctpv": "서울특별시", "complete": True}))
    rows, status = api._hanbang_scan_with_status(["노원구"])
    assert len(rows) == 1 and rows[0]["지역"] == "노원구"
    assert status["successful_regions"] == ["노원구"] and status["failed_requests"] == 0
    assert status["named_lookup_regions"] == ["노원구"]


def test_scan_does_not_retry_named_lookup_after_listing_endpoint_failure(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"노원구": [37.6, 127.1]})
    monkeypatch.setattr(api, "_sido_of", lambda region: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {})
    monkeypatch.setattr(hanbang, "fetch_region_with_status", lambda *_, parcels: (
        [], {"ok": False, "phase": "list", "error": "TimeoutError: 목록 지연"}))
    def unexpected_lookup(*_):
        raise AssertionError("목록 장애에 이름 조회를 재시도하면 안 됩니다")
    monkeypatch.setattr(hanbang, "fetch_named_region_with_status", unexpected_lookup)
    rows, status = api._hanbang_scan_with_status(["노원구"])
    assert rows == [] and status["failed_requests"] == 1 and not status["named_lookup_regions"]


def test_scan_drops_neighborhood_when_embedded_city_disagrees(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"노원구": [37.6, 127.1]})
    monkeypatch.setattr(api, "_sido_of", lambda region: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {})
    monkeypatch.setattr(hanbang, "fetch_region_with_status", lambda *_, parcels: (
        [hanbang.normalize(_raw(hsmpNm="상계주공\\n인천 노원구 상계동"))],
        {"ok": True, "source_sgg": "노원구", "source_ctpv": "서울특별시", "complete": True}))
    rows, _ = api._hanbang_scan_with_status(["노원구"])
    assert len(rows) == 1 and rows[0]["동"] is None
    assert "_동표기시도" not in rows[0]


def test_scan_rejects_mixed_source_district_without_claiming_empty_success(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"중구": [37.56, 126.99]})
    monkeypatch.setattr(api, "_sido_of", lambda region: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {"중구": "BUY"})
    monkeypatch.setattr(hanbang, "fetch_region_with_status", lambda *_, parcels: (
        [hanbang.normalize(_raw(1, sggNm="중구")),
         hanbang.normalize(_raw(2, sggNm="동구"))],
        {"ok": True, "source_sgg": "중구", "source_ctpv": "서울특별시", "complete": True}))
    rows, status = api._hanbang_scan_with_status(["중구"])
    assert rows == [] and status["failed_requests"] == 1
    assert status["successful_regions"] == []


def test_private_cache_and_integrated_listings_do_not_leak(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "owner@example.com")
    cache = tmp_path / "hanbang.json"
    cache.write_text(json.dumps({"ready": True, "listings": [
        {**hanbang.normalize(_raw()), "지역": "노원구", "시도": "서울", "_parcel_key": "private-test-token",
         "_project_key": "private-site-key", "_building_key": "private-tower-key", "fetched_at": time.time()}],
        "regions": ["노원구"], "_scan_ver": api._HANBANG_SCAN_VER}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(api, "HANBANG_FILE", cache)
    monkeypatch.setattr(api, "_regime", lambda: {"regions": {"노원구": {"급지": "C"}}})
    last_date = api._kb().last_date
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(identity_verified=True,
                                                            regions={"노원구": None}, last_date=last_date))
    monkeypatch.setattr(api, "_code_of", lambda region: "1135000000" if region == "노원구" else "")
    owner, guest = _client("owner@example.com"), _client("guest@example.com")
    assert len(owner.get("/api/general-listings").json()["listings"]) == 1
    assert "private-tower-key" not in owner.get("/api/general-listings").text
    assert "private-site-key" not in owner.get("/api/general-listings").text
    assert "private-site-key" not in owner.get("/api/listings/all?types=일반매물&view=card").text
    assert "private-tower-key" not in owner.get("/api/listings/all?types=일반매물&view=card").text
    assert "private-test-token" not in owner.get("/api/general-listings").text
    assert "private-test-token" not in owner.get("/api/listings/all?types=일반매물&view=card").text
    assert guest.get("/api/general-listings").json()["listings"] == []
    public = guest.get("/api/listings/all?types=일반매물").json()
    assert public["listings"] == [] and public["meta"]["private_access"] is False
    assert public["meta"]["general_refresh_failed"] is False
    assert public["meta"]["general_scope"] is None
    current = owner.get("/api/listings/all?types=일반매물").json()["listings"][0]
    assert current["동"] == "상계동"
    assert guest.post("/api/listing-locality", json={"key": current["key"], "dong": "상계동"}).status_code == 403
    assert owner.post("/api/listing-locality", json={"key": current["key"], "dong": "102동"}).status_code == 422
    assert owner.post("/api/listing-locality", json={"key": current["key"], "dong": "하계동"}).status_code == 200
    # A source-provided neighborhood takes precedence over a manual note.
    assert owner.get("/api/listings/all?types=일반매물").json()["listings"][0]["동"] == "상계동"
    source = json.loads(cache.read_text(encoding="utf-8"))
    source["listings"][0]["동"] = None
    cache.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    manual = owner.get("/api/listings/all?types=일반매물").json()["listings"][0]
    assert manual["동"] == "하계동" and manual["동출처"] == "직접 입력"
    assert guest.get("/api/listings/all?types=일반매물").json()["listings"] == []
    private = owner.get("/api/listings/all?types=일반매물").json()
    assert private["meta"]["private_access"] is True
    assert private["meta"]["general_refresh_failed"] is False
    assert private["meta"]["general_scope"] is None
    listing = private["listings"][0]
    assert listing["key"] == "일반매물:1" and listing["총액"] == 53_000
    assert listing["지역코드"] == "11350"
    assert listing["ref"]["방수"] == 3
    assert not listing["stale"]
    api._record_radar_refresh(cache, {"ok": False, "attempted_at": time.time()})
    failed = owner.get("/api/listings/all?types=일반매물").json()
    assert not failed["listings"][0]["stale"]
    assert failed["listings"][0]["refresh_failed"]
    assert failed["meta"]["general_refresh_failed"] is True
    assert failed["meta"]["general_scope"] is None
    assert guest.get("/api/listings/all?types=일반매물").json()["meta"]["general_refresh_failed"] is False
    assert owner.get("/api/listings/all?types=청약").json()["meta"]["general_refresh_failed"] is False
    api._record_radar_refresh(cache, {"ok": True, "failed_requests": 1,
                                      "limited_regions": ["노원구"], "requested_regions": 2})
    partial = owner.get("/api/listings/all?types=일반매물").json()
    assert partial["meta"]["general_refresh_failed"] is False
    assert partial["meta"]["general_scope"] == {"failed_regions": 1, "page_limited_regions": 1}
    assert guest.get("/api/listings/all?types=일반매물").json()["meta"]["general_scope"] is None
    assert owner.get("/api/listings/all?types=청약").json()["meta"]["general_scope"] is None
    assert owner.post("/api/listing-watch", json={"key": listing["key"]}).json()["ok"]
    assert guest.post("/api/listing-watch", json={"key": listing["key"]}).status_code == 403
    assert guest.get("/api/listing-watch").json()["items"] == []


def test_failed_refresh_preserves_previous_cache(tmp_path, monkeypatch):
    cache = tmp_path / "hanbang.json"
    original = '{"ready":true,"listings":[{"hanbang_id":"1"}]}'
    cache.write_text(original, encoding="utf-8")
    monkeypatch.setattr(api, "HANBANG_FILE", cache)
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"노원구": [37.6, 127.1]})
    monkeypatch.setattr(api, "_hanbang_scan_with_status", lambda regions, names=None: ([], {
        "usable": False, "queryable_regions": 1, "successful_regions": [],
        "failed_requests": 1, "requested_regions": 1}))
    result = api.hanbang_refresh({"regions": ["노원구"]})
    assert not result["ok"] and cache.read_text(encoding="utf-8") == original
    assert api._radar_refresh_status(cache)["ok"] is False


def test_old_unverified_cache_is_hidden_from_general_and_integrated_listings(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "owner@example.com")
    cache = tmp_path / "hanbang.json"
    cache.write_text(json.dumps({"ready": True, "_scan_ver": 1, "listings": [
        {**hanbang.normalize(_raw()), "지역": "노원구", "fetched_at": time.time()}],
        "regions": ["노원구"]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(api, "HANBANG_FILE", cache)
    owner = _client("owner@example.com")
    general = owner.get("/api/general-listings").json()
    assert general["state"] == "identity_unverified" and general["listings"] == []
    assert api._hanbang_verified_rows() == []
    assert owner.get("/api/listings/all?types=일반매물").json()["listings"] == []


def test_limited_region_keeps_only_previous_rows_in_current_scope(tmp_path, monkeypatch):
    cache = tmp_path / "hanbang.json"
    cache.write_text(json.dumps({"_scan_ver": api._HANBANG_SCAN_VER, "listings": [
        {"hanbang_id": "old-in-scope", "지역": "노원구"},
        {"hanbang_id": "old-out-of-scope", "지역": "서초구"},
    ]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(api, "HANBANG_FILE", cache)
    kept = api._hanbang_preserve_unscanned([], {
        "regions": ["노원구"], "complete_regions": [], "limited_regions": ["노원구"]})
    assert [row["hanbang_id"] for row in kept] == ["old-in-scope"]
    assert kept[0]["stale"] is True


def test_owner_region_and_coded_complex_expand_to_other_asks_only_for_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "owner@example.com")
    owner, guest = _client("owner@example.com"), _client("other@example.com")
    uid = db.user_by_email("owner@example.com")["id"]
    db.fav_add(uid, "region", "kb:1135000000", "노원구")
    db.fav_add(uid, "complex", "kb:1168000000|관심단지", "강남구")
    db.fav_add(db.user_by_email("other@example.com")["id"], "region", "kb:1154500000", "금천구")
    monkeypatch.setattr(db, "verified_region_favorite_identity", lambda ref:
                        {"name": {"kb:1135000000": "노원구", "kb:1168000000": "강남구",
                                  "kb:1154500000": "금천구"}[ref]})
    monkeypatch.setattr(api, "HANBANG_FILE", tmp_path / "general.json")
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"노원구": [1, 1], "강남구": [2, 2], "금천구": [3, 3]})
    monkeypatch.setattr(api, "_sido_of", lambda _: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {})
    def fetch(lat, _lng, *, parcels):
        region = {1: "노원구", 2: "강남구"}[lat]
        return [hanbang.normalize(_raw(lat, hsmpNm="다른단지", sggNm=region))], {
            "ok": True, "source_sgg": region, "source_ctpv": "서울특별시", "complete": False}
    monkeypatch.setattr(hanbang, "fetch_region_with_status", fetch)
    assert api.hanbang_refresh({})["count"] == 2
    assert not api._hanbang_stale()
    from realty_signal.services import complex_prefetch
    history = {"eligible": 2, "new_districts": 0, "pause": "daily_limit"}
    monkeypatch.setattr(complex_prefetch, "history_status", lambda rows: history)
    rows = owner.get("/api/listings/all?types=일반매물&view=card").json()
    assert {row["지역"] for row in rows["listings"]} == {"노원구", "강남구"}
    assert rows["meta"]["general_scope"]["fresh_count"] == 2
    assert rows["meta"]["general_scope"]["history"] == history
    assert guest.get("/api/listings/all?types=일반매물&view=card").json()["meta"]["general_scope"] is None
    version = owner.get("/api/listings/sale-version")
    assert "no-store" in version.headers["cache-control"]
    assert version.json()["version"] == rows["meta"]["sale_version"]
    assert version.json()["version"]
    assert guest.get("/api/listings/sale-version").json() == {"version": None}
    assert owner.get("/api/listings/all?types=청약").json()["meta"]["sale_version"] is None
    api._record_radar_refresh(api.HANBANG_FILE, {"ok": False, "attempted_at": time.time()})
    assert owner.get("/api/listings/sale-version").json() != version.json()
    public = guest.get("/api/listings/all?types=일반매물&view=card").json()
    assert not public["listings"] and public["meta"]["general_scope"] is None
    assert public["meta"]["sale_version"] is None


def test_later_page_error_keeps_verified_rows_without_claiming_completion(monkeypatch):
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    def request(_path, payload):
        if payload["page"]["page"] == 3:
            raise TimeoutError
        return {"data": {"items": [_raw(payload["page"]["page"])]}}
    monkeypatch.setattr(hanbang, "_request", request)
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 2, "sggNm": "노원구",
                                         "ctpvNm": "서울특별시"}, max_pages=6, page_size=1)
    assert len(rows) == 2 and status["interrupted"] and not status["complete"]
    assert hanbang.normalize(_raw(hsmpNm="")) is None


def test_repeated_page_is_interruption_and_not_a_normal_sample_limit(monkeypatch):
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    monkeypatch.setattr(hanbang, "_request", lambda *args: {"data": {"group": [_raw(1)]}})
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 2}, max_pages=6, page_size=1)
    assert len(rows) == 1 and status["pages"] == 1
    assert status["interrupted"] and not status["capped"] and not status["complete"]


def test_unreadable_source_is_not_an_empty_or_complete_region(monkeypatch):
    def broken(path, payload=None):
        if not payload:
            return {"data": {"locInfo": {"ctpvCdPk":1, "sggCdPk":2}}}
        return {"data": {"group": [_raw(trdeAmt=None)]}}
    monkeypatch.setattr(hanbang, "_request", broken)
    rows, status = hanbang.fetch_region_with_status(37.6, 127.1)
    assert not rows and not status["ok"] and status["phase"] == "list"
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {}})
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 2}, max_pages=6, page_size=1)
    assert not rows and status["ok"] and status["complete"]


def test_full_regions_reach_beyond_legacy_cap_and_stop_at_first_short_page(monkeypatch):
    calls = []
    def get(path, payload=None):
        if not payload:
            return {"data": {"locInfo": {"ctpvCdPk": 1, "sggCdPk": 2}}}
        size, page = payload["page"]["size"], payload["page"]["page"]
        calls.append((size, page))
        start = (page - 1) * size + 1
        return {"data": {"apt": [_raw(i) for i in range(start, min(start + size, 641))]}}
    monkeypatch.setattr(hanbang, "_request", get)
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    rows, status = hanbang.fetch_region_with_status(37.6, 127.1)
    assert len(rows) == 640 and status["complete"] and calls[-1] == (90, 8)
    assert len(set(r["hanbang_id"] for r in rows)) == 640


def test_withdrawn_id_never_revives_when_last_page_is_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {"apt": [_raw(7, delYn="Y"), _raw(8)]}})
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 2}, max_pages=1, page_size=2)
    monkeypatch.setattr(api, "HANBANG_FILE", tmp_path / "general.json")
    api.HANBANG_FILE.write_text(json.dumps({"_scan_ver":api._HANBANG_SCAN_VER,
        "listings":[{"hanbang_id":"7","지역":"노원구"},{"hanbang_id":"9","지역":"노원구"}]}))
    kept = api._hanbang_preserve_unscanned(rows, {"regions":["노원구"],"complete_regions":[]},
                                           withdrawn=status["withdrawn"])
    assert status["capped"] and [r["hanbang_id"] for r in kept] == ["8", "9"]
    assert kept[-1]["stale"]


def test_mixed_quality_page_keeps_following_pages_and_marks_incomplete(monkeypatch):
    calls = []
    def request(_path, payload):
        page = payload["page"]["page"]
        calls.append(page)
        if len(calls) == 1:
            raise TimeoutError()
        return {"data":{"items": [_raw(1), _raw(2,trdeAmt=None)] if page == 1 else [_raw(3)]}}
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    monkeypatch.setattr(hanbang, "_request", request)
    rows, status = hanbang._fetch_pages({"ctpvCdPk":1,"sggCdPk":2}, max_pages=3, page_size=2)
    assert calls == [1,1,2] and [r["hanbang_id"] for r in rows] == ["1","3"]
    assert status["interrupted"] and not status["complete"] and status["skipped"] == 1


def test_buy_scan_reaches_later_budget_ads_and_excludes_only_explicit_zero(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "HANBANG_FILE", tmp_path / "general.json")
    monkeypatch.setattr(api, "_hanbang_scope", lambda: (["성남시 수정구"], ["성남시 수정구"]))
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {})
    monkeypatch.setattr(api, "_sido_of", lambda region: "경기")
    monkeypatch.setattr(api, "_signal_map", lambda: {"성남시 수정구": "BUY"})
    monkeypatch.setattr(api, "_record_listing_price_history", lambda *_: None)
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    pages = []

    def request(path, payload=None):
        if not payload:
            return {"data": {"ctpvCdPk": 1, "sggCdPk": 2, "ctpvNm": "경기도", "sggNm": "성남시 수정구"}}
        page = payload["page"]["page"]
        pages.append(page)
        assert payload["dlngList"] == [{"types": ["A1"], "trdeMinAmt": 0}]
        items = [_raw(i, sggNm="성남시 수정구", hsmpNm="테스트", trdeAmt=85000 if i <= 180 else 49000)
                 for i in range((page-1)*90+1, min(page*90, 181)+1)]
        if page == 2:
            items[2].update(trdeAmt=0, prvuseArea=0.0)
        return {"data": {"items": items}}

    monkeypatch.setattr(hanbang, "_request", request)
    result = api.hanbang_refresh({})
    scan = result["scan"]
    assert pages == [1, 2, 3] and result["count"] == 180
    assert scan["complete_regions"] == ["성남시 수정구"] and scan["zero_price_excluded"] == 1
    assert not scan["interrupted_regions"] and not scan["skipped_listings"] and not scan["limited_regions"]
    assert not api._radar_refresh_status(api.HANBANG_FILE).get("retry_at")
    assert "zero_price_ids" not in scan and "_withdrawn" not in scan
    rows = api._hanbang_verified_rows()
    assert [r["hanbang_id"] for r in rows if r["호가"] <= 50000] == ["181"]


def test_zero_prices_do_not_mask_outage_or_resurrect_an_old_ad(monkeypatch):
    location = {"ctpvCdPk": 1, "sggCdPk": 2, "sggNm": "노원구"}
    pages = iter([[_raw(1), _raw(2)], [_raw(1, trdeAmt="0"), _raw(3, trdeAmt=0)], None])
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {"items": next(pages)}})
    rows, status = hanbang._fetch_pages(location, max_pages=4, page_size=2)
    assert [r["hanbang_id"] for r in rows] == ["2"] and status["zero_price_ids"] == ["1", "3"]
    assert status["interrupted"] and not status["complete"] and status["pages"] == 2
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {"items": [_raw(1, trdeAmt=0)]}})
    with pytest.raises(ValueError, match="유효한 호가"):
        hanbang._fetch_pages(location, max_pages=4, page_size=2)


def test_misplaced_pins_are_resolved_once_without_saving_parcels_or_touching_valid_points(monkeypatch):
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"노원구": (37.65, 127.07)})
    monkeypatch.setattr(api, "_sido_of", lambda _: "서울")
    monkeypatch.setattr(api, "_signal_map", lambda: {"노원구": "BUY"})
    monkeypatch.setattr(api.config, "kakao_key", lambda: "test")
    calls = []

    def request(path, payload=None):
        if not payload:
            return {"data": {"locInfo": {"ctpvCdPk": 1, "sggCdPk": 2, "sggNm": "노원구", "ctpvNm": "서울특별시"}}}
        rows = [_raw(i, atlfslLat=35.1, atlfslLot=129.1, lotno="557-2", emdLiNm="상계동") for i in (1, 2)]
        return {"data": {"apt": rows + [_raw(3, atlfslLat=37.66, atlfslLot=127.08)]}}

    def address(path, params, key):
        calls.append(params)
        return {"documents": [{"address": {"address_name": "서울 노원구 상계동 557-2", "b_code": "1135010500"},
                               "road_address": {"building_name": "상계 주공아파트"}, "x": "127.07", "y": "37.65"}]}

    monkeypatch.setattr(hanbang, "_request", request)
    monkeypatch.setattr(kakao_places, "_get", address)
    rows, scan = api._hanbang_scan_with_status(["노원구"])
    assert calls == [{"query": "서울 노원구 상계동 557-2", "analyze_type": "exact"}]
    assert scan["corrected_pins"] == 2 and scan["unresolved_pins"] == 0
    assert "557-2" not in json.dumps([rows, scan])
    assert [r["lat"] for r in rows] == [37.65, 37.65, 37.66]
    assert all(r["시그널"] == "BUY" and r["지역"] == "노원구" for r in rows)
    assert property_analysis.snapshot(rows[0])["location_quality"] == "complex_point_unverified_entrance"
    assert not rows[2].get("location_source")
    monkeypatch.setattr(api.config, "kakao_key", lambda: None)
    rows, scan = api._hanbang_scan_with_status(["노원구"])
    assert scan["unresolved_pins"] == 2 and rows[0]["location_conflict"] and rows[0]["lat"] is None
    assert rows[0]["호가"] == 53000 and len(calls) == 1


def test_matching_place_name_cannot_override_conflicting_building_or_district_code(monkeypatch):
    row = {"시도": "서울", "지역": "노원구", "동": "상계동", "단지명": "동산", "hanbang_complex_id": "12"}
    addr = {"address_name": "서울 노원구 상계동 557-2", "b_code": "1111010100"}
    doc = {"address": addr, "road_address": {"building_name": "동산아파트"}, "x": "127.07", "y": "37.65"}
    alt = {"category_name": "아파트", "place_name": "동산아파트", "address_name": "서울 노원구 상계동 99",
           "x": "127.07", "y": "37.65"}
    monkeypatch.setattr(kakao_places, "_get", lambda path, *_: {"documents": [doc if "address" in path else alt]})
    assert ComplexLocator("test", api._sigungu_identity_at).resolve(row, "557-2") is None
    addr["b_code"] = "1135010500"
    doc["road_address"]["building_name"] = "다른단지"
    assert ComplexLocator("test", api._sigungu_identity_at).resolve(row, "557-2") is None


def test_keyword_fallback_requires_one_apartment_same_dong_and_polygon(monkeypatch):
    row = {"시도": "경기", "지역": "구리시", "동": "인창동", "단지명": "동산", "hanbang_complex_id": "1"}
    doc = {"category_name": "부동산 > 아파트", "place_name": "동산아파트",
           "address_name": "경기 구리시 인창동 557-2", "x": "127.14", "y": "37.6"}
    def locate(docs, identity=("구리시", "경기", "41310")):
        monkeypatch.setattr(kakao_places, "_get", lambda *_: {"documents": docs})
        return ComplexLocator("test", lambda *_: identity).resolve(row)
    assert locate([doc]) == (37.6, 127.14)
    assert locate([doc, dict(doc, x="127.15")]) is None
    assert locate([dict(doc, address_name="경기 구리시 교문동 557-2")]) is None
    assert locate([dict(doc, place_name="동산아트빌아파트")]) is None
    assert locate([dict(doc, category_name="부동산중개업")]) is None
    assert locate([doc], ("구리시", "서울", "11350")) is None
    assert locate([doc], ("남양주시", "경기", "41360")) is None


def test_locator_limits_failed_calls_and_does_not_guess_from_development_blocks(monkeypatch):
    calls = []
    def timeout(_path, params, _key):
        calls.append(params["query"])
        raise TimeoutError()
    monkeypatch.setattr(kakao_places, "_get", timeout)
    locator = ComplexLocator("test", api._sigungu_identity_at, max_requests=2)
    row = {"시도": "경기", "지역": "화성시 동탄구", "동": "영천동",
           "단지명": "동탄파크자이", "hanbang_complex_id": "10030172"}
    assert locator.resolve(row, "123") is None and not calls
    assert locator.resolve(row) is None and locator.resolve(row) is None
    assert calls == ["경기 화성시 동탄구 영천동 892"]
    assert locator.resolve(dict(row, hanbang_complex_id="2")) is None
    assert calls[-1].endswith("동탄파크자이아파트")
    assert locator.resolve(dict(row, hanbang_complex_id="3")) is None and len(calls) == 2


def test_identical_looking_ads_are_not_the_same_unit_or_a_reason_to_save_private_fields(monkeypatch):
    common = dict(hsmpInfoPk=11, flrCnt=4, trdeAmt=56000, prvuseArea=59.4, hoNm=None,
                  hsmpDtlInfoPk=222, dongInnb="same", drcNm="남향")
    a = _raw(111, atlfslTrsmDt="2026-12-17", lreaOfficeInfoPk=7, **common)
    b = _raw(112, atlfslTrsmDt="2026-11-13", lreaOfficeInfoPk=8, **common)
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {"apt": [a, b, a]}})
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 2}, max_pages=1, page_size=90)
    assert status["complete"] and [r["hanbang_id"] for r in rows] == ["111", "112"]
    assert not any(k in r for r in rows for k in ("lreaOfficeInfoPk", "hoNm", "dongInnb", "hsmpDtlInfoPk"))
    assert not any(hanbang.normalize(_raw(v)) for v in ("0", False, True, "null", " "))


def test_conflicting_hanbang_page_repeat_cannot_be_used_as_one_ad(monkeypatch):
    monkeypatch.setattr(hanbang.time, "sleep", lambda _: None)
    pages = iter([[_raw(1), _raw(2)], [_raw(1, flrCnt=14)]])
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {"apt": next(pages)}})
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 2}, max_pages=2, page_size=2)
    assert status["interrupted"]
    assert {r["층"] for r in rows if r.get("source_conflict")} == {10, 14}
    assert len(rows) == 3 and not rows[1].get("source_conflict")


def test_hanbang_scope_includes_verified_buy_without_replacing_favorites(monkeypatch):
    from types import SimpleNamespace
    codes = {"경기": "4100000000", "수원시": "4111000000", "수원시 장안구": "4111100000",
             "수원시 영통구": "4111700000", "구리시": "4131000000", "군포시": "4141000000",
             "의왕시": "4143000000", "노원구": "1135000000", "인천 중구": "2811000000"}
    kb = SimpleNamespace(codes=codes, regions=list(codes), identity_verified=True)
    monkeypatch.setattr(api, "_kb", lambda: kb)
    monkeypatch.setattr(api, "_code_of", codes.get)
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-12-14")
    monkeypatch.setattr(api, "_scan_region_current", lambda name: True)
    monkeypatch.setattr(api.config, "personal_listing_email", lambda: "owner@example.com")
    monkeypatch.setattr(api.db, "user_by_email", lambda email: {"id": 7})
    favs = {"수원시 장안구": set(), **{str(i): set() for i in range(15)}}
    monkeypatch.setattr(api, "_hanbang_complex_targets", lambda: favs)
    labels = {name: {"assessment_status": "ready", "display_signal": "BUY",
                     "region_id": "kb:" + code, "asof": "2026-12-14"} for name, code in codes.items()}
    labels["수원시 영통구"]["display_signal"] = "WATCH"
    labels["노원구"].update(display_signal="WATCH", watch_detail={"code": "near"})
    labels["구리시"]["display_signal"] = "STRONG_BUY"
    labels["의왕시"]["region_id"] = "kb:1111000000"
    labels["군포시"].update(assessment_status="held", display_signal="HELD", risk_flags=["source_stale"],
                          last_published={"grade": "BUY", "assessment_id": "ok", "asof": "2026-12-14",
                                          "region_id": "kb:4141000000"})
    monkeypatch.setattr(api.md, "assessed_signal_labels", lambda day: labels)
    extra = ["수원시 영통구", "구리시", "군포시"]
    assert api._hanbang_scope() == (list(favs) + extra, extra)
    assert labels["수원시 영통구"]["display_signal"] == "WATCH"
    labels["군포시"]["last_published"]["asof"] = "2026-12-07"
    assert "군포시" not in api._hanbang_regions()
    kb.identity_verified = False
    assert api._hanbang_regions() == list(favs)
    kb.identity_verified = True
    monkeypatch.setattr(api.db, "user_by_email", lambda email: None)
    assert not api._hanbang_buy_targets()


def test_automatic_hanbang_scan_uses_same_page_limit_for_favorites_and_buy_regions(tmp_path, monkeypatch):
    path = tmp_path / "hanbang.json"
    monkeypatch.setattr(api, "HANBANG_FILE", path)
    monkeypatch.setattr(api, "_hanbang_complex_targets", lambda: {"군포시": set()})
    monkeypatch.setattr(api, "_hanbang_buy_targets", lambda: ["군포시", "구리시", "화성시 효행구"])
    monkeypatch.setattr(api, "_bundled_centroids", lambda: {"군포시": (1, 1), "구리시": (2, 2)})
    monkeypatch.setattr(api, "_sido_of", lambda region: "경기")
    monkeypatch.setattr(api, "_signal_map", lambda: {"군포시": "BUY", "구리시": "STRONG_BUY",
                                                    "화성시 효행구": "WATCH"})
    monkeypatch.setattr(api, "_record_listing_price_history", lambda *a: None)
    calls = []

    def response(name, opts):
        assert opts.pop("parcels") == {}
        calls.append((name, opts))
        row = {"hanbang_id": str(len(calls)), "지역": name}
        return [row], {"ok": True, "complete": False, "source_sgg": name, "source_ctpv": "경기도"}

    monkeypatch.setattr(hanbang, "fetch_region_with_status",
                        lambda lat, lng, **kw: response("군포시" if lat == 1 else "구리시", kw))
    monkeypatch.setattr(hanbang, "fetch_named_region_with_status", lambda sido, name, **kw: response(name, kw))
    result = api.hanbang_refresh({})
    assert result["ok"] and result["count"] == 3
    assert calls == [("군포시", {}), ("구리시", {}), ("화성시 효행구", {})]
    assert result["scan"]["buy_max_pages"] == result["scan"]["max_pages"] == hanbang.MAX_PAGES
    assert result["scan"]["buy_only_regions"] == ["구리시", "화성시 효행구"]
    assert json.loads(path.read_text())["listings"][-1]["시그널"] == "WATCH"
    assert not api._hanbang_stale()
    monkeypatch.setattr(api, "_hanbang_buy_targets", lambda: ["구리시", "의왕시"])
    assert not api._hanbang_stale()
    monkeypatch.setattr(api.time, "time", lambda: result["scan"]["attempted_at"] + 601)
    assert api._hanbang_stale()

def test_disclosed_building_number_is_internal_only_and_never_inferred_from_unit():
    from realty_signal.services import complex_identity as ci
    for flag, suffix in (("Y", "102호"), ("N", "102동"), ("Y", "102동 901호"), ("Y", "0102동")):
        raw = _raw(hsmpNm=f"상계주공 {suffix}\n서울 노원구 상계동", bldgAptcmplIndctYn=flag)
        assert "_building_no" not in hanbang.normalize(raw)
    row = hanbang.normalize(_raw(bldgAptcmplIndctYn="Y"))
    assert row["_building_no"] == "102"
    ci.mark_parcels([row], "11350", {"1": "51-2"})
    assert "_building_no" not in row
    assert row["_building_key"] == ci.building_key(row["_parcel_key"], "102동")


def test_layout_peers_separate_from_transactions_and_exclude_self_and_duplicates():
    from realty_signal.services import listing_prices
    def ad(i, **changes):
        item = hanbang.normalize(_raw(i, drcNm="남동", splyArea=112.4, **changes))
        return dict(ref=item, source="hanbang", 유형="일반매물", 지역코드="11350", 지역식별상태="matched",
                    price_kind="asking", 총액=50000+i*1000)
    a = ad(1)
    rest = [ad(2), ad(3), ad(4), ad(4), ad(5, drcCd="03"), ad(6), ad(7), ad(8)]
    rest[4]["ref"]["방향"] = "남"
    rest[5]["ref"]["방수"] = 2
    rest[6]["ref"]["공급면적"] = 112.41
    rest[7]["stale"] = True
    def check(group):
        return listing_prices._attach_asking_comparison([a], [a, *group])[0]["asking_comparison"]
    result = check(rest)
    assert result["표본수"] == 6
    assert result["layout_peers"]["표본수"] == 3 and result["layout_peers"]["중앙값"] == 53000
    assert "layout_peers" not in check(rest[1:])
    assert "layout_peers" not in check([dict(x, location_conflict=True) for x in rest])
    assert property_analysis.snapshot(a)["direction"] == "남동"
    assert property_analysis.snapshot(a)["supply_m2"] == 112.4
    for bad in (84.5, 222, True, "junk", "nan"):
        assert hanbang.normalize(_raw(splyArea=bad))["공급면적"] is None
    assert hanbang.normalize(_raw(drcNm="연락처"))["방향"] is None


def test_development_site_is_never_promoted_to_a_parcel_or_propagated(monkeypatch):
    from realty_signal.services import complex_identity as ci
    raw = [_raw(1, emdLiNm="상계동", lotno="256-1번지 일대", bldgAptcmplIndctYn="Y"), _raw(2)]
    monkeypatch.setattr(hanbang, "_request", lambda *_: {"data": {"a": raw}})
    parcels = {}
    rows, status = hanbang._fetch_pages({"ctpvCdPk": 1, "sggCdPk": 3}, max_pages=1, page_size=10, parcels=parcels)
    ci.mark_parcels(rows, "11350", parcels)
    site = ci.project_key("11350", "상계동", "256-1번지 일원")
    assert site and rows[0]["_project_key"] == site
    assert rows[0]["_building_key"] == ci.building_key(site, "102")
    assert "_project_key" not in rows[1] and not any("_parcel_key" in r for r in rows)
    assert "256-1" not in json.dumps([rows, status])
    assert not ci.project_key("11350", "상계동", "산256-1번지 일원")
    assert not ci.project_key("11350", "상계동", "256-1, 22번지 일대")
    ci.mark_parcels(rows, "11350", {**parcels, "2": "256-1"})
    assert all(r["_parcel_conflict"] and "_project_key" not in r for r in rows)
