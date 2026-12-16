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
        <excluUseAr>{size}</excluUseAr><dealAmount>80,000</dealAmount><deposit>42,000</deposit>
        <dealYear>{month[:4]}</dealYear><dealMonth>{month[4:]}</dealMonth><dealDay>5</dealDay>
        <dealingGbn>중개거래</dealingGbn><umdNm>상계동</umdNm><jibun>{seq}</jibun></item>""")


def _setup(monkeypatch):
    monkeypatch.setattr(warm.config, "public_data_key", lambda: "key")
    monkeypatch.setattr(warm, "_targets", lambda: {"11350": (IDENTITY, ["주공1", "주공"])})
    monkeypatch.setattr(warm, "_listed_names", lambda _: ["주공10"])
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
    monkeypatch.setattr(warm, "_listed_names", lambda _: [])
    monkeypatch.setattr(source, "room_for_prefetch", lambda: True)
    monkeypatch.setattr(cx, "_items_parallel", lambda *_a, **_k:
                        [_row("인기주공")] * 8 + [_row("관심단지", seq="2", age=7)])
    assert warm._prepare(IDENTITY, ["관심단지"], "key", warm.transaction_months(24)) == 1
    assert db.kv_get("complex:11350:관심단지")["총거래"] == 1
    assert db.kv_get("complex:11350:인기주공") is None
