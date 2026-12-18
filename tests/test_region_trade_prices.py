"""Regional price comparison uses verified MOLIT sales, never locality proxies."""

import xml.etree.ElementTree as ET

from realty_signal import api
from realty_signal.ingest import complex, complex_grade


def _deal(area: str, amount: str, month: str = "9"):
    return ET.fromstring(f"<item><excluUseAr>{area}</excluUseAr>"
                       f"<dealAmount>{amount}</dealAmount><dealYear>2026</dealYear>"
                       f"<dealMonth>{month}</dealMonth></item>")


def test_same_area_band_and_minimum_sample(monkeypatch):
    rows = [_deal("84.1", "80,000"), _deal("83.9", "81,000"),
            _deal("84", "82,000"), _deal("79", "83,000"),
            _deal("89", "84,000"), _deal("59", "50,000"),
            _deal("95", "90,000"), _deal("84", "bad")]
    monkeypatch.setattr(complex, "_items_parallel", lambda *_a: rows)
    found = complex_grade.region_trade_prices("11350", "test-key", 84)
    assert found["status"] == "ready"
    assert found["count"] == 5
    assert found["median_manwon"] == 82000
    assert found["area_band_m2"] == [79, 89]
    assert found["observed_months"] == ["2026-09", "2026-09"]
    sparse = complex_grade.region_trade_prices("11350", "test-key", 59)
    assert sparse["status"] == "insufficient_sample"
    assert sparse["count"] == 1 and sparse["median_manwon"] is None


def test_identity_gate_and_cached_observed_sample(monkeypatch):
    cache = {}
    monkeypatch.setattr(api.db, "kv_get", lambda key, max_age=None: cache.get(key))
    monkeypatch.setattr(api.db, "kv_set", lambda key, value: cache.__setitem__(key, value))
    monkeypatch.setattr(api.md, "current_region_identity", lambda ref: {
        "region_id": ref, "code": "1135000000", "name": "노원구"} if ref == "kb:1135000000" else None)
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api.config, "public_data_key", lambda: "test-key")
    calls = []
    def collect(code, key, area):
        calls.append((code, key, area))
        return {"status": "ready", "count": 7, "median_manwon": 80000,
                "observed_months": ["2026-04", "2026-09"]}
    monkeypatch.setattr(complex_grade, "region_trade_prices", collect)
    assert api.region_trade_prices("중구")["status"] == "region_unverified"
    assert api.region_trade_prices("kb:1135000000", 30)["status"] == "unsupported_area"
    first = api.region_trade_prices("kb:1135000000", 84)
    assert first["source"] == "국토교통부 아파트 매매 실거래 공개자료"
    assert api.region_trade_prices("kb:1135000000", 84) == first
    assert calls == [("11350", "test-key", 84)]


def test_source_failure_is_not_zero_trades(monkeypatch):
    monkeypatch.setattr(api.md, "current_region_identity", lambda ref: {
        "region_id": ref, "code": "1135000000", "name": "노원구"})
    monkeypatch.setattr(api.db, "kv_get", lambda *_a, **_k: None)
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api.config, "public_data_key", lambda: "test-key")
    def fail(*_a):
        raise complex.SourceUnavailable("secret detail")
    monkeypatch.setattr(complex_grade, "region_trade_prices", fail)
    result = api.region_trade_prices("kb:1135000000", 59)
    assert result["status"] == "source_unavailable"
    assert "secret detail" not in str(result)


def test_price_comparison_route_is_registered():
    from realty_signal.routes.complex import router
    assert any(getattr(route, "path", None) == "/api/region-trade-prices/{region_ref}"
               for route in router.routes)


def test_authenticated_query_area_reaches_handler(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from realty_signal import auth, db

    monkeypatch.setattr(db, "DB", tmp_path / "app.db")
    db._migrated[0] = False
    for key in ("INVITE_CODES", "STUDENT_ALLOWLIST", "RAILWAY_ENVIRONMENT", "APP_ENV"):
        monkeypatch.delenv(key, raising=False)
    token, error = auth.signup("price@example.com", "secret1", accept_tos=True)
    assert error is None
    client = TestClient(api.app)
    assert client.get("/api/district-atlas?sido=11&area=59").status_code == 401
    client.cookies.set(auth.COOKIE, token)
    assert client.get("/api/district-atlas?sido=11&area=60").status_code == 422
    assert client.get("/api/district-atlas?sido=00&area=84").status_code == 422
    monkeypatch.setattr(api, "region_trade_prices", lambda ref, area: {"region_ref": ref, "area": area})
    response = client.get("/api/region-trade-prices/kb%3A1135000000?area=84")
    assert response.status_code == 200, response.text
    assert response.json() == {"region_ref": "kb:1135000000", "area": 84}
    assert client.get("/api/region-trade-prices/kb%3A1135000000?area=59").json()["area"] == 59
    assert client.get("/api/region-trade-prices/kb%3A1135000000?area=invalid").status_code == 422


def test_district_candidates_only_count_brokered_sales_at_one_address(monkeypatch):
    def sale(name, amount, *, land="19", size="84", method="중개거래"):
        row = _deal(size, str(amount))
        for tag, value in (("aptNm", name), ("umdNm", "상계동"), ("jibun", land),
                           ("dealingGbn", method)):
            ET.SubElement(row, tag).text = value
        return row

    rows = ([sale("푸른집", x) for x in (78000, 80000, 85000)]
            + [sale("바다", 60000) for _ in range(4)]
            + [sale("동명", 70000) for _ in range(3)]
            + [sale("거래부족", 85000) for _ in range(2)]
            + [sale("동명", 30000, land="20", size="59"),
               sale("푸른집", 40000, size="59"), sale("푸른집", 93000, method="직거래"),
               sale("거래부족", 55000, method="")])
    monkeypatch.setattr(complex, "_items_parallel", lambda *_: rows)
    result = complex_grade.region_trade_prices("11350", "test-key", 84)
    assert result["complexes"] == [
        {"name": "바다", "dong": "상계동", "count": 4, "median_manwon": 60000},
        {"name": "푸른집", "dong": "상계동", "count": 3, "median_manwon": 80000},
    ]


def test_atlas_filters_area_district_type_cancellations_and_months(monkeypatch):
    from datetime import date
    from realty_signal import time_kst

    months = ["202610", "202609", "202608", "202607", "202606", "202605"]
    monkeypatch.setattr(time_kst, "transaction_months", lambda n: months[:n])
    monkeypatch.setattr(time_kst, "today_kst", lambda: date(2026, 10, 17))

    def sale(area="59.99", month="10", day="7", code="11350", kind="중개거래", cancel=""):
        row = _deal(area, "50,000", month)
        for tag, value in (("sggCd", code), ("dealDay", day), ("dealingGbn", kind), ("cdealType", cancel)):
            ET.SubElement(row, tag).text = value
        return row

    excluded = [sale("60"), sale("57.99"), sale(kind="직거래"), sale(cancel="O"),
                sale(code="11110"), sale(day="18"), sale(month="9", day="31"), sale(month="4")]

    def sample(items):
        return complex_grade.region_trade_prices("11350", "unused", 59, items=items)["atlas"]

    rows = [sale("58")] * 9 + excluded
    assert sample(rows)["median_manwon"] is None
    across = sample(rows + [sale(month="9")])
    assert across["count"] == 10 and across["median_manwon"] == 50000
    assert all(c["median_manwon"] is None for c in across["monthly"])
    within = sample(rows + [sale()])
    assert within["monthly"][-1] == {"month": "202610", "count": 10, "median_manwon": 50000}


def test_atlas_only_exposes_verified_current_cached_aggregates(monkeypatch):
    from types import SimpleNamespace
    from realty_signal import db, time_kst
    from realty_signal.routes import complex as routes
    from realty_signal.services import market_data as md
    from realty_signal.services.complex_prefetch import prices_key

    months = ["202610", "202609", "202608", "202607", "202606", "202605"]
    monkeypatch.setattr(time_kst, "transaction_months", lambda n: months[:n])
    codes = {"서울": "1100000000", "노원구": "1135000000", "경기": "4100000000",
             "지역A": "1111000000", "지역B": "1111000000"}
    kb = SimpleNamespace(identity_verified=True, regions=list(codes), codes=codes)
    monkeypatch.setattr(md, "kb", lambda: kb)
    bars = [{"month": m, "count": 2, "median_manwon": 99, "extra": "excluded"} for m in months[::-1]]
    from datetime import timedelta
    # Still visible late in the daily preparation cycle, with the actual timestamp.
    stamp = time_kst.now_kst() - timedelta(hours=21)
    row = {"region_id": "kb:1135000000", "area": 59, "status": "ready",
           "computed_at": stamp.isoformat(),
           "requested_months": ["202605", "202610"],
           "atlas": {"count": 12, "median_manwon": 50000, "monthly": bars, "extra": "excluded"}}

    def read(keys, *, max_age):
        assert keys == [prices_key("11350", 59, "202610")] and max_age == 86400
        return {keys[0]: row}

    monkeypatch.setattr(db, "kv_get_many", read)
    result = routes.district_atlas("11", 59)
    assert result["months"] == months[::-1]
    assert result["rows"]["kb:1135000000"]["median_manwon"] == 50000
    assert result["rows"]["kb:1135000000"]["computed_at"] == stamp.isoformat()
    assert "excluded" not in str(result)
    assert all(v["median_manwon"] is None for v in result["rows"]["kb:1135000000"]["monthly"])
    for field, value in [("computed_at", (stamp - timedelta(hours=4)).isoformat()),
                         ("computed_at", "unavailable"), ("status", "stale"), ("area", 84), ("region_id", "kb:1111000000"),
                         ("requested_months", ["202604", "202609"])]:
        original, row[field] = row[field], value
        assert not routes.district_atlas("11", 59)["rows"]
        row[field] = original
    bars.reverse()
    assert not routes.district_atlas("11", 59)["rows"]
    kb.identity_verified = False
    assert not routes.district_atlas("11", 59)["rows"]


def test_rank_math_uses_true_median_equal_ranks_and_unambiguous_complex_names(monkeypatch):
    rows = [("주공10", 4000), ("주공1", 4000), ("한빛A", 2000), ("한빛B", 1000)]
    monkeypatch.setattr(complex_grade, "_collect", lambda *a: rows)
    grades = complex_grade.region_grades("11350", "key")
    assert complex_grade.region_median_pyeong("11350", "key") == 3000
    assert [g["중앙대비"] for g in grades] == [33, 33, -33, -67]
    assert grades[0]["급지"] == grades[1]["급지"] and grades[1]["상위"] == 0
    assert complex_grade.grade_in_region("주공1아파트", grades) == grades[1]
    assert complex_grade.grade_in_region("주공", grades) is None
    assert complex_grade.grade_in_region("한빛B", grades) == grades[3]
    assert complex_grade.grade_in_region("한빛A", grades + [grades[2]]) is None


def test_rank_rejects_non_finite_invalid_and_ambiguous_complex_data(monkeypatch):
    import pytest
    def deal(name, seq, amount, area="84", district="11350"):
        node = _deal(area, amount)
        for k, value in [("aptNm",name), ("aptSeq",seq), ("sggCd",district)]:
            ET.SubElement(node, k).text = value
        return node
    rows = [deal("단지A", "1", "80,000"), deal("단지A", "1", "-12000"), deal("단지A", "1", "90000", "nan"),
            deal("단지B", "2", "60000"), deal("동명", "3", "90000"), deal("동명", "4", "40000"),
            deal("미확인", "", "10")]
    monkeypatch.setattr(complex, "_items", lambda *a: rows)
    ranked = complex_grade.region_grades("11350", "key", months=1)
    assert [r["단지"] for r in ranked] == ["단지A","단지B"]
    assert ranked[0]["평단가"] == round(80000 / (84 / 3.3058))
    rows.append(deal("타지역", "1", "70000", district="11680"))
    with pytest.raises(complex.SourceUnavailable, match="district"):
        complex_grade.region_grades("11350", "key", months=1)
