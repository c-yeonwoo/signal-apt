"""Shared, paginated MOLIT evidence cache. Failure is never an empty market.

All consumers share (endpoint, district, month, schema), not apartment name.
Recent months are revisited for delayed filings/cancellations. No keys in logs.
"""
import base64
from contextlib import closing
import sqlite3
import shutil
import zlib
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import os
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

from realty_signal import db, jsonx

_LOCKS = [threading.Lock() for _ in range(64)]
_NETWORK = threading.BoundedSemaphore(4)
SCHEMA_VERSION = "molit-v2"
# Up to 30 active districts × 24 months, plus bounded pagination headroom.
# The account-wide half-quota reservation, upstream blocks and disk guard still apply.
PREFETCH_DAILY_LIMIT = 750


def cancelled(item):
    return (item.findtext("cdealType") or "").strip().upper() in {"O", "Y", "1"} or bool((item.findtext("cdealDay") or "").strip())


def quota_blocked(key):
    return bool(db.kv_get(_quota_key(key), max_age=86400))


def _quota_key(key):
    day = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    return f"molit:blocked:{day}:{sha256(key.encode()).hexdigest()[:16]}"


PREFETCH_RESERVE = 96 * 1024**2


def room_for_prefetch():
    # Leave space for user records, SQLite WAL and backups on the small volume.
    try:
        return shutil.disk_usage(db.DB.parent).free > PREFETCH_RESERVE
    except OSError:
        return False


def _room_for_archive():
    # Keep foreground lookups available longer than prefetch, but never crowd out user writes.
    try:
        return shutil.disk_usage(db.DB.parent).free > 32 * 1024**2
    except OSError:
        return False


def _reserved(used, runs, limit):
    return runs >= PREFETCH_DAILY_LIMIT or used >= limit // 2


def prefetch_pause(key):
    """A read-only indication for the inventory owner. Never disclose key or counters."""
    if not key:
        return None
    if not room_for_prefetch():
        return "storage"
    block = _quota_key(key)
    calls = block.replace(":blocked:", ":calls:")
    background = block.replace(":blocked:", ":prefetch:")
    counts = db.kv_get_many([block, calls, background], max_age=86400)
    if counts.get(block) or _reserved(int(counts.get(calls, 0)), int(counts.get(background, 0)),
                                      int(os.getenv("MOLIT_DAILY_REQUEST_LIMIT", "9500"))):
        return "daily_limit"
    return None


def _claim_request(key, *, background=False):
    if quota_blocked(key):
        return False
    counter = _quota_key(key).replace(":blocked:", ":calls:")
    c = db.conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT v FROM kv WHERE k=?", (counter,)).fetchone()
        used = int(jsonx.loads(row[0])) if row else 0
        limit = int(os.getenv("MOLIT_DAILY_REQUEST_LIMIT", "9500"))
        if not used:
            # Only expired quota counters. Never remove source revisions or private history.
            for namespace in ("calls", "prefetch", "blocked"):
                c.execute("DELETE FROM kv WHERE k GLOB ? AND ts<?",
                          (f"molit:{namespace}:????-??-??:*", int(time.time()) - 7 * 86400))
        if background:
            # Global, not per worker. Foreground requests retain at least half the quota.
            bg_counter = counter.replace(":calls:", ":prefetch:")
            row = c.execute("SELECT v FROM kv WHERE k=?", (bg_counter,)).fetchone()
            runs = int(jsonx.loads(row[0])) if row else 0
            if _reserved(used, runs, limit):
                return False
            c.execute("INSERT OR REPLACE INTO kv VALUES(?,?,?)",
                      (bg_counter, str(runs+1), int(time.time())))
        if used >= limit:
            c.execute("INSERT OR REPLACE INTO kv VALUES(?,?,?)", (_quota_key(key), "true", int(time.time())))
            c.commit()
            return False
        c.execute("INSERT OR REPLACE INTO kv VALUES(?,?,?)", (counter, str(used+1), int(time.time())))
        c.commit()
        return True
    finally:
        c.close()


def _pack(result):
    raw = json.dumps(result["items"], ensure_ascii=False).encode()
    return {**result, "items": base64.b64encode(zlib.compress(raw)).decode(), "encoding": "zlib64"}


def _unpack(result):
    if result.get("encoding") == "zlib64":
        result = result.copy()
        result.pop("encoding")
        result["items"] = jsonx.loads(zlib.decompress(base64.b64decode(result["items"])))
    return result


def _content_hash(items):
    return sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


def _read_month(cached, identity, ym, *, connection=None):
    """Old inline entries remain usable until refreshed. New entries point to one archive copy."""
    revision = cached.get("revision")
    if revision:
        from contextlib import nullcontext
        with (nullcontext(connection) if connection is not None else closing(db.conn())) as c:
            row = c.execute("SELECT payload FROM source_revisions WHERE identity=? AND hash=?",
                            (identity, revision)).fetchone()
        if not row:
            raise ValueError("missing_revision")
        archive = _unpack(jsonx.loads(row[0]))
        if _content_hash(archive["items"]) != revision:
            raise ValueError("damaged_revision")
        cached = {**cached, "items": archive["items"]}
        cached.pop("revision")
    else:
        cached = _unpack(cached)
    if (cached["status"] != "ok" or cached["observed_month"] != ym
            or cached["schema_version"] != SCHEMA_VERSION or not isinstance(cached["items"], list)
            or len(cached["items"]) + cached["cancelled"] != cached["api_total"]):
        raise ValueError("invalid_cached_month")
    return {**cached, "items": [ET.fromstring(x) for x in cached["items"]], "cached": True}


def month_identity(base, lawd, ym):
    return sha256(f"{SCHEMA_VERSION}:{base}:{lawd}:{ym}".encode()).hexdigest()


def fetch_items(base, lawd, key, ym, *, timeout=12, background=False, cache_only=False,
                refresh_if=None, validate=None):
    if not (str(lawd).isdigit() and len(str(lawd)) == 5 and str(ym).isdigit() and len(str(ym)) == 6):
        return {"status": "failed", "items": [], "error": "invalid_identity"}
    identity = month_identity(base, lawd, ym)
    ckey = f"molit:z1:{identity}"
    with _LOCKS[int(identity[:8], 16) % len(_LOCKS)]:
        broken_revision = None
        cached = None
        try:
            cached = db.kv_get(ckey) or db.kv_get(f"molit:raw:{identity}")
            if (cached and cached["valid_until"] > time.time()
                    and not (background and refresh_if and refresh_if(cached))):
                return _read_month(cached, identity, ym)
        except (KeyError, ValueError, TypeError, AttributeError, zlib.error, ET.ParseError, sqlite3.Error):
            # Never convert a corrupt or incomplete month into zero transactions.
            broken_revision = cached.get("revision") if isinstance(cached, dict) else None
            cached = None
        if cache_only:
            return {"status": "failed", "items": [], "error": "cache_miss"}
        failure = db.kv_get(ckey+":error", max_age=30)
        if failure:
            return {"status": "failed", "items": [], "error": failure}
        items, total, pages = [], None, 0
        fingerprints = set()
        deadline = time.monotonic() + 90
        error = None
        while pages < 100 and time.monotonic() < deadline:
            if background and not room_for_prefetch():
                return {"status": "failed", "items": [], "error": "prefetch_storage"}
            if not _room_for_archive():
                return {"status": "failed", "items": [], "error": "archive_storage"}
            if not _claim_request(key, background=background):
                if background:
                    return {"status": "failed", "items": [], "error": "prefetch_quota"}
                error = "quota_exhausted"
                break
            pages += 1
            url = f"{base}?serviceKey={key}&LAWD_CD={lawd}&DEAL_YMD={ym}&numOfRows=999&pageNo={pages}"
            try:
                with _NETWORK:
                    response = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "realty-signal/1.0"}), timeout=timeout)
                    try:
                        root = ET.fromstring(response.read())
                    finally:
                        if hasattr(response, "close"):
                            response.close()
                code = (root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or "").strip()
                if code not in {"00", "000"}:
                    error = "quota_exhausted" if code.lstrip("0") == "22" else "upstream_error"
                    if error == "quota_exhausted":
                        db.kv_set(_quota_key(key), True)
                    break
                count = int(root.findtext(".//totalCount"))
                reported = root.findtext(".//pageNo")
                if (total is not None and total != count) or (reported and int(reported) != pages):
                    error = "inconsistent_pages"
                    break
                total = count
                batch = list(root.iter("item"))
                if batch and (pages > 1 or len(batch) < count):
                    fingerprint = sha256(b"".join(ET.tostring(row) for row in batch)).digest()
                    if fingerprint in fingerprints:
                        error = "repeated_page"
                        break
                    fingerprints.add(fingerprint)
                items.extend(batch)
                if len(items) == total:
                    break
                if not batch or len(items) > total:
                    error = "incomplete_pages"
                    break
            except Exception:
                error = "transport_or_schema_error"
                break
        if not error and total is not None and len(items) == total and validate:
            # A rejected refresh must not overwrite the last good snapshot.
            if not validate(items):
                error = "invalid_month"
        if error or total is None or len(items) != total:
            error = error or "incomplete_pages"
            db.kv_set(ckey+":error", error)
            # Last known good data is not silently promoted to fresh results.
            return {"status": "failed", "items": [], "error": error, "cached_available": bool(cached)}
        now = time.time()
        month_start = datetime.strptime(ym, "%Y%m").replace(tzinfo=timezone.utc)
        age_days = (datetime.fromtimestamp(now, timezone.utc)-month_start).days
        ttl = 6*3600 if age_days < 100 else 30*86400
        if age_days < 100:
            from realty_signal.ingest.complex import _TRADE
            from realty_signal.time_kst import KST
            month_end = (month_start.date() + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            # Only on a new, successful fetch. Open and still-reporting months
            # retain the short lifetime, as do rents. Never re-date old rows.
            if base == _TRADE and datetime.fromtimestamp(now, KST).date() >= month_end + timedelta(days=35):
                ttl = 86400
        active = [x for x in items if not cancelled(x)]
        result = {"status": "ok", "api_total": total, "pages": pages,
                  "cancelled": len(items)-len(active), "items": [ET.tostring(x, encoding="unicode") for x in active],
                  "fetched_at": now, "valid_until": now + ttl,
                  "observed_month": ym, "published_at": None, "schema_version": SCHEMA_VERSION}
        # Keep one immutable body and the latest fetch metadata. An unchanged
        # active set can still have a new cancellation count or expiry time.
        content_hash = _content_hash(result["items"])
        packed = _pack(result)
        if not _room_for_archive():
            return {"status": "failed", "items": [], "error": "archive_storage"}
        payload = json.dumps(packed, ensure_ascii=False)
        pointer = {k: v for k, v in result.items() if k != "items"}
        pointer["revision"] = content_hash
        with closing(db.conn()) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS source_revisions(identity TEXT, hash TEXT, fetched_at REAL, payload TEXT, PRIMARY KEY(identity,hash))")
            c.execute("INSERT OR IGNORE INTO source_revisions VALUES(?,?,?,?)", (identity, content_hash, now, payload))
            # Never rewrite damaged historical evidence. If the same hash is
            # downloaded again, retain a readable inline cache for this month.
            current = packed if content_hash == broken_revision else pointer
            c.execute("INSERT OR REPLACE INTO kv(k,v,ts) VALUES(?,?,?)", (ckey, json.dumps(current), int(now)))
            c.execute("DELETE FROM kv WHERE k=?", (ckey + ":error",))
        return {**result, "items": active, "cached": False}
