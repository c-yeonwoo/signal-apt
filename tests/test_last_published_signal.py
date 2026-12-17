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
