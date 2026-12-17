"""A publication gap can expose a dated issuance, never a new trading signal."""
from datetime import date
import json

import pandas as pd
import pytest

from realty_signal import api
from realty_signal.routes import market, reports_v2
from realty_signal.services import market_data as md, signal_assessment as sa
from realty_signal.signals.engine import SignalConfig
from test_signal_assessment_v2 import _kb, _row

THURSDAY = date(2026, 10, 8)
FRIDAY = date(2026, 10, 9)


def assess(today=FRIDAY, *, grade="BUY", kb=None):
    return sa.build(kb or _kb(), _row(grade), SignalConfig(), today=today)


def test_friday_read_only_reference_matches_list_and_report(monkeypatch):
    kb, row = _kb(), _row()
    for module in (market, sa, api):
        monkeypatch.setattr(module, "today_kst", lambda: FRIDAY)
    monkeypatch.setattr(md, "kb", lambda: kb)
    monkeypatch.setattr(md, "signals_df", lambda: pd.DataFrame([row]))
    monkeypatch.setattr(md, "signal_config", SignalConfig)
    ready = assess(THURSDAY)
    assert ready["assessment_status"] == "ready"
    assert sa.issue_many([ready]) == 1
    assert sa.issue_many([assess()]) == 1  # full read after midnight
    before = sa.issued_history(ready["region_id"])
    assert not sa.last_published([ready])
    record = market.signals()[0]
    report = json.loads(reports_v2.region_report("kb:1114000000").body)
    assert report["last_published"] == record["last_published"] == {
        "assessment_id": ready["assessment_id"], "region_id": "kb:1114000000",
        "grade": "BUY", "asof": "2026-09-28", "passed_drivers": ["jeonse_pressure", "buyer_interest"]}
    assert report["status"] == record["assessment_status"] == "held"
    assert record["display_signal"] == "HELD" and market.signals(only="BUY") == []
    assert api._display_signal_map() == {"중구": "HELD"}
    assert sa.issued_history(ready["region_id"]) == before
    assert sa.last_published([assess(date(2026, 10, 10))]) == {ready["region_id"]: record["last_published"]}
    # The next verified week replaces the reference without carrying it forward.
    kb.long["date"] += pd.Timedelta(days=7)
    md.assessed_signal_labels.cache_clear()
    fresh = market.signals()[0]
    assert fresh["display_signal"] == "BUY" and "last_published" not in fresh
    assert "last_published" not in json.loads(reports_v2.region_report("중구").body)


@pytest.mark.parametrize("grade", ["BUY", "STRONG_BUY", "WATCH", "NEUTRAL", "SELL_RISK"])
def test_grade_must_have_been_issued_for_that_exact_week_and_identity(grade):
    kb = _kb((.2,) * 4) if grade == "STRONG_BUY" else _kb()
    stale = assess(grade=grade, kb=kb)
    assert sa.last_published([stale]) == {}
    sa.issue_many([assess(THURSDAY, grade=grade, kb=kb)])
    assert sa.last_published([stale])[stale["region_id"]]["grade"] == grade
    for mismatch in ({"region_id": "kb:2811000000"}, {"asof": "2026-09-21"},
                     {"config_hash": "changed"}, {"reasons": []},
                     {"risk_flags": ["source_stale", "market_inputs_missing"]}):
        assert sa.last_published([{**stale, **mismatch}]) == {}


def test_never_resurrect_an_earlier_grade_after_correction_or_quality_hold():
    sa.issue_many([assess(THURSDAY)])
    sa.issue_many([assess(THURSDAY, kb=_kb((.08,) * 4))])
    assert sa.last_published([assess()]) == {}
    corrected = assess(kb=_kb((.08,) * 4))
    assert sa.last_published([corrected])
    sa.issue_many([assess(THURSDAY, kb=_kb((-.1,) * 4))])
    assert sa.last_published([corrected]) == {}
    assert sa.last_published([assess(kb=_kb((-.1,) * 4))]) == {}


def test_listing_and_report_show_the_same_issued_week_without_regrading(monkeypatch, tmp_path):
    from realty_signal.brain import ranking
    from realty_signal.services import listing_refresh, property_analysis

    kb = _kb()
    monkeypatch.setattr(api, "today_kst", lambda: FRIDAY)
    monkeypatch.setattr(md, "kb", lambda: kb)
    monkeypatch.setattr(md, "signals_df", lambda: pd.DataFrame([_row()]))
    monkeypatch.setattr(md, "signal_config", SignalConfig)
    monkeypatch.setattr(api, "_regime", lambda: {"regions": {}})
    monkeypatch.setattr(api, "_personal_listings_allowed", lambda **kw: True)
    monkeypatch.setattr(api, "_uid", lambda request: None)
    monkeypatch.setattr(market.deps, "personal_listings_allowed", lambda request: True)
    monkeypatch.setattr(market.deps, "uid", lambda request: 7)
    monkeypatch.setattr(ranking, "engagement_scores", lambda **kw: {})
    monkeypatch.setattr(listing_refresh, "schedule", lambda *args, **kw: None)
    monkeypatch.setattr(api, "complex_detail", lambda *args, **kw: {"status": "unavailable"})
    path = tmp_path / "hanbang.json"
    path.write_text("{}")
    monkeypatch.setattr(api, "HANBANG_FILE", path)
    ad = {"지역": "중구", "시도": "서울", "지역코드": "11140", "단지명": "가나다",
          "시그널": "STRONG_BUY", "호가": 50000, "전용면적": 59, "hanbang_id": "1", "naver_id": "2"}
    monkeypatch.setattr(api, "_hanbang_verified_rows", lambda: [ad])
    monkeypatch.setattr(api, "_radar_verified_rows", lambda *args: [dict(ad, fetched_at=1)])
    md.assessed_signal_labels.cache_clear()
    assert sa.issue_many([assess(THURSDAY)]) == 1
    result = api.listings_all(None, "일반매물,급매,찐매물", view="card")
    assert result["meta"]["signal_hold_reasons"] == {}
    assert len(result["listings"]) == 2  # same ad on both radar feeds
    expected = {"previous": True, "grade": "BUY", "region_id": "kb:1114000000", "asof": "2026-09-28"}
    for row in result["listings"]:
        assert row["region_signal"] == expected
        assert row["시그널"] == "HELD" and row["판정상태"] == "held"
        assert "원시시그널" not in row
        assert "region_signal" not in property_analysis.snapshot(dict(row, source_conflict=True))
        changed = property_analysis.build(row, {"시그널": "BUY", "단지시그널": {"등급": "BUY"}})
        assert "시그널" not in changed["complex"] and "단지시그널" not in changed["complex"]
        report = json.loads(reports_v2.listing_report(None, row["key"]).body)
        assert report["subject"]["region_signal"] == expected
        assert "trade_cache_unavailable" in report["partial_failures"]
    for changes in ({"시도": "부산"}, {"지역코드": "11350"}, {"source_conflict": True}):
        monkeypatch.setattr(api, "_hanbang_verified_rows", lambda: [dict(ad, **changes)])
        assert "region_signal" not in api._build_listings({"일반매물"}, include_private=True)[0]
    monkeypatch.setattr(api, "_hanbang_verified_rows", lambda: [ad])
    kb.long["date"] += pd.Timedelta(days=7)
    md.assessed_signal_labels.cache_clear()
    row = api.listings_all(None, "일반매물", view="card")["listings"][0]
    assert row["시그널"] == "BUY"
    assert row["region_signal"] == dict(expected, previous=False, asof="2026-10-05")
    md.assessed_signal_labels.cache_clear()


def test_listing_reference_rejects_other_holds_and_mismatched_evidence():
    day = "2026-09-28"
    issued = {"grade": "WATCH", "asof": day, "region_id": "kb:1114000000", "assessment_id": "verified"}
    label = {"assessment_status": "held", "risk_flags": ["source_stale"], "asof": day,
             "region_id": issued["region_id"], "display_signal": "HELD", "last_published": issued}
    assert sa.listing_reference(label, day)["grade"] == "WATCH"
    assert not sa.listing_reference(label, "2026-10-05")
    for change in ({"risk_flags": ["source_stale", "market_inputs_missing"]},
                   {"assessment_status": "unknown"}, {"last_published": None},
                   {"last_published": dict(issued, region_id="kb:1135000000")},
                   {"last_published": dict(issued, assessment_id="")},
                   {"last_published": dict(issued, grade="HELD")},
                   {"last_published": dict(issued, asof="2026-09-21")}):
        assert not sa.listing_reference({**label, **change}, day)


def test_kb_publication_invalidates_visible_sale_version(monkeypatch, tmp_path):
    path = tmp_path / "kb"
    monkeypatch.setattr(api.store, "CACHE_FILE", path)
    version = api.sale_source_version()
    assert version
    path.write_text("new week")
    assert api.sale_source_version() != version
