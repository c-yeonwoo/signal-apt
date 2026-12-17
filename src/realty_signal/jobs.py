"""Durable per-job due times and renewable SQLite leases (one shared volume)."""
import sqlite3
import threading
import time
from contextlib import closing
from uuid import uuid4

from realty_signal import db


_WEEK = 7 * 86400


def _schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS jobs(name TEXT PRIMARY KEY, owner TEXT,
        lease_until REAL DEFAULT 0, due_at REAL DEFAULT 0, last_success REAL,
        last_attempt REAL, failures INTEGER DEFAULT 0, error TEXT)""")


def _claim(name, owner, lease_seconds, *, expedite=False):
    c = db.conn()
    try:
        _schema(c)
        now = time.time()
        # Most scheduler polls have nothing due. Keep them read-only, but
        # always claim atomically if we actually intend to run a job.
        if not expedite and c.execute(
            "SELECT 1 FROM jobs WHERE name=? AND (due_at>? OR lease_until>?)", (name, now, now)
        ).fetchone():
            return False
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT OR IGNORE INTO jobs(name) VALUES(?)", (name,))
        now = time.time()
        # A newly due source must not wait for a persisted no-op interval from
        # an older scheduler release. Keep failed jobs on their retry clock.
        if expedite:
            c.execute("UPDATE jobs SET due_at=? WHERE name=? AND due_at>? AND lease_until<=? AND failures=0",
                      (now, name, now, now))
        changed = c.execute("UPDATE jobs SET owner=?,lease_until=?,last_attempt=? WHERE name=? AND due_at<=? AND lease_until<=?",
                            (owner, now+lease_seconds, now, name, now, now)).rowcount
        if changed:
            c.execute("DELETE FROM job_runs WHERE started<?", (now - _WEEK,))
            c.execute("UPDATE job_runs SET outcome='interrupted', finished=? "
                      "WHERE name=? AND outcome='running'", (now, name))
            c.execute("INSERT INTO job_runs(owner,name,started,outcome) VALUES(?,?,?,'running')",
                      (owner, name, now))
        c.commit()
        return bool(changed)
    finally:
        c.close()


def run(name, fn, *, interval, retry=3600, lease_seconds=300, expedite=False):
    owner = uuid4().hex
    if not _claim(name, owner, lease_seconds, expedite=expedite):
        return {"status": "not_due_or_running"}
    stop = threading.Event()
    def renew():
        while not stop.wait(lease_seconds / 3):
            c = db.conn()
            try:
                c.execute("UPDATE jobs SET lease_until=? WHERE name=? AND owner=?", (time.time()+lease_seconds, name, owner))
                c.commit()
            finally:
                c.close()
    heartbeat = threading.Thread(target=renew, daemon=True)
    heartbeat.start()
    status, error = "interrupted", None
    try:
        result = fn()
        if isinstance(result, dict) and result.get("ok") is False:
            raise RuntimeError("job_returned_failure")
        status = "complete"
        return {"status": status}
    except Exception as exc:
        # Error type only: source exception strings may contain credentials.
        status, error = "failed", type(exc).__name__
        if isinstance(exc, sqlite3.OperationalError) and (
            getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            or "database is locked" in str(exc).lower()
        ):
            error = "DatabaseBusy"
        return {"status": status, "error": error}
    finally:
        stop.set()
        heartbeat.join(timeout=1)
        c = db.conn()
        try:
            finished = time.time()
            changed = c.execute("""UPDATE jobs SET lease_until=0, owner=NULL, due_at=?,
                last_success=CASE WHEN ?='complete' THEN ? ELSE last_success END,
                failures=CASE WHEN ?='complete' THEN 0 ELSE failures+1 END, error=?
                WHERE name=? AND owner=?""",
                (finished+(interval if status == "complete" else retry), status, finished, status, error, name, owner))
            if changed.rowcount:
                c.execute("UPDATE job_runs SET finished=?,outcome=?,reason=? WHERE owner=? AND outcome='running'",
                          (finished, status, error, owner))
            c.commit()
        finally:
            c.close()


def status():
    c = db.conn()
    try:
        _schema(c)
        return [dict(zip(("name", "due_at", "lease_until", "last_success", "last_attempt", "failures", "error"), row))
                for row in c.execute("SELECT name,due_at,lease_until,last_success,last_attempt,failures,error FROM jobs")]
    finally:
        c.close()

def recent():
    """Report only observed scheduler executions, not source or delivery success."""
    now = time.time()
    with closing(db.conn()) as c:
        _schema(c)
        result = c.execute("""
            SELECT CASE WHEN r.name LIKE 'telegram_briefing:%' THEN 'telegram_briefing' ELSE r.name END,
                   r.started,r.finished,
                   CASE WHEN r.outcome='running' AND
                       (j.owner IS NULL OR j.owner!=r.owner OR j.lease_until<=?)
                       THEN 'interrupted' ELSE r.outcome END,
                   r.reason
            FROM job_runs r LEFT JOIN jobs j ON j.name=r.name
            WHERE r.started>=? AND r.started<=? ORDER BY r.started, r.rowid
        """, (now, now - _WEEK, now)).fetchall()
    by_name = {}
    for name, started, finished, outcome, reason in result:
        item = by_name.setdefault(name, dict(name=name, complete=0, failed=0, running=0,
                                            interrupted=0, busy=0, last_failure=None))
        item[outcome] += 1
        item.update(last_attempt=started, last_outcome=outcome)
        if outcome in ("failed", "interrupted"):
            item["last_failure"] = finished or started
        if reason == "DatabaseBusy":
            item["busy"] += 1
    return {"window_days": 7, "since": result[0][1] if result else None, "checked": now,
            "items": sorted(by_name.values(), key=lambda x: x["name"])}
