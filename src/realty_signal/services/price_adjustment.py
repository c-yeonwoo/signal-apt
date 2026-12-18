"""A separate floor/time reference. Never overwrite observed medians or price screens."""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from math import isfinite, prod
from statistics import median

from realty_signal.area import area_hundredths
from realty_signal.signals.freshness import kb_window

# Median relative to floors 6–15 in the same complex, fine area, year and contract
# month, Sep 2025–Apr 2026. Beyond 30 floors the training sample is too sparse.
_LOW = (0.914, 0.949, 0.969, 0.981, 0.989)


def floor_factor(floor):
    if type(floor) is not int or not 1 <= floor <= 30:
        return None
    if floor <= 5:
        return _LOW[floor - 1]
    return 1.0 if floor <= 15 else 1.004 if floor <= 20 else 1.008


def make_factors(kb, today):
    """Compound published district changes since each sale month's midpoint.

    A skipped national publication is not a zero change. A district missing
    on a published date cannot be used across that gap.
    """
    from realty_signal.services.tier_rotation import districts

    codes = districts(kb)
    if not codes:
        return {}
    end = today - timedelta(days=4)  # Monday observation, Friday release
    table = kb.long
    table = table[(table.metric == "sale_change") & table.date.between(
        (today - timedelta(days=400)).isoformat(), end.isoformat())]
    if table.empty or table.duplicated(["date", "region"]).any():
        return {}
    weekly = table.pivot(index="date", columns="region", values="value").sort_index()
    if "전국" not in weekly:
        return {}
    days = [stamp.date() for stamp in weekly.index]
    last = days[-1]
    if not kb_window(last, today)["current"] or last.weekday() != 0:
        return {}
    out = {}
    for region, code in codes.items():
        if region not in weekly:
            continue
        valid = []
        for day, country, change in reversed(list(zip(days, weekly["전국"], weekly[region]))):
            if (day.weekday() != 0 or not isfinite(country) or not isfinite(change)
                    or abs(change) > 5 or (valid and (valid[-1][0] - day).days not in (7, 14))):
                break
            valid.append((day, 1 + change / 100))
        ratios = {}
        month = today.replace(day=1)
        for _ in range(12):
            midpoint = min(month.replace(day=15), last)
            if not valid or valid[-1][0] > midpoint:
                break
            ratio = prod(x for day, x in valid if day > midpoint)
            if 0.8 <= ratio <= 1.25:
                ratios[month.strftime("%Y-%m")] = ratio
            month = (month - timedelta(days=1)).replace(day=1)
        if ratios:
            out[code] = (last.isoformat(), ratios)
    return out


@lru_cache(maxsize=2)
def district_factors(today):
    from realty_signal.services.market_data import kb
    try:
        return make_factors(kb(), today)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return {}  # Keep raw evidence usable while the shared market cache is unavailable.


def reference(rows, area, floor, asof, months, factors):
    """Only use fine-area matches and complete, recent, same-vintage evidence."""
    target = floor_factor(floor)
    if not target or not factors:
        return None
    index_date, ratios = factors
    size = area_hundredths(area)
    matched = []
    for row in rows:
        if row.get("area100") != size:
            continue
        month = row["거래월"]
        day = date.fromisoformat(month + "-01")
        age = (asof.year - day.year) * 12 + asof.month - day.month
        if not 0 <= age < months:
            return None
        level, price, year = row.get("층"), row.get("가격"), row.get("준공연도")
        factor = floor_factor(level)
        if (not factor or type(price) not in (int, float) or not isfinite(price) or price <= 0
                or type(year) is not int or not 1900 <= year <= day.year):
            continue
        matched.append((age, row))
    if len(matched) < 3 or min(i for i, _ in matched) >= 6:
        return None
    for window in sorted({min(m, months) for m in (3, 6, 9, 12)}):
        selected = [r for age, r in matched if age < window]
        dates = {r["거래월"] for r in selected}
        if len(selected) >= 3 and len(dates) >= 2:
            break
    else:
        return None
    if len({r["준공연도"] for r in selected}) != 1 or not dates <= ratios.keys():
        return None
    raw = [r["가격"] for r in selected]
    leveled = [r["가격"] * target / floor_factor(r["층"]) for r in selected]
    aligned = [p * ratios[r["거래월"]] for p, r in zip(leveled, selected)]
    estimate = median(aligned)
    if not isfinite(estimate) or estimate <= 0 or max(aligned) > min(aligned) * 1.5:
        return None
    return {"price": round(estimate), "raw_median": round(median(raw)),
            "floor_median": round(median(leveled)), "area_m2": size / 100,
            "count": len(selected), "months": window, "index_date": index_date,
            "first": min(dates), "last": max(dates)}
