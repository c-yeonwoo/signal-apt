"""A separate floor/time reference. Never overwrite observed medians or price screens."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from math import ceil, exp, isfinite, log, prod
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


def _age(month, asof):
    day = date.fromisoformat(month + "-01")
    return (asof.year - day.year) * 12 + asof.month - day.month


def _complex_drift(rows, size, year, asof, months, ratios):
    """Estimate monthly deviation from KB within repeated fine sizes, never across sizes."""
    groups = defaultdict(list)
    for r in rows:
        other, month = r.get("area100"), r.get("거래월")
        price, level = r.get("가격"), floor_factor(r.get("층"))
        if (r.get("준공연도") != year or type(other) is not int or not .55*size <= other <= 1.8*size
                or not level or type(price) not in (int, float) or not isfinite(price) or price <= 0
                or not .8 <= ratios.get(month, 0) <= 1.45):
            continue
        age = _age(month, asof)
        if 0 <= age < months:
            groups[other].append((age, log(price/level), log(ratios[month])))

    slopes = []
    for observations in groups.values():
        ages = [x[0] for x in observations]
        if max(ages) - min(ages) < 5:
            continue
        split = (min(ages) + max(ages)) / 2
        newer = [x for x in observations if x[0] <= split]
        older = [x for x in observations if x[0] > split]
        # Cap the influence of the most actively traded floor plan.
        gap, change, index = (median(x[i] for x in newer) - median(x[i] for x in older)
                              for i in range(3))
        if abs(change) <= .5:
            slopes.extend([(change + index) / max(7, -gap)] * min(4, len(newer), len(older)))
    if len(slopes) < 2:
        return 0, 0
    return median(slopes), len(slopes)


def _local_midpoint(rows, selected, size, tower, asof, months, ratios):
    slope, pairs = _complex_drift(rows, size, selected[0][0]["준공연도"], asof, months, ratios)
    total = weights = adjustment = 0.
    same = 0
    for r, leveled in selected:
        month = r["거래월"]
        age = _age(month, asof)
        close = bool(tower and r.get("tower") == tower)
        same += close
        # Approx. 4.3-month half-life. No implicit preference for missing tower IDs.
        weight = exp(-.16 * age) * (1.7 if close else 1) * (2 if r["area100"] == size else 1)
        raw = r["가격"] * size / r["area100"]
        move = ratios[month] - 1
        delta = 0.
        if abs(move) > .02:
            delta = .5 * min(pairs / 5, 1) * max(-.10, min(.10, slope * age))
        total += weight * (.9 * leveled + .1 * raw) * (1 + .75 * move + delta)
        weights += weight
        adjustment += weight * delta

    info = {"weighted": True, "same_tower_count": same}
    if adjustment:
        info.update(trend_pairs=pairs, trend_pp=round(100 * adjustment / weights, 2),
                    trend_months=months)
    return total / weights, info


def local_band(rows, area, floor, asof, months, factors, *, tower=None, stabilize=True):
    """Reprice established bands. A separate rescue uses all close sizes in six months."""
    band = history_band(rows, area, floor, asof, months, factors, weighted=True, tower=tower,
                        stabilize=stabilize)
    if band or not factors or not floor_factor(floor) or not 6 <= months <= 24:
        return band
    size, target = area_hundredths(area), floor_factor(floor)
    stamp, ratios = factors
    selected = []
    for r in rows:
        other, level = r.get("area100"), floor_factor(r.get("층"))
        if not level or not _close_area(size, other):
            continue
        month = r["거래월"]
        age = _age(month, asof)
        if not 0 <= age < months:
            return None
        if age >= 6:
            continue
        price, year = r.get("가격"), r.get("준공연도")
        if (type(price) not in (int, float) or not isfinite(price) or price <= 0
                or type(year) is not int or not 1900 <= year <= int(month[:4])
                or not .8 <= ratios.get(month, 0) <= 1.25):
            return None
        selected.append((r, price * size / other * target / level))
    dates = {r["거래월"] for r, _ in selected}
    sizes = [r["area100"] for r, _ in selected]
    if len(selected) < 2 or len({r["준공연도"] for r, _ in selected}) != 1:
        return None
    if len(dates) == 1:
        # Distinct floors rule out repeated records from a single unit.
        if set(sizes) != {size} or len({r["층"] for r, _ in selected}) < 2:
            return None
    elif len(selected) < 3:
        return None
    levels = [value * (1 + .75 * (ratios[r["거래월"]] - 1)) for r, value in selected]
    if not all(isfinite(x) and x > 0 for x in levels) or max(levels) > min(levels) * 1.15:
        return None
    mid, info = _local_midpoint(rows, selected, size, tower, asof, months, ratios)
    return _range(mid, info, size, sizes, dates, 6, stamp, 16)


def _range(mid, info, size, sizes, dates, window, stamp, width):
    low, high = int(mid * (100-width) / 10000) * 100, ceil(mid * (100+width) / 10000) * 100
    if low > 0:
        return {**info, "area_m2": size / 100, "count": len(sizes), "months": window,
                "first": min(dates), "last": max(dates), "index_date": stamp,
                "low": low, "high": high, "width_pct": width, "extended": True,
                "similar": set(sizes) != {size}, "min_m2": min(sizes)/100, "max_m2": max(sizes)/100}
    return None


def _close_area(size, other):
    return (type(other) is int and other > 0 and abs(other - size) <= min(80, size * .01)
            and not any(min(other, size) <= boundary < max(other, size) for boundary in (6000, 8500)))


def history_band(rows, area, floor, asof, months, factors, *, weighted=False, tower=None, stabilize=True):
    """Last resort for a verified parcel. No point estimate, rank, or discount."""
    target = floor_factor(floor)
    if not target or not factors or not 1 <= months <= 24:
        return None
    stamp, ratios = factors
    size = area_hundredths(area)
    candidates = []
    for row in rows:
        other = row.get("area100")
        if not _close_area(size, other):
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
    info = {}
    if weighted:
        baseline = mid
        mid, info = _local_midpoint(rows, selected, size, tower, asof, months, ratios)
        if stabilize and len(selected) == 2 and last_age >= 6:
            # A newer ground-floor sale can dominate even after adjustment.
            latest = max(r["거래월"] for r, _ in selected)
            newest = next(r for r, _ in selected if r["거래월"] == latest)
            crosses_low = (newest["층"] <= 3) != (floor <= 3)
            old_low = last_age >= 12 and floor > 5 and all(r["층"] <= 5 for r, _ in selected)
            if crosses_low or old_low:
                mid = (baseline + mid) / 2
                info["stabilized"] = True
    width = 18 if last_age >= 12 or any(ratios[m] > 1.25 for m in dates) else 16
    return _range(mid, info, size, [r["area100"] for r, _ in selected], dates, window, stamp, width)


def _nearby_band(rows, area, floor, asof, months, factors, *, pooled=False):
    """Last resort for a verified complex only. Never grade, rank or compare a point price."""
    if not factors or type(floor) is not int or not 1 <= floor <= 100 or not 12 <= months <= 24:
        return None
    stamp, ratios = factors
    size = area_hundredths(area)
    high = floor > 30
    window = min(18, months) if high or pooled else 12
    candidates = []
    for r in rows:
        other, level = r.get("area100"), r.get("층")
        if (type(other) is not int or other <= 0 or type(level) is not int or not 1 <= level <= 100
                or any(min(other, size) <= limit < max(other, size) for limit in (6000, 8500))):
            continue
        if high:
            if not _close_area(size, other) or abs(level - floor) > 7:
                continue
        elif not floor_factor(level) or abs(other - size) > (.2 * size if pooled else min(800, .10 * size)):
            continue
        month = r["거래월"]
        age = _age(month, asof)
        if age >= window:
            continue
        price, year = r.get("가격"), r.get("준공연도")
        if (age < 0 or type(year) is not int or not 1900 <= year <= int(month[:4])
                or type(price) not in (int, float) or not isfinite(price) or price <= 0
                or not .8 <= ratios.get(month, 0) <= 1.45):
            return None
        # No extrapolation of the floor premium above the calibrated 30 levels.
        scale = 1 if high else .9 * floor_factor(floor) / floor_factor(level) + .1
        value = price * (size / other) ** (.80 if pooled else .85) * scale * (1 + .75 * (ratios[month] - 1))
        weight = exp(-.16 * age) * (2 if other == size else 1)
        candidates.append((r, value, weight))
    if len({r["준공연도"] for r, _, _ in candidates}) != 1:
        return None
    # Select by distance and floor alone. Never remove a sale based on its price.
    near = [x for x in candidates if _close_area(size, x[0]["area100"]) and abs(x[0]["층"] - floor) <= 3]
    if pooled:
        method, selected, minimum, freshness, spread = "pooled", candidates, 5, 6, 1.18
    elif high:
        method, selected, minimum, freshness, spread = "upper", candidates, 3, 9, 1.18
    elif len({r["거래월"] for r, _, _ in near}) >= 2 and _age(max(r["거래월"] for r, _, _ in near), asof) < 6:
        method, selected, minimum, freshness, spread = "near_floor", near, 2, 6, 1.15
    else:
        method, selected, minimum, freshness, spread = "adjacent_size", candidates, 3, 6, 1.16
    dates = {r["거래월"] for r, _, _ in selected}
    if len(selected) < minimum or len(dates) < 2 or _age(max(dates), asof) >= freshness:
        return None
    values = [v for _, v, _ in selected]
    if not all(isfinite(v) and v > 0 for v in values) or max(values) > min(values) * spread:
        return None
    mid = sum(v*w for _, v, w in selected) / sum(w for _, _, w in selected)
    sizes = [r["area100"] for r, _, _ in selected]
    return _range(mid, {"support": method}, size, sizes, dates, window, stamp, 18)


def _corroborated_band(rows, area, floor, asof, months, factors):
    # One sale alone is never enough. Require a separate, recent peer market
    # within the same verified complex and the same 60/85 m² segment.
    size = area_hundredths(area)
    stamp, ratios = factors
    anchor, others = [], []
    for row in rows:
        other, level = row.get("area100"), floor_factor(row.get("층"))
        if (type(other) is not int or not level or abs(other-size) > .5*size
                or any(min(other, size) <= x < max(other, size) for x in (6000, 8500))):
            continue
        age = _age(row["거래월"], asof)
        if not 0 <= age < months:
            return None
        if _close_area(size, other):
            anchor.append(row)
        elif age < 18:
            others.append((abs(log(other/size)), row))
    if len(anchor) != 1 or len(others) < 3:
        return None
    nearest = min(delta for delta, _ in others)
    peers = [r for delta, r in others if delta < nearest + .02]
    dates = {r["거래월"] for r in peers}
    if len(peers) < 3 or len(dates) < 2 or _age(max(dates), asof) >= 6:
        return None
    chosen = anchor + peers
    if len({r.get("준공연도") for r in chosen}) != 1:
        return None
    values = []
    for r in chosen:
        price, year, month = r.get("가격"), r.get("준공연도"), r["거래월"]
        if (type(price) not in (int, float) or not isfinite(price) or price <= 0
                or type(year) is not int or not 1900 <= year <= int(month[:4])
                or not .8 <= ratios.get(month, 0) <= 1.45):
            return None
        scale = .1 + .9*floor_factor(floor)/floor_factor(r["층"])
        values.append(price * scale * (1 + .75*(ratios[month] - 1)))
    point, nearby = values[0] * size/anchor[0]["area100"], values[1:]
    if max(nearby) > min(nearby)*1.30:
        return None
    check = median(v*(size/r["area100"])**.72 for v, r in zip(nearby, peers))
    if not isfinite(check) or not isfinite(point) or abs(check/point - 1) > .13:
        return None
    info = {"support": "corroborated", "anchor_m2": anchor[0]["area100"]/100,
            "anchor_month": anchor[0]["거래월"], "peer_min_m2": min(r["area100"] for r in peers)/100,
            "peer_max_m2": max(r["area100"] for r in peers)/100}
    return _range(.6*point + .4*check, info, size, [r["area100"] for r in chosen],
                  dates | {anchor[0]["거래월"]}, months, stamp, 18)


def supported_band(rows, area, floor, asof, months, factors):
    band = _nearby_band(rows, area, floor, asof, months, factors)
    if band or not factors or not floor_factor(floor) or not 12 <= months <= 24:
        return band
    return (_corroborated_band(rows, area, floor, asof, months, factors)
            or _nearby_band(rows, area, floor, asof, months, factors, pooled=True))


def checked_floor_band(rows, area, floor, asof, months, factors, *, tower=None):
    """Check a local subset against the full complex. No rank or point estimate."""
    if not factors or type(floor) is not int or not 1 <= floor <= 100 or not 12 <= months <= 24:
        return None
    stamp, ratios = factors
    size = area_hundredths(area)
    sales = []
    for r in rows:
        if not _close_area(size, r.get("area100")):
            continue
        level, month, price, year = r.get("층"), r["거래월"], r.get("가격"), r.get("준공연도")
        if type(level) is not int or not 1 <= level <= 100:
            return None
        distance = abs(level - floor)
        if max(level, floor) > 30 and distance > 7:
            continue
        age = _age(month, asof)
        if (not 0 <= age < months or type(year) is not int or not 1900 <= year <= int(month[:4])
                or type(price) not in (int, float) or not isfinite(price) or price <= 0
                or not .8 <= ratios.get(month, 0) <= 1.45):
            return None
        scale = 1 if max(level, floor) > 30 else .1 + .9 * floor_factor(floor) / floor_factor(level)
        value = price * size/r["area100"] * scale * (1 + .75 * (ratios[month] - 1))
        weight = exp(-.16*age) * (2 if size == r["area100"] else 1) / (1 + .08*distance)
        sales.append((r, value, weight, age, distance))
    if len({x[0]["준공연도"] for x in sales}) != 1:
        return None
    recent = [x[1] for x in sales if x[3] < 18]
    if not recent:
        return None
    center = median(recent)
    # Fixed tiers by geometry and time. No price-based exclusion of individual rows.
    for label, window, last, distance, spread in (
            ("tower_check", 18, 9, 30, 1.18), ("floor_check", 18, 9, 5, 1.17),
            ("floor_check", 24, 12, 8, 1.14)):
        same = label == "tower_check"
        if same and not tower:
            continue
        selected = [x for x in sales if x[3] < window and x[4] <= distance
                    and (not same or x[0].get("tower") == tower)]
        dates = {x[0]["거래월"] for x in selected}
        if len(dates) < 2 or min(x[3] for x in selected) >= last:
            continue
        values = [x[1] for x in selected]
        if max(values) > min(values)*spread:
            continue
        mid = sum(x[1]*x[2] for x in selected) / sum(x[2] for x in selected)
        if not isfinite(mid) or abs(mid/center - 1) > .10:
            return None  # Never override conflicting same-building evidence with another tier.
        info = {"support": label, "check_count": len(recent), "floor_distance": distance,
                "same_tower_count": len(selected) if same else 0}
        return _range(mid, info, size, [x[0]["area100"] for x in selected], dates, min(months, window), stamp, 18)
    return None
