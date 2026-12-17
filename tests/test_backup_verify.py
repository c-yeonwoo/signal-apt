"""Backup verification is a non-destructive restore drill, not a production restore."""

import gzip
import sqlite3
from io import BytesIO
from types import SimpleNamespace

import pytest

from realty_signal import backup, db


def _database(path):
    with sqlite3.connect(path) as connection:
        connection.executescript(db._SCHEMA)
        connection.execute("INSERT INTO users(id) VALUES(1)")


def test_online_snapshot_restores_in_temp_without_modifying_live_db(tmp_path, monkeypatch):
    live = tmp_path / "app.db"
    _database(live)
    before = live.read_bytes()
    monkeypatch.setattr(backup._db, "DB", live)
    result = backup.verify_gz(backup.dump_gz())
    assert result["integrity"] == "ok"
    assert result["row_counts"] == {k: int(k == "users") for k in backup._REQUIRED_TABLES}
    assert result["restored_bytes"] > 0
    assert live.read_bytes() == before


def test_restore_drill_rejects_corrupt_archive_and_incomplete_schema(tmp_path):
    with pytest.raises((gzip.BadGzipFile, EOFError, OSError)):
        backup.verify_gz(b"not a gzip archive")
    missing = tmp_path / "missing.db"
    with sqlite3.connect(missing) as connection:
        connection.execute("CREATE TABLE users(id INTEGER)")
    with pytest.raises(ValueError, match="backup_schema_incomplete"):
        backup.verify_gz(gzip.compress(missing.read_bytes()))


def test_remote_verification_reads_only_named_backup(tmp_path, monkeypatch):
    live = tmp_path / "app.db"
    _database(live)
    blob = gzip.compress(live.read_bytes())
    requests = []
    def client(service, **kwargs):
        assert service == "s3"
        return SimpleNamespace(get_object=lambda **args: (
            requests.append(args) or {"Body": BytesIO(blob)}))
    monkeypatch.setattr(backup, "enabled", lambda: True)
    monkeypatch.setattr(backup, "_cfg", lambda: {"endpoint": None, "bucket": "test-bucket",
                                                 "key": "test", "secret": "test", "region": "auto"})
    monkeypatch.setitem(__import__("sys").modules, "boto3", SimpleNamespace(client=client))
    with pytest.raises(ValueError, match="invalid_backup_key"):
        backup.verify_remote("other/private.db.gz")
    result = backup.verify_remote("signalapt/app-20261003-120000.db.gz")
    assert requests == [{"Bucket": "test-bucket", "Key": "signalapt/app-20261003-120000.db.gz"}]
    assert result["row_counts"]["users"] == 1


def test_scheduled_upload_is_read_back_before_retention(tmp_path, monkeypatch):
    live = tmp_path / "app.db"
    _database(live)
    monkeypatch.setattr(backup._db, "DB", live)
    monkeypatch.setattr(backup, "_cfg", lambda: {"endpoint": None, "bucket": "test-bucket",
                                                 "key": "test", "secret": "test", "region": "auto"})
    events = []
    uploaded = {}

    def put_object(**args):
        events.append("put")
        uploaded[args["Key"]] = args["Body"]

    def get_object(**args):
        events.append("get")
        return {"Body": BytesIO(uploaded[args["Key"]])}

    client = SimpleNamespace(
        put_object=put_object,
        get_object=get_object,
        list_objects_v2=lambda **_args: (events.append("list") or {"Contents": []}),
        delete_object=lambda **_args: events.append("delete"),
    )
    monkeypatch.setitem(__import__("sys").modules, "boto3",
                        SimpleNamespace(client=lambda *_args, **_kwargs: client))
    key = backup.run_backup()
    assert key in uploaded
    assert events == ["put", "get", "list"]


def test_unrestorable_or_different_remote_backup_keeps_older_objects(tmp_path, monkeypatch):
    live = tmp_path / "app.db"
    other = tmp_path / "other.db"
    _database(live)
    _database(other)
    with sqlite3.connect(other) as connection:
        connection.execute("INSERT INTO users(id) VALUES(2)")
    monkeypatch.setattr(backup._db, "DB", live)
    monkeypatch.setattr(backup, "_cfg", lambda: {"endpoint": None, "bucket": "test-bucket",
                                                 "key": "test", "secret": "test", "region": "auto"})

    for remote_blob in (b"not a gzip archive", gzip.compress(other.read_bytes())):
        events = []

        def put_object(**_args):
            events.append("put")

        def get_object(**_args):
            events.append("get")
            return {"Body": BytesIO(remote_blob)}

        client = SimpleNamespace(
            put_object=put_object,
            get_object=get_object,
            list_objects_v2=lambda **_args: (events.append("list") or {"Contents": []}),
            delete_object=lambda **_args: events.append("delete"),
        )
        monkeypatch.setitem(__import__("sys").modules, "boto3",
                            SimpleNamespace(client=lambda *_args, **_kwargs: client))
        assert backup.run_backup() is None
        assert events == ["put", "get"]


def test_snapshot_keeps_profile_and_removes_live_credentials_only_in_copy(tmp_path):
    from contextlib import closing
    uid = db.user_create("buyer@example.test", "hash")
    db.profile_set(uid, {"telegram": {"chat_id": 111}})
    db.session_create("active", uid)
    db.kv_set("pwreset:v2:1", {"uid": uid})
    db.kv_set("tg_link:old", uid)
    with closing(db.conn()) as c, c:
        c.execute("INSERT INTO telegram_link_codes VALUES(1,'digest',123)")
    restored = tmp_path / "restored.db"
    restored.write_bytes(gzip.decompress(backup.dump_gz()))
    with closing(sqlite3.connect(restored)) as c:
        assert all(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
                   for table in ("sessions", "telegram_link_codes", "kv"))
        assert c.execute("SELECT uid FROM profile").fetchall() == [(uid,)]
    assert db.session_user("active")["id"] == uid
    assert db.kv_get("tg_link:old") == uid
    assert db.kv_get("pwreset:v2:1") == {"uid": uid}


def test_restore_rejects_orphaned_records_and_missing_columns(tmp_path):
    live = tmp_path / "bad.db"
    _database(live)
    with sqlite3.connect(live) as c:
        c.execute("INSERT INTO profile VALUES(987,'{}')")
    with pytest.raises(ValueError, match="backup_owner_missing"):
        backup.verify_gz(gzip.compress(live.read_bytes()))
    with sqlite3.connect(live) as c:
        c.execute("ALTER TABLE profile RENAME COLUMN uid TO owner")
    with pytest.raises(ValueError, match="backup_columns_incomplete"):
        backup.verify_gz(gzip.compress(live.read_bytes()))
    with pytest.raises(ValueError, match="invalid_retention"):
        backup.run_backup(keep=0)
