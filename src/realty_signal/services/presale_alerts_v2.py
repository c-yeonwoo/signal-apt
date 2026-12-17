"""Owner-scoped reminders for saved presale announcements with a fresh source check.

The date is an announced *next milestone*, not proof of eligibility, allocation
or completion. A missing/failed announcement refresh never becomes a deadline.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

from realty_signal import db


def korea_today() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def _boundaries(dates):
    """A one-day window represents both endpoints when a correction changes its length."""
    expanded = {}
    for label, day in dates.items():
        if "순위 · " in label:
            rank, areas = label.split(" · ", 1)
            for area in areas.split("·"):
                name = rank + " " + area
                if area.endswith((" 시작", " 마감")):
                    expanded[name] = day
                else:
                    expanded[name + " 시작"] = expanded[name + " 마감"] = day
        elif label.endswith(" 당일"):
            for edge in (" 시작", " 마감"):
                expanded[label.removesuffix(" 당일") + edge] = day
        else:
            expanded[label] = day
    return expanded


def _changes(before, dates):
    old, new = _boundaries(before), _boundaries(dates)
    changes = []
    for label, day in new.items():
        if label not in old or old[label] == day:
            continue
        field = label.rsplit(" ", 1)[0] + " 당일"
        display = field if field in before and field in dates else label
        if "순위 " in label:
            base = label.rsplit(" ", 1)[0]
            if (old.get(base + " 시작") == old.get(base + " 마감")
                    and new.get(base + " 시작") == new.get(base + " 마감")):
                display = base
        change = {"label": display, "before": old[label], "after": day}
        if change not in changes:
            changes.append(change)
    return changes


def materialize(uid: int, saved: list[dict], current: list[dict], *,
                today: date | None = None, prefs: dict | None = None) -> int:
    """One owner-scoped baseline. Absence or partial schedule never proves a cancellation."""
    from realty_signal.services.presale_schedule import valid_day

    today = today or korea_today()
    prefs = prefs or {}
    offsets = {n for n, field in ((0, "presale_deadline"), (1, "presale_day_before"), (7, "presale_week_before"))
               if prefs.get(field, n == 0) is True}
    by_key = {k: row for row in current for k in (row.get("key"), row.get("legacy_key")) if k}
    c = db.conn()
    count, now = 0, int(time.time())

    def emit(kind, signature, payload):
        revision = json.dumps(signature, ensure_ascii=False, separators=(",", ":"))
        event_id = sha256(json.dumps([uid, key, kind, signature], ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()
        return c.execute(
            "INSERT OR IGNORE INTO alert_outbox_v2"
            "(id,uid,subject_type,subject_key,kind,evidence_revision,payload,created_at) "
            "VALUES(?,?,'listing',?,?,?,?,?)",
            (event_id, uid, key, kind, revision, json.dumps({**base, **payload}, ensure_ascii=False,
                                                           allow_nan=False), now)).rowcount

    try:
        c.execute("BEGIN IMMEDIATE")
        for watch in saved:
            key = watch["key"]
            row = by_key.get(key)
            if not row or row.get("stale") or row.get("유형") != "청약":
                continue
            if not c.execute("SELECT 1 FROM listing_watch WHERE uid=? AND key=? AND kind='청약'",
                             (uid, key)).fetchone():
                continue
            ref = row.get("ref") or {}
            facts = ref.get("일정")
            if facts is None:
                facts = [{"label": "다음 일정", "date": ref.get("다음일정")}]
            dates = {e["label"]: e["date"] for e in facts if e.get("label") and valid_day(e.get("date"))}
            notice = str(ref.get("공고번호") or "")
            base = {"name": watch["name"], "region": watch.get("region"), "kind": "청약",
                    "notice": notice, "status": row.get("지표값"), "source_checked_at": row.get("source_checked_at")}
            state = c.execute("SELECT notice,dates,revision,checked FROM presale_watch_schedule "
                              "WHERE uid=? AND key=?", (uid, key)).fetchone()
            checked = float(row.get("source_checked_at") or now)
            if state and (state[0] != notice or checked < state[3]):
                # A legacy favorite cannot follow another announcement with the same housing number.
                continue
            before = json.loads(state[1]) if state else {}
            revision = state[2] if state else 0
            changes = _changes(before, dates)
            if state and before != dates:
                # Retire only obsolete reminders, leaving sent receipts and unrelated dates intact.
                pending = c.execute(
                    "SELECT id,payload FROM alert_outbox_v2 WHERE uid=? AND subject_type='listing' "
                    "AND subject_key=? AND kind='presale_deadline'", (uid, key)).fetchall()
                for event_id, raw in pending:
                    payload = json.loads(raw)
                    if payload.get("notice") == notice and dates.get(payload.get("milestone")) != payload.get("date"):
                        c.execute("DELETE FROM alert_outbox_v2 WHERE uid=? AND id=?", (uid, event_id))
            if changes:
                revision += 1
                if prefs.get("presale_changes", False) is True:
                    count += emit("presale_change", [notice, revision], {"changes": changes})
            # Never promote dates missing from this response to fresh reminders.
            c.execute("INSERT OR REPLACE INTO presale_watch_schedule VALUES(?,?,?,?,?,?)",
                      (uid, key, notice, json.dumps(dates, ensure_ascii=False), revision, checked))
            for label, day in dates.items():
                offset = (date.fromisoformat(day) - today).days
                if offset not in offsets:
                    continue
                count += emit("presale_deadline", [notice, label, day, offset],
                              {"date": day, "milestone": label, "offset": offset, "send_day": today.isoformat()})
        c.commit()
        return count
    finally:
        c.close()


def scan_fresh_announcements() -> int:
    """Refresh the public notice once per due job, then inspect saved notices."""
    from realty_signal import api, config

    c = db.conn()
    try:
        rows = c.execute("SELECT uid,key,name,region FROM listing_watch "
                         "WHERE kind='청약' ORDER BY uid").fetchall()
    finally:
        c.close()
    if not rows or not config.public_data_key():
        return 0
    started = time.time()
    api._presale.cache_clear()
    announcements = api._presale()
    source = db.kv_get("presale_fetch_status") or {}
    if source.get("ok") is not True or float(source.get("ts") or 0) < started - 1:
        raise RuntimeError("presale_source_unavailable")
    current = []
    for item in announcements:
        key = api._listing_key("청약", item, {"관리번호": item.get("관리번호")},
                               item.get("단지명"), item.get("지역"))
        current.append({"key": key, "legacy_key": item.get("legacy_key"), "유형": "청약",
                        "지표값": item.get("상태"), "stale": bool(item.get("stale")),
                        "ref": {"다음일정": item.get("다음일정"), "공고번호": item.get("공고번호"),
                                "일정": item.get("일정")},
                        "source_checked_at": source.get("ts")})
    owners: dict[int, list[dict]] = {}
    for uid, key, name, region in rows:
        owners.setdefault(uid, []).append({"key": key, "name": name, "region": region})
    return sum(materialize(uid, saved, current, prefs=db.alert_prefs_get(uid))
               for uid, saved in owners.items())
