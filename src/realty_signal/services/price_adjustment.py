"""A separate floor/time reference. Never overwrite observed medians or price screens."""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from math import ceil, isfinite, prod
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
        (today - timedelta(days=760)).isoformat(), end.isoformat())]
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
        for _ in range(24):
            midpoint = min(month.replace(day=15), last)
            if not valid or valid[-1][0] > midpoint:
                break
            ratio = prod(x for day, x in valid if day > midpoint)
            # The wider guard is exclusive to historical bands. reference()
            # independently enforces the original 1.25 maximum for point estimates.
            if 0.8 <= ratio <= 1.45:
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


def select_window(rows: list[dict], asof: date, *, months=6) -> tuple[list[dict], int]:
    """Shortest supported window with three matches. Never use old trades alone."""
    pairs = []
    for row in rows:
        month = date.fromisoformat(row["거래월"] + "-01")
        age = (asof.year - month.year) * 12 + asof.month - month.month
        if age < 0 or age >= months:
            raise ValueError("comparison_month_outside_window")
        pairs.append((row, age))
    for window in sorted({min(n, months) for n in (3, 6, 9, 12)}):
        recent = [row for row, age in pairs if age < window]
        if len(recent) >= 3 or (window == 6 and not recent):
            return recent, window
    return rows, months


def reference(rows, area, floor, asof, months, factors, *, sparse=False, blend=True):
    """Only use fine-area matches and complete, recent, same-vintage evidence."""
    target = floor_factor(floor)
    if not target or not factors or not 1 <= months <= 12:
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
    minimum, freshness = (2, 9) if sparse else (3, 6)
    if len(matched) < minimum or min(i for i, _ in matched) >= freshness:
        return None
    # A sparse range must use ALL observations, never cherry-pick a tight pair.
    windows = [months] if sparse else sorted({min(m, months) for m in (3, 6, 9, 12)})
    for window in windows:
        selected = [r for age, r in matched if age < window]
        dates = {r["거래월"] for r in selected}
        if len(selected) >= minimum and len(dates) >= 2:
            break
    else:
        return None
    if len({r["준공연도"] for r in selected}) != 1 or not dates <= ratios.keys():
        return None
    raw = [r["가격"] for r in selected]
    leveled = [r["가격"] * target / floor_factor(r["층"]) for r in selected]
    aligned = [p * ratios[r["거래월"]] for p, r in zip(leveled, selected)]
    estimate = median(aligned)
    spread = 1.12 if sparse else 1.50
    if (not all(isfinite(p) and p > 0 for p in aligned) or max(aligned) > min(aligned) * spread
            or not all(0.8 <= ratios[m] <= 1.25 for m in dates)):
        return None
    info = {"area_m2": size / 100, "count": len(selected), "months": window,
            "index_date": index_date, "first": min(dates), "last": max(dates)}
    if sparse:
        # A numerical gap or screening score must not be inferred from the midpoint.
        # Outward rounding to 100만원. This is a descriptive band, not a confidence level.
        low = int(estimate * .88 / 100) * 100
        high = ceil(estimate * 112 / 10000) * 100
        return {**info, "low": low, "high": high} if low > 0 else None
    if blend and median(ratios[r["거래월"]] for r in selected) < 1:
        # A district decline may not describe the complex. Give two parts to
        # observed nearby floors and one to the district-adjusted estimate.
        near, _ = select_window([r for _, r in matched if abs(r["층"] - floor) <= 2],
                                asof, months=months)
        if (len(near) >= 3 and len({r["거래월"] for r in near}) >= 2
                and all(r["준공연도"] == selected[0]["준공연도"] for r in near)):
            anchor = median(r["가격"] for r in near)
            if abs(anchor / estimate - 1) <= .12:
                info.update(index_price=round(estimate), nearby_price=round(anchor), nearby_count=len(near),
                            nearby_first=min(r["거래월"] for r in near), nearby_last=max(r["거래월"] for r in near))
                estimate = (estimate + 2 * anchor) / 3
    return {**info, "price": round(estimate), "raw_median": round(median(raw)),
            "floor_median": round(median(leveled))}


def history_band(rows, area, floor, asof, months, factors):
    """Last resort for a verified parcel. No point estimate, rank, or discount."""
    target = floor_factor(floor)
    if not target or not factors or not 1 <= months <= 24:
        return None
    stamp, ratios = factors
    size = area_hundredths(area)
    candidates = []
    for row in rows:
        other = row.get("area100")
        if (type(other) is not int or other <= 0 or abs(other - size) > min(80, size * .01)
                or any(min(other, size) <= boundary < max(other, size) for boundary in (6000, 8500))):
            continue
        day = date.fromisoformat(row["거래월"] + "-01")
        age = (asof.year - day.year) * 12 + asof.month - day.month
        year, price = row.get("준공연도"), row.get("가격")
        if (not 0 <= age < months or type(year) is not int or not 1900 <= year <= day.year
                or type(price) not in (float, int) or not isfinite(price) or price <= 0):
            return None
        level = floor_factor(row.get("층"))
        if level:
            candidates.append((age, row, price * size / other * target / level))
    if len({r["준공연도"] for _, r, _ in candidates}) != 1:
        return None
    for similar in (False, True):
        eligible = [x for x in candidates if similar or x[1]["area100"] == size]
        if len({age for age, _, _ in eligible}) >= 2:
            break
    else:
        return None
    # Pick the shortest complete period by count alone, never by the resulting price.
    for window in sorted({min(m, months) for m in (6, 12, 18, 24)}):
        selected = [(r, p) for age, r, p in eligible if age < window]
        dates = {r["거래월"] for r, _ in selected}
        if len(dates) >= 2:
            break
    else:
        return None
    last_age = min(age for age, _, _ in eligible)
    if (last_age >= (12 if similar else 18)
            or not all(.8 <= ratios.get(m, 0) <= 1.45 for m in dates)):
        return None
    # Shrink the district change toward zero for the long/similar-size band.
    # The district is a proxy for this complex, not a repeat sale of the unit.
    values = [p * (1 + .8 * (ratios[r["거래월"]] - 1)) for r, p in selected]
    mid = median(values)
    if not isfinite(mid) or mid <= 0 or max(values) > min(values) * (1.15 if last_age >= 12 else 1.20):
        return None
    width = 18 if last_age >= 12 or any(ratios[m] > 1.25 for m in dates) else 16
    low, high = int(mid * (100-width) / 10000) * 100, ceil(mid * (100+width) / 10000) * 100
    sizes = [r["area100"] for r, _ in selected]
    if low > 0:
        return {"area_m2": size / 100, "count": len(selected), "months": window,
                "first": min(dates), "last": max(dates), "index_date": stamp,
                "low": low, "high": high, "width_pct": width, "extended": True,
                "similar": similar, "min_m2": min(sizes)/100, "max_m2": max(sizes)/100}
    return None
