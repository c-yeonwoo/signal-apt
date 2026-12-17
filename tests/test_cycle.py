"""현재 시장과 과거 밴드가 독립적으로 동작하는지 검증한다."""

from datetime import timedelta

import pandas as pd

from realty_signal.signals.cycle import current_phase, cycle_history
from realty_signal.signals.freshness import MAX_KB_OBSERVATION_AGE_DAYS


class WeeklyKB:
    def __init__(self, changes, sentiment=None):
        dates = pd.date_range("2024-01-01", periods=len(changes), freq="W")
        self.sale = pd.Series(changes, index=dates)
        self.sentiment = pd.Series(sentiment or [], index=dates[:len(sentiment or [])], dtype=float)

    def series(self, region, metric):
        if metric == "sale_change":
            return self.sale
        if metric == "buyer_superiority":
            return self.sentiment
        return pd.Series(dtype=float)


def test_flat_market_is_neutral_without_sentiment():
    kb = WeeklyKB([0.0] * 80)
    current = current_phase(kb, today=kb.sale.index[-1].date())
    bands = cycle_history(kb)
    assert current["phase"] == "관망"
    assert bands[-1]["phase"] == current["phase"]
    assert current["demand"]["now"] is None


def test_current_and_history_use_same_phase_even_with_opposite_sentiment():
    kb = WeeklyKB([0.2] * 80, [120.0] * 76 + [80.0] * 4)
    current = current_phase(kb, today=kb.sale.index[-1].date())
    assert current["demand"]["dir"] == "둔화"
    assert current["phase"] == cycle_history(kb)[-1]["phase"] == "상승기"


def test_new_neutral_band_not_swallowed_by_previous_trend():
    kb = WeeklyKB([0.2] * 80 + [0.0] * 32)
    current = current_phase(kb, today=kb.sale.index[-1].date())
    assert current["phase"] == cycle_history(kb)[-1]["phase"] == "관망"


def test_positive_but_slowing_weekly_prices_are_visible_before_long_band_changes():
    # 26-week mean drops by .05/26 per observation, crossing .02 after 11 observations.
    kb = WeeklyKB([0.2] * 80 + [0.15] * 26)
    today = kb.sale.index[-1].date()
    result = current_phase(kb, today=today)
    assert result["phase"] == cycle_history(kb)[-1]["phase"] == "상승기"
    assert result["latest_price_phase"] == {
        "phase": "후퇴기", "since": kb.sale.index[-16].date().isoformat(), "count": 16}
    assert "latest_price_phase" not in current_phase(kb, today=today + timedelta(days=15))


def test_only_chart_merges_short_bands_while_current_tracks_four_matching_observations():
    for count in (19, 20):
        kb = WeeklyKB([0.2] * 80 + [0.1] * (count + 5))
        result = current_phase(kb, today=kb.sale.index[-1].date())
        assert result["latest_price_phase"]["count"] == count
        assert result["latest_price_phase"]["phase"] == "후퇴기"
        assert cycle_history(kb)[-1]["phase"] == ("상승기" if count == 19 else "후퇴기")
        assert result["market"]["count"] == count - 16
        assert result["phase"] == ("후퇴기" if count == 19 else "상승기")


def test_insufficient_history_does_not_guess_phase():
    assert current_phase(WeeklyKB([0.2] * 25)) is None
    assert cycle_history(WeeklyKB([0.2] * 25)) == []


def test_current_phase_holds_after_shared_kb_freshness_boundary():
    kb = WeeklyKB([0.2] * 80)
    asof = kb.sale.index[-1].date()
    ready = current_phase(kb, today=asof + timedelta(days=MAX_KB_OBSERVATION_AGE_DAYS))
    held = current_phase(kb, today=asof + timedelta(days=MAX_KB_OBSERVATION_AGE_DAYS + 1))
    assert ready["status"] == "ready" and ready["phase"] == "상승기"
    assert held["status"] == "held" and held["phase"] is None
    assert held["observed_phase"] == "상승기" and held["asof"] == asof.isoformat()
    assert current_phase(kb, today=asof - timedelta(days=1))["status"] == "held"


def test_companion_sentiment_from_another_week_is_not_called_current():
    kb = WeeklyKB([0.2] * 80, [120.0] * 76 + [80.0] * 3)
    current = current_phase(kb, today=kb.sale.index[-1].date())
    assert current["status"] == "ready" and current["demand"]["now"] is None
    assert any("자료 없음" in reason for reason in current["reasons"])


def test_missing_region_does_not_borrow_seoul_bands(monkeypatch):
    from realty_signal import api

    class RegionalKB(WeeklyKB):
        def series(self, region, metric):
            return super().series(region, metric) if region == "서울" else pd.Series(dtype=float)

    monkeypatch.setattr(api, "_kb", lambda: RegionalKB([0.2] * 80))
    result = api.cycle_history("경기")
    assert result == {"region": "경기", "bands": []}


def test_brief_chart_uses_actual_dated_observations_and_omits_stale_series():
    kb = WeeklyKB([0.2] * 68 + [-0.135, 0.112] * 6)
    day = kb.sale.index[-1].date()
    data = current_phase(kb, today=day)
    assert data["phase_basis"] == {"recent": 0.102, "previous": 0.2, "previous_count": 26}
    weekly = data["price"]["weekly"]
    assert len(weekly) == 12
    assert weekly[0] == {"date": kb.sale.index[-12].date().isoformat(), "change": -0.135}
    assert weekly[-1] == {"date": data["asof"], "change": 0.112}
    stale = current_phase(kb, today=day + timedelta(days=MAX_KB_OBSERVATION_AGE_DAYS + 1))
    assert "price" not in stale and stale["status"] == "held"
