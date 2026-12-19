"""Capacity and lossless reuse of already archived MOLIT months on a single volume."""
from contextlib import closing
import json
import logging
import shutil
import sqlite3
import zlib

from realty_signal import db
from realty_signal.ingest import transaction_source as source

_MIB = 1024 ** 2
_log = logging.getLogger("realty_signal")


def status():
    """Report filesystem free space separately from pages reusable inside SQLite."""
    try:
        disk = shutil.disk_usage(db.DB.parent)
        with closing(db.conn()) as c:
            reusable = c.execute("PRAGMA freelist_count").fetchone()[0] * c.execute(
                "PRAGMA page_size").fetchone()[0]
        used = round(100 * (disk.total - disk.free) / disk.total, 1)
        level = ("critical" if disk.free <= source.PREFETCH_RESERVE or used >= 95
                 else "warning" if used >= 80 else "ok")
        return {"level": level, "free_mib": disk.free // _MIB, "used_pct": used,
                "sqlite_reusable_mib": reusable // _MIB}
    except (OSError, sqlite3.Error, ZeroDivisionError):
        return {"level": "unknown"}


def _pointer(c, identity, raw):
    """Only identical, complete archives qualify. Preserve the cache's own metadata."""
    try:
        old = source._unpack(json.loads(raw))
        if (old.get("status") != "ok" or old.get("revision") or
                old.get("schema_version") != source.SCHEMA_VERSION or
                not isinstance(old.get("items"), list) or
                len(old["items"]) + old["cancelled"] != old["api_total"]):
            return None
        digest = source._content_hash(old["items"])
        row = c.execute("SELECT payload FROM source_revisions WHERE identity=? AND hash=?",
                        (identity, digest)).fetchone()
        if not row:
            return None
        archived = source._unpack(json.loads(row[0]))
        if any(archived.get(k) != old[k] for k in ("items", "status", "schema_version", "observed_month")):
            return None
        del old["items"]
        return json.dumps(dict(old, revision=digest)), digest, row[0]
    except (ValueError, KeyError, TypeError, AttributeError, zlib.error):
        return None


def maintain():
    """No VACUUM or history deletion. Bound both journal size and work per run."""
    state = status()
    count = saved = 0
    if state.get("free_mib", 0) > 32:
        with closing(db.conn()) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_revisions'").fetchone():
                keys = c.execute("""SELECT k FROM kv WHERE (k GLOB 'molit:raw:*' OR k GLOB 'molit:z1:*')
                                    AND length(CAST(v AS BLOB)) BETWEEN 1024 AND 4194304
                                    ORDER BY k""").fetchall()
                for (key,) in keys:
                    identity = key.rsplit(":", 1)[-1]
                    if len(identity) != 64:
                        continue
                    row = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
                    if not row or not isinstance(row[0], str):
                        continue
                    match = _pointer(c, identity, row[0])
                    if not match:
                        continue
                    pointer, digest, payload = match
                    delta = len(row[0].encode()) - len(pointer.encode())
                    if delta <= 0:
                        continue
                    # Readers and refresh jobs can race this sweep. Check both copies
                    # in the same UPDATE, without holding a write lock during hashing.
                    with c:
                        changed = c.execute("""UPDATE kv SET v=? WHERE k=? AND v=? AND EXISTS
                            (SELECT 1 FROM source_revisions WHERE identity=? AND hash=? AND payload=?)""",
                            (pointer, key, row[0], identity, digest, payload)).rowcount
                    if changed:
                        saved += delta
                        count += 1
                    if saved >= 12 * _MIB or count >= 64:
                        break
    state = status()
    _log.log(logging.INFO if state["level"] == "ok" else logging.WARNING,
             "volume audit level=%s free_mib=%s sqlite_reusable_mib=%s cache_refs=%s reduced_bytes=%s",
             state["level"], state.get("free_mib"), state.get("sqlite_reusable_mib"), count, saved)
    return {"ok": state["level"] != "unknown", "converted": count, "reduced_bytes": saved}
