"""Audit actual published district grades against subsequent KB changes, never backfills."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import sqlite3
from math import isfinite, prod

from realty_signal import db
from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES, LABELS
from realty_signal.time_kst import KST

DIRECTION = {"STRONG_BUY": 1, "BUY": 1, "SELL_RISK": -1}


def _issued():
    uri = db.DB.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as c:
        yield from c.execute("SELECT region_id,region,asof,issued_at,data FROM signal_assessments "
                             "ORDER BY issued_at,id")


def evaluate(kb, records=None, *, horizon=12):
    """First public decision per district/observation. Anchor at the next Monday after issuance."""
    if horizon not in (4, 12):
        raise ValueError("unsupported horizon")
    codes = kb.codes if kb.identity_verified else {}
    counts = Counter(codes.values())
    eligible = {name: code for name, code in codes.items()
                if isinstance(code, str) and len(code) == 10 and code.isdigit()
                and code[2:5] != "000" and code[5:] == "00000" and counts[code] == 1
                and code[:5] not in INCHEON_RETIRED_CODES}
    latest = kb.last_date.date()
    seen, omitted = set(), Counter()
    samples = defaultdict(lambda: defaultdict(list))
    awaiting = Counter()
    due, reasons = {}, Counter()
    observations = {}
    prices = kb.long[kb.long.metric == "sale_change"]
    for day, region, value in prices[["date", "region", "value"]].itertuples(index=False, name=None):
        if region in eligible:
            key = (region, day.date())
            observations[key] = None if key in observations else value
    cache = {}

    def change(region, base):
        key = (region, base)
        if key not in cache:
            values = [observations.get((region, base + timedelta(weeks=i))) for i in range(horizon + 1)]
            good = all(isinstance(x, (int,float)) and isfinite(x) and x > -100 for x in values)
            cache[key] = (prod(1 + x / 100 for x in values[1:]) - 1) * 100 if good else None
        return cache[key]

    for ref, name, asof, ts, raw in (_issued() if records is None else records):
        if (ref, asof) in seen:
            omitted["revision"] += 1
            continue
        # Do not promote a correction even when the first record was unusable.
        seen.add((ref, asof))
        reason = "malformed"
        try:
            row = json.loads(raw)
            issued = datetime.fromtimestamp(ts / 1e9, KST).date()
            observed = date.fromisoformat(asof)
            if name not in eligible:
                reason = "outside_eligible_districts"
            elif (not isinstance(row, dict) or ref != "kb:" + eligible[name]
                  or row.get("region_id") != ref or row.get("asof") != asof or row.get("region") != name):
                reason = "identity"
            elif not 0 <= (issued - observed).days <= 8:
                reason = "issue_date"
            else:
                reason = None
        except (ValueError, OverflowError, TypeError, OSError):
            pass
        if reason:
            reasons[reason] += 1
            omitted["invalid"] += 1
            continue
        grade = row.get("raw_grade")
        if (row.get("assessment_status") != "ready" or row.get("risk_flags")
                or not isinstance(grade, str) or grade not in DIRECTION or row.get("display_grade") != LABELS[grade]):
            omitted["non_directional"] += 1
            continue
        base = issued + timedelta(days=7 - issued.weekday())
        target = base + timedelta(weeks=horizon)
        if target > latest:
            due[grade] = min(due.get(grade, target), target)
            awaiting[grade] += 1
            continue
        value = change(name, base)
        peers = [v for r,code in eligible.items() if r != name and code[:2] == eligible[name][:2]
                 and (v := change(r, base)) is not None]
        if value is None or len(peers) < 3:
            omitted["incomplete"] += 1
            continue
        direction = DIRECTION[grade]
        method = tuple(row.get(k) for k in ("version", "config_hash", "guard_version"))
        if not all(isinstance(v, str) and v.strip() for v in method):
            method = None
        samples[grade][method].append((base, value, value * direction > 0,
                                       sum(p * direction > 0 for p in peers) / len(peers)))

    groups = []
    for grade in DIRECTION:
        by_method = samples[grade]
        starts = {row[0] for rows in by_method.values() for row in rows}
        # Never pool unlike rules. Only expose start dates, counts and eligible aggregates.
        cohorts = []
        for method, rows in by_method.items():
            weeks = {row[0] for row in rows}
            n = len(rows)
            show = method is not None and n >= 10 and len(weeks) >= 3
            cohorts.append({
                "from": min(weeks).isoformat(), "through": max(weeks).isoformat(),
                "identified": method is not None, "evaluated": n, "weeks": len(weeks),
                "hit_pct": round(100 * sum(row[2] for row in rows) / n, 1) if show else None,
                "peer_pct": round(100 * sum(row[3] for row in rows) / n, 1) if show else None,
                "mean_change_pct": round(sum(row[1] for row in rows) / n, 2) if show else None,
            })
        cohorts.sort(key=lambda c: (c["through"], c["from"]), reverse=True)
        groups.append({
            "grade": LABELS[grade], "evaluated": sum(c["evaluated"] for c in cohorts),
            "waiting": awaiting[grade], "weeks": len(starts), "method_count": len(cohorts),
            "first_due": due[grade].isoformat() if grade in due else None, "cohorts": cohorts,
            **{k: cohorts[0][k] if len(cohorts) == 1 else None
               for k in ("hit_pct", "peer_pct", "mean_change_pct")},
        })
    return {"groups": groups, "asof": latest.isoformat(), "excluded": dict(omitted),
            "invalid_detail": dict(reasons), "horizon": horizon,
            "protocol": f"first-issue-next-monday-{horizon}w-v3"}


def report(kb):
    """Use the same ordered issue snapshot for the primary and early observations."""
    records = list(_issued())
    primary = evaluate(kb, records)
    primary["early"] = evaluate(kb, records, horizon=4)
    return primary
