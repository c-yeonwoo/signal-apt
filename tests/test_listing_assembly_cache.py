"""매물 목록은 원본 파일이 그대로면 다시 조립하지 않고, 경매 갱신은 응답을 막지 않는다."""

import os
import time

from realty_signal import api, auction
from realty_signal.brain import ranking
from realty_signal.ingest import external
from realty_signal.routes import auction as auction_routes


def _row():
    return {"유형": "경매", "단지명": "가", "지역": "노원구", "시그널": "HELD",
            "기회도": 3, "key": "경매:1", "총액": 1, "ref": {}, "원시시그널": "BUY"}


def _quiet(monkeypatch, build):
    monkeypatch.setattr(api, "_build_listings", build)
    monkeypatch.setattr(api, "_personal_listings_allowed", lambda **_kwargs: False)
    monkeypatch.setattr(api, "_uid", lambda _request: None)
    monkeypatch.setattr(api, "_attach_card_lines", lambda items, _uid: items)
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-10-05")
    monkeypatch.setattr(api, "_data_age_days", lambda: 1)
    monkeypatch.setattr(ranking, "engagement_scores", lambda **_kwargs: {})
    monkeypatch.setattr(external, "schedule_hank_refresh", lambda: None)


def test_assembled_listings_reuse_until_a_source_file_changes(monkeypatch, tmp_path):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    api._listing_assembly_cache.clear()
    hank = tmp_path / "hank.json"
    hank.write_text("{}")
    monkeypatch.setattr(external, "cache_path", lambda: hank)
    calls = []

    def build(kinds, include_private=False):
        calls.append(sorted(kinds))
        return [_row()]

    _quiet(monkeypatch, build)
    try:
        first = api.listings_all(None, "경매")
        second = api.listings_all(None, "경매")
        assert calls == [["경매"]]
        assert first["listings"][0]["단지명"] == second["listings"][0]["단지명"] == "가"
        assert "원시시그널" not in first["listings"][0]
        first["listings"][0]["단지명"] = "바뀜"
        assert api.listings_all(None, "경매")["listings"][0]["단지명"] == "가"
        os.utime(hank, (time.time() + 5, time.time() + 5))
        api.listings_all(None, "경매")
        assert calls == [["경매"], ["경매"]]
    finally:
        api._listing_assembly_cache.clear()


def test_warm_cache_expires_carried_quotations_without_a_file_change(monkeypatch):
    now = 1_800_000_000
    row = {"source": "baroezip", "preserved": True, "fetched_at": now - 7 * 86400}
    calls = []
    def assemble(*args):
        calls.append(1)
        return ([row], 1) if len(calls) == 1 else ([], 0)
    monkeypatch.setattr(api.time, "time", lambda: now)
    monkeypatch.setattr(api, "_listing_assembly_key", lambda *_: ("test",))
    monkeypatch.setattr(api, "_listing_assembly_cache", {})
    monkeypatch.setattr(api, "_assemble_listings", assemble)
    assert api._assembled_listings({"급매"}, True) == ([row], 1)
    assert api._assembled_listings({"급매"}, True) == ([row], 1)
    now += 1
    assert api._assembled_listings({"급매"}, True) == ([], 0)


def test_presale_and_redev_lists_are_rebuilt_every_read(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    api._listing_assembly_cache.clear()
    calls = []

    def build(kinds, include_private=False):
        calls.append(sorted(kinds))
        return [{**_row(), "유형": "청약", "key": "청약:1"}]

    _quiet(monkeypatch, build)
    try:
        api.listings_all(None, "청약")
        api.listings_all(None, "재건축")
        api.listings_all(None, "청약")
        assert calls == [["청약"], ["재건축"], ["청약"]]
    finally:
        api._listing_assembly_cache.clear()


def test_card_view_skips_unused_decision_envelope_without_changing_default(monkeypatch):
    _quiet(monkeypatch, lambda *_args, **_kwargs: [_row()])
    calls = []

    def annotate(rows, _uid):
        calls.append(1)
        return [{**row, "decision": {"id": "detail"}, "lines": {"cash": "detail"}}
                for row in rows]

    monkeypatch.setattr(api, "_attach_card_lines", annotate)
    compact = api.listings_all(None, "경매", view="card")["listings"][0]
    full = api.listings_all(None, "경매")["listings"][0]
    assert calls == [1]
    assert "decision" not in compact and "lines" not in compact
    assert compact["시그널"] == full["시그널"] == "HELD"
    assert compact["key"] == full["key"]
    assert full["decision"]["id"] == "detail"


def test_unified_listing_api_does_not_rank_auction_against_sale_or_presale(monkeypatch):
    from realty_signal.services import listing_refresh

    _quiet(monkeypatch, lambda *_args, **_kwargs: [])
    monkeypatch.setattr(listing_refresh, "schedule", lambda *_args, **_kwargs: None)
    rows = [{**_row(), "유형": kind, "key": f"{kind}:{score}", "기회도": score}
            for kind, score in (("경매", 99), ("급매", 5), ("청약", 85),
                                ("일반매물", 25), ("재건축", 90))]
    monkeypatch.setattr(api, "_assembled_listings", lambda *_args: (rows, len(rows)))
    out = api.listings_all(None, "경매,급매,청약,일반매물,재건축", view="card")
    assert [row["유형"] for row in out["listings"]] == [
        "일반매물", "급매", "청약", "경매", "재건축"]


def test_hank_refresh_stays_off_the_listing_response(monkeypatch):
    called = []
    monkeypatch.setattr(external, "hank_due", lambda path=None: True)
    monkeypatch.setattr(external, "refresh_hank_cache", lambda *args, **kwargs: called.append(1))
    external.schedule_hank_refresh()
    assert called == []

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    external._REFRESH_RUNNING = False
    external.schedule_hank_refresh()
    deadline = time.time() + 2
    while not called and time.time() < deadline:
        time.sleep(0.02)
    assert called == [1]


def test_auction_screen_does_not_wait_for_hank(monkeypatch):
    seen = []
    monkeypatch.setattr(external, "schedule_hank_refresh", lambda: seen.append("sched"))
    monkeypatch.setattr(external, "ensure_hank_cache", lambda: seen.append("block"))
    monkeypatch.setattr(api, "_auction_signal_map", lambda: {})
    monkeypatch.setattr(api, "_regime", lambda: {"regions": {}})
    monkeypatch.setattr(auction, "load", lambda: [])
    monkeypatch.setattr(external, "read_hank_cards", lambda: [])
    auction_routes.auction_listings()
    assert seen == ["sched"]


def test_warm_sale_and_readers_build_once_and_keep_personal_data_separate(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release = Event(), Event()
    calls = []
    kinds = {"일반매물", "급매", "찐매물"}

    def build(types, include_private):
        assert types == kinds
        calls.append(include_private)
        started.set()
        assert release.wait(4)
        return ([{"key": "일반매물:1"}], 1) if include_private else ([], 0)

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(api.config, "personal_listing_email", lambda: "owner@example.com")
    monkeypatch.setattr(api.store, "CACHE_FILE", tmp_path / "kb")
    monkeypatch.setattr(api, "HANBANG_FILE", tmp_path / "sale")
    api.store.CACHE_FILE.touch()
    api.HANBANG_FILE.touch()
    monkeypatch.setattr(api, "_listing_assembly_cache", {})
    monkeypatch.setattr(api, "_assemble_listings", build)
    with ThreadPoolExecutor(max_workers=4) as pool:
        warm = pool.submit(api._warm_sale_model)
        assert started.wait(4)
        reads = [pool.submit(api._assembled_listings, kinds, True) for _ in range(3)]
        release.set()
        warm.result()
        rows = [read.result()[0][0] for read in reads]
    assert calls == [True]
    rows[0]["budget_fit"] = "personal"
    assert "budget_fit" not in rows[1]
    assert "budget_fit" not in api._assembled_listings(kinds, True)[0][0]
    assert api._assembled_listings(kinds, False) == ([], 0)
    api.db.kv_set("complex:11350:x", {})
    api._assembled_listings(kinds, True)
    assert calls == [True, False, True]


def test_warm_sale_skips_missing_data_and_unconfigured_owner(monkeypatch, tmp_path):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    calls = []
    monkeypatch.setattr(api, "_assembled_listings", lambda *a, **kw: calls.append(kw))
    monkeypatch.setattr(api.store, "CACHE_FILE", tmp_path / "kb")
    for name in ("HANBANG_FILE", "QUICKSALE_FILE", "CERTIFIED_FILE"):
        monkeypatch.setattr(api, name, tmp_path / name)
    monkeypatch.setattr(api.config, "personal_listing_email", lambda: "owner@example.com")
    api._warm_sale_model()
    api.store.CACHE_FILE.touch()
    api._warm_sale_model()
    api.HANBANG_FILE.touch()
    monkeypatch.setattr(api.config, "personal_listing_email", lambda: None)
    api._warm_sale_model()
    assert not calls


def test_only_latest_revision_per_scope_and_expiry_for_ordinary_sales(monkeypatch):
    now = 1800000000
    revision = 0
    calls = []
    def assemble(types, private):
        calls.append(now)
        return [{"source": "hanbang", "fetched_at": 1800000000,
                 "refresh_due": now >= 1800000000 + 86400,
                 "stale": now > 1800000000 + 7 * 86400}], 1
    monkeypatch.setattr(api.time, "time", lambda: now)
    monkeypatch.setattr(api, "_listing_assembly_cache", {})
    monkeypatch.setattr(api, "_listing_assembly_key", lambda kinds, private: (private, tuple(kinds), revision))
    monkeypatch.setattr(api, "_assemble_listings", assemble)
    def read():
        return api._assembled_listings({"일반매물"}, True)[0][0]
    for revision in range(12):
        assert not read()["refresh_due"]
    assert len(api._listing_assembly_cache) == 1
    now += 86400
    assert read()["refresh_due"]
    now += 6 * 86400
    assert not read()["stale"]
    now += 1
    assert read()["stale"] and read()["stale"]
    assert len(calls) == 14


def test_report_reuses_warm_inventory_only_after_access_check(monkeypatch):
    import pytest
    from realty_signal.services import listing_refresh, property_analysis
    key = "일반매물:x"
    item = {"key": key, "ref": {"층": 12}, "listing_aliases": [key]}
    monkeypatch.setattr(listing_refresh, "schedule", lambda *a, **kw: None)
    monkeypatch.setattr(api, "_listing_assembly_key", lambda *args: ("scope",))
    monkeypatch.setattr(api, "_listing_assembly_cache", {("scope",): ([item], 1, float("inf"))})
    monkeypatch.setattr(api, "_build_listings", lambda *a, **kw: pytest.fail("unexpected rebuild"))
    with pytest.raises(PermissionError):
        property_analysis.resolve(key, private_allowed=False)
    found = property_analysis.resolve(key, private_allowed=True)
    found["ref"]["층"] = 3
    assert item["ref"]["층"] == 12


def test_private_cache_reprices_only_published_districts(monkeypatch):
    from realty_signal.services import listing_prices
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(api, "_listing_assembly_cache", {})
    rows = [{"지역코드": code} for code in ("11350", "41115") for _ in range(60)]
    calls = []
    def assemble(*args):
        calls.append("full")
        return rows, 137
    def refresh(group):
        calls.append((len(group), group[0]["지역코드"]))
        return [{**row, "updated": True} for row in group]
    monkeypatch.setattr(api, "_assemble_listings", assemble)
    monkeypatch.setattr(listing_prices, "attach", refresh)
    def read():
        return api._assembled_listings({"급매", "찐매물", "일반매물"}, True)
    first, _ = read()
    api.db.put_complex_batch({"complex:11350:A": {}, "complex:11350:B": {}})
    api.db.kv_set("listing_prices:11350", {})
    updated, count = read()
    assert count == 137 and calls == ["full", (60, "11350")]
    assert "updated" not in first[0] and updated[0]["updated"] and "updated" not in updated[-1]
    api.db.kv_set("complex:41115:C", {})
    assert all(r["updated"] for r in read()[0])
    assert calls[-1] == (60, "41115")
    api.db.put_complex_batch({"complex:41115:C": {}, "complex:11350:B": {}})
    assert read()[0] == rows and calls[-1] == "full"


def test_card_compression_negotiation_and_nonfinite_fallback(monkeypatch):
    import gzip
    import json
    from types import SimpleNamespace
    from realty_signal.routes import market
    payload = {"listings": ["매물"] * 2000, "missing": float("nan")}
    monkeypatch.setattr(api, "listings_all", lambda *_: payload)
    def read(header):
        return market.listings_all(SimpleNamespace(headers={"accept-encoding": header}), view="card")
    raw = read("br, gzip;q=0")
    assert "content-encoding" not in raw.headers
    assert json.loads(raw.body)["missing"] is None
    payload["missing"] = None
    compressed = read("br, GZip; q=0.5")
    assert compressed.headers["content-encoding"] == "gzip"
    assert compressed.headers["vary"] == "Accept-Encoding"
    assert compressed.headers["cache-control"] == "private, no-store"
    assert gzip.decompress(compressed.body) == raw.body
    assert len(compressed.body) < len(raw.body) / 10


def test_map_scope_before_personalization_and_revision_checked_pages(monkeypatch):
    import json
    from types import SimpleNamespace
    import pytest
    from starlette.datastructures import QueryParams
    from realty_signal.services import listing_refresh, property_analysis

    _quiet(monkeypatch, lambda *a: [])
    monkeypatch.setattr(api, "_personal_listings_allowed", lambda **kw: True)
    monkeypatch.setattr(listing_refresh, "schedule", lambda *a, **kw: None)
    monkeypatch.setattr(api, "_radar_refresh_status", lambda *a: {})
    version = ["v1"]
    monkeypatch.setattr(api, "sale_source_version", lambda: version[0])
    sample = {**_row(), "유형": "일반매물", "시도": "서울", "지역": "중구", "총액": 80000,
              "ref": {"전용면적": 59, "hanbang_complex_id": "A", "원문": "private"},
              "price_comparison": {"상태": "보류", "sparse": {"low": 70000, "high": 90000, "count": 2, "내부": 2}},
              "region_signal": {"previous": True, "region_id": "kb:1114000000", "grade": "BUY", "asof": "2026-10-05"}}
    rows = [dict(sample, key=str(i), **v) for i,v in enumerate([
        {}, {"시도": "인천"}, {"ref": {"전용면적": 64}}, {"ref": {"전용면적": 65}},
        {"총액": 82000}, {"총액": None}, {"source_conflict": True}])]
    monkeypatch.setattr(api, "_assembled_listings", lambda *a: ([dict(x) for x in rows], len(rows)+3))
    calls = []
    fit = property_analysis.buyer_fit
    def capture(row, *args, **kwargs):
        calls.append(row)
        return fit(row, *args, **kwargs)
    monkeypatch.setattr(property_analysis, "buyer_fit", capture)

    def read(**kwargs):
        req = SimpleNamespace(query_params=QueryParams(dict(compact="1", **kwargs)))
        return api.listings_all(req, "일반매물", view="card")
    opts = dict(region=json.dumps(["서울","중구"]), area=59, min_price=80000, max_price=80000, limit=2)
    first = read(**opts)
    assert [x["key"] for x in first["listings"]] == ["0","2"] and len(calls) == 2
    card = first["listings"][0]
    assert card["region_signal"]["previous"] and card["ref"]["hanbang_complex_id"] == "A"
    assert "원문" not in card["ref"] and "원시시그널" not in card
    assert card["price_comparison"]["sparse"] == {"count": 2, "low": 70000, "high": 90000}
    assert all(property_analysis.snapshot(sample)[k] == v for k,v in calls[0].items())
    meta = first["meta"]
    assert meta["page"]["total"] == 3 and meta["page"]["next_offset"] == 2
    assert len(meta["available_regions"]) == 2 and meta["duplicate_records_collapsed"] == 3
    rev = meta["page"]["revision"]
    last = read(**opts, offset=2, revision=rev)
    assert last["meta"]["page"]["next_offset"] is None and "region_signal" not in last["listings"][0]
    assert len(read()["listings"]) == len(rows)
    version[0] = "v2"
    for bad, code in [({**opts, "offset": 2, "revision": rev}, 409), ({"region": "null"}, 422),
                      ({"area": "NaN"}, 422), ({"limit": 51}, 422), ({"min_price": 2, "max_price": 1}, 422)]:
        with pytest.raises(api.HTTPException) as e:
            read(**bad)
        assert e.value.status_code == code


def test_warm_district_map_reuses_order_and_expiry_without_sharing_user_fields(monkeypatch):
    from types import SimpleNamespace
    from starlette.datastructures import QueryParams
    from realty_signal.services import listing_refresh

    _quiet(monkeypatch, lambda *a: [])
    monkeypatch.setattr(listing_refresh, "schedule", lambda *a, **kw: None)
    monkeypatch.setattr(api, "_radar_refresh_status", lambda *a: {})
    monkeypatch.setattr(api, "_personal_listings_allowed", lambda **kw: True)
    monkeypatch.setattr(api, "_uid", lambda req: req.uid)
    monkeypatch.setattr(api.db, "profile_get", lambda uid: {})
    monkeypatch.setattr(api.db, "listing_localities", lambda uid, keys: {"a": "가동"} if uid == 1 else {})
    monkeypatch.setattr(api, "sale_source_version", lambda: "v1")
    monkeypatch.setattr(api, "_listing_assembly_key", lambda *a: (True, "sale"))
    monkeypatch.setattr(api, "_listing_assembly_cache", {})
    stamp = time.time() - 20
    rows = [dict(_row(), 유형="일반매물", 시도=city, 지역="중구", key=key, source="hanbang",
                 지역식별상태="matched", fetched_at=stamp) for key, city in
            [("a", "서울"), ("b", "인천"), ("c", "서울"), ("d", "부산")]]
    builds = []

    def assemble(*a):
        builds.append(True)
        return rows, 7

    monkeypatch.setattr(api, "_assemble_listings", assemble)
    params = QueryParams([("compact", "1"), ("region", '["인천","중구"]'),
                          ("region", '["서울","중구"]'), ("limit", "2")])

    def read(uid):
        return api.listings_all(SimpleNamespace(uid=uid, query_params=params), "일반매물", "card")

    cold = read(1)
    assert cold == read(1)
    assert [r["key"] for r in cold["listings"]] == ["a", "b"]
    assert cold["meta"]["sale_expires_at"] == stamp + api._RADAR_MAX_AGE
    assert cold["meta"]["page"]["total"] == 3 and len(cold["meta"]["available_regions"]) == 3
    assert cold["meta"]["duplicate_records_collapsed"] == 3
    assert cold["listings"][0]["동"] == "가동" and not read(2)["listings"][0].get("동")
    assert all("budget_fit" not in row and "동" not in row for row in rows)
    assert len(builds) == 1
    monkeypatch.setattr(api.time, "time", lambda: stamp + api._RADAR_MAX_AGE)
    read(2)
    assert len(builds) == 2


def test_map_scope_never_discovers_personal_districts(monkeypatch):
    from types import SimpleNamespace
    from starlette.datastructures import QueryParams
    from realty_signal.services import listing_refresh
    _quiet(monkeypatch, lambda *a: [])
    monkeypatch.setattr(listing_refresh, "schedule", lambda *a, **kw: None)
    def build(requested, allowed):
        assert not allowed
        return [], 0
    monkeypatch.setattr(api, "_assembled_listings", build)
    data = api.listings_all(SimpleNamespace(query_params=QueryParams("compact=1&limit=30")), "일반매물", "card")
    assert data["listings"] == [] and data["meta"]["available_regions"] == []
    assert data["meta"]["sale_version"] is None and data["meta"]["page"]["total"] == 0
