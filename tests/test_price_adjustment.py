"""Price adjustment uses only known, verified past evidence. No network, ads or API key."""
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from runpy import run_path

import pandas as pd
import pytest

from realty_signal.area import area_hundredths
from realty_signal.ingest.kb_weekly import KBWeekly
from realty_signal.services import market_data, price_adjustment as adj

TODAY = date(2026, 12, 18)


def market():
    rows = [(day, name, "sale_change", value)
            for day in pd.date_range("2026-01-05", "2026-12-21", freq="W-MON")
            for name, value in (("전국", 0.), ("노원구", .1), ("구리시", -.1))]
    return KBWeekly(pd.DataFrame(rows, columns=["date", "region", "metric", "value"]),
                    {"전국":"0000000000", "노원구":"1135000000", "구리시":"4131000000"}, True)


def test_compound_only_published_observations_of_verified_district_no_parent_fallback():
    kb = market()
    factors = adj.make_factors(kb, TODAY)
    assert factors["11350"][0] == "2026-12-14"
    assert factors["11350"][1]["2026-11"] == pytest.approx(1.001**5)
    assert factors["41310"][1]["2026-11"] == pytest.approx(.999**5)
    assert factors["11350"][1]["2026-12"] == 1
    assert adj.make_factors(kb, TODAY - timedelta(days=1))["11350"][0] == "2026-12-07"
    kb.long = kb.long[~((kb.long.date == "2026-11-30") & (kb.long.region == "노원구"))]
    assert "2026-11" not in adj.make_factors(kb, TODAY)["11350"][1]
    kb.codes["중복"] = kb.codes["노원구"]
    assert "11350" not in adj.make_factors(kb, TODAY)
    kb.identity_verified = False
    assert not adj.make_factors(kb, TODAY)


def test_no_stale_or_impossible_index_and_same_day_correction_invalidates_cache(monkeypatch):
    kb = market()
    monkeypatch.setattr(market_data, "kb", lru_cache(maxsize=1)(lambda: kb))
    market_data.clear_caches()
    assert adj.district_factors(TODAY)
    kb.long.loc[kb.long.date=="2026-12-14", "value"] = float("inf")
    market_data.clear_caches()
    assert not adj.district_factors(TODAY)
    market_data.clear_caches()
    assert not adj.make_factors(kb, TODAY + timedelta(days=30))


def samples():
    return [{"층": f, "가격": p, "거래월": m, "준공연도": 2010, "area100": 5998}
            for f,p,m in [(1,91400,"2026-11"), (7,100000,"2026-10"), (9,100000,"2026-10")]]


def calculate(rows, floor=2, area=59.98):
    return adj.reference(rows, area, floor, TODAY, 12,
                         ("2026-12-14", {"2026-11":1., "2026-10":1.05, "2026-06":1.1}))


def test_floor_then_kb_on_each_trade_before_median_and_fine_area_rounding():
    rows = samples() + [dict(samples()[1], area100=5997, 가격=50000)]
    assert area_hundredths("59.975") == 5998
    result = calculate(rows)
    assert result["raw_median"] == 100000
    assert result["floor_median"] == 94900
    assert result["price"] == 99645
    assert result["count"] == 3 and result["months"] == 3
    assert calculate(rows, area=59.97) is None
    assert calculate(rows, area=84.98) is None
    assert calculate(rows, floor=31) is None
    assert rows[0]["가격"] == 91400


@pytest.mark.parametrize("change", [{"층": None}, {"층": True}, {"층": 31}, {"준공연도": 2011},
                                   {"가격": 1}, {"가격": float("nan")}, {"area100": None},
                                   {"거래월":"2026-09"}, {"거래월":"2027-01"}])
def test_sparse_invalid_or_mixed_history_does_not_get_an_estimate(change):
    rows = samples()
    rows[0].update(change)
    assert calculate(rows) is None


def test_requires_two_contract_months_and_recent_sale_even_if_history_is_large():
    rows = [dict(r, 거래월="2026-11") for r in samples()]
    assert calculate(rows) is None
    rows.append(dict(rows[0], 거래월="2026-06"))
    assert calculate(rows)["months"] == 9
    assert not calculate([dict(r, 거래월="2026-06") for r in rows])


def test_month_replay_excludes_late_contracts_and_the_whole_target_month():
    replay = run_path(str(Path(__file__).resolve().parents[1] / "scripts/audit/adjusted_sales.py"))["replay"]
    def sale(day, floor, price=100000):
        return date.fromisoformat(day), {"층": floor, "가격": price, "거래월": day[:7],
                                         "area100": 5998, "준공연도": 2010}
    data = {("11350", "a", 60.0, 2010, "상계동", "1"): [
        sale("2026-08-10", 6), sale("2026-08-12", 12), sale("2026-09-01", 11),
        sale("2026-09-25", 1, 200000), sale("2026-10-01", 1, 200000),
        sale("2026-11-01", 1), sale("2026-11-30", 1, 200000)]}
    early = replay(data, market(), 45, months=["202611"])["all"]
    assert early["targets"] == early["additional"]["n"] == 2
    assert "previous" not in early
    assert replay(data, market(), 65, months=["202611"])["all"] == {"targets": 2}


def test_blend_requires_decline_consistent_recent_fine_area_nearby_trades():
    rows = [dict(r, 층=8, 가격=100000) for r in samples()]
    def price(data, ratio):
        return adj.reference(data, 59.98, 8, TODAY, 12,
                             ("2026-12-14", {"2026-11":ratio, "2026-10":ratio, "2026-05":ratio}))
    blended = price(rows, .94)
    assert blended["price"] == 98000 and blended["index_price"] == 94000
    assert blended["nearby_price"] == 100000 and blended["nearby_count"] == 3
    assert price(rows, 1.06)["price"] == 106000
    assert "nearby_price" not in price(rows, .85)
    assert "nearby_price" not in price([dict(rows[0], 층=15), *rows[1:]], .94)
    assert "nearby_price" not in price([dict(rows[0], 층=15), *rows[1:], dict(rows[0], area100=5999)], .94)


def test_sparse_requires_close_prices_distinct_months_same_vintage_and_complete_index():
    rows = [dict(r, 층=8, 가격=100000) for r in samples()[:2]]
    index = ("2026-12-14", {"2026-11":1., "2026-10":1., "2026-02":1., "2026-01":1.})
    def band(data):
        return adj.reference(data, 59.98, 8, TODAY, 12, index, sparse=True)
    assert band(rows)["low"] == 88000 and band(rows)["high"] == 112000
    assert not band(rows[:1])
    for change in [{"거래월":"2026-10"}, {"거래월":"2026-09"}, {"거래월":"2027-01"},
                   {"가격":112001}, {"area100":5997}, {"층":0}, {"준공연도":2011}]:
        assert not band([dict(rows[0], **change), rows[1]])
    assert not band([dict(rows[0], 거래월="2026-01"), dict(rows[1], 거래월="2026-02")])
    assert not band([*rows, dict(rows[0], 가격=60000)])


def test_extended_band_size_and_time_safeguards():
    rows = [dict(samples()[1], 거래월=m, 층=8, 가격=100000) for m in ("2026-10","2025-01")]
    ratios = {"2026-10":1., "2025-01":1., "2025-07":1., "2025-06":1.}
    def calc(data, target=59.98):
        return adj.history_band(data, target, 8, TODAY, 24, ("2026-12-14", ratios))
    assert calc(rows)["months"] == 24
    assert calc([dict(rows[0], 거래월="2025-07"), rows[1]])["width_pct"] == 18
    assert not calc([dict(rows[0], 거래월="2025-06"), rows[1]])
    assert not calc(rows[:1]) and not calc(rows[:1]*4)
    for change in ({"가격":125000}, {"층":31}, {"준공연도":2012}, {"거래월":"2024-12"},
                   {"거래월":"2025-02"}, {"거래월":"2027-01"}, {"area100":8400}, {"area100":6001}):
        assert not calc([rows[0], dict(rows[1], **change)])
    result = calc([rows[0], dict(rows[1], area100=5950)])
    assert result["similar"] and result["min_m2"] == 59.5 and result["width_pct"] == 16
    assert not calc([dict(t, area100=8499) for t in rows], 85.01)
    ratios.update({"2026-10":1.3, "2025-01":1.4})
    high = calc(rows)
    assert high["width_pct"] == 18 and (high["low"]+high["high"])/2 == 128000
    ratios["2025-01"] = 1.46
    assert not calc(rows)


def test_local_band_uses_comparable_repeat_sizes_and_registered_towers_only():
    def row(month, price, size=5998, tower=None):
        return dict(거래월=month, 층=8, 가격=price, area100=size, 준공연도=2010, tower=tower)

    rows = [row("2026-10", 100000, tower="a"), row("2025-08", 95000, tower="b")]
    other = [row("2026-09", 130000, 8499), row("2026-08", 131000, 8499),
             row("2025-10", 131000, 8499), row("2025-09", 132000, 8499)]
    ratios = {r["거래월"]: 1.03 if r["거래월"].startswith("2026") else 1.15 for r in rows + other}

    def band(data, tower=None):
        return adj.local_band(data, 59.98, 8, TODAY, 24, ("2026-12-14", ratios), tower=tower)

    plain = band(rows)
    assert plain["same_tower_count"] == 0 and "trend_pp" not in plain
    assert band(rows, "b")["same_tower_count"] == 1
    assert band(rows, "b")["low"] > plain["low"]
    assert band(rows, "missing") == plain
    adjusted = band(rows + other, "a")
    assert adjusted["trend_pp"] < 0 and adjusted["count"] == 2
    assert adjusted["low"] < band(rows, "a")["low"]
    assert "tower" not in adjusted and "price" not in adjusted
    assert band(rows + [dict(r, 준공연도=2001) for r in other]) == plain
    assert band(rows + [dict(r, 거래월="2027-01") for r in other]) == plain
    assert not band([rows[0], dict(rows[1], 가격=45000)])


def test_single_month_rescue_requires_recent_distinct_floors_and_exact_sizes():
    row = dict(거래월="2026-10", 층=8, 가격=80000, area100=5998, 준공연도=2010)
    factors = ("2026-12-14", {"2026-10": 1., "2026-06": 1.})
    def rescue(rows):
        return adj.local_band(rows, 59.98, 8, TODAY, 24, factors)

    assert not rescue([row]) and not rescue([row, row])
    assert rescue([row, dict(row, 층=9)])["count"] == 2
    for change in ({"가격": 60000}, {"area100": 5999}, {"준공연도": 2012}, {"층": 0}):
        assert not rescue([row, {**row, "층": 9, **change}])
    assert not rescue([dict(row, 거래월="2026-06", 층=f) for f in (8, 9)])


def test_replay_masks_registration_on_or_after_cutoff(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts.audit.history_sales import _known
    day = date(2026, 8, 1)
    sale = date(2026, 4, 10)
    for stamp in ("", "26.03.01", "26.08.01", "26.12.01", "26.04.31"):
        assert _known(dict(tower="abc", registered=stamp), sale, day)["tower"] is None
    assert _known(dict(tower="abc", registered="26.07.31"), sale, day)["tower"] == "abc"


def _extra(rows, area=59.98, floor=8):
    ratios = {row["거래월"]: 1. for row in rows}
    return adj.supported_band(rows, area, floor, TODAY, 24, ("2026-12-14", ratios))


def test_sparse_only_uses_nearby_floors_and_does_not_extrapolate_tower_premiums():
    sales = [dict(r, 층=i, 가격=100000) for i, r in zip((29, 30, 34), samples())]
    assert _extra(sales, floor=35)["support"] == "upper"
    assert not _extra(sales, floor=37)
    assert not _extra(sales[:2], floor=35)
    assert not _extra([dict(r, 거래월="2026-10") for r in sales], floor=35)
    assert not _extra([dict(r, area100=6001) for r in sales], floor=35)
    assert not _extra(sales, floor=101)
    assert _extra([dict(r, 층=9, 가격=100000) for r in samples()[:2]])["support"] == "near_floor"


def test_adjacent_and_pooled_do_not_cross_segment_or_exclude_inconvenient_prices():
    sales = [dict(r, area100=5500, 층=8, 가격=90000) for r in samples()]
    assert _extra(sales)["support"] == "adjacent_size"
    assert not _extra(sales, 60.01)
    assert not _extra(sales, 85.01)
    assert not _extra(sales + [dict(sales[0], 가격=50000)])
    assert not _extra(sales + [dict(sales[0], 준공연도=2011)])
    more = [dict(r, area100=5100) for r in sales] + [dict(sales[0], area100=5100, 거래월=m)
                                                       for m in ("2026-09", "2026-08")]
    assert _extra(more)["support"] == "pooled"
    assert not _extra(more[:-1])
    assert not _extra([dict(r, area100=4600) for r in more])


def test_single_anchor_requires_independent_peer_market_and_price_agreement():
    peers = [dict(r, 층=10, 가격=90000, area100=5999) for r in samples()]
    target = dict(peers[0], 거래월="2025-10", 가격=80000, area100=5199)
    assert not _extra([target], 51.99)
    assert not _extra(peers, 51.99)
    assert not _extra(peers[:-1] + [target], 51.99)
    band = _extra(peers + [target], 51.99)
    assert band["count"] == 4 and band["support"] == "corroborated"
    assert band["anchor_month"] == "2025-10" and band["peer_min_m2"] == 59.99
    assert not _extra(peers + [dict(target, 가격=60000)], 51.99)
    for override in ({"area100": 6001}, {"거래월": "2026-01"}, {"준공연도": 2014}):
        assert not _extra([dict(r, **override) for r in peers] + [target], 51.99)
    assert not adj.supported_band(peers + [target], 51.99, 8, TODAY, 24, ("2026-12-14", {}))


def test_two_old_low_floor_trades_shrink_weights_without_discarding_a_sale():
    rows = [dict(samples()[0], 거래월="2026-05", 가격=90000), dict(samples()[1], 거래월="2025-07", 가격=110000)]
    args = rows, 59.98, 17, TODAY, 24, ("2026-12-14", {r["거래월"]: 1. for r in rows})
    old = adj.local_band(*args, stabilize=False)
    stable = adj.local_band(*args)
    assert stable["stabilized"] and stable["count"] == old["count"] == 2
    assert old["low"] < stable["low"] < adj.history_band(*args)["low"]
    assert adj.local_band(list(reversed(rows)), *args[1:]) == stable


def test_checked_floor_band_uses_only_known_tower_and_checks_other_floors():
    def sale(month, level, price, tower):
        return dict(거래월=month, 층=level, 가격=price, area100=5998, 준공연도=2010, tower=tower)

    def check(rows, tower="a", area=59.98, floor=17):
        return adj.checked_floor_band(rows, area, floor, TODAY, 24,
                                      ("2026-12-14", {r["거래월"]: 1.0 for r in rows}), tower=tower)

    rows = [sale("2026-10", 6, 100000, "a"), sale("2025-11", 8, 101000, "a")]
    found = check(rows)
    assert found["support"] == "tower_check" and found["same_tower_count"] == 2
    assert not check(rows, tower=None)
    assert not check(rows, tower="b")
    assert not check(rows, area=60.01)
    assert not check([rows[0], dict(rows[1], 거래월="2026-10")])
    assert not check(rows + [sale("2026-10", 14, 150000, "b"), sale("2026-09", 15, 150000, "c"),
                             sale("2026-11", 17, 150000, "b")])
    assert not check(rows + [dict(rows[1], 거래월="2027-01")])
    assert not check(rows + [dict(rows[1], 준공연도=2020)])
    assert not check(rows, floor=31)
    floor = check(rows, floor=10, tower=None)
    assert floor["support"] == "floor_check" and floor["same_tower_count"] == 0
    assert check(rows, floor=10, tower=None) == check(rows[::-1], floor=10, tower=None)
