"""Current price, conditional confirmation, and district aggregate safety."""
from datetime import date, timedelta
from io import BytesIO
import json
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pandas as pd
import pytest

from realty_signal import api, db
from realty_signal.ingest import complex as cx
from realty_signal.services import cycle_volume as cv, market_data as md
from realty_signal.signals.market_flow import (confirmations, confirmed_flow, price_phase,
                                               volume_at, volume_months)
from realty_signal.signals.cycle import current_phase
from test_cycle import WeeklyKB


ASOF = date(2026, 12, 7)
TODAY = date(2026, 12, 17)


def _counts(day=TODAY, recent=50):
    months = volume_months(day)
    return {m: 100 if i < 12 else recent for i, m in enumerate(months)}


def _source(counts):
    return {"counts": counts, "source": "서울부동산정보광장", "checked_on": TODAY.isoformat()}


def _kb(values):
    kb = WeeklyKB(values)
    kb.sale.index = pd.date_range(end=ASOF, periods=len(values), freq="W-MON")
    return kb


def test_report_delay_and_denominator_no_lookahead():
    assert volume_months(date(2026, 12, 4))[-1] == "202609"
    assert volume_months(date(2026, 12, 5))[-1] == "202610"
    assert volume_months(date(2020, 4, 4))[-1] == "201912"
    assert volume_months(date(2020, 4, 5))[-1] == "202001"
    assert volume_months(date(2020, 5, 4))[-1] == "202002"
    counts = _counts() | {"202611": 100000, "202612": 70000}
    counts.update({"202508": 10, "202607": 190})
    assert volume_at(counts, TODAY) == {
        "ratio": .5, "activity": "위축", "start": "202608", "end": "202610",
        "baseline_start": "202508", "baseline_end": "202607", "total": 150, "baseline_total": 1200}
    assert volume_at(_counts(recent=0), TODAY)["ratio"] == 0
    assert volume_at(dict.fromkeys(counts, 0), TODAY) is None


@pytest.mark.parametrize("bad", [None, -1, "0", True, 4.5])
def test_bad_or_missing_month_cannot_shorten_confirmation(bad):
    assert volume_at(_counts() | {"202605": bad}, TODAY) is None
    assert volume_at({k:v for k,v in _counts().items() if k != "202605"}, TODAY) is None


def test_boundaries_and_no_volume_only_signals():
    assert price_phase(.03, 0) == "상승기"
    assert price_phase(-.03, 0) == "침체기"
    assert price_phase(.08, .10) == "상승기"
    assert price_phase(-.08, -.10) == "침체기"
    for phase in ("회복기", "상승기", "후퇴기", "침체기", "관망"):
        assert confirmations(phase, None) == 4
        assert confirmations(phase, {"ratio": .8}) == 4
        assert confirmations(phase, {"ratio": 1.199}) == 4
        assert confirmations(phase, {"ratio": .799}) == (2 if phase in ("후퇴기", "침체기") else 4)
        assert confirmations(phase, {"ratio": 1.2}) == (2 if phase in ("회복기", "상승기") else 4)
    d = current_phase(_kb([0.] * 60), today=TODAY, monthly=_source(_counts(recent=300)))
    assert d["phase"] == d["early"]["phase"] == "관망"


def test_early_decline_can_disagree_with_current_but_never_change_the_grade():
    # 2 observations of negative 8-week mean; 12-week mean just turned negative.
    kb = _kb([.1] * 60 + [-1., -.6])
    d = current_phase(kb, today=TODAY, monthly=_source(_counts()))
    assert d["market"]["candidate"] == "침체기" and d["market"]["count"] == 1
    assert d["early"]["count"] == d["early"]["confirmed_after"] == 2
    assert d["early"]["phase"] == "침체기"
    assert d["early"]["confirmed_on"] == ASOF.isoformat()
    assert d["market"]["phase"] == d["phase"] == "상승기"
    assert d["volume"]["end"] == "202610" and d["volume"]["ratio"] == .5
    assert d["early"]["since"] == "2026-11-30"
    for source in (None, _source(_counts(recent=130)), _source({"202610": 500})):
        other = current_phase(kb, today=TODAY, monthly=source)
        assert other["market"] == d["market"]
        assert other["early"]["phase"] == "상승기" and other["early"]["required"] == 4
    stale = current_phase(kb, today=TODAY + timedelta(days=1), monthly=_source(_counts()))
    assert stale["status"] == "held" and not {"market", "early", "volume"} & stale.keys()


def test_confirmation_does_not_backdate_monthly_release_or_skip_aborted_run():
    kb = _kb([.1] * 60 + [-1., -.6, -.3])
    # The data window ending October is available Dec 5, after the second reading.
    m = confirmed_flow(kb.sale, 8, today=TODAY, counts=_counts())
    assert m["phase"] == "침체기" and m["confirmed_after"] == 3 and m["confirmed_on"] == "2026-12-07"
    before = confirmed_flow(kb.sale.iloc[:-1], 8, today=TODAY, counts=_counts())
    assert before["phase"] == "상승기" and before["required"] == 4
    d = current_phase(_kb([.1] * 60 + [-1., -.6, -.3, -.3, -.3]), today=TODAY)
    assert d["phase"] == "침체기" and d["market"]["confirmed_after"] == 4
    assert d["early"]["phase"] == "침체기" and d["early"]["confirmed_after"] == 4


def test_invalid_and_short_price_windows_do_not_reuse_long_phase():
    assert current_phase(_kb([.1] * 26), today=TODAY) is None
    ready = current_phase(_kb([.1] * 27), today=TODAY)
    assert ready["phase"] == "상승기" and ready["phase_basis"] is None
    kb = _kb([.1] * 40)
    kb.sale.iloc[-1] = float("inf")
    assert current_phase(kb, today=TODAY) is None
    kb.sale = pd.concat([kb.sale.iloc[:-1], kb.sale.iloc[-2:-1]])
    assert current_phase(kb, today=TODAY) is None


def test_seoul_source_selects_only_sales_and_rejects_repeated_or_incomplete_month(monkeypatch):
    months = ["202609", "202610"]
    rows = [{"trGbnNm":"매매  ", "statYm":ym, "dealCnt":str(i)} for i,ym in enumerate(months)]
    rows.append({"trGbnNm":"전세", "statYm":"202610", "dealCnt":"799"})
    def load(req, **kwargs):
        assert b"selectSigungu=11000" in req.data
        return BytesIO(json.dumps({"result": rows}).encode())
    monkeypatch.setattr(cv.urllib.request, "urlopen", load)
    assert cv._fetch("11000", months) == {"202609": 0, "202610": 1}
    rows.append(rows[0])
    with pytest.raises(ValueError):
        cv._fetch("11000", months)
    rows.pop(0)
    rows.pop(0)
    with pytest.raises(ValueError):
        cv._fetch("11000", months)


def test_city_and_all_districts_publish_together_and_expire(monkeypatch):
    codes = {"서울": "1100000000", **{f"{i}구": f"11{i:03d}00000" for i in range(1, 26)}}
    kb = SimpleNamespace(codes=codes, regions=list(codes), identity_verified=True)
    monkeypatch.setattr(md, "kb", lambda: kb)
    monkeypatch.setattr(cv, "today_kst", lambda: TODAY)
    monkeypatch.setattr(cv, "previous_months", lambda n: [d.strftime("%Y%m") for d in
                        pd.date_range(end="2026-11-01", periods=n, freq="MS")[::-1]])
    monkeypatch.setattr(cv.time, "sleep", lambda _: None)
    def fetch(code, months):
        return dict.fromkeys(months, 25 if code == "11000" else 1)
    monkeypatch.setattr(cv, "_fetch", fetch)
    assert cv.refresh_seoul()["ok"]
    old = cv.monthly_for(kb, "서울", TODAY)
    assert old["counts"]["202610"] == 25
    assert cv.monthly_for(kb, "1구", TODAY)["counts"]["202610"] == 1
    monkeypatch.setattr(cv, "_fetch", lambda c,m: dict.fromkeys(m, 1))
    assert not cv.refresh_seoul()["ok"]
    assert cv.monthly_for(kb, "서울", TODAY) == old
    assert cv.monthly_for(kb, "서울", TODAY + timedelta(days=4)) is None
    kb.codes.pop("1구")
    assert not cv.refresh_seoul()["ok"] and cv.monthly_for(kb, "서울", TODAY) is None


def test_district_requires_verified_identity_and_complete_public_sales_batch(monkeypatch):
    kb = _kb([.1] * 60 + [-1., -.6])
    kb.codes = {"남양주시":"4136000000", "인천 중구":"2811000000"}
    kb.identity_verified = True
    monkeypatch.setattr(api, "_kb", lambda: kb)
    monkeypatch.setattr(api, "today_kst", lambda: TODAY)
    monkeypatch.setattr(cv, "today_kst", lambda: TODAY)
    months = list(volume_months(TODAY)) + ["202611", "202612"]
    def fetch(base, code, key, ym):
        return [ET.fromstring(f"<item><sggCd>{code}</sggCd><dealYear>{ym[:4]}</dealYear>"
                              f"<dealMonth>{ym[4:]}</dealMonth><dealDay>1</dealDay>"
                              f"<cdealType>{cancel}</cdealType></item>") for cancel in ("", "O")]
    monkeypatch.setattr(cx, "_items", fetch)
    cx._items_parallel(cx._TRADE, "41360", "key", months)
    result = api.cycle("남양주시")
    assert result["region_id"] == "kb:4136000000" and result["volume"]["total"] == 3
    assert result["volume"]["source"] == "국토교통부"
    assert api.cycle("인천 중구")["status"] == "unavailable"
    assert api.cycle("중구")["status"] == "unavailable"
    cv.save_district("41360", months, fetch(None,"11110",None,months[0]))
    assert api.cycle("남양주시")["volume"]["total"] == 3
    kb.identity_verified = False
    assert api.cycle("남양주시")["volume"] is None
    assert db.kv_get("cycle:molit:v1:41360")["code"] == "41360"


def test_pre_split_empty_results_are_not_zero_sales():
    months = list(volume_months(TODAY)) + ["202611", "202612"]
    for code, first in (("41597", "202602"), ("28290", "202607")):
        cv.save_district(code, months, [])
        counts = db.kv_get("cycle:molit:v1:" + code)["counts"]
        assert min(counts) == first and counts[first] == 0
        assert volume_at(counts, TODAY) is None


def test_first_observation_survives_volume_revisions_and_retries(monkeypatch):
    from realty_signal.ingest.kb_weekly import KBWeekly
    from realty_signal.services import flow_observations as history

    prices = _kb([.1] * 60 + [-1., -.6]).sale
    kb = KBWeekly(pd.DataFrame({"date": prices.index, "value": prices.values,
                                "metric": "sale_change", "region": "남양주시"}),
                  {"남양주시": "4136000000"}, identity_verified=True)
    monkeypatch.setattr(history, "today_kst", lambda: TODAY)
    monkeypatch.setattr(md, "kb", lambda: kb)
    monkeypatch.setattr(cv, "refresh_seoul", lambda: {"ok": False})
    assert not history.refresh()["ok"]
    keys = db.kv_keys("cycle:record:")
    assert len(keys) == 1
    first = db.kv_get(keys[0])
    assert first["volume"] is None and first["early"]["phase"] == "상승기"
    counts = _counts()
    monkeypatch.setattr(cv, "monthly_for", lambda *_: _source(counts))
    assert history.record(kb) == 1
    counts["202611"] = 9999
    assert history.record(kb) == 0
    counts["202610"] += 1
    assert history.record(kb) == 1
    assert len(db.kv_keys("cycle:record:")) == 3
    assert db.kv_get(keys[0]) == first
    assert {db.kv_get(k)["early"]["phase"] for k in db.kv_keys("cycle:record:")} == {"상승기", "침체기"}
