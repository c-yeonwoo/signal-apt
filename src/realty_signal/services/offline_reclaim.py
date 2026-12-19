"""One-shot, operator-requested compaction before a single server opens its DB."""
from contextlib import closing
from itertools import zip_longest
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from realty_signal import db

_MIB = 1024 ** 2
_MIN_SAVINGS = 256 * _MIB
_RESERVE = 24 * _MIB
_log = logging.getLogger("realty_signal")


def _same_contents(original, copy):
    """Compare schema, sequences, metadata and every row without loading whole tables."""
    schema = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        return False
    for query in (schema, "PRAGMA application_id", "PRAGMA user_version"):
        if original.execute(query).fetchall() != copy.execute(query).fetchall():
            return False
    for (name,) in original.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        query = 'SELECT * FROM "' + name.replace('"', '""') + '" ORDER BY rowid'
        if any(a != b for a, b in zip_longest(original.execute(query), copy.execute(query))):
            return False
    return True


def _compact(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        return "unsafe_path"
    if any(path.with_name(path.name + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        return "journal_present"
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)) as original:
        if original.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            return "journal_mode"
        # Hold the lock across the copy and comparison. VACUUM INTO requires
        # autocommit. No server or scheduler may be running on this volume.
        original.execute("PRAGMA locking_mode=EXCLUSIVE")
        original.execute("BEGIN EXCLUSIVE")
        original.commit()
        size = original.execute("PRAGMA page_size").fetchone()[0]
        pages = original.execute("PRAGMA page_count").fetchone()[0]
        unused = original.execute("PRAGMA freelist_count").fetchone()[0]
        if unused * size < _MIN_SAVINGS or unused * 2 < pages:
            return "small_gain"
        if original.execute("SELECT v FROM kv WHERE k='storage:molit-pack:v1'").fetchone() != ("-1",):
            return "sweep_incomplete"
        if shutil.disk_usage(path.parent).free < (pages - unused) * size + _RESERVE:
            return "low_space"
        with tempfile.TemporaryDirectory(prefix=".signal-reclaim-", dir=path.parent) as temp:
            target = Path(temp) / "compact.db"
            original.execute("VACUUM INTO ?", (str(target),))
            if target.stat().st_size >= path.stat().st_size or shutil.disk_usage(path.parent).free < _RESERVE:
                return "low_space"
            with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as copy:
                if not _same_contents(original, copy):
                    return "mismatch"
            target.chmod(0o600)
            with target.open("rb") as staged:
                os.fsync(staged.fileno())
            # Same filesystem, no mutation of the old image before the atomic switch.
            os.replace(target, path)
            parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
            return "reclaimed"


def before_serve():
    """Consume the local maintenance request once. Never run from a request or job."""
    path = db.DB.absolute()
    marker = path.with_name(path.name + ".reclaim-once")
    if not marker.is_file() or marker.is_symlink() or os.name != "posix":
        return "not_requested"
    try:
        if marker.stat().st_size:
            return "invalid_marker"
        marker.unlink()
        result = _compact(path)
    except (OSError, sqlite3.Error) as exc:
        result = type(exc).__name__
    _log.warning("offline storage maintenance outcome=%s", result)
    return result
