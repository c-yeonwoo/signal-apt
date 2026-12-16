"""Source-observed asking-price changes for the private sale listing feeds.

Only successful refreshes write observations. Raw supplier identifiers are hashed,
unchanged prices are not repeated, and history is retained for a bounded window.
This is a record of collected asking prices, never a record of completed sales.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import math
import time

from realty_signal import db
from realty_signal.time_kst import KST
from realty_signal.services.listing_inventory import SALE_KINDS

RETENTION_SECONDS = 90 * 86400
_ID_FIELDS = {"baroezip": ("naver_id",), "hanbang": ("hanbang_id",)}


def _listing_hash(source: object, ref: object) -> str | None:
    fields = _ID_FIELDS.get(source) if isinstance(source, str) else None
    if not fields or not isinstance(ref, dict):
        return None
    value = next((ref.get(field) for field in fields
                  if type(ref.get(field)) in (str, int) and str(ref.get(field)).strip() not in ("", "0")), None)
    if value is None:
        return None
    canonical = json.dumps([source, str(value)], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _positive_price(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if math.isfinite(price) and 0 < price < 1_000_000_000 else None


def _unit(source, ref):
    """An ad ID can be reused. Compare stable attributes without storing their raw values."""
    field = "hanbang_complex_id" if source == "hanbang" else "complex_no"
    area = _positive_price(ref.get("전용면적"))
    unit = [str(ref.get(field) or "").strip(), round(area, 2) if area else None,
            str(ref.get("층") if ref.get("층") is not None else "").strip()]
    return hashlib.sha256(json.dumps(unit).encode()).hexdigest()


def _observed(value, now):
    if type(value) not in (int, float) or not now - RETENTION_SECONDS <= value < now + 1:
        return None
    return int(value)


def _unusable(row):
    return any(row.get(k) for k in ("stale", "degraded", "source_conflict", "preserved", "refresh_failed"))


def record_source_rows(source: str, rows: list[dict], *, now: int | None = None) -> int:
    """Atomically keep changed observations and a separate last-seen watermark."""
    now = int(time.time()) if now is None else int(now)
    cutoff = now - RETENTION_SECONDS
    valid = {}
    conflicts = set()
    for row in rows:
        if not isinstance(row, dict) or _unusable(row) or row.get("source", source) != source:
            continue
        price = _positive_price(row.get("호가"))
        identity = _listing_hash(source, row)
        observed = _observed(row.get("fetched_at"), now)
        if price is None or identity is None or observed is None:
            continue
        unit = _unit(source, row)
        prior = valid.get(identity)
        if prior and prior[1:] != (price, unit):
            conflicts.add(identity)
        if not prior or observed > prior[0]:
            valid[identity] = (observed, price, unit)

    c = db.conn()
    written = 0
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM listing_price_history_v1 WHERE observed_at<?", (cutoff,))
        c.execute("DELETE FROM listing_price_seen_v1 WHERE seen_at<?", (cutoff,))
        for identity, (observed, price, unit) in valid.items():
            if identity in conflicts:
                continue
            seen = c.execute("SELECT seen_at,unit_hash FROM listing_price_seen_v1 "
                             "WHERE listing_hash=?", (identity,)).fetchone()
            if seen and observed <= seen[0]:
                continue
            previous = c.execute("SELECT observed_at,price_manwon FROM listing_price_history_v1 "
                                 "WHERE listing_hash=? ORDER BY observed_at DESC LIMIT 1",
                                 (identity,)).fetchone()
            if previous and observed <= previous[0]:
                continue
            if seen and seen[1] != unit:
                # Different area/floor/complex under a recycled ad ID starts its own series.
                c.execute("DELETE FROM listing_price_history_v1 WHERE listing_hash=?", (identity,))
                previous = None
            c.execute("INSERT OR REPLACE INTO listing_price_seen_v1 VALUES(?,?,?)",
                      (identity, observed, unit))
            if previous and previous[1] == price:
                continue
            written += c.execute("INSERT OR IGNORE INTO listing_price_history_v1 "
                                 "(listing_hash,observed_at,price_manwon) VALUES(?,?,?)",
                                 (identity, observed, price)).rowcount
        c.commit()
        return written
    finally:
        c.close()


def _eligible(row, now):
    if row.get("유형") not in SALE_KINDS or _unusable(row) or row.get("price_kind") != "asking":
        return None
    source, ref = row.get("source"), row.get("ref")
    identity = _listing_hash(source, ref)
    price = _positive_price(row.get("총액"))
    observed = _observed(row.get("fetched_at"), now)
    if not identity or price is None or observed is None or now - observed > 7 * 86400:
        return None
    return identity, price, observed, _unit(source, ref)


def _latest(hashes: list[str], *, since: int, limit: int) -> dict:
    if not hashes:
        return {}
    found = {}
    c = db.conn()
    try:
        for start in range(0, len(hashes), 400):
            chunk = hashes[start:start + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = c.execute(
                "SELECT listing_hash,observed_at,price_manwon,unit_hash FROM ("
                "SELECT listing_hash,observed_at,price_manwon,unit_hash,"
                "ROW_NUMBER() OVER(PARTITION BY listing_hash ORDER BY observed_at DESC) AS n "
                "FROM listing_price_history_v1 LEFT JOIN listing_price_seen_v1 USING(listing_hash) "
                f"WHERE observed_at>=? AND listing_hash IN ({placeholders})"
                ") WHERE n<=? ORDER BY listing_hash,n", (since, *chunk, limit)).fetchall()
            for identity, observed, price, unit in rows:
                found.setdefault((identity, unit), []).append((int(observed), float(price)))
        return found
    finally:
        c.close()


def _matching(rows, now, limit):
    prepared = [_eligible(row, now) for row in rows]
    try:
        histories = _latest(list({item[0] for item in prepared if item}),
                            since=now - RETENTION_SECONDS, limit=limit)
    except Exception:  # A history outage must not hide the current listing.
        histories = {}
    for item in prepared:
        history = []
        if item:
            identity, price, observed, unit = item
            # Earlier releases only recorded the source and ad ID.
            series = histories.get((identity, unit)) or histories.get((identity, None))
            if series and series[0][0] <= observed and series[0][1] == price:
                history = series
        yield history


def timeline(row: dict, *, now: int | None = None) -> list[dict]:
    """Latest six changes or baseline, seen in Korea time, for one authorized live report."""
    now = int(time.time()) if now is None else int(now)
    history = next(_matching([row], now, 6))
    return [{"observed_at": datetime.fromtimestamp(ts, KST).isoformat(timespec="seconds"),
             "asking_manwon": round(price)} for ts, price in history]


def attach(rows: list[dict], *, now: int | None = None) -> list[dict]:
    """Add a price-change clue without mutating rows or writing from a read path."""
    now = int(time.time()) if now is None else int(now)
    out = []
    for row, history in zip(rows, _matching(rows, now, 2)):
        evidence = None
        if len(history) == 2 and history[1][1] > history[0][1]:
            old_at, old_price = history[1]
            new_at, new_price = history[0]
            evidence = {
                "상태": "수집호가인하관측",
                "이전호가": round(old_price), "현재호가": round(new_price),
                "차액": round(new_price - old_price),
                "차이율": round((new_price - old_price) / old_price * 100, 1),
                "관측간일수": max(0, (new_at - old_at) // 86400),
                "확인시각": new_at,
                "관측횟수": 2,
                "기준": "동일 원천 매물의 서로 다른 수집 시점 호가",
                "안내": "수집 호가 변화입니다. 실제 거래가·판매 상태·인하 이유는 확인되지 않았습니다.",
            }
        out.append({**row, "price_reduction": evidence} if row.get("유형") in SALE_KINDS else row)
    return out
