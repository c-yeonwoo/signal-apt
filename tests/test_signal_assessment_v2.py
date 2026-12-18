from datetime import date

import pandas as pd

from realty_signal import db, store
from realty_signal.ingest import kb_datahub
from realty_signal.ingest.kb_weekly import KBWeekly
from realty_signal.services import signal_assessment as sa
from realty_signal.signals.engine import SignalConfig


def _kb(changes=(0.1, 0.1, 0.1, 0.1), code="1114000000", identity_verified=True):
    dates = pd.date_range("2026-09-07", periods=4, freq="W-MON")
    rows = [(day, "중구", "sale_change", change) for day, change in zip(dates, changes)]
    rows += [(day, "중구", "jeonse_supply", 180) for day in dates]
    rows += [(day, "중구", "buyer_superiority", 80) for day in dates]
    rows += [(day, "강북14개구", "jeonse_supply", 180) for day in dates]
    rows += [(day, "강북14개구", "buyer_superiority", 80) for day in dates]
    return KBWeekly(pd.DataFrame(rows, columns=["date", "region", "metric", "value"]),
                    {"중구": code}, identity_verified=identity_verified)


def _row(raw="BUY"):
    return {"region": "중구", "signal": raw, "전세수급": 180,
            "매수우위지수": 80, "수급출처": "강북14개구"}


def test_missing_price_and_negative_price_hold_a_raw_buy():
    c = SignalConfig()
    missing = sa.build(_kb((0.1, 0.1, 0.1)), _row(), c,
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert missing["raw_grade"] == "BUY"
    assert missing["display_grade"] == "판단 보류"
    assert "sale_weeks_incomplete" in missing["risk_flags"]
    falling = sa.build(_kb((-0.15,) * 4), _row(), c,
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert falling["display_grade"] == "판단 보류"
    assert "price_direction_conflict" in falling["risk_flags"]
    assert falling["reasons"][2]["unit"] == "%/주"


def test_buy_grade_is_held_when_saved_label_disagrees_with_three_conditions():
    config = SignalConfig()
    strong_with_two = sa.build(_kb(), _row("STRONG_BUY"), config,
                               asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert strong_with_two["buy_rule"] == {"passed": 2, "total": 3,
                                           "strong_buy_min": 3, "buy_min": 2,
                                           "expected_grade": "BUY"}
    assert strong_with_two["assessment_status"] == "held"
    assert "grade_rule_mismatch" in strong_with_two["risk_flags"]
    assert "세 조건" in strong_with_two["summary"]

    buy_with_three = sa.build(_kb((0.2,) * 4), _row("BUY"), config,
                              asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert buy_with_three["buy_rule"]["expected_grade"] == "STRONG_BUY"
    assert "grade_rule_mismatch" in buy_with_three["risk_flags"]
    aligned = sa.build(_kb((0.2,) * 4), _row("STRONG_BUY"), config,
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert aligned["assessment_status"] == "ready"


def test_market_input_revision_mismatch_holds_cached_grade():
    kb = _kb()
    config = SignalConfig()
    for key, changed in (("전세수급", 170.1), ("매수우위지수", 75.1)):
        row = _row("BUY")
        row[key] = changed
        result = sa.build(kb, row, config,
                          asof=date(2026, 9, 28), today=date(2026, 9, 28))
        assert result["raw_grade"] == "BUY"
        assert result["assessment_status"] == "held"
        assert result["display_grade"] == "판단 보류"
        assert "market_inputs_mismatch" in result["risk_flags"]
        assert "같은 날짜의 KB 원본" in result["summary"]

    # The engine rounds the source to one decimal; harmless source precision
    # must not turn a valid assessment into a held state.
    kb.long.loc[(kb.long["region"] == "강북14개구")
                & (kb.long["metric"] == "jeonse_supply"), "value"] = 180.04
    aligned = sa.build(kb, _row("BUY"), config,
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert "market_inputs_mismatch" not in aligned["risk_flags"]
    assert aligned["assessment_status"] == "ready"


def test_legacy_jung_gu_identity_is_held_and_issued_history_is_immutable():
    c = SignalConfig()
    old = sa.build(_kb(code="2811000000"), _row(), c,
                   asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert old["region_id"] == "ambiguous:중구"
    assert "region_identity_ambiguous" in old["risk_flags"]
    good = sa.build(_kb(), _row(), c, asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert good["assessment_status"] == "ready"
    assert sa.issue_many([good, good]) == 1
    cdb = db.conn()
    try:
        assert cdb.execute("SELECT count(*) FROM signal_assessments").fetchone()[0] == 1
    finally:
        cdb.close()


def test_issued_history_uses_actual_issuance_time_and_keeps_same_day_revision(monkeypatch):
    stamps = iter([1_759_000_000_000_000_000, 1_759_000_060_000_000_000,
                   1_759_000_120_000_000_000])
    monkeypatch.setattr(sa.time, "time_ns", lambda: next(stamps))
    first = sa.build(_kb(), _row("BUY"), SignalConfig(),
                     asof=date(2026, 9, 28), today=date(2026, 9, 28))
    revised = sa.build(_kb((0.2,) * 4), _row("STRONG_BUY"), SignalConfig(),
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    stale = sa.build(_kb((0.2,) * 4), _row("STRONG_BUY"), SignalConfig(),
                     asof=date(2026, 9, 28), today=date(2026, 10, 20))
    assert sa.issue_many([first]) == 1
    assert sa.issue_many([revised]) == 1
    assert sa.issue_many([stale]) == 1
    records = sa.issued_history(first["region_id"])
    assert [record["grade"] for record in records] == ["판단 보류", "강력매수", "매수"]
    assert records[0]["change"] == "safety_change"
    assert records[1]["change"] == "source_revision"
    assert {record["asof"] for record in records} == {"2026-09-28"}
    assert records[0]["issued_at"].endswith("+09:00")
    assert records[1]["drivers"][2]["passing"] is True
    assert sa.issued_history(first["region_id"], limit=1)[0]["change"] == "safety_change"
    assert sa.issued_history("ambiguous:중구") == []
    assert sa.issued_history("kb:9999999999") == []


def test_old_cache_with_seoul_code_does_not_prove_jung_gu_price_origin():
    old = sa.build(_kb(identity_verified=False), _row(), SignalConfig(),
                   asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert old["region_id"] == "ambiguous:중구"
    assert old["assessment_status"] == "held"
    assert "region_identity_ambiguous" in old["risk_flags"]


def test_pre_reform_incheon_codes_cannot_display_current_buy_grade():
    dates = pd.date_range("2026-09-07", periods=4, freq="W-MON")
    for code in sorted(sa.INCHEON_RETIRED_CODES):
        rows = [(day, "서구", metric, value) for day in dates
                for metric, value in (("sale_change", 0.1), ("jeonse_supply", 180),
                                      ("buyer_superiority", 80))]
        kb = KBWeekly(pd.DataFrame(rows, columns=["date", "region", "metric", "value"]),
                      {"서구": code + "00000"}, identity_verified=True)
        result = sa.build(kb, {"region": "서구", "signal": "BUY", "전세수급": 180,
                               "매수우위지수": 80, "수급출처": "서구"}, SignalConfig(),
                          asof=date(2026, 9, 28), today=date(2026, 9, 28))
        assert result["raw_grade"] == "BUY" and result["assessment_status"] == "held"
        assert "region_boundary_obsolete" in result["risk_flags"]
        assert "2026-07 인천 행정구역 개편" in result["summary"]


def test_datahub_disambiguates_incheon_jung_gu(monkeypatch):
    def source(_path, params):
        return {"날짜리스트": ["20260928"], "데이터리스트": [
            {"지역명": "중구", "지역코드": "1114000000", "dataList": [0.1]},
            {"지역명": "중구", "지역코드": "2811000000", "dataList": [-0.1]},
        ]}
    monkeypatch.setattr(kb_datahub, "_get", source)
    codes = {}
    rows = kb_datahub._change_rows("01", "sale_change", code_sink=codes)
    assert {r[1] for r in rows} == {"중구", "인천 중구"}
    assert codes == {"중구": "1114000000", "인천 중구": "2811000000"}


def test_datahub_rejects_new_same_name_different_code(monkeypatch):
    monkeypatch.setattr(kb_datahub, "_get", lambda *_: {
        "날짜리스트": ["20260928"], "데이터리스트": [
            {"지역명": "서구", "지역코드": "2817000000", "dataList": [0.1]},
            {"지역명": "서구", "지역코드": "2614000000", "dataList": [0.2]},
        ]})
    import pytest
    with pytest.raises(ValueError, match="지역명 코드 충돌"):
        kb_datahub._change_rows("01", "sale_change", code_sink={})


def test_identity_manifest_only_trusts_matching_new_source_files(tmp_path, monkeypatch):
    cache = tmp_path / "long.parquet"
    monkeypatch.setattr(store, "CACHE_FILE", cache)
    monkeypatch.setattr(store, "CODES_FILE", tmp_path / "codes.json")
    monkeypatch.setattr(store, "IDENTITY_FILE", tmp_path / "identity.json")
    monkeypatch.setattr(store, "MACRO_FILE", tmp_path / "macro.json")
    monkeypatch.setattr(kb_datahub, "fetch", lambda: _kb())
    monkeypatch.setattr(kb_datahub, "fetch_macro", lambda: {})
    store.fetch(out=cache, with_supply=False)
    assert store.load(cache).identity_verified

    store.CODES_FILE.write_text('{"중구":"2811000000"}', encoding="utf-8")
    assert not store.load(cache).identity_verified
    store.IDENTITY_FILE.unlink()
    assert not store.load(cache).identity_verified


def test_previous_issuance_explains_same_date_revision_without_mutating_original():
    previous = sa.build(_kb(), _row("BUY"), SignalConfig(),
                        asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert sa.issue_many([previous]) == 1
    current = sa.build(_kb((0.1, 0.1, 0.1, 0.5)), _row("STRONG_BUY"), SignalConfig(),
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    comparison = sa.with_previous(current)
    assert comparison["change"]["type"] == "source_revision"
    assert set(comparison["change"]["changed_reasons"]) == {"sale_momentum", "grade"}
    assert comparison["reasons"][2]["previous_value"] == 0.1
    assert "previous_value" not in current["reasons"][2]


def test_same_market_data_can_become_held_when_source_ages():
    previous = sa.build(_kb(), _row(), SignalConfig(),
                        asof=date(2026, 9, 28), today=date(2026, 9, 28))
    sa.issue_many([previous])
    current = sa.build(_kb(), _row(), SignalConfig(),
                       asof=date(2026, 9, 28), today=date(2026, 10, 20))
    assert current["assessment_status"] == "held"
    comparison = sa.with_previous(current)
    assert comparison["change"]["type"] == "freshness_change"
    assert comparison["change"]["changed_reasons"] == ["safety_status"]


def test_twelve_day_old_kb_observation_cannot_display_strong_buy():
    asof = date(2026, 9, 28)
    current = sa.build(_kb((0.2,) * 4), _row("STRONG_BUY"), SignalConfig(),
                       asof=asof, today=date(2026, 10, 10))
    assert current["raw_grade"] == "STRONG_BUY"
    assert current["assessment_status"] == "held"
    assert current["display_grade"] == "판단 보류"
    assert "source_stale" in current["risk_flags"]
    assert "12일" in current["summary"]
    assert "과거 매수·매도 등급" in current["summary"]
    at_limit = sa.build(_kb((0.2,) * 4), _row("STRONG_BUY"), SignalConfig(),
                        asof=asof, today=date(2026, 10, 6))
    assert at_limit["assessment_status"] == "ready"


def test_hold_summary_names_identity_and_price_conflict():
    ambiguous = sa.build(_kb(identity_verified=False), _row(), SignalConfig(),
                         asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert "같은 이름의 다른 지역" in ambiguous["summary"]
    falling = sa.build(_kb((-0.15,) * 4), _row(), SignalConfig(),
                       asof=date(2026, 9, 28), today=date(2026, 9, 28))
    assert "가격 하락" in falling["summary"]


def test_watch_detail_uses_consecutive_weeks_and_never_promotes_watch():
    def build(change, prior=None, ratio=None, gap=False, today=date(2026, 9, 28), js=180):
        kb = _kb((change,) * 4)
        kb.long.loc[kb.long.metric == "buyer_superiority", "value"] = 45
        kb.long.loc[kb.long.metric == "jeonse_supply", "value"] = js
        if prior is not None:
            day = "2026-08-24" if gap else "2026-08-31"
            kb.long.loc[len(kb.long)] = [pd.Timestamp(day), "중구", "sale_change", prior]
        return sa.build(kb, {**_row("WATCH"), "매수우위지수": 45, "전세수급": js,
                             "거래량비": ratio}, SignalConfig(), asof=date(2026, 9, 28), today=today)

    for assessment, code in [
        (build(.18), "near"), (build(.19998), "near"), (build(.1799), "neutral"),
        (build(.19, js=150), "neutral"), (build(.14, prior=.4), "cooling"),
        (build(.14, prior=.4, gap=True), "neutral"), (build(-.20), "decline"),
        (build(-.01, ratio=.8), "decline"), (build(-.01, ratio=.81), "neutral"),
        (build(-.01), "neutral"), (build(.15, ratio=.6), "neutral"),
    ]:
        assert assessment["watch_detail"]["code"] == code
        assert assessment["watch_detail"]["reason"]
        assert assessment["raw_grade"] == "WATCH" and assessment["display_grade"] == "관망"
        ref = sa.listing_reference({**assessment, "display_signal": "WATCH"}, assessment["asof"])
        assert ref["watch_code"] == code and ref["grade"] == "WATCH" and not ref["previous"]
    boundary = build(.19998)
    assert not boundary["reasons"][2]["passing"] and boundary["buy_rule"]["passed"] == 1
    assert "0.0001%p 미만" in boundary["watch_detail"]["reason"]
    expired = build(.19, today=date(2026, 10, 26))
    assert "watch_detail" not in expired
    assert "watch_detail" not in sa.build(_kb(), _row(), SignalConfig(),
                                           asof=date(2026, 9, 28), today=date(2026, 9, 28))
    issued = {**build(.19), "grade": "WATCH"}
    label = {**expired, "display_signal": "HELD", "last_published": issued}
    assert sa.listing_reference(label, expired["asof"])["watch_code"] == "near"
    assert sa.listing_reference({**label, "risk_flags": ["market_inputs_missing"]}, expired["asof"]) is None
