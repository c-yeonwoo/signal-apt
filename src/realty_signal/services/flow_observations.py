"""Versioned observations for subsequent comparisons, separate from buyer grades."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import time

from realty_signal import db
from realty_signal.services import cycle_volume
from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES
from realty_signal.signals.freshness import kb_window
from realty_signal.signals.market_flow import (confirmed_flow, early_change, observation_cutoff,
                                               volume_months)
from realty_signal.time_kst import today_kst


def record(kb):
    """Freeze inputs on background collection only. No page views or personal data."""
    today = today_kst()
    latest = kb.last_date
    if not kb.identity_verified or not kb_window(latest.date(), today)["current"]:
        return 0
    rows = []
    identities = Counter(kb.codes.values())
    last_month = volume_months(observation_cutoff(latest.date(), today))[-1]
    data = kb.long[kb.long.metric == "sale_change"]
    for region, group in data.groupby("region"):
        code = kb.codes.get(region) or ""
        if (len(code) != 10 or not code.isdigit() or code[:5] in INCHEON_RETIRED_CODES
                or identities[code] != 1):
            continue
        sale = group.set_index("date").value.dropna().sort_index()
        if (len(sale) < 27 or not sale.index.is_unique or sale.index[-1] != latest
                or not sale.abs().lt(float("inf")).all()):
            continue
        market = confirmed_flow(sale, 12, today=today)
        if not market["phase"]:
            continue
        monthly = cycle_volume.monthly_for(kb, region, today)
        early, volume = early_change(sale, today, monthly)
        asof = sale.index[-1].date().isoformat()
        # Repeated successful polls of the same inputs are not revisions.
        checked = volume.pop("checked_on") if volume else None
        entry = {"version": 1, "region": region, "code": code, "asof": asof,
                 "market": market, "early": early, "volume": volume,
                 "counts": {m: n for m, n in monthly["counts"].items() if m <= last_month} if volume else {},
                 "weekly": {d.date().isoformat(): float(x) for d, x in sale.tail(52).items()}}
        digest = sha256(json.dumps(entry, sort_keys=True, allow_nan=False).encode()).hexdigest()
        entry["volume_checked_on"] = checked
        rows.append((f"cycle:record:v1:{code}:{asof}:{digest}",
                     json.dumps(entry, ensure_ascii=False), int(time.time())))
    with closing(db.conn()) as c, c:
        c.executemany("INSERT OR IGNORE INTO kv(k,v,ts) VALUES(?,?,?)", rows)
        return c.total_changes


def refresh():
    """Record price-only observations even when the Seoul source is unavailable."""
    from realty_signal.services.market_data import kb

    try:
        return cycle_volume.refresh_seoul()
    finally:
        record(kb())
