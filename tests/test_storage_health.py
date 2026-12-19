import json
from contextlib import closing
from types import SimpleNamespace

from realty_signal import db
from realty_signal.ingest import transaction_source as source
from realty_signal.services import storage_health as storage


def test_archive_pointer_preserves_expiry_and_ignores_mismatches(monkeypatch):
    monkeypatch.setattr(storage, "status", lambda: {"level": "warning", "free_mib": 100})
    items = ["<item><aptNm>" + "가" * 600 + "</aptNm></item>"]
    digest = source._content_hash(items)
    month = {"api_total": 2, "cancelled": 1, "items": items, "status": "ok",
             "valid_until": 123, "observed_month": "202609", "schema_version": source.SCHEMA_VERSION}
    with closing(db.conn()) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS source_revisions(identity TEXT, hash TEXT, fetched_at REAL, payload TEXT, PRIMARY KEY(identity,hash))")
        for i in range(4):
            ident = str(i) * 64
            if i < 3:
                value = (json.dumps(source._pack(dict(month, valid_until=1))) if i == 0 else
                         json.dumps(dict(month, items=[])) if i == 1 else "broken")
                c.execute("INSERT INTO source_revisions VALUES(?,?,?,?)", (ident, digest, 1, value))
            c.execute("INSERT INTO kv VALUES(?,?,?)", ("molit:raw:" + ident, json.dumps(month), 99))
    first = storage.maintain()
    assert first["converted"] == 1 and first["reduced_bytes"] > 1024
    assert storage.maintain()["converted"] == 0
    pointer, ts = db.kv_get_stamped("molit:raw:" + "0"*64)
    assert ts == 99 and pointer["valid_until"] == 123 and "items" not in pointer
    assert len(source._read_month(pointer, "0"*64, "202609")["items"]) == 1
    for i in range(1, 4):
        assert db.kv_get("molit:raw:" + str(i)*64) == month
    with closing(db.conn()) as c:
        assert c.execute("SELECT count(*) FROM source_revisions").fetchone()[0] == 3


def test_critical_space_skips_network_and_maintenance(monkeypatch):
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda p: SimpleNamespace(total=1024**3, free=16*1024**2))
    assert storage.status()["level"] == "critical"
    assert not source.room_for_prefetch()
    assert storage.maintain()["converted"] == 0
    monkeypatch.setattr(source, "_claim_request", lambda *_a, **_kw: 1/0)
    assert source.fetch_items("https://test", "11350", "key", "202610")["error"] == "archive_storage"


def test_sweep_packs_only_verified_revisions_preserves_entire_history_and_timestamps():
    good = {"status": "ok", "schema_version": source.SCHEMA_VERSION, "observed_month": "202610",
            "api_total": 2, "cancelled": 1, "items": ["<item>" + "가" * 900 + "</item>"],
            "fetched_at": 123, "valid_until": 456, "pages": 1}
    digest = source._content_hash(good["items"])
    wrong = {**good, "items": ["b" * 1500]}
    with closing(db.conn()) as c, c:
        c.execute("CREATE TABLE source_revisions(identity TEXT, hash TEXT, fetched_at REAL, payload TEXT, PRIMARY KEY(identity,hash))")
        for i in range(66):
            c.execute("INSERT INTO source_revisions VALUES(?,?,?,?)",
                      (str(i), digest, 123, json.dumps(wrong if i == 1 else good)))
        c.execute("INSERT INTO kv VALUES('unrelated','[]',7)")
    assert storage.maintain()["packed"] == 63
    assert storage.maintain()["packed"] == 2
    assert storage.maintain()["packed"] == 0
    with closing(db.conn()) as c:
        rows = c.execute("SELECT identity,hash,fetched_at,payload FROM source_revisions").fetchall()
        assert len(rows) == 66
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    for code, h, stamp, body in rows:
        assert (h, stamp) == (digest, 123)
        if code == "1":
            assert body == json.dumps(wrong)
        else:
            assert json.loads(body)["encoding"] == "zlib64"
            assert source._unpack(json.loads(body)) == good
    assert db.kv_get_stamped("unrelated") == ([], 7)


def test_archive_update_does_not_replace_concurrent_body(monkeypatch):
    value = {"status":"ok", "schema_version":source.SCHEMA_VERSION, "items":["x"*3000],
             "cancelled":0, "api_total":1}
    digest = source._content_hash(value["items"])
    with closing(db.conn()) as c, c:
        c.execute("CREATE TABLE source_revisions(identity TEXT, hash TEXT, fetched_at REAL, payload TEXT)")
        c.execute("INSERT INTO source_revisions VALUES('old',?,0,?)", (digest, json.dumps(value)))
    original = storage._packed

    def concurrent_change(raw, key):
        with closing(db.conn()) as c, c:
            c.execute("UPDATE source_revisions SET payload='changed'")
        return original(raw, key)
    monkeypatch.setattr(storage, "_packed", concurrent_change)
    assert storage.maintain()["packed"] == 0
    with closing(db.conn()) as c:
        assert c.execute("SELECT payload FROM source_revisions").fetchone()[0] == "changed"
