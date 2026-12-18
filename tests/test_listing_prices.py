from copy import deepcopy
from datetime import timedelta
import time

import pytest

from realty_signal import db
from realty_signal.services import listing_prices, property_analysis, quote_check
from realty_signal.time_kst import today_kst


def row(area=59, price=50000, **kw):
    return {"key": f"일반매물:{area}", "유형": "일반매물", "단지명": "비교단지", "지역": "노원구",
            "지역코드": "11350", "지역식별상태": "matched", "source": "hanbang", "총액": price,
            "ref": {"전용면적": area, "층": 8}, **kw}


def detail():
    def area(size, price):
        return {"전용㎡": size, "비교거래": {"상태": "관측", "건수": 3,
                "기준일": today_kst().isoformat(), "중앙값": price, "최저": price, "최고": price,
                "층별표본": [{"층": n, "가격": price, "거래월": "2026-09"} for n in [7, 8, 9]]}}
    from realty_signal.ingest.complex import SCHEMA_VERSION
    return {"schema_version": SCHEMA_VERSION, "through_month": today_kst().strftime("%Y-%m"), "identity_status": "single_observed",
            "평형별": [area(59, 50000), area(84, 80000)]}


def test_cached_listing_and_report_use_identical_area_floor_and_source_contract(monkeypatch):
    data = detail()
    db.kv_set("complex:11350:비교단지", data)
    rows = [row(), row(84, 72000)]
    before = deepcopy(rows)
    calls = []
    original = db.kv_get_many
    monkeypatch.setattr(db, "kv_get_many", lambda keys, **kw: calls.append(keys) or original(keys, **kw))
    result = listing_prices.attach(rows)
    assert calls == [["complex:11350:비교단지"]]
    assert rows == before
    assert result[0]["price_comparison"]["호가차이율"] == 0
    assert result[1]["price_comparison"]["호가차이율"] == -10
    for source, enriched in zip(rows, result):
        assert enriched["price_comparison"] == property_analysis.build(source, data)["price"]
        assert enriched["price_comparison"]["price_kind"] == "source_asking"
        assert enriched["price_comparison"]["comparison_version"] == quote_check.VERSION


@pytest.mark.parametrize("case", ["missing", "expired", "old_schema", "bad_json", "old_observation", "other_area", "sparse", "bad_shape"])
def test_bad_cache_never_uses_complex_average_or_hides_listing(case):
    data = detail()
    if case == "old_schema":
        data["schema_version"] = 4
    if case == "old_observation":
        data["평형별"][0]["비교거래"]["기준일"] = (today_kst() - timedelta(days=8)).isoformat()
    if case == "other_area":
        data["평형별"] = data["평형별"][1:]
    if case == "sparse":
        data["평형별"][0]["비교거래"]["층별표본"] = []
    if case == "bad_shape":
        data["평형별"][0]["전용㎡"] = "알 수 없음"
    if case != "missing":
        db.kv_set("complex:11350:비교단지", data)
    if case in {"expired", "bad_json"}:
        c = db.conn()
        try:
            if case == "expired":
                c.execute("UPDATE kv SET ts=?", (time.time() - 8 * 86400,))
            else:
                c.execute("UPDATE kv SET v='not json'")
            c.commit()
        finally:
            c.close()
    result = listing_prices.attach([row()])
    assert len(result) == 1 and result[0]["총액"] == 50000
    assert result[0]["price_comparison"]["상태"] == "보류"
    assert result[0]["price_comparison"]["호가차이율"] is None


def test_unverified_region_is_not_used_as_another_district_cache_key(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "kv_get_many", lambda keys, **kw: calls.extend(keys) or {})
    listing_prices.attach([row(지역코드=None), row(지역식별상태="held"), row(source_conflict=True)])
    assert calls == []


def test_stale_listing_and_conflicting_identity_are_held_in_report_too():
    for source in [row(stale=True), row(source_conflict=True), row(지역식별상태="held")]:
        assert property_analysis.build(source, detail())["price"]["상태"] == "보류"


def test_auction_minimum_is_not_relabelled_as_a_collected_sale_asking():
    result = property_analysis.build(row(유형="경매"), detail())["price"]
    assert result["상태"] == "보류" and result["price_kind"] == "non_sale_price"


def test_list_report_and_discovery_endpoints_share_cached_evidence(monkeypatch):
    from fastapi.testclient import TestClient
    from realty_signal import api, auth
    from realty_signal.ingest import complex as cx

    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "price-owner@example.com")
    token, err = auth.signup("price-owner@example.com", "secret1", accept_tos=True)
    assert err is None
    client = TestClient(api.app)
    client.cookies.set(auth.COOKIE, token)
    import time
    from realty_signal.services import listing_price_history
    now = int(time.time())
    rows = [row(기회도=0, price_kind="asking", fetched_at=now), row(84, 72000, 기회도=0)]
    rows[0]["ref"]["hanbang_id"] = "owner-59"
    listing_price_history.record_source_rows("hanbang", [{**rows[0]["ref"], "호가": 50000, "fetched_at": now}])
    build_calls = []
    def build(kinds, **kw):
        build_calls.append((set(kinds), kw.get("include_private")))
        return rows if kw.get("include_private") and "일반매물" in kinds else []
    monkeypatch.setattr(api, "_build_listings", build)
    monkeypatch.setattr(api, "_attach_card_lines", lambda items, uid: items)
    monkeypatch.setattr(api, "_regime", lambda: {"regions": {}})
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    monkeypatch.setattr(api, "_code_of", lambda region: "11350")
    monkeypatch.setattr(api, "hanbang", lambda: {"state": "ready", "regions": ["노원구"]})
    monkeypatch.setattr(api, "quicksale", lambda: {"state": "empty"})
    monkeypatch.setattr(api, "certified", lambda: {"state": "empty"})
    monkeypatch.setattr(cx, "fetch_complex", lambda *a, **kw: pytest.fail("cache reads must not open trade source"))
    db.kv_set("complex:11350:비교단지", detail())
    listed = client.get("/api/listings/all", params={"types": "일반매물"})
    assert listed.status_code == 200
    assert build_calls == [({"일반매물"}, True)]  # Provider-specific comparisons need no second scan.
    listed_rows = {r["key"]: r for r in listed.json()["listings"]}
    compact = client.get("/api/listings/all", params={"types": "일반매물", "view":"card"})
    assert compact.status_code == 200 and compact.headers["cache-control"] == "private, no-store"
    for card in compact.json()["listings"]:
        complete = listed_rows[card["key"]]["price_comparison"]
        assert "안내" in complete and "안내" not in card["price_comparison"]
        assert card["price_comparison"]["호가차이율"] == complete["호가차이율"]
    prices = {key: r["price_comparison"] for key, r in listed_rows.items()}
    assert [prices[r["key"]]["호가차이율"] for r in rows] == [0, -10]
    for r in rows:
        report = client.get("/api/v2/listings/report", params={"key": r["key"]})
        assert report.status_code == 200
        assert "asking_history" not in listed_rows[r["key"]]
        if r is rows[0]:
            assert report.json()["subject"]["asking_history"][0]["asking_manwon"] == 50000
        else:
            assert "asking_history" not in report.json()["subject"]
        assert report.json()["price"] == prices[r["key"]]
        assert report.json()["subject"]["asking_comparison"] == listed_rows[r["key"]]["asking_comparison"]
        assert report.json()["subject"]["price_reduction"] == listed_rows[r["key"]]["price_reduction"]
        assert report.headers["cache-control"] == "private, no-store"
    discovered = client.post("/api/v2/discovery", json={})
    assert discovered.status_code == 200
    items = [item for group in discovered.json()["groups"].values() for item in group]
    assert len(items) == 2
    assert all(item["listing"]["price_comparison"] == prices[item["listing"]["key"]] for item in items)


def test_bulk_cache_reads_are_chunked_read_only_and_tolerate_one_broken_entry(monkeypatch):
    for i in range(405):
        db.kv_set(f"test:{i}", {"index": i})
    before = db.DB.read_bytes()
    statements = []
    original = db.conn
    def connected():
        c = original()
        c.set_trace_callback(statements.append)
        return c
    monkeypatch.setattr(db, "conn", connected)
    rows = db.kv_get_many([f"test:{i}" for i in range(405)] * 2, max_age=60)
    assert len(rows) == 405
    assert len([s for s in statements if s.startswith("SELECT k,v,ts")]) == 2
    assert db.DB.read_bytes() == before


def test_cache_failure_keeps_all_source_rows(monkeypatch):
    monkeypatch.setattr(db, "kv_get_many", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("cache down")))
    rows = listing_prices.attach([row(), row(84, 80000)])
    assert len(rows) == 2 and all(r["price_comparison"]["상태"] == "보류" for r in rows)


def asking_row(source_id, price, *, source="hanbang", area=59, complex_id="c-1", **kw):
    provider_id = "hanbang_id" if source == "hanbang" else "naver_id"
    complex_field = "hanbang_complex_id" if source == "hanbang" else "complex_no"
    return {"key": f"{source}:{source_id}", "유형": "일반매물" if source == "hanbang" else "급매",
            "단지명": "비교단지", "지역코드": "11350", "지역식별상태": "matched",
            "source": source, "price_kind": "asking", "총액": price,
            "ref": {provider_id: source_id, complex_field: complex_id, "전용면적": area}, **kw}


def test_current_asking_comparison_is_same_provider_verified_complex_and_exact_area_only():
    target = asking_row("target", 48000)
    peers = [asking_row(f"peer-{i}", price) for i, price in enumerate([50000, 52000, 55000, 60000])]
    peers += [asking_row("other-area", 30000, area=84),
              asking_row("other-complex", 10000, complex_id="c-2"),
              asking_row("other-source", 10000, source="baroezip")]
    result = listing_prices._attach_asking_comparison([target], [target, *peers])[0]["asking_comparison"]
    assert result["상태"] == "관측비교"
    assert result["표본수"] == 4
    assert result["중앙값"] == 53500
    assert result["호가차이율"] == -10.3
    assert result["공급사"] == "hanbang"
    assert result["price_kind"] == "source_asking_sample"


def test_asking_comparison_excludes_exact_source_identity_when_prices_repeat():
    target = asking_row("target", 50000)
    peers = [asking_row("a", 50000), asking_row("b", 50000),
             asking_row("c", 55000), asking_row("d", 60000)]
    result = listing_prices._attach_asking_comparison([target], [target, *peers])[0]["asking_comparison"]
    assert result["상태"] == "관측비교"
    assert result["표본수"] == 4
    assert result["중앙값"] == 52500
    assert result["호가차이율"] == -4.8


@pytest.mark.parametrize("target_update", [
    {"지역식별상태": "held"}, {"source_conflict": True}, {"stale": True},
    {"degraded": True}, {"지역코드": ""}, {"price_kind": "unknown"},
])
def test_unverified_or_stale_listing_is_not_compared_to_asking_sample(target_update):
    target = asking_row("target", 48000, **target_update)
    peers = [asking_row(f"peer-{i}", price) for i, price in enumerate([50000, 52000, 55000])]
    evidence = listing_prices._attach_asking_comparison([target], [target, *peers])[0]["asking_comparison"]
    assert evidence["상태"] == "보류" and evidence["중앙값"] is None


def test_asking_comparison_requires_three_distinct_other_listings_and_valid_identity():
    target = asking_row("target", 48000)
    peers = [asking_row("peer", 50000), asking_row("peer", 51000), asking_row("second", 52000),
             asking_row("stale", 10000, stale=True)]
    evidence = listing_prices._attach_asking_comparison([target], [target, *peers])[0]["asking_comparison"]
    assert evidence["상태"] == "보류" and evidence["표본수"] == 0
    missing_id = asking_row("", 50000)
    evidence = listing_prices._attach_asking_comparison([target], [target, missing_id])[0]["asking_comparison"]
    assert evidence["상태"] == "보류"


def test_assembled_sale_updates_on_evidence_change_without_source_file_change(monkeypatch):
    from realty_signal import api

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(api, "_listing_assembly_cache", {})
    calls = []

    def build(*args, **kwargs):
        calls.append(1)
        return [row()]

    monkeypatch.setattr(api, "_build_listings", build)
    kinds = {"일반매물", "급매", "찐매물"}

    def comparison():
        listings, _ = api._assembled_listings(kinds, True)
        return listings[0]["price_comparison"]

    assert comparison()["상태"] == "보류"
    db.kv_set("unrelated", 1)
    assert comparison()["상태"] == "보류" and len(calls) == 1
    db.kv_set("complex:11350:비교단지", detail())
    assert comparison()["호가차이율"] == 0
    db.kv_set("complex:11350:비교단지", {"status": "ambiguous"})
    assert comparison()["상태"] == "보류" and len(calls) == 3



def test_report_cash_matches_compare_and_holds_when_evidence_missing(monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from realty_signal import api, auth, buying_power
    from realty_signal.services import market_data as md

    monkeypatch.setattr(md, "kb", lambda: SimpleNamespace(
        codes={"노원구": "1135000000"}, regions=["노원구"], identity_verified=True))
    monkeypatch.setenv("PERSONAL_LISTING_EMAIL", "owner@example.com")
    token, err = auth.signup("owner@example.com", "secret1", accept_tos=True)
    assert err is None
    client = TestClient(api.app)
    client.cookies.set(auth.COOKIE, token)
    profile = {"가용자본": 30000, "연소득": 9000, "매수지역코드": "kb:1135000000", "매수지역": "노원구"}
    profile["매수력"] = buying_power.statement(buying_power.params_from_profile(profile))
    db.profile_set(auth.current_user(token)["id"], profile)
    home = row(95)
    monkeypatch.setattr(property_analysis, "resolve", lambda *a, **kw: home)
    monkeypatch.setattr(api, "complex_detail", lambda *a, **kw: detail())
    def report():
        return client.get("/api/v2/listings/report", params={"key": home["key"]}).json()
    forecast = report()["finance"]
    expected = client.post("/api/buying-power/compare", json={"homes": [
        {"region": "노원구", "price": 50000, "exclusive_m2": 95}]}).json()["homes"][0]
    for field in ["cash", "monthly", "monthly_plus_one", "shortfall", "monthly_limit", "loan"]:
        assert forecast[field] == expected[field]
    for key, value in [("stale", True), ("source_conflict", True), ("지역식별상태", "held"), ("ref", {})]:
        home = {**row(95), key: value}
        assert report()["finance"] is None


def _priced_home():
    this_month = today_kst().replace(day=1)
    previous = (this_month - timedelta(days=1)).strftime("%Y-%m")
    samples = [{"층": 8, "거래월": previous if i < 2 else this_month.strftime("%Y-%m"),
                "가격": val, "준공연도": 2006}
               for i, val in enumerate((41000, 48000, 50000, 52000, 71000))]
    data = {**detail(), "exact_name": True}
    data["평형별"][0]["비교거래"].update(건수=5, 층별표본=samples)
    home = asking_row("target", 47500, fetched_at=time.time())
    home["ref"]["층"] = 8
    peers = [asking_row(f"peer-{i}", 50000, fetched_at=time.time()) for i in range(3)]
    return data, home, peers


def test_price_band_and_candidate_match_the_report_without_forcing_a_sale_label():
    data, home, peers = _priced_home()
    db.kv_set("complex:11350:비교단지", data)
    item = listing_prices.attach([home], cohort_rows=[home, *peers])[0]
    band = item["price_comparison"]["가격대"]
    assert band == {"하단":48000, "상단":52000, "거래월수":2, "준공연도":2006}
    assert item["price_screen"]["candidate"] and item["유형"] == "일반매물"
    report = property_analysis.build(item, data)
    assert report["listing"]["price_screen"] == item["price_screen"]
    assert report["price"] == item["price_comparison"]
    assert property_analysis.build(item, None)["listing"]["price_screen"] is None
    assert not listing_prices.attach([home], cohort_rows=peers[:2])[0].get("price_screen")
    drop = {"상태":"수집호가인하관측","현재호가":47500,"이전호가":50000}
    assert property_analysis.build({**home, "price_reduction":drop}, data)["listing"]["price_screen"]
    drop["현재호가"] = 47000
    assert not property_analysis.build({**home,"price_reduction":drop},data)["listing"]["price_screen"]


@pytest.mark.parametrize("case", ["above_cut", "not_below_quartile", "wrong_year", "missing_year",
                                  "one_month", "floor", "missing_floor", "stale", "preserved",
                                  "degraded", "refresh_failed", "fuzzy", "peer_other_area"])
def test_price_screen_rejects_weak_evidence(case):
    data, home, peers = _priced_home()
    samples = data["평형별"][0]["비교거래"]["층별표본"]
    if case == "above_cut":
        home["총액"] += 1
    elif case == "not_below_quartile":
        samples[1]["가격"] = 47500
    elif case in ("wrong_year","missing_year"):
        samples[0]["준공연도"] = 2009 if case == "wrong_year" else None
    elif case == "one_month":
        for s in samples:
            s["거래월"] = samples[0]["거래월"]
    elif case == "floor":
        samples[0]["층"] = 11
    elif case == "missing_floor":
        home["ref"]["층"] = None
    elif case == "fuzzy":
        data["exact_name"] = False
    elif case == "peer_other_area":
        peers[0]["ref"]["전용면적"] = 84
    else:
        home[case] = True
    db.kv_set("complex:11350:비교단지", data)
    item = listing_prices.attach([home], cohort_rows=peers)[0]
    assert not item.get("price_screen")
    assert not property_analysis.build(item, data)["listing"]["price_screen"]


def test_recent_three_months_only_with_sufficient_floor_matches():
    data, _, _ = _priced_home()
    rows = data["평형별"][0]["비교거래"]["층별표본"]
    older = (today_kst().replace(day=1) - timedelta(days=100)).strftime("%Y-%m")
    rows[0]["거래월"] = rows[1]["거래월"] = older
    price = quote_check.assess(data, asking=47500, exclusive_m2=59, floor=8)
    assert (price["비교개월"], price["표본수"], price["중앙값"]) == (3, 3, 52000)
    assert price["가격대"] is None
    rows[2]["거래월"] = older
    price = quote_check.assess(data, asking=47500, exclusive_m2=59, floor=8)
    assert (price["비교개월"], price["표본수"], price["중앙값"]) == (6, 5, 50000)
    rows[2]["거래월"] = "2099-01"
    assert quote_check.assess(data, asking=47500, exclusive_m2=59, floor=8)["상태"] == "보류"


def test_asking_peers_use_fine_area_while_legacy_raw_trades_keep_their_original_bucket():
    target = asking_row("self", 42000, area=73.55)
    peers = [asking_row(f"other-{i}", 50000 + i, area=area)
             for i, area in enumerate([73.55, 73.551, 73.554, 73.555, 73.56, 73.6, 73.47])]
    compared = listing_prices._attach_asking_comparison([target], [target, *peers])[0]
    assert compared["asking_comparison"]["중앙값"] == 50001
    assert compared["asking_comparison"]["표본수"] == 3
    data = detail()
    data["평형별"][0]["전용㎡"] = 73.6
    assert property_analysis.build(row(73.55), data)["price"]["중앙값"] == 50000
    assert property_analysis.build(row(73.47), data)["price"]["중앙값"] is None
    for bad in [True, "NaN", "Inf", -1]:
        assert listing_prices._asking_group(asking_row("a", 45000, area=bad)) is None
    for invalid in ["000", "null", 0, True]:
        assert listing_prices._asking_group(asking_row("a", 45000, complex_id=invalid)) is None


def test_report_trades_are_the_selected_window_and_kst_day():
    from datetime import datetime, timezone
    data, home, _ = _priced_home()
    samples = data["평형별"][0]["비교거래"]["층별표본"]
    for sample in samples[:2]:
        sample["거래월"] = (today_kst().replace(day=1) - timedelta(days=100)).strftime("%Y-%m")
    home["fetched_at"] = datetime(2026, 12, 17, 15, 20, tzinfo=timezone.utc).timestamp()
    report = property_analysis.build(home, data)
    assert report["listing"]["collected_at"] == "2026-12-18"
    assert report["price"]["비교개월"] == 3
    assert len(report["trades"]) == report["price"]["표본수"] == 3
    assert sorted(t["price_manwon"] for t in report["trades"]) == [50000, 52000, 71000]
    for floor in (True, -1, "잘못된 층"):
        home["ref"]["층"] = floor
        assert property_analysis.build(home, data)["price"]["상태"] == "보류"


def test_different_dong_or_partial_name_never_compares():
    data = dict(detail(), trade_dong="하계동")
    assert property_analysis.build(row(동="상계동"), data)["price"]["상태"] == "보류"
    assert property_analysis.build(row(동="하계동"), data)["price"]["상태"] == "관측비교"
    assert property_analysis.build(row(), dict(data, exact_name=False))["price"]["상태"] == "보류"


@pytest.mark.parametrize("listed,observed,matched", [
    ("남양읍", "남양읍 남양리", True), ("봉담읍", "봉담읍 와우리", True),
    ("비봉면", "비봉면  양노리", True), ("봉담읍", "봉담읍", True),
    ("신남양읍", "남양읍 남양리", False), ("남양읍", "신남양읍 남양리", False),
    ("남양읍", "남양읍 남양동", False), ("남양읍", "남양읍 남양리 1", False),
    ("상계동", "상계동 다른리", False), ("봉담읍 수영리", "봉담읍 와우리", False),
])
def test_exact_township_can_have_a_more_precise_official_village(listed, observed, matched):
    data = dict(detail(), trade_dong=observed, exact_name=True)
    result = property_analysis.build(row(동=listed), data)["price"]
    assert (result["상태"] == "관측비교") is matched
    assert property_analysis.build(row(동=listed), dict(data, exact_name=False))["price"]["상태"] == "보류"


def test_checked_district_without_exact_home_is_distinct_from_no_source():
    from realty_signal.ingest import complex as cx
    source = row()
    assert "준비되지" in listing_prices.attach([source])[0]["price_comparison"]["이유"]
    book = {"schema_version": cx.SCHEMA_VERSION, "code": "11350", "through_month": today_kst().strftime("%Y-%m"),
            "homes": {}}
    db.kv_set(cx.listing_prices_key("11350"), book)
    price = listing_prices.attach([source])[0]["price_comparison"]
    assert "같은 단지로 확인된 거래" in price["이유"] and price["중앙값"] is None
    assert property_analysis.build(source, {"status":"unavailable"})["price"] == price
    db.kv_set(cx.listing_prices_key("11350"), {**book, "through_month":"2001-01"})
    assert "준비되지" in listing_prices.attach([source])[0]["price_comparison"]["이유"]


@pytest.mark.parametrize("age", [0, 8 * 86400])
def test_legacy_ambiguous_detail_vetoes_shorter_snapshot_without_reusing_prices(age):
    from contextlib import closing
    from realty_signal.ingest import complex as cx
    source = row()
    key = "complex:11350:비교단지"
    previous = {**detail(), "schema_version":6, "identity_status":"ambiguous", "status":"ambiguous"}
    db.kv_set(key, previous)
    if age:
        with closing(db.conn()) as c, c:
            c.execute("UPDATE kv SET ts=? WHERE k=?", (time.time()-age, key))
        assert db.kv_get_many([key], max_age=86400) == {}
        assert db.kv_get_many([key], max_age=86400, keep_identity_holds=True) == {
            key: {"identity_status":"ambiguous"}}
    db.kv_set(cx.listing_prices_key("11350"), {**detail(), "code":"11350",
              "homes":{"비교단지":{**detail(), "단지명":"비교단지"}}})
    card = listing_prices.attach([source])[0]["price_comparison"]
    report = property_analysis.build(source, {**previous, "status":"stale", "degraded":True})
    assert card == report["price"] and card["evidence_status"] == "ambiguous"
    assert not report["trades"] and not card["중앙값"] and "여러 단지" in card["이유"]
    db.kv_set(key, detail())
    assert listing_prices.attach([source])[0]["price_comparison"]["상태"] == "관측비교"
