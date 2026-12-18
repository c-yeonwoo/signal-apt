"""Public district precomputation uses the interactive evidence path and reserved quota."""
from concurrent.futures import ThreadPoolExecutor
import json
import time
from types import SimpleNamespace
import xml.etree.ElementTree as ET

from realty_signal import api, db
from realty_signal.ingest import complex as cx, transaction_source as source
from realty_signal.services import complex_prefetch as warm
from realty_signal.time_kst import previous_months

IDENTITY = {"code": "1135000000", "region_id": "kb:1135000000", "name": "노원구", "sido": "서울"}


def _row(name, size=84, seq="1", age=1):
    month = previous_months(age)[-1]
    return ET.fromstring(f"""<item><aptNm>{name}</aptNm><aptSeq>{seq}</aptSeq>
        <excluUseAr>{size}</excluUseAr><dealAmount>80,000</dealAmount><deposit>42,000</deposit><monthlyRent>0</monthlyRent>
        <dealYear>{month[:4]}</dealYear><dealMonth>{month[4:]}</dealMonth><dealDay>5</dealDay>
        <dealingGbn>중개거래</dealingGbn><umdNm>상계동</umdNm><jibun>{seq}</jibun></item>""")


def _setup(monkeypatch):
    monkeypatch.setattr(warm.config, "public_data_key", lambda: "key")
    monkeypatch.setattr(warm, "_targets", lambda: {"11350": (IDENTITY, ["주공1", "주공"])})
    monkeypatch.setattr(warm, "_listed_districts", lambda: {})
    monkeypatch.setattr(source, "room_for_prefetch", lambda: True)


def test_daily_district_prepares_multiple_complexes_and_both_area_samples(monkeypatch):
    _setup(monkeypatch)
    calls = []
    def fetch(base, code, key, months, *, background):
        calls.append((base, len(months), background))
        assert code == "11350"
        if base == cx._RENT:
            return [_row("주공1"), _row("주공10", 59, "2")]
        return ([_row("주공1")] * 5 + [_row("주공10", 59, "2")] * 6
                + [_row("옛거래", age=7)] * 8 + [_row("동명"), _row("동명", seq="2")])
    monkeypatch.setattr(cx, "_items_parallel", fetch)
    assert warm.run() == {"ok": True, "prepared": 2, "districts": 1}
    assert warm.run()["prepared"] == 0
    state = db.kv_get("health:complex_prefetch")
    assert state["completed"] == state["targeted"] == 1 and state["pending"] == 0
    assert calls == [(cx._TRADE, 24, True), (cx._RENT, 12, True)]
    assert db.kv_get("revision:complex") == 1
    assert db.kv_get("complex:11350:동명") is None
    assert db.kv_get("complex:11350:주공") is None
    assert db.kv_get("complex:11350:옛거래") is None
    monkeypatch.setattr(api.md, "current_region_identity", lambda _: IDENTITY)
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    monkeypatch.setattr(api, "_schedule_gongsi", lambda *_: None)
    monkeypatch.setattr(api, "_complex_signal", lambda *_: {})
    monkeypatch.setattr(cx, "fetch_complex", lambda *_: (_ for _ in ()).throw(AssertionError()))
    for area, name, count in [(84, "주공1", 5), (59, "주공10", 6)]:
        prices = api.region_trade_prices(IDENTITY["region_id"], area)
        # The two ambiguous 84㎡ sales count for the district, never the named home.
        assert prices["count"] == (7 if area == 84 else 6)
        assert prices["complexes"][0]["name"] == name
        detail = api.complex_detail("노원구", name)
        assert detail["cached"] and detail["prepared_at"] and detail["총거래"] == count
        assert detail["평형별"][0]["최근전세"] == 42000


def test_failed_rent_does_not_replace_previous_detail_or_mark_district_complete(monkeypatch):
    _setup(monkeypatch)
    db.kv_set("complex:11350:주공1", {"old": True})
    def broken(base, *_a, **_k):
        if base == cx._RENT:
            raise cx.SourceUnavailable("upstream_error")
        return [_row("주공1")]
    monkeypatch.setattr(cx, "_items_parallel", broken)
    assert warm.run() == {"ok": False, "prepared": 0, "districts": 0}
    assert db.kv_get("complex:11350:주공1") == {"old": True}
    state = db.kv_get("health:complex_prefetch")
    assert state["pending"] == 1 and state["completed"] == 0 and "주공1" not in str(state)
    assert not db.kv_get(f"prepared:v{cx.SCHEMA_VERSION}:11350")
    assert not db.kv_get(warm.prices_key("11350", 84, warm.transaction_months(1)[0]))


def test_active_district_is_resolved_from_verified_reference_not_address(monkeypatch):
    monkeypatch.setattr(warm.md, "current_region_identity",
                        lambda ref: IDENTITY if ref == IDENTITY["region_id"] else None)
    db.kv_set("region_trade_prices:v2:11350:84:202611", {"region_id": IDENTITY["region_id"]})
    db.kv_set("region_trade_prices:v2:00000:59:202611", {"region_id": "kb:0000000000"})
    assert warm._targets() == {"11350": (IDENTITY, [])}


def test_background_reservation_is_atomic_and_does_not_block_foreground(monkeypatch):
    monkeypatch.setenv("MOLIT_DAILY_REQUEST_LIMIT", "8")
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: source._claim_request("key", background=True), range(16))) == 4
    assert not source.quota_blocked("key")
    assert source._claim_request("key")


def test_storage_guard_does_not_poison_foreground_cache_and_archives_are_readable(monkeypatch):
    monkeypatch.setattr(source, "room_for_prefetch", lambda: False)
    args = ("https://test", "11350", "secret", "202610")
    assert source.fetch_items(*args, background=True)["error"] == "prefetch_storage"
    xml = b"<response><resultCode>000</resultCode><totalCount>1</totalCount><item><aptNm>A</aptNm></item></response>"
    monkeypatch.setattr(source.urllib.request, "urlopen", lambda *_a, **_kw: SimpleNamespace(read=lambda: xml))
    assert not source.fetch_items(*args)["cached"]
    assert source.fetch_items(*args, background=True)["cached"]
    c = db.conn()
    try:
        identity, payload = c.execute("SELECT identity,payload FROM source_revisions").fetchone()
        assert "secret" not in payload and json.loads(payload)["encoding"] == "zlib64"
        data = source._unpack(json.loads(payload))
        c.execute("DELETE FROM kv WHERE k=?", (f"molit:z1:{identity}",))
        c.commit()
    finally:
        c.close()
    assert "<aptNm>A</aptNm>" in data["items"][0]
    db.kv_set(f"molit:raw:{identity}", {**data, "valid_until": time.time()+1000})
    assert source.fetch_items(*args, background=True)["cached"]


def test_concurrent_cold_detail_reads_share_one_calculation_and_skip_gongsi_io(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    monkeypatch.setattr(api, "_complex_signal", lambda *_: {})
    monkeypatch.setattr(api, "_schedule_gongsi", lambda *_: None)
    calls, gongsi = [], []
    monkeypatch.setattr(api, "_gongsi_for", lambda *a, **kw: gongsi.append(kw["cache_only"]))

    def collect(code, name, key):
        calls.append((code, name))
        time.sleep(.05)
        return cx.aggregate_many([_row(name)], [], [name])[name]

    monkeypatch.setattr(cx, "fetch_complex", collect)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: api.complex_detail("노원구", "주공1"), range(4)))
    assert calls == [("11350", "주공1")]
    assert gongsi == [True] * 4
    assert sum(bool(result.get("cached")) for result in results) == 3


def test_corrupt_packed_month_is_refetched(monkeypatch):
    from hashlib import sha256
    args = ("https://test", "11350", "key", "202610")
    digest = sha256(f"{source.SCHEMA_VERSION}:https://test:11350:202610".encode()).hexdigest()
    db.kv_set(f"molit:z1:{digest}", {"encoding": "zlib64", "items": "error", "valid_until": time.time()+10})
    xml = b"<response><resultCode>000</resultCode><totalCount>1</totalCount><item/></response>"
    monkeypatch.setattr(source.urllib.request, "urlopen", lambda *a, **kw: SimpleNamespace(read=lambda: xml))
    result = source.fetch_items(*args)
    assert result["api_total"] == 1 and not result["cached"]


def test_favorite_district_and_exact_name_get_slots_before_popular_samples(monkeypatch):
    monkeypatch.setattr(warm, "DISTRICTS", 1)
    monkeypatch.setattr(warm, "COMPLEXES", 1)
    monkeypatch.setattr(db, "all_fav_complexes", lambda: [("노원구", "관심단지")])
    monkeypatch.setattr(db, "verified_region_favorite_identity", lambda _: IDENTITY)
    monkeypatch.setattr(warm.md, "current_region_identity", lambda _: {**IDENTITY, "code": "1168000000"})
    db.kv_set("region_trade_prices:v2:11680:84:202611", {"region_id": "kb:1168000000"})
    assert warm._targets() == {"11350": (IDENTITY, ["관심단지"])}
    monkeypatch.setattr(source, "room_for_prefetch", lambda: True)
    monkeypatch.setattr(cx, "_items_parallel", lambda *_a, **_k:
                        [_row("인기주공")] * 8 + [_row("관심단지", seq="2", age=7)])
    assert warm._prepare(IDENTITY, ["관심단지"], "key", warm.transaction_months(24)) == 1
    assert db.kv_get("complex:11350:관심단지")["총거래"] == 1
    assert db.kv_get("complex:11350:인기주공") is None


def test_inventory_prepares_two_year_evidence_without_deep_dive_or_private_fields(monkeypatch):
    from realty_signal.services import listing_prices, property_analysis
    _setup(monkeypatch)
    monkeypatch.setattr(warm, "_targets", lambda: {})
    monkeypatch.setattr(warm, "_listed_districts", lambda: {"11350": ["주공1"]})
    calls = []
    def fetch(base, code, key, months, *, background):
        calls.append((base, code, months, background))
        if months[0] != warm.transaction_months(1)[0]:
            return []
        trades = [_row("주공1", 73.55) for _ in range(3)]
        for t in trades:
            ET.SubElement(t, "floor").text = "9"
        return trades + [_row("동명"), _row("동명", seq="2")]
    monkeypatch.setattr(cx, "_items_parallel", fetch)
    assert warm.run()["ok"] and warm.run()["ok"]
    assert calls == [(cx._TRADE, "11350", warm.transaction_months(12), True),
                     (cx._TRADE, "11350", warm.transaction_months(24)[12:], True)]
    assert db.kv_get("complex:11350:주공1") is None
    assert db.kv_get("health:listing_prices")["completed"] == 1
    book = db.kv_get(cx.listing_prices_key("11350"))
    assert set(book["homes"]) == {"주공1"}
    assert "최근전세" not in str(book) and "호가" not in str(book)
    row = {"유형": "일반매물", "지역코드": "11350", "단지명": "주공1", "지역식별상태": "matched",
           "총액": 70000, "ref": {"전용면적": 73.6, "층": 8}, "동": "상계동"}
    card = listing_prices.attach([row])[0]
    report = property_analysis.build(row, {"status": "unavailable"})
    assert card["price_comparison"] == report["price"]
    assert report["price"]["중앙값"] == 80000 and len(report["trades"]) == 3
    for override in [{"단지명":"주공"}, {"동":"다른동"}, {"지역코드":"11680"}, {"지역식별상태":"held"}]:
        assert listing_prices.attach([{**row, **override}])[0]["price_comparison"]["상태"] == "보류"
    db.kv_set("complex:11350:주공1", {**book, "identity_status": "ambiguous"})
    assert listing_prices.attach([row])[0]["price_comparison"]["상태"] == "보류"


def test_district_price_failure_does_not_publish_empty_book_or_replace_old(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(warm, "_targets", lambda: {})
    monkeypatch.setattr(warm, "_listed_districts", lambda: {"11350": ["주공1"], "11680": ["다른단지"]})
    db.kv_set(cx.listing_prices_key("11350"), {"old": True})
    def fail(*a, **kw):
        raise cx.SourceUnavailable("prefetch_quota")
    monkeypatch.setattr(cx, "_items_parallel", fail)
    assert not warm.run()["ok"]
    assert db.kv_get(cx.listing_prices_key("11350")) == {"old": True}
    assert db.kv_get(cx.listing_prices_key("11680")) is None
    assert db.kv_get("health:listing_prices")["pending"] == 2


def test_inventory_index_requires_current_verified_region_and_owner(monkeypatch):
    monkeypatch.setattr(warm.config, "personal_listing_email", lambda: "owner@example.com")
    monkeypatch.setattr(db, "user_by_email", lambda _: {"id": 1})
    monkeypatch.setattr(warm.md, "code_of", lambda _: IDENTITY["code"])
    monkeypatch.setattr(warm.md, "current_region_identity", lambda _: IDENTITY)
    row = {"시도":"서울", "지역":"노원구", "단지명":"주공1", "fetched_at":time.time()}
    readings = []
    def inventory():
        readings.append(True)
        return [row, row, *[{**row, "단지명":"제외", **bad} for bad in
                            ({"시도":"경기"}, {"지역":"다른구"}, {"지역코드":"11680"},
                             {"stale":True}, {"fetched_at":time.time()-8*86400})]]
    monkeypatch.setattr(api, "_hanbang_verified_rows", inventory)
    assert warm._listed_districts() == {"11350": ["주공1"]}
    monkeypatch.setattr(db, "user_by_email", lambda _: None)
    assert warm._listed_districts() == {} and readings == [True]


def test_cache_references_the_archive_and_reload_preserves_new_cancellation_metadata(monkeypatch):
    from contextlib import closing
    args = ("https://test", "11350", "secret", "202610")
    xml = b"<response><resultCode>000</resultCode><totalCount>1</totalCount><item><aptNm>A</aptNm></item></response>"
    monkeypatch.setattr(source.urllib.request, "urlopen", lambda *_a, **_kw: SimpleNamespace(read=lambda: xml))
    assert not source.fetch_items(*args)["cached"]
    with closing(db.conn()) as c:
        identity = c.execute("SELECT identity FROM source_revisions").fetchone()[0]
    k = "molit:z1:" + identity
    pointer = db.kv_get(k)
    assert "items" not in pointer and pointer["revision"]
    db.kv_set(k, {**pointer, "valid_until":0})
    xml = xml.replace(b">1</total", b">2</total").replace(b"</response>", b"<item><cdealType>O</cdealType></item></response>")
    assert not source.fetch_items(*args)["cached"]
    cached = source.fetch_items(*args)
    assert cached["cached"] and cached["cancelled"] == 1 and cached["api_total"] == 2
    with closing(db.conn()) as c, c:
        assert c.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0] == 1
        c.execute("DELETE FROM source_revisions")
    assert not source.fetch_items(*args)["cached"]
    assert source.fetch_items(*args)["cached"]


def test_wrong_district_fails_before_parallel_batch_can_be_cached(monkeypatch):
    import pytest
    row = _row("다른지역")
    ET.SubElement(row, "sggCd").text = "11680"
    monkeypatch.setattr(cx, "_items", lambda *a, **kw: [row])
    with pytest.raises(cx.SourceUnavailable, match="inconsistent_district"):
        cx._items_parallel(cx._TRADE, "11350", "key", ["202610"], background=True)


def test_old_counters_expire_without_touching_observation_or_personal_history():
    from contextlib import closing
    old = int(time.time() - 8 * 86400)
    keys = ["molit:calls:2001-02-03:old", "molit:prefetch:2001-02-03:old", "molit:blocked:2001-02-03:old",
            "molit:z1:old", "unrelated", "complex:11350:주공1"]
    with closing(db.conn()) as c, c:
        c.executemany("INSERT INTO kv(k,v,ts) VALUES(?,'42',?)", [(k, old) for k in keys])
    assert source._claim_request("new")
    assert [db.kv_get(key) for key in keys] == [None, None, None, 42, 42, 42]


def test_history_limit_keeps_recent_months_and_retries_supplement(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(warm, "_targets", lambda: {})
    monkeypatch.setattr(warm, "_listed_districts", lambda: {"11350":["주공1"]})
    calls = []
    def fetch(base, code, key, months, *, background):
        calls.append(months)
        if len(calls) == 2:
            raise cx.SourceUnavailable("prefetch_quota")
        return [_row("주공1")] if months[0] == warm.transaction_months(1)[0] else []
    monkeypatch.setattr(cx, "_items_parallel", fetch)
    assert not warm.run()["ok"]
    assert db.kv_get(cx.listing_prices_key("11350"))["available_months"] == 12
    assert warm.run()["ok"] and warm.run()["ok"] and len(calls) == 4
    assert db.kv_get(cx.listing_prices_key("11350"))["available_months"] == 24


def test_exhausted_allowance_still_uses_later_complete_archives_without_network(monkeypatch):
    from hashlib import sha256
    _setup(monkeypatch)
    months = warm.transaction_months(24)
    monkeypatch.setattr(warm, "_targets", lambda: {})
    monkeypatch.setattr(warm, "_listed_districts", lambda: {"11680": ["미수집"], "11350": ["주공1"]})
    calls = []
    def forbidden(*args, **kwargs):
        raise AssertionError("cache-only lookup attempted a network call")
    monkeypatch.setattr(source.urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(source, "_claim_request", forbidden)
    monkeypatch.setattr(warm.parcel_registry, "enrich", lambda *a, limit: calls.append(limit))
    db.kv_set(source._quota_key("key").replace(":blocked:", ":prefetch:"), source.PREFETCH_DAILY_LIMIT)
    assert source.prefetch_pause("key") == "daily_limit"
    for ym in months:
        identity = sha256(f"{source.SCHEMA_VERSION}:{cx._TRADE}:11350:{ym}".encode()).hexdigest()
        rows = [ET.tostring(_row("주공1"), encoding="unicode")] if ym == months[1] else []
        db.kv_set("molit:z1:" + identity, source._pack({
            "valid_until": time.time()+60, "status": "ok", "observed_month": ym,
            "schema_version": source.SCHEMA_VERSION, "items": rows, "cancelled": 0, "api_total": len(rows)}))
    assert not warm.run()["ok"]
    assert db.kv_get(cx.listing_prices_key("11680")) is None
    assert db.kv_get(cx.listing_prices_key("11350"))["available_months"] == 24
    assert calls == [0] and db.kv_get("health:listing_prices")["pending"] == 1
    db.kv_set("molit:z1:" + identity, {"valid_until": time.time()-1})
    assert source.fetch_items(cx._TRADE, "11350", "key", ym, cache_only=True)["error"] == "cache_miss"


def test_history_status_separates_new_districts_and_omits_private_details(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(warm, "transaction_months", lambda n: ["202612", "202501"])
    monkeypatch.setenv("MOLIT_DAILY_REQUEST_LIMIT", "4")
    db.kv_set(source._quota_key("key").replace(":blocked:", ":calls:"), 2)
    row = {"source": "hanbang", "유형": "일반매물", "지역식별상태": "matched", "지역코드": "11350"}
    assert warm.history_status([row, row, {**row,"지역코드":"41593"}, {**row,"지역코드":"11680","stale":True}]) == {
        "eligible": 1, "new_districts": 1, "pause": "daily_limit"}
    assert warm.history_status([{**row,"source":"baroezip"}]) is None
    monkeypatch.setattr(source, "room_for_prefetch", lambda: False)
    assert warm.history_status([row])["pause"] == "storage"
