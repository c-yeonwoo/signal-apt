"""Read-only MOLIT observations for the guest web and future tool adapters.

No user context, provider credentials, live fetch, KB classification or listing
inventory belongs here. The only DB reads are known monthly MOLIT keys and
their matching immutable revisions, through a mode=ro connection.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3
from statistics import median
import threading
import time
import xml.etree.ElementTree as ET
import zlib

from realty_signal import db
from realty_signal.ingest import complex as cx, transaction_source as source
from realty_signal.signals.market_flow import volume_months
from realty_signal.time_kst import KST, today_kst

SOURCE = "https://www.data.go.kr/data/15126468/openapi.do"
AREAS = (59, 84)
PAGE = 10
_LOCKS = [threading.Lock() for _ in range(8)]
_CACHE = {}
_CATALOG = None
_TTL = 180
MAX_CHECK_AGE = 7 * 86400
_SIDO = {"11": "서울", "28": "인천", "41": "경기"}


class InvalidQuery(ValueError):
    pass


class Unavailable(Exception):
    pass


@lru_cache(maxsize=1)
def regions():
    # Only the public administrative code and name, never a KB region alias.
    geo = Path(__file__).parents[1] / "web" / "sudo_gu.geojson"
    props = [f["properties"] for f in json.loads(geo.read_text(encoding="utf-8"))["features"]]
    return {p["code"]: {"code": p["code"], "sido": _SIDO[p["sido"]], "name": p["name"]}
            for p in props if p["sido"] in _SIDO and re.fullmatch(r"[0-9]{5}", p["code"])
            and p["code"].startswith(p["sido"])}


def _connect():
    return sqlite3.connect(db.DB.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)


def _months():
    return volume_months(today_kst())[-3:]


def invalidate(code):
    """A collector committed a new month. Release negative and normal caches."""
    global _CATALOG
    with _LOCKS[int(code) % len(_LOCKS)]:
        _CACHE.pop(code, None)
    with _LOCKS[0]:
        _CATALOG = None


def _envelope(months):
    return {"version": 1, "months": list(months), "source": "국토교통부 아파트 매매 실거래가 상세 자료",
            "source_url": SOURCE, "unit": "만원", "reporting_buffer_days": 35}


def _keys(code, month):
    identity = source.month_identity(cx._TRADE, code, month)
    return "molit:z1:" + identity, "molit:raw:" + identity


def _eligible(stamp, month, now):
    if type(stamp) not in (int, float) or not 0 <= now - stamp <= 30 * 86400:
        return False
    # A copy taken during the reporting window is not a settled monthly sample.
    end = (datetime.strptime(month, "%Y%m").date() + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return datetime.fromtimestamp(stamp, KST).date() >= end + timedelta(days=35)


def _archived(stamp, month, now):
    if not _eligible(stamp, month, now):
        return False
    # Mirrors the short TTL for recent months in transaction_source. Avoid
    # decoding hundreds of full monthly payloads just to draw the picker.
    start = datetime.strptime(month, "%Y%m").replace(tzinfo=timezone.utc).timestamp()
    return stamp - start >= 100 * 86400 or now < stamp + 7 * 86400


def catalog():
    """Presence is a hint. A district read verifies every page and row separately."""
    global _CATALOG
    months, now = _months(), time.time()
    with _LOCKS[0]:
        if _CATALOG and _CATALOG[:2] == (db.DB, months) and 0 <= now - _CATALOG[2] < _TTL:
            return _CATALOG[3]
        keys = [k for code in regions() for month in months for k in _keys(code, month)]
        with closing(_connect()) as c:
            marks = ",".join("?" for _ in keys)
            stamps = dict(c.execute(f"SELECT k,ts FROM kv WHERE k IN ({marks})", keys))
        rows = []
        for code, region in regions().items():
            available = all(_archived(next((stamps[k] for k in _keys(code, m) if k in stamps), None), m, now)
                            for m in months)
            rows.append({**region, "available": available})
        rows.sort(key=lambda r: (list(_SIDO.values()).index(r["sido"]), r["name"]))
        result = {**_envelope(months), "regions": rows}
        _CATALOG = db.DB, months, now, result
        return result


def _read(c, code, month, now):
    key, old = _keys(code, month)
    row = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    if not row:
        row = c.execute("SELECT v FROM kv WHERE k=?", (old,)).fetchone()
    if not row:
        raise Unavailable()
    data = json.loads(row[0])
    stamp, expires = data["fetched_at"], data["valid_until"]
    if (not _eligible(stamp, month, now) or type(expires) not in (int, float)
            or not math.isfinite(expires) or expires <= stamp):
        raise Unavailable()
    # Historical extracts may outlive a short collector retry window. The web
    # must label these as dated, and never serve them indefinitely.
    until = min(stamp + 30 * 86400, max(expires, stamp + 7 * 86400))
    if now >= until:
        raise Unavailable()
    return source._read_month(data, key.split(":")[-1], month, connection=c), until


def _stats(prices, minimum):
    n = len(prices)
    return {"count": n, "median": median(prices) if n >= minimum else None,
            "low": min(prices) if n >= minimum else None, "high": max(prices) if n >= minimum else None}


def sale_values(item, code, month, today):
    """Apply the same checks before publishing a refresh and before displaying it."""
    if (item.findtext("sggCd") or "").strip() != code or not cx._valid_contract(item, month, today):
        raise Unavailable()
    if source.cancelled(item) or (item.findtext("dealingGbn") or "").strip() != "중개거래":
        return None
    area = Decimal((item.findtext("excluUseAr") or "").strip())
    amount = int((item.findtext("dealAmount") or "").replace(",", ""))
    if not area.is_finite() or not 0 < area <= 2000 or not 0 < amount < 10**9:
        raise Unavailable()
    return area, amount


def _summarize(code, months, data, now):
    today = today_kst()
    totals = {a: {m: [] for m in months} for a in AREAS}
    names, samples = defaultdict(set), defaultdict(list)
    for month, archive in zip(months, data, strict=True):
        for item in archive["items"]:
            sale = sale_values(item, code, month, today)
            if sale is None:
                continue
            area, amount = sale
            band = int(area)
            if band not in AREAS:
                continue
            totals[band][month].append(amount)
            seq, name, dong = ((item.findtext(k) or "").strip() for k in ("aptSeq", "aptNm", "umdNm"))
            if not re.fullmatch(r"[0-9]{5}-[0-9]{1,12}", seq) or not name or not dong:
                continue
            names[seq].add((name, dong))
            samples[band, seq].append((amount, f"{month[:4]}-{month[4:]}-{cx._day_of(item):02d}", float(area)))

    # All pages must describe one set of three successful source reads.
    revision = sha256(repr([(m, a["fetched_at"]) for m, a in zip(months, data)]).encode()).hexdigest()[:20]
    result = {}
    for band, periods in totals.items():
        rows = []
        for (area, seq), trades in samples.items():
            if band != area or len(names[seq]) != 1:
                continue
            name, dong = next(iter(names[seq]))
            amounts, days, sizes = zip(*trades)
            by_month = {m: [] for m in months}
            for amount, day, _ in trades:
                by_month[day[:7].replace("-", "")].append(amount)
            monthly = [{"month": m, "count": len(values),
                        "median": median(values) if len(values) >= 3 else None}
                       for m, values in by_month.items()]
            rows.append({"id": code + ":" + seq, "name": name, "dong": dong, "code": code,
                         "area_min": min(sizes), "area_max": max(sizes), "last_date": max(days),
                         "monthly": monthly,
                         "sample": "small" if len(trades) < 3 else "limited" if len(trades) < 5 else "multiple",
                         **_stats(amounts, 3)})
        rows.sort(key=lambda r: (-r["count"], r["name"], r["dong"], r["id"]))
        monthly = [{"month": m, **_stats(prices, 10)} for m, prices in periods.items()]
        result[band] = ({"region": regions()[code], "area": band, "revision": revision,
                         "checked_from": min(datetime.fromtimestamp(d["fetched_at"], KST).date().isoformat() for d in data),
                         "checked_to": max(datetime.fromtimestamp(d["fetched_at"], KST).date().isoformat() for d in data),
                         "dated": any(now >= min(d["valid_until"], d["fetched_at"] + MAX_CHECK_AGE) for d in data),
                         "monthly": monthly, "total": _stats([p for group in periods.values() for p in group], 10)}, rows)
    return result


def _snapshot(code, area, months):
    if not isinstance(code, str) or code not in regions() or type(area) is not int or area not in AREAS:
        raise InvalidQuery()
    with _LOCKS[int(code) % len(_LOCKS)]:
        now = time.time()
        cached = _CACHE.get(code)
        if cached and cached[:2] == (db.DB, months) and cached[2] <= now < cached[3]:
            if cached[4] is None:
                raise Unavailable()
            return cached[4][area]
        try:
            with closing(_connect()) as c:
                c.execute("BEGIN")
                observed = [_read(c, code, m, now) for m in months]
            data, limits = zip(*observed)
            result = _summarize(code, months, data, now)
            deadlines = [min(d["valid_until"], d["fetched_at"] + MAX_CHECK_AGE) for d in data]
            until = min(now + _TTL, *limits, *(t for t in deadlines if t > now))
        except (Unavailable, ValueError, KeyError, AttributeError, TypeError, InvalidOperation,
                OverflowError, ET.ParseError, zlib.error) as exc:
            _CACHE[code] = (db.DB, months, now, now + 30, None)
            raise Unavailable() from exc
        _CACHE[code] = (db.DB, months, now, until, result)
        return result[area]


def region_trend(code, area):
    months = _months()
    trend, _ = _snapshot(code, area, months)
    return {**_envelope(months), **trend}


def find_complexes(code, area, query="", page=1, *, max_price=None, order="volume"):
    if not isinstance(query, str) or len(query) > 40 or type(page) is not int or not 1 <= page <= 500:
        raise InvalidQuery()
    if max_price is not None and (type(max_price) is not int or not 1 <= max_price < 10**9):
        raise InvalidQuery()
    if order not in ("volume", "price", "recent"):
        raise InvalidQuery()
    months = _months()
    trend, rows = _snapshot(code, area, months)
    needle = "".join(query.split()).casefold()
    if needle:
        rows = [r for r in rows if needle in "".join((r["name"] + r["dong"]).split()).casefold()]
    # The cap applies to the published three-month median. Never infer the
    # price of a thin sample from whether it survives a series of filters.
    if max_price is not None:
        rows = [r for r in rows if r["median"] is not None and r["median"] <= max_price]
    if order == "price":
        rows = sorted(rows, key=lambda r: (r["median"] is None, r["median"]))
    elif order == "recent":
        rows = sorted(rows, key=lambda r: r["last_date"], reverse=True)
    start = PAGE * (page - 1)
    return {**_envelope(months), **trend, "items": rows[start:start + PAGE], "page": page,
            "matches": len(rows), "has_more": len(rows) > start + PAGE}


def compare_complexes(first, second, area):
    months = _months()
    if first == second:
        raise InvalidQuery()
    items = []
    snapshots = {}
    for identity in (first, second):
        if not isinstance(identity, str) or not re.fullmatch(r"[0-9]{5}:[0-9]{5}-[0-9]{1,12}", identity):
            raise InvalidQuery()
        code = identity[:5]
        if code not in snapshots:
            snapshots[code] = _snapshot(code, area, months)
        trend, rows = snapshots[code]
        row = next((r for r in rows if r["id"] == identity), None)
        if not row:
            raise InvalidQuery()
        items.append({**row, "region": trend["region"], "checked_from": trend["checked_from"],
                      "checked_to": trend["checked_to"], "dated": trend["dated"]})
    left, right = items
    if first.split(":")[1] == second.split(":")[1]:
        raise InvalidQuery()
    delta = right["median"] - left["median"] if min(left["count"], right["count"]) >= 3 else None
    return {**_envelope(months), "area": area, "items": items, "difference": delta}
