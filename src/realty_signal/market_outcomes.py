"""Offline aggregate-only measurement from isolated MOLIT month revisions and KB history."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
import sqlite3
from statistics import median
import xml.etree.ElementTree as ET

from realty_signal.area import area_group
from realty_signal.services.quote_check import select_window
from realty_signal.ingest import transaction_source as source
from realty_signal.ingest.complex import _RENT, _TRADE
from realty_signal.real_trade_validation import shift_month
from realty_signal.time_kst import KST


def month_index(day):
    return day.year * 12 + day.month


def as_trade(node, ym):
    if source.cancelled(node) or (node.findtext("dealingGbn") or "").strip() != "중개거래":
        return None
    def field(tag):
        return (node.findtext(tag) or "").strip()
    try:
        day = date(*(int(field("deal"+part)) for part in ("Year", "Month", "Day")))
        price = int(field("dealAmount").replace(",", ""))
        area = area_group(field("excluUseAr"))
        district = field("sggCd")
        building, year = field("aptSeq"), int(field("buildYear"))
        floor = int(field("floor"))
    except (TypeError, ValueError):
        return None
    if (day.strftime("%Y%m") != ym or not 1 <= floor <= 200 or not 1900 <= year <= day.year
            or not isfinite(area) or area <= 0 or price <= 0 or not building
            or not district.isdigit() or len(district) != 5):
        return None
    return ((district, building, area, year), (day, floor, price))


def read_archive(path, asof):
    """Require complete, dated trade months. Fetched history is not a vintage archive."""
    counts = Counter()
    data = defaultdict(list)
    seen = set()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        rows = c.execute("SELECT identity,payload FROM source_revisions ORDER BY fetched_at DESC")
        for identity, payload in rows:
            month = source._unpack(json.loads(payload))
            ym = month["observed_month"]
            fetched = datetime.fromtimestamp(month["fetched_at"], KST).date()
            if fetched > asof or identity in seen:
                continue
            seen.add(identity)
            if month["status"] != "ok" or len(month["items"]) + month["cancelled"] != month["api_total"]:
                raise ValueError("incomplete month")
            end = datetime.strptime(shift_month(ym, 1), "%Y%m").date() - timedelta(days=1)
            if (fetched - end).days < 45:
                counts["immature_months"] += 1
                continue
            if not month["items"]:
                counts["empty_months"] += 1
                continue
            district = ET.fromstring(month["items"][0]).findtext("sggCd")
            expected = sha256(f"{source.SCHEMA_VERSION}:{_TRADE}:{district}:{ym}".encode()).hexdigest()
            rent = sha256(f"{source.SCHEMA_VERSION}:{_RENT}:{district}:{ym}".encode()).hexdigest()
            if identity == rent:
                counts["rental_months_skipped"] += 1
                continue
            if expected != identity or month["schema_version"] != source.SCHEMA_VERSION:
                raise ValueError("district/month or source mismatch")
            counts["months"] += 1
            counts["reported"] += month["api_total"]
            counts["cancelled"] += month["cancelled"]
            for xml in month["items"]:
                node = ET.fromstring(xml)
                if node.findtext("sggCd") != district:
                    raise ValueError("mixed districts")
                trade = as_trade(node, ym)
                if trade is not None:
                    key, value = trade
                    data[key].append(value)
                    counts["eligible"] += 1
    return data, counts


def peers_for(history, day, floor, lag=45):
    return [(d, price) for d, f, price in history
            if (day - d).days >= lag and month_index(day) - month_index(d) < 6 and abs(floor - f) <= 2]


def cohort(area):
    if 58 <= area < 60:
        return "59"
    if 83 <= area < 85:
        return "84"
    return "other"


def score(rows):
    stats = {"targets": len(rows)}
    usable = [r for r in rows if r is not None]
    stats["n"] = len(usable)
    stats["coverage"] = round(100 * len(usable) / len(rows), 2) if rows else None
    if len(usable) < 30:
        return stats
    for i, method in enumerate(("six", "recent")):
        errors = sorted(100 * abs(v[i] / v[2] - 1) for v in usable)
        stats[method] = [round(median(errors), 2), round(errors[(9*len(errors)-1)//10], 2)]
    stats["recent_n"] = sum(row[3] for row in usable)
    stats["within5"] = [round(100 * sum(abs(v[i]-v[2])*20 <= v[2] for v in usable)/len(usable), 2)
                        for i in (0, 1)]
    return stats


def evaluate(data, start="202602", split="202606", end="202610", *, lag=45):
    if lag < 1:
        raise ValueError("comparison lag must be positive")
    groups = defaultdict(list)
    for (district, _building, area, _year), trades in data.items():
        history = []
        for day, floor, price in sorted(trades):
            ym = day.strftime("%Y%m")
            if start <= ym <= end:
                peers = peers_for(history, day, floor, lag)
                result = None
                if len(peers) >= 3:
                    old = median(p for _, p in peers)
                    subset, months = select_window([
                        {"거래월": d.strftime("%Y-%m"), "가격": p} for d, p in peers
                    ], day)
                    candidate = median(r["가격"] for r in subset)
                    result = old, candidate, price, months == 3
                part = "holdout" if ym >= split else "development"
                for region in (district, "all"):
                    for size in (cohort(area), "all"):
                        groups[part, region, size].append(result)
            history.append((day, floor, price))
    return {"/".join(k): score(rows) for k, rows in sorted(groups.items())}
