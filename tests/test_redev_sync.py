"""Run the domestic collector against stripped public responses, without bundled pins."""
from contextlib import closing
import gzip
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace
import urllib.request

import pytest

from realty_signal import api, db
from realty_signal.ingest import building, redev_evidence as ev, redev_geometry as geo
from realty_signal.ingest import redev_location as loc, redev_parcels as pc
from realty_signal.ingest import redev_sync as sync, redev_worker as worker


@pytest.fixture
def case(monkeypatch):
    monkeypatch.setattr(loc, "reference", lambda: {})
    monkeypatch.setattr(loc, "verified_sites", lambda: {})
    monkeypatch.setattr(loc, "roads", lambda: {})
    monkeypatch.setattr(pc, "seed", lambda: ({}, {}))
    with gzip.open(Path(__file__).with_name("fixtures") / "redev_automation.json.gz") as f:
        samples = json.load(f)

    def prepare(label="parcel"):
        raw, proof = samples[label]
        name, year, seq, code, town, lot, street, main, sub, _, _, umd, bon, bub, land = raw
        row = dict(단지명=name, 연식=int(year), _site=loc.site_key(code, seq, umd, bon, bub),
                   _parcel=pc.parcel(code, seq, umd, bon, bub, land, lot, town),
                   _road=loc.road_key(code, town, street, main, sub, name), 가격=12345678)
        db.kv_set("redev_cand:" + code, [row])
        monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes={code: code + "00000"},
                                                                 identity_verified=True))
        return {code: code}, row, proof

    return prepare


def age(key, seconds):
    with closing(db.conn()) as con, con:
        con.execute("UPDATE kv SET ts=ts-? WHERE k=?", (seconds, key))


@pytest.mark.parametrize("sample,method", [
    ("parcel", "parcel"), ("footprint_register", "footprint_register"),
    ("현대A", "footprint_attached"), ("현대파인빌리지(204동)", "footprint_attached"),
])
def test_unseen_to_map(case, monkeypatch, sample, method):
    codes, row, proof = case(sample)
    code, = codes
    db.kv_set("redev:vworld:outage", "http_502")
    db.kv_set(pc._CACHE + row["_parcel"][1], None)
    job, = sync.export(codes, geo.district)
    assert len(job) == 6 and "12345678" not in str(job) and worker.valid_job(list(job))
    monkeypatch.setattr(ev, "_lot", lambda p: proof["lot"] if p == job[3] else proof["lots"][p])
    monkeypatch.setattr(ev, "_features", lambda layer, **kw: [proof["boundary"]]
                        if layer == "LT_C_ADSIGG_INFO" else proof["buildings"])
    monkeypatch.setattr(ev, "_registry", lambda _, ep: proof["titles" if ep == "getBrTitleInfo" else "attachments"])
    output = ev.collect(job)
    key = sync.token(job)
    assert sync.publish({key: output}, codes, geo.district) == {"status": "ok", "verified": 1}
    assert sync.export(codes, geo.district) == []
    assert sync.publish({key: output}, codes, geo.district)["obsolete"] == 1
    result, = api._located_redev({code: [row]})[code]
    assert result["map_source"] == method and result["map_point"]
    assert not {"_site", "_parcel", "_road"}.intersection(result)
    assert db.kv_get(key) == [*result["map_point"], method]
    assert pc.refresh(codes, "key", "localhost", geo.district)["geometry"]["known"] == 1


def test_late_reply_or_invalid_identity(case):
    codes, row, proof = case()
    code, = codes
    job, = sync.export(codes, geo.district)
    db.kv_set("redev_cand:" + code, [dict(row, 연식=1999)])
    assert sync.publish({sync.token(job): proof}, codes, geo.district)["obsolete"] == 1
    assert not sync.lookup([job], geo.district)
    db.kv_set("redev_cand:" + code, [dict(row, _site="wrong")])
    assert not sync.export(codes, geo.district)
    db.kv_set("redev_cand:" + code, [row])
    age("redev_cand:" + code, 31 * sync.DAY)
    assert not sync.export(codes, geo.district)


def test_outage_conflict_and_retention(case):
    codes, row, proof = case()
    job, = sync.export(codes, geo.district)
    key = sync.token(job)
    sync.publish({key: proof}, codes, geo.district)
    age(key, 31 * sync.DAY)
    assert sync.export(codes, geo.district) == [job]
    for invalid in (None, {"lat": 37, "lng": 127}, {"lot": {"properties": {"pnu": "wrong"}}}):
        assert sync.publish({key: invalid}, codes, geo.district)["retry"] == 1
        assert sync.lookup([job], geo.district) and not sync.export(codes, geo.district)
        age(key + ":retry", 7 * 3600)
    assert sync.publish({key: {"lot": None}}, codes, geo.district)["held"] == 1
    assert not sync.lookup([job], geo.district) and not sync.export(codes, geo.district)
    age(key + ":hold", 8 * sync.DAY)
    assert sync.export(codes, geo.district) == [job]
    sync.publish({key: proof}, codes, geo.district)
    age(key, 91 * sync.DAY)
    assert not sync.lookup([job], geo.district)
    pc.refresh(codes, None, "", geo.district)
    assert db.kv_ts(key) is None


def test_notice_only_and_wrong_block_never_infer(case):
    for sample in ("우성4차", "현대파인빌리지(204동)"):
        codes, _, proof = case(sample)
        job, = sync.export(codes, geo.district)
        if "attachments" in proof:
            for item in proof["attachments"]:
                item["mgmBldrgstPk"] = "unrelated"
        assert sync.publish({sync.token(job): proof}, codes, geo.district)["held"] == 1
        assert not sync.lookup([job], geo.district)


def test_limits_and_fairness(case, monkeypatch):
    codes, row, proof = case()
    code, = codes
    rows = [dict(row, 단지명=str(i)) for i in range(sync.LIMIT + 1)]
    db.kv_set("redev_cand:" + code, rows)
    jobs = sync.export(codes, geo.district)
    assert len(jobs) == sync.LIMIT
    batch = {sync.token(j): None for j in jobs}
    assert sync.publish(batch, codes, geo.district)["retry"] == sync.LIMIT
    for key in batch:
        age(key + ":retry", 7 * 3600)
    assert sync.export(codes, geo.district)[0] not in jobs
    with pytest.raises(ValueError):
        sync.publish({**batch, "extra": None}, codes, geo.district)
    monkeypatch.setattr(sync, "room_for_prefetch", lambda: False)
    assert not sync.export(codes, geo.district)
    assert sync.publish(batch, codes, geo.district)["status"] == "storage"


def test_worker_private_transport(case, tmp_path, monkeypatch):
    codes, _, proof = case()
    jobs = sync.export(codes, geo.district)
    monkeypatch.setenv("VWORLD_KEY", "test-key")
    monkeypatch.setenv("PUBLIC_DATA_KEY", "test-secret")
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    env_file = tmp_path / "keys"
    env_file.write_text("PUBLIC_DATA_KEY=test-secret\nVWORLD_KEY=test-key\nUNRELATED=ignored")
    calls = []

    def transport(cmd, **kw):
        calls.append(cmd[-1])
        assert not worker._SOURCE_KEYS.intersection(kw["env"])
        assert "test-secret" not in str(kw) and "test-key" not in str(kw)
        if cmd[-1].endswith("pull"):
            assert not kw["input"]
            return SimpleNamespace(stdout=worker.encode(jobs))
        return SimpleNamespace(stdout=worker.encode(sync.publish(json.loads(kw["input"]), codes, geo.district)))

    monkeypatch.setattr(subprocess, "run", transport)
    monkeypatch.setattr(ev, "collect", lambda job: proof)
    assert worker.run(["railway", "ssh"], env_file)["verified"] == 1
    assert [x.rsplit(" ", 1)[1] for x in calls] == ["pull", "apply"]
    jobs.clear()
    assert worker.run(["railway", "ssh"], tmp_path / "absent") == {"status": "idle"}
    jobs.append(["bad", "name", 2000, "x&key=value", "동", None])
    with pytest.raises(ValueError):
        worker.run([], env_file)


def test_worker_source_error_does_not_send_secret(case, monkeypatch, tmp_path):
    codes, _, _ = case()
    work = sync.export(codes, geo.district)
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    monkeypatch.setattr(worker, "load_keys", lambda _: None)

    def down(job):
        raise TimeoutError("https://example.org?key=do-not-log")

    def exchange(ssh, batch=None):
        if batch is None:
            return json.loads(worker.encode(work))
        assert batch == {sync.token(work[0]): None}
        return sync.publish(batch, codes, geo.district)

    monkeypatch.setattr(ev, "collect", down)
    monkeypatch.setattr(worker, "exchange", exchange)
    assert worker.run([], tmp_path) == {"status": "retry", "retry": 1}
    assert not sync.export(codes, geo.district)


def test_partial_sources_are_retryable(monkeypatch):
    xml = b"<r><resultCode>00</resultCode><pageNo>1</pageNo><totalCount>2</totalCount><item/></r>"
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: BytesIO(xml))
    with pytest.raises(ValueError, match="registry unavailable"):
        building._items("getBrTitleInfo", "1", "2", "3", "4", "key", complete=True, strict=True)
    bad = dict(status="OK", record={"total": 300, "current": 1}, result={"featureCollection": {"features": [{}]}})
    monkeypatch.setattr(ev, "urlopen", lambda *args, **kw: BytesIO(worker.encode({"response": bad})))
    with pytest.raises(ValueError, match="partial"):
        ev._lot("1" * 19)


def test_ssh_cache_only(monkeypatch):
    monkeypatch.setattr(db, "_existing_cache", False)
    with pytest.raises(sqlite3.OperationalError):
        db.use_existing_cache()
    db.kv_set("test", 1)
    monkeypatch.setattr(db, "_migrate", lambda con: pytest.fail("cache job cannot run migrations"))
    monkeypatch.setattr(db, "_migrated", [False])
    db.use_existing_cache()
    assert db.kv_get("test") == 1
