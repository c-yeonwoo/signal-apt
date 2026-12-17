"""Price cohorts, warnings and safe rollout under incomplete inputs."""
from datetime import date, timedelta
import time
from xml.etree import ElementTree as ET

import pandas as pd
import pytest

from realty_signal import api, db, store
from realty_signal.ingest import transaction_source
from realty_signal.ingest.kb_weekly import KBWeekly
from realty_signal.routes import market
from realty_signal.services import cycle_volume as cv, market_data as md, tier_rotation as tr
from realty_signal.signals.market_flow import volume_months
from realty_signal.signals.regime import classify, warning

TODAY = date(2026, 12, 17)
MONTHS = volume_months(TODAY)


@pytest.mark.parametrize("rises,ratio,expected", [
    ([2, 1, .5, .2, -.2], .6, 0),
    ([-3, -2, -1, -.5, -.1], .6, 0),
    ([.4, .4, .9, .9, 1.5], .6, 1),
    ([.1, .5, .9, 1.2, 2.], .6, 2),
    ([-.1, .5, .9, 1.2, 2.], .8, 2),
    ([-.1, .5, .9, 1.2, 2.], None, 2),
    ([-.1, .5, .9, 1.2, 2.], .799, 3),
])
def test_stage_is_not_an_automatic_sell(rises, ratio, expected):
    rows = [{"region": str(i), "price": 5000-i, "rise": rises[i//5]} for i in range(25)]
    result = classify(rows, seoul=True)
    v = {"ratio": ratio} if ratio is not None else None
    assert warning(result, v)["level"] == expected
    assert warning(classify(rows), v)["level"] is None  # metro guard still applies
    assert not classify(rows[:-1], seoul=True)
    assert all("급지" not in r for r in rows)


@pytest.fixture
def cohort(monkeypatch):
    codes = {"서울": "1100000000", "경기": "4100000000", "인천": "2800000000",
             "옛구": "2811000000", "경기시": "4190000000"}
    rates, items = {}, {}
    for prefix, size in (("11", 25), ("41", 47), ("28", 10)):
        for i in range(size):
            name = f"{prefix}-{i}" if prefix != "41" else f"경기시 {i}구"
            code = f"{prefix}{i+1:03d}"
            codes[name] = code + "00000"
            rates[name] = [-.43, .75, 1.22, 1.56, 2][i//5] if prefix == "11" else -.25
            items[code] = {"price": (9000-i*100 if prefix == "11" else 900+i*20),
                           "counts": dict.fromkeys(MONTHS[-3:], 5)}
    dates = pd.date_range(end="2026-12-07", periods=60, freq="W-MON")
    frame = pd.DataFrame([(r, d, "sale_change", rates.get(r, .8)/8) for r in codes for d in dates],
                         columns=["region", "date", "metric", "value"])
    kb = KBWeekly(frame, codes, True)
    monkeypatch.setattr(md, "kb", lambda: kb)
    for module in (api, md, tr, cv):
        monkeypatch.setattr(module, "today_kst", lambda: TODAY)
    monkeypatch.setattr(store, "load_localities", lambda: pytest.fail("transport cache used"))
    monkeypatch.setattr(tr.config, "public_data_key", lambda: "synthetic")
    monkeypatch.setattr(tr, "district_price", lambda code, months, key: items[code])
    monkeypatch.setattr(tr, "_history", lambda *args: False)
    seoul_codes = cv.seoul_codes(kb)
    db.kv_set(cv.SEOUL_KEY, {"codes": seoul_codes, "checked_on": TODAY.isoformat(),
                            "series": {"11000": {m: 100 if m in MONTHS[:-3] else 60 for m in MONTHS}}})
    return kb


def test_scope_independence_and_no_live_calls_on_read(cohort, monkeypatch):
    assert len(tr.districts(cohort)) == 82
    assert not md.rotation()
    assert not tr.refresh()["ok"]  # metro volume history pending, prices are usable
    scopes = md.rotation()
    assert scopes["서울"]["warning"]["level"] == 3
    assert scopes["수도권"]["warning"]["level"] == 0
    assert scopes["수도권"]["volume"] is None
    monkeypatch.setattr(tr, "district_price", lambda *a: pytest.fail("page called MOLIT"))
    data = api.cycle("11-24")["rotation"]
    assert [r["local_tier"] for r in data] == ["E", "B"]
    assert "regions" not in market.regime() and all("regions" not in r for r in data)
    assert [r["scope"] for r in api.cycle("경기")["rotation"]] == ["수도권"]
    assert "endgame" not in md.regime() and all("막차" not in r for r in md.regime()["regions"].values())
    assert tr.summaries(scopes, "부산", "2600000000") == []
    assert tr.build(cohort, TODAY + timedelta(days=1))["서울"]["status"] == "historical"
    cohort.identity_verified = False
    assert not tr.build(cohort, TODAY)


def test_missing_price_week_or_incomplete_outskirts_do_not_relabel_seoul(cohort):
    tr.refresh()
    latest = cohort.last_date
    cohort.long = cohort.long[~((cohort.long.region == "28-2") & (cohort.long.date == latest))]
    assert list(tr.build(cohort, TODAY)) == ["서울"]
    cohort.long = cohort.long[~((cohort.long.region == "11-2") & (cohort.long.date == latest))]
    assert not tr.build(cohort, TODAY)


def test_refresh_scope_atomicity_and_no_stale_volume_promotion(cohort, monkeypatch):
    actual = tr.district_price
    def fail(code, *args):
        if code == "28001":
            raise tr.cx.SourceUnavailable("quota")
        return actual(code, *args)
    monkeypatch.setattr(tr, "district_price", fail)
    tr.refresh()
    assert list(md.rotation()) == ["서울"]
    monkeypatch.setattr(tr, "district_price", actual)
    tr.refresh()
    assert len(md.rotation()) == 2
    db.kv_set(cv.SEOUL_KEY, {})
    assert tr.build(cohort, TODAY)["서울"]["warning"]["level"] == 2
    snap = db.kv_get(tr.KEY)
    snap["outside"]["collected"] = time.time()-tr.MAX_AGE-1
    db.kv_set(tr.KEY, snap)
    assert list(tr.build(cohort, TODAY)) == ["서울"]
    snap["end"] = "202611"
    db.kv_set(tr.KEY, snap)
    assert not tr.build(cohort, TODAY)


def test_volume_compares_the_same_panel_and_requires_all_months(cohort):
    tr.refresh()
    codes = tr.districts(cohort)
    panel = tr._panel(codes, MONTHS)
    assert tr._panel({"new": "28125", "other": "41111", "서울": "11110"}, MONTHS) == ["41111"]
    base = {"panel": panel, "totals": dict.fromkeys(MONTHS[:-3], 100), "end": MONTHS[-1]}
    db.kv_set(tr.HISTORY, base)
    result = tr.build(cohort, TODAY)
    assert result["수도권"]["volume"]["ratio"] == pytest.approx((60 + 57*5)/200)
    assert result["서울"]["volume"]["ratio"] == .6
    base["totals"].pop(MONTHS[0])
    db.kv_set(tr.HISTORY, base)
    assert tr.build(cohort, TODAY)["수도권"]["volume"] is None


def test_price_excludes_cancellations_and_rejects_wrong_region_or_date(monkeypatch):
    def node(price, cancel=""):
        return ET.fromstring(f"<item><sggCd>11110</sggCd><dealYear>2026</dealYear><dealMonth>10</dealMonth>"
                             f"<dealDay>1</dealDay><dealAmount>{price}</dealAmount><excluUseAr>100</excluUseAr>"
                             f"<cdealType>{cancel}</cdealType></item>")
    rows = [node(n) for n in (100, 200, 30250, 90000, 95000)] + [node(1, "O")]
    monkeypatch.setattr(tr.cx, "today_kst", lambda: TODAY)
    monkeypatch.setattr(transaction_source, "fetch_items", lambda *a, **kw: {"status":"ok","items":rows})
    assert tr.district_price("11110", ["202610"], "key") == {"price":1000, "counts":{"202610":5}}
    with pytest.raises(ValueError):
        tr.district_price("11140", ["202610"], "key")
    with pytest.raises(tr.cx.SourceUnavailable):
        tr.district_price("11110", ["202609"], "key")


def test_public_history_matches_only_same_panel_and_months_until_recheck(monkeypatch):
    baseline = tr.rotation_baseline
    codes = {c: c for c in baseline.PANEL}
    day = baseline.CHECKED
    calls = []

    def one_sale(endpoint, code, key, month, background):
        assert background
        calls.append((code, month))
        return [ET.fromstring(f"<item><sggCd>{code}</sggCd></item>")]

    monkeypatch.setattr(tr, "today_kst", lambda: day)
    monkeypatch.setattr(tr.cx, "_items", one_sale)
    assert tr._history(codes, MONTHS, "key")
    assert not calls and db.kv_get(tr.HISTORY)["totals"] == baseline.TOTALS
    day += timedelta(days=19)
    assert tr._history(codes, MONTHS, "key")
    assert calls == [(code, "202601") for code in baseline.PANEL]
    assert db.kv_get(tr.HISTORY)["totals"]["202601"] == len(codes)
    calls.clear()
    assert tr._history(codes, MONTHS, "key") and not calls
    next_window = MONTHS[1:] + ("202611",)
    assert tr._history(codes, next_window, "key")
    assert calls == [(code, "202608") for code in baseline.PANEL]
    assert list(sorted(db.kv_get(tr.HISTORY)["totals"])) == list(next_window[:-3])
    calls.clear()
    assert tr._history({"new": "41001"}, next_window, "key")
    assert len(calls) == 12 and sum(db.kv_get(tr.HISTORY)["totals"].values()) == 12


def test_failed_history_never_replaces_complete_snapshot(monkeypatch):
    db.kv_set(tr.HISTORY, {"end": "old"})
    wrong = ET.fromstring("<item><sggCd>41999</sggCd></item>")
    monkeypatch.setattr(tr.cx, "_items", lambda *a, **kw: [wrong])
    assert not tr._history({"new": "41001"}, MONTHS, "key")
    assert db.kv_get(tr.HISTORY) == {"end": "old"}


def test_missing_district_cannot_reduce_the_metro_denominator(cohort):
    cohort.codes.pop("28-3")
    tr.refresh()
    assert list(tr.build(cohort, TODAY)) == ["서울"]


def test_invalid_outer_price_does_not_hide_seoul_and_future_is_rejected(cohort):
    tr.refresh()
    snap = db.kv_get(tr.KEY)
    snap["outside"]["items"]["28001"]["price"] = 0
    db.kv_set(tr.KEY, snap)
    assert list(tr.build(cohort, TODAY)) == ["서울"]
    assert not tr.build(cohort, date(2026, 12, 6))


def test_exact_five_hundredths_does_not_count_as_an_extra_step():
    rows = [{"region": str(i), "price": 5000-i, "rise": [.1, .15, .7, .75, 1.2][i//5]}
            for i in range(25)]
    result = classify(rows, seoul=True)
    assert result["ascents"] == 2
    assert warning(result, None)["level"] == 1
