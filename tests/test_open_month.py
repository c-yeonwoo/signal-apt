"""Partial KST months are visible as filings, never treated as a closed signal period."""
from datetime import date, datetime, timezone
from xml.etree import ElementTree as ET

import pytest

from realty_signal import api, db, time_kst
from realty_signal.ingest import complex as cx, complex_grade, transaction_source
from realty_signal.services import complex_prefetch, complex_signal, listing_prices


def _row(month, price, day=1, cancelled=""):
    return ET.fromstring(f"""<item><aptNm>한빛</aptNm><aptSeq>11350-1</aptSeq>
        <excluUseAr>84.8</excluUseAr><dealAmount>{price}</dealAmount><deposit>{price}</deposit><monthlyRent>0</monthlyRent>
        <dealYear>{month[:4]}</dealYear><dealMonth>{month[4:]}</dealMonth><dealDay>{day}</dealDay>
        <dealingGbn>중개거래</dealingGbn><cdealDay>{cancelled}</cdealDay></item>""")


def test_open_month_rolls_at_kst_midnight_and_keeps_the_window_length():
    before = datetime(2026, 12, 31, 14, 59, tzinfo=timezone.utc)
    after = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)
    assert time_kst.transaction_months(2, before) == ["202612", "202611"]
    assert time_kst.transaction_months(2, after) == ["202701", "202612"]
    assert time_kst.previous_months(1, after) == ["202612"]
    assert not time_kst.transaction_months(0)


def test_open_month_changes_latest_and_comparable_but_not_signal(monkeypatch):
    current, last = time_kst.transaction_months(2)
    calls = []
    def load(base, code, key, months):
        calls.append(months)
        if base == cx._RENT:
            return [_row(current, 45000, 2), _row(current, 39000), _row(last, 35000)]
        return [_row(current, 90000)] * 3 + [_row(last, 70000)] * 2
    monkeypatch.setattr(cx, "_items_parallel", load)
    data = cx.fetch_complex("11350", "한빛", "key")
    assert calls == [time_kst.transaction_months(24), time_kst.transaction_months(12)]
    area = data["평형별"][0]
    assert (area["최근매매"], area["최근전세"]) == (90000, 45000)
    assert area["비교거래"]["중앙값"] == 90000
    basis = data["completed_basis"]
    assert basis["총거래"] == 2 and basis["평형별"][0]["전세가율"] == 50
    assert complex_signal.complex_signal("노원구", data, "BUY") == complex_signal.complex_signal("노원구", basis, "BUY")
    sample = complex_grade.region_trade_prices("11350", "key", 84)
    assert sample["requested_months"] == [time_kst.transaction_months(6)[-1], current]
    assert sample["median_manwon"] == 90000
    assert sample["through_month"] == data["through_month"]
    cx.fetch_complex("11350", "한빛", "key", completed_only=True)
    assert calls[-2][0] == last and calls[-1][0] == last


def test_partial_month_alone_never_creates_a_signal(monkeypatch):
    current = time_kst.transaction_months(1)[0]
    data = cx.aggregate_many([_row(current, 50000)], [], ["한빛"])["한빛"]
    assert complex_signal.complex_signal("노원구", data, "STRONG_BUY")["등급"] == "HELD"


def test_monthly_source_rejects_date_mismatch_and_excludes_cancelled_records(monkeypatch):
    monkeypatch.setattr(cx, "today_kst", lambda: date(2026, 12, 16))
    rows = [_row("202612", 80000), _row("202612", 91000, cancelled="20261215")]
    monkeypatch.setattr(transaction_source, "fetch_items", lambda *args, **kw: {"status":"ok", "items":rows})
    assert len(cx._items(cx._TRADE, "11350", "key", "202612")) == 1
    for month, day in [("202612", 17), ("202611", 1), ("202612", 0)]:
        rows[0] = _row(month, 90000, day)
        with pytest.raises(cx.SourceUnavailable, match="inconsistent_contract_date"):
            cx._items(cx._TRADE, "11350", "key", "202612")


def test_month_change_drops_recent_but_out_of_period_cache(monkeypatch):
    old = {"schema_version": cx.SCHEMA_VERSION, "through_month": "2020-01", "총거래": 33}
    db.kv_set("complex:11350:한빛", old)
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    assert api.complex_detail("노원구", "한빛", cache_only=True)["status"] == "stale"
    assert not listing_prices.current_summary(old)
    assert not cx.current_summary({**old, "schema_version": 5})


def test_prefetch_and_first_open_use_the_same_period(monkeypatch):
    identity = {"name":"노원구", "code":"1135000000", "region_id":"kb:1135000000", "sido":"서울"}
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {"11350":(identity, [])})
    monkeypatch.setattr(complex_prefetch, "_listed_districts", lambda: {})
    monkeypatch.setattr(api.config, "public_data_key", lambda: "key")
    monkeypatch.setattr(transaction_source, "room_for_prefetch", lambda: True)
    current = time_kst.transaction_months(1)[0]
    monkeypatch.setattr(cx, "_items_parallel", lambda *args, **kw: [_row(args[3][0], 70000)] * 5)
    assert complex_prefetch.run()["prepared"] == 1
    region = db.kv_get(complex_prefetch.prices_key("11350",84,current))
    assert region["count"] == 5
    detail = db.kv_get("complex:11350:한빛")
    assert detail["through_month"] == region["through_month"]
    assert detail["평형별"] == cx.fetch_complex("11350", "한빛", "key")["평형별"]
