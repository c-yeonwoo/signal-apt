from contextlib import closing
import os
import sqlite3
from types import SimpleNamespace

import pytest

from realty_signal import db
from realty_signal.services import offline_reclaim as reclaim


@pytest.fixture
def fragmented(monkeypatch):
    monkeypatch.setattr(reclaim, "_MIN_SAVINGS", 1024)
    with closing(db.conn()) as c, c:
        c.execute("PRAGMA user_version=13")
        c.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY AUTOINCREMENT, data BLOB)")
        c.execute("INSERT INTO sample(data) VALUES (zeroblob(3000000))")
        c.execute("INSERT INTO sample(data) VALUES (?)", (b"keep",))
        c.execute("DELETE FROM sample WHERE id=1")
        c.execute("INSERT INTO kv VALUES('storage:molit-pack:v1','-1',1)")
        c.execute("INSERT INTO kv VALUES('public-test','42',17)")
    return db.DB.with_name(db.DB.name + ".reclaim-once")


def test_reclaim_only_when_requested_before_serve(fragmented, monkeypatch):
    from realty_signal import cli
    import uvicorn

    old = db.DB.stat()
    assert reclaim.before_serve() == "not_requested"
    assert db.DB.stat().st_ino == old.st_ino
    fragmented.touch()
    starts = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: starts.append(db.DB.stat().st_size))
    cli.serve(host="127.0.0.1", port=8765)
    assert starts[0] < old.st_size // 2
    assert reclaim.before_serve() == "not_requested"
    assert db.DB.stat().st_mode & 0o777 == 0o600
    assert db.kv_get_stamped("public-test") == (42, 17)
    with closing(db.conn()) as c:
        assert c.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert c.execute("PRAGMA user_version").fetchone() == (13,)
        assert c.execute("SELECT * FROM sample").fetchall() == [(2, b"keep")]
        assert c.execute("INSERT INTO sample DEFAULT VALUES").lastrowid == 3


@pytest.mark.parametrize("case", ["low_space", "small_gain", "journal_present", "mismatch",
                                  "sweep_incomplete", "OperationalError", "OSError"])
def test_reclaim_fails_closed(fragmented, monkeypatch, case):
    fragmented.touch()
    with closing(db.conn()) as c:
        if case == "low_space":
            monkeypatch.setattr(reclaim.shutil, "disk_usage", lambda p: SimpleNamespace(free=1024))
        if case == "small_gain":
            monkeypatch.setattr(reclaim, "_MIN_SAVINGS", 1 << 30)
        if case == "journal_present":
            db.DB.with_name(db.DB.name + "-wal").touch()
        if case == "sweep_incomplete":
            with c:
                c.execute("DELETE FROM kv WHERE k='storage:molit-pack:v1'")
        if case == "mismatch":
            monkeypatch.setattr(reclaim, "_same_contents", lambda *args: False)
        if case == "OperationalError":
            c.execute("BEGIN IMMEDIATE")
        if case == "OSError":
            def fail(*args):
                raise OSError("interrupted")
            monkeypatch.setattr(os, "replace", fail)
        before = db.DB.read_bytes()
        assert reclaim.before_serve() == case
        assert db.DB.read_bytes() == before
        assert not list(db.DB.parent.glob(".signal-reclaim-*"))
        assert not fragmented.exists()


def test_compare_detects_wrong_row_with_equal_count():
    with closing(sqlite3.connect(":memory:")) as a, closing(sqlite3.connect(":memory:")) as b:
        for connection in (a, b):
            connection.execute('CREATE TABLE "old""table"(data TEXT)')
            connection.execute('INSERT INTO "old""table" VALUES("one")')
        assert reclaim._same_contents(a, b)
        b.execute('UPDATE "old""table" SET data="two"')
        assert not reclaim._same_contents(a, b)
