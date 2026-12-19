"""Bounded refresh of the exact MOLIT window served to guest readers."""
from contextlib import closing
from decimal import InvalidOperation
import json
import math
import time

from realty_signal import config, db
from realty_signal.ingest import complex as cx, transaction_source as source
from realty_signal.services import public_trades as public

INTERVAL = 15 * 60
BATCH = 96
HEALTH = "health:public_trade_refresh"
_LEAD = 2 * 3600


def _due_at(row, month):
    """Missing/invalid first. Refresh historical months within a week even if shared TTL is longer."""
    try:
        stamp, expiry = row["fetched_at"], row["valid_until"]
        if (not public._eligible(stamp, month, time.time()) or not math.isfinite(expiry)
                or expiry <= stamp or row["observed_month"] != month or row["status"] != "ok"
                or row["schema_version"] != source.SCHEMA_VERSION):
            return 0
        return min(expiry, stamp + public.MAX_CHECK_AGE) - _LEAD
    except (KeyError, TypeError, ValueError, OverflowError):
        return 0


def _pending(months):
    # Use the public geography, not the smaller KB cohort. Keep no DB lock across network calls.
    keys = {(code, m): public._keys(code, m) for code in public.regions() for m in months}
    params = [k for pair in keys.values() for k in pair]
    now = time.time()
    with closing(db.conn()) as c:
        marks = ",".join("?" for _ in params)
        rows = dict(c.execute(f"SELECT k,v FROM kv WHERE k IN ({marks})", params))
    pending = []
    for (code, month), (new, old) in keys.items():
        try:
            due = _due_at(json.loads(rows.get(new, rows.get(old, "null"))), month)
        except (ValueError, TypeError):
            due = 0
        if due <= now:
            pending.append((due, code, month))
    # A persistent error in the first few districts must not starve the
    # rest of a month rollover. Defer just the last failed pairs one pass.
    previous = db.kv_get("public_refresh:retry", max_age=3600) or []
    return sorted(pending, key=lambda item: (list(item[1:]) in previous, item))


def _valid(items, code, month):
    # Check even cancelled rows for region/month, then apply the same rules as a guest read.
    try:
        today = public.today_kst()
        for item in items:
            public.sale_values(item, code, month, today)
        return True
    except (public.Unavailable, ValueError, TypeError, InvalidOperation, OverflowError):
        return False


def refresh():
    key = config.public_data_key()
    months = public._months()
    pending = _pending(months)
    refreshed = failed = processed = 0
    defer = []
    reason = None
    for _, code, month in pending[:BATCH]:
        reason = source.prefetch_pause(key) if key else "no_key"
        if reason or public._months() != months:
            reason = reason or "period_changed"
            break
        result = source.fetch_items(
            cx._TRADE, code, key, month, background=True,
            refresh_if=lambda row: _due_at(row, month) <= time.time(),
            validate=lambda items: _valid(items, code, month))
        processed += 1
        if result["status"] != "ok":
            failed += 1
            if result["error"] in {"prefetch_quota", "quota_exhausted", "prefetch_storage", "archive_storage"}:
                reason = result["error"]
                break
            defer.append([code, month])
            if failed >= 5:
                reason = "source_errors"
                break
            continue
        refreshed += int(not result.get("cached"))
        public.invalidate(code)
    state = {"checked_at": int(time.time()), "through_month": months[-1], "districts": len(public.regions()),
             "due": len(pending), "refreshed": refreshed, "failed": failed,
             "pending": len(pending) - processed + failed, "pause": reason}
    if pending:
        db.kv_set("public_refresh:retry", defer)
    db.kv_set(HEALTH, state)
    return {**state, "ok": not failed and not reason}
