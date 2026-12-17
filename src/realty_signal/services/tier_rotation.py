"""Public apartment price ranks and independent regional rotation observations.

Only the leased collector calls MOLIT. Page reads use a verified KB snapshot
and completed public aggregates, never the optional accessibility dataset.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import math
import statistics
import time

from realty_signal import config, db
from realty_signal.ingest import complex as cx
from realty_signal.services import cycle_volume, rotation_baseline
from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES
from realty_signal.signals.freshness import kb_window
from realty_signal.signals.market_flow import observation_cutoff, volume_at, volume_months
from realty_signal.signals.regime import classify, warning
from realty_signal.time_kst import today_kst

KEY = "rotation:prices:v1"
HISTORY = "rotation:volume:v1"
MAX_AGE = 3 * 86400
SCOPES = ("서울", "수도권")


def districts(kb):
    if not getattr(kb, "identity_verified", False):
        return {}
    codes = kb.codes
    seen = Counter(codes.values())
    return {name: code[:5] for name, code in codes.items()
            if isinstance(code, str) and code.startswith(("11", "28", "41"))
            and len(code) == 10 and code.isdigit() and code.endswith("00000")
            and code[2:5] != "000" and code[:5] not in INCHEON_RETIRED_CODES
            and seen[code] == 1 and not any(n.startswith(name + " ") for n in codes)}


def district_price(code, months, key):
    prices, counts = [], {}
    for month in months:
        rows = cx._items(cx._TRADE, code, key, month, background=True)
        counts[month] = len(rows)
        for row in rows:
            if (row.findtext("sggCd") or "").strip() != code:
                raise ValueError("wrong district")
            amount = int((row.findtext("dealAmount") or "").replace(",", ""))
            area = float(row.findtext("excluUseAr") or "")
            if not (amount > 0 and math.isfinite(area) and area > 0):
                raise ValueError("invalid unit price")
            prices.append(amount / (area * .3025))
    if len(prices) < 5:
        raise ValueError("insufficient transactions")
    return {"price": round(statistics.median(prices)), "counts": counts}


def _panel(codes, months):
    # The comparison window must not straddle the creation of a district.
    return sorted(c for c in codes.values() if not c.startswith("11")
                  and months[0] >= cycle_volume.FIRST_CONTRACT_MONTH.get(c, ""))


def _history(codes, months, key):
    """Recheck one month at a time, spreading the 12 baseline refreshes across days."""
    today = today_kst()
    panel = _panel(codes, months)
    if not panel:
        return False
    totals = {}
    for month in months[:-3]:
        cache_key = f"rotation:base:v1:{month}"
        entry = db.kv_get(cache_key) or {}
        # The initial public aggregate expires exactly like a local collection.
        if not entry and tuple(panel) == rotation_baseline.PANEL and month in rotation_baseline.TOTALS:
            entry = {"panel": panel, "day": rotation_baseline.CHECKED.toordinal(),
                     "total": rotation_baseline.TOTALS[month]}
        age = today.toordinal() - entry.get("day", 0)
        if (entry.get("panel") == panel and 0 <= age < 18 + int(month[-2:])
                and type(entry.get("total")) is int and entry["total"] >= 0):
            totals[month] = entry["total"]
            continue
        total = 0
        for code in panel:
            try:
                rows = cx._items(cx._TRADE, code, key, month, background=True)
            except (ValueError, cx.SourceUnavailable):
                return False
            if any((r.findtext("sggCd") or "").strip() != code for r in rows):
                return False
            total += len(rows)
        db.kv_set(cache_key, {"panel": panel, "day": today.toordinal(), "total": total})
        totals[month] = total
    db.kv_set(HISTORY, {"panel": panel, "totals": totals, "end": months[-1]})
    return True


def refresh():
    """Publish complete scopes independently. A partial fetch cannot replace a good cohort."""
    from realty_signal.services import market_data as md

    kb, today = md.kb(), today_kst()
    codes, key = districts(kb), config.public_data_key()
    if not codes or not key:
        return {"ok": False}
    months = volume_months(observation_cutoff(kb.last_date.date(), today))
    snapshot = db.kv_get(KEY, max_age=MAX_AGE) or {}
    if snapshot.get("end") != months[-1] or snapshot.get("codes") != codes:
        snapshot = {"end": months[-1], "codes": codes}

    def get(code):
        try:
            return district_price(code, months[-3:], key)
        except (ValueError, cx.SourceUnavailable):
            return None

    ok = True
    for group in ("seoul", "outside"):
        old = snapshot.get(group) or {}
        if 0 <= time.time() - old.get("collected", 0) < 86400:
            continue
        targets = sorted(c for c in codes.values() if c.startswith("11") == (group == "seoul"))
        with ThreadPoolExecutor(max_workers=3) as workers:
            items = dict(zip(targets, workers.map(get, targets)))
        if not items or not all(items.values()):
            ok = False
            continue
        snapshot[group] = {"collected": time.time(), "items": items}
        db.kv_set(KEY, snapshot)
        md.clear_rotation()
    if not ok:
        return {"ok": False}
    history = db.kv_get(HISTORY, max_age=86400) or {}
    if history.get("end") != months[-1] or history.get("panel") != _panel(codes, months):
        ok = _history(codes, months, key)
        md.clear_rotation()
    return {"ok": ok}


def _volume(scope, kb, codes, items, cutoff, today):
    source = cycle_volume.monthly_for(kb, "서울", today)
    if not source:
        return None
    months = volume_months(cutoff)
    counts = source["counts"]
    n = 25
    if scope == "수도권":
        base = db.kv_get(HISTORY, max_age=MAX_AGE) or {}
        panel = _panel(codes, months)
        if not panel or base.get("panel") != panel or base.get("end") != months[-1]:
            return None
        if not isinstance(base.get("totals"), dict):
            return None
        outside = {**base["totals"], **{m: sum(items[c]["counts"][m] for c in panel) for m in months[-3:]}}
        if any(type(s.get(m)) is not int or s[m] < 0 for m in months for s in (outside, counts)):
            return None
        counts = {m: counts[m] + outside[m] for m in months}
        n += len(panel)
    result = volume_at(counts, cutoff)
    if result:
        result.update(n_regions=n, source="서울부동산정보광장" if scope == "서울" else "서울부동산정보광장·국토교통부")
    return result


def build(kb, today: date):
    """Return scope summaries plus separate membership maps for the regional view."""
    codes = districts(kb)
    if not codes:
        return {}
    asof = kb.last_date.date()
    if asof > today:
        return {}
    cutoff = observation_cutoff(asof, today)
    months = volume_months(cutoff)
    snapshot = db.kv_get(KEY, max_age=MAX_AGE) or {}
    if snapshot.get("end") != months[-1] or snapshot.get("codes") != codes:
        return {}
    items = {}
    for group in ("seoul", "outside"):
        batch = snapshot.get(group) or {}
        stamp = batch.get("collected") if isinstance(batch, dict) else None
        if (isinstance(stamp, (int, float)) and 0 <= time.time() - stamp < MAX_AGE
                and isinstance(batch.get("items"), dict)):
            items.update({code: row for code, row in batch["items"].items()
                          if isinstance(row, dict) and type(row.get("price")) is int and row["price"] > 0
                          and code.startswith("11") == (group == "seoul")})
    data = kb.long
    data = data[data.metric == "sale_change"]
    days = sorted(data.date.unique())[-8:]
    if len(days) != 8 or days[-1] != kb.last_date:
        return {}
    weekly = data[data.date.isin(days)]
    changes = {}
    for name, part in weekly.groupby("region"):
        if len(part) == 8 and part.date.is_unique and all(map(math.isfinite, part.value)):
            changes[name] = round(float(part.sort_values("date").value.sum()), 2)
    out = {}
    for scope in SCOPES:
        cohort = {n: c for n, c in codes.items() if scope == "수도권" or c.startswith("11")}
        coverage = Counter(c[:2] for c in cohort.values())
        if (coverage["11"] != 25 or scope == "수도권" and (coverage["41"] < 47 or coverage["28"] < 10)
                or not cohort.keys() <= changes.keys() or not set(cohort.values()) <= items.keys()):
            continue
        rows = [{"region": name, "price": items[code]["price"], "rise": changes[name]}
                for name, code in cohort.items()]
        result = classify(rows, seoul=scope == "서울")
        if not result or result["quality"] != "ok":
            continue
        try:
            volume = _volume(scope, kb, codes, items, cutoff, today)
        except (KeyError, TypeError, ValueError, AttributeError):
            volume = None
        state = warning(result, volume)
        out[scope] = {
            "scope": scope, "asof": asof.isoformat(),
            "status": "ready" if kb_window(asof, today)["current"] else "historical",
            "start": months[-3], "end": months[-1], "volume": volume, "warning": state,
            "regions": {name: {"급지": row["급지"], "평단가": row["평단가"], "rise": row["rise"]}
                        for name, row in result["regions"].items()},
            **{k: result[k] for k in ("tier_avgs", "ascents", "descents", "gap", "n_regions",
                                     "upper_mean", "lower_mean", "window", "desc")},
        }
    return out


def summaries(scopes, region=None, code=None):
    if code is not None and not code.startswith(("11", "41", "28")):
        return []
    result = []
    for scope in SCOPES:
        if scope == "서울" and code is not None and not code.startswith("11"):
            continue
        data = scopes.get(scope)
        if not data:
            result.append({"scope": scope, "status": "unavailable"})
            continue
        summary = {k: v for k, v in data.items() if k != "regions"}
        summary["local_tier"] = data["regions"].get(region, {}).get("급지")
        result.append(summary)
    return result
