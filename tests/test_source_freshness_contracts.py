"""Only complete observations can advance the displayed source date."""

from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
from io import BytesIO
import json
import time

import pytest

from realty_signal import api, db
from realty_signal.ingest import external, redev


@pytest.mark.parametrize("second", [
    {"results": [{"id": 2, "latlng": [127.0, 37.5]}], "count": 3},
    {"results": [{"id": " ", "latlng": [127.0, 37.5]}]},
    {}, {"results": None}, {"results": []}, {"results": [None]},
    {"results": [{"id": 3}]}, {"results": [{"id": 1, "latlng": [127.0, 37.5]}]},
])
def test_interrupted_hank_page_preserves_previous_file(tmp_path, second):
    path = tmp_path / "hank.json"
    path.write_text("previous", encoding="utf-8")

    class Source:
        def get_json(self, url):
            if "page=1&" in url:
                return {"results": [{"id": 1, "latlng": [127.0, 37.5]}], "next": "next"}
            return second

    with pytest.raises(external.FetchError):
        external.refresh_hank_cache(Source(), path=path)
    assert path.read_text() == "previous"


def test_hank_clock_ignores_new_file_time_and_invalid_observations(tmp_path):
    path = tmp_path / "hank.json"
    now = datetime.now(timezone.utc)
    stamp = now - timedelta(hours=13)
    data = {"rows": [{"id": 1}], "count": 1, "fetched_at": stamp.isoformat(), "truncated": True}
    path.write_text(json.dumps(data))
    assert external.hank_snapshot(path) == {"ts": int(stamp.timestamp()), "max_age_seconds": 43200, "truncated": True}
    assert external.hank_due(path)
    for invalid in [{"fetched_at": (now + timedelta(days=1)).isoformat()}, {"count": 2},
                    {"rows": []}, {"fetched_at": "broken"}]:
        path.write_text(json.dumps({**data, **invalid}))
        assert external.hank_snapshot(path)["ts"] is None and external.hank_due(path)


def test_failed_hank_publish_preserves_previous_file(tmp_path, monkeypatch):
    from realty_signal import storage
    path = tmp_path / "hank.json"
    path.write_text("previous", encoding="utf-8")
    def fail(*args):
        raise OSError("full")
    monkeypatch.setattr(storage.os, "replace", fail)
    with pytest.raises(OSError):
        external.write_hank_cache(external.SourceResult(name="hank", ok=True, rows=[{"id": 1}]), path)
    assert path.read_text() == "previous"


def _xml(count, rows=1):
    return BytesIO(("<data><list_total_count>" + str(count) + "</list_total_count>"
                    "<RESULT><CODE>INFO-000</CODE></RESULT>" +
                    "".join(f"<row><RGN_NM>구역{i}</RGN_NM><PSTN_NM>동</PSTN_NM></row>"
                            for i in range(rows)) + "</data>").encode())


def test_partial_zone_feed_never_publishes_one_endpoint_as_the_whole(monkeypatch):
    def failed(*args, **kwargs):
        raise IncompleteRead(b"partial")
    for response in [lambda: _xml(2), lambda: _xml(1001), lambda: BytesIO(b"<bad>"),
                     lambda: BytesIO(b"<RESULT><CODE>ERROR-300</CODE></RESULT>"), failed]:
        monkeypatch.setattr(redev.urllib.request, "urlopen", lambda req, **kw:
                            _xml(1) if "upisRebuild" in req.full_url else response())
        assert redev.fetch_zones("test") == []
    monkeypatch.setattr(redev.urllib.request, "urlopen", lambda req, **kw: _xml(1))
    assert len(redev.fetch_zones("test")) == 1


def test_repeated_zone_page_does_not_replace_cache(monkeypatch):
    monkeypatch.setattr(redev.urllib.request, "urlopen", lambda req, **kw: _xml(2000, 1000))
    assert redev.fetch_zones("test") == []


def test_expired_zone_cache_is_not_reported_as_a_successful_empty_search(monkeypatch):
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api.config, "seoul_key", lambda: "test")
    calls = []
    monkeypatch.setattr(redev, "fetch_zones", lambda key: calls.append(1) or [])
    zone = {"구역명": "구역1", "위치": "서울", "구분": "재건축"}
    db.kv_set("redev_zones", [zone])
    assert api.redev_zones(q="없음")["total"] == 0
    c = db.conn()
    try:
        c.execute("UPDATE kv SET ts=? WHERE k=?", (int(time.time())-91*86400, "redev_zones"))
        c.commit()
    finally:
        c.close()
    assert api.redev_zones()["status"] == "unavailable"
    assert api.redev_zones()["total"] is None
    assert calls == [1]
    assert db.kv_get("redev_zones") == [zone]


def test_full_seoul_feed_stops_at_declared_page_counts(monkeypatch):
    calls = []

    def page(request, **kw):
        source, start, end = request.full_url.rstrip("/").split("/")[-3:]
        count = 6823 if source == "upisRebuild" else 699
        calls.append((source, int(start)))
        rows = "".join(f"<row><RGN_NM>{source}{i}</RGN_NM></row>"
                       for i in range(int(start), min(int(end), count) + 1))
        return BytesIO(f"<data><list_total_count>{count}</list_total_count>{rows}</data>".encode())

    monkeypatch.setattr(redev.urllib.request, "urlopen", page)
    assert len(redev.fetch_zones("test")) == 7522
    assert len(calls) == 8
    assert calls[-2:] == [("upisRebuild", 6001), ("upisNewtown", 1)]
    assert api.redev_stages()["status"] == "retired"
    assert api.redev_stages()["사업수"] is None


def test_redev_job_keeps_previous_snapshot_and_bounds_attempts(monkeypatch):
    from realty_signal.services import complex_prefetch
    from realty_signal.ingest.complex import SourceUnavailable
    codes = {f"지역{i}": f"1111{i}" for i in range(4)}
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {
        code: ({"name": r}, []) for r, code in codes.items()})
    monkeypatch.setattr(api, "_code_of", codes.get)
    monkeypatch.setattr(api.config, "public_data_key", lambda: "test")
    db.kv_set("redev_cand:지역0", [{"이전": True}])
    with db.conn() as con:
        con.execute("UPDATE kv SET ts=1 WHERE k='redev_cand:지역0'")

    def collect(code, key, *, background):
        assert background
        if code == "11110":
            raise SourceUnavailable("incomplete")
        return []

    monkeypatch.setattr(redev, "rebuild_candidates", collect)
    result = api._refresh_redev_job()
    assert not result["ok"] and result["pending"] == 2 and result["completed"] == 2
    assert result["reasons"] == {"unavailable": 1}
    assert db.kv_ts("redev_cand:지역0") == 1
    assert db.kv_get("redev_cand:지역0") == [{"이전": True}]
    assert db.kv_get("redev_cand:지역3") is None
    api._refresh_redev_job()
    assert db.kv_get("redev_cand:지역3") == []


@pytest.mark.parametrize("failure,category", [("prefetch_quota", "quota"), ("prefetch_storage", "storage")])
def test_background_pause_does_not_block_foreground_candidates(monkeypatch, failure, category):
    from realty_signal.services import complex_prefetch
    from realty_signal.ingest.complex import SourceUnavailable
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {"11110": ({"name": "종로구"}, [])})
    monkeypatch.setattr(api, "_code_of", lambda _: "11110")
    monkeypatch.setattr(api.config, "public_data_key", lambda: "test")

    def collect(code, key, *, background):
        if background:
            raise SourceUnavailable(failure)
        return [{"단지명": "정상"}]

    monkeypatch.setattr(redev, "rebuild_candidates", collect)
    assert api._refresh_redev_job()["reasons"] == {category: 1}
    assert db.kv_get("redev_cand:종로구") is None
    assert api._redev_candidates("종로구") == [{"단지명": "정상"}]


def test_redevelopment_rejects_other_district_in_same_month(monkeypatch):
    import xml.etree.ElementTree as ET
    from realty_signal.ingest import complex as cx
    row = ET.fromstring("<item><sggCd>11350</sggCd></item>")
    monkeypatch.setattr(cx, "_items", lambda *args, **kwargs: [row])
    with pytest.raises(cx.SourceUnavailable, match="inconsistent_district"):
        redev._trade_complexes("11110", "test", months=1)


def test_redevelopment_inventory_does_not_refresh_expired_rows(monkeypatch):
    monkeypatch.setattr(api, "_signal_map", lambda: {"종로구": "WATCH", "노원구": "WATCH"})
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-12-14")
    monkeypatch.setattr(api.md, "assessed_signal_labels", lambda _: {})
    monkeypatch.setattr(api, "_redev_candidates", lambda *a: pytest.fail("live request"))
    db.kv_set("redev_cand:종로구", [{"단지명": "유효", "잠재력": 42, "용적률": 180, "세대수": 1200}])
    db.kv_set("redev_cand:노원구", [{"단지명": "만료", "잠재력": 80}])
    with db.conn() as con:
        con.execute("UPDATE kv SET ts=1 WHERE k='redev_cand:노원구'")
    rows = api._build_listings({"재건축"})
    assert [r["단지명"] for r in rows] == ["유효"]
    assert rows[0]["ref"]["용적률"] == 180 and rows[0]["ref"]["세대수"] == 1200


def test_redevelopment_map_uses_only_unambiguous_district_checked_cache(monkeypatch):
    from types import SimpleNamespace

    rows = [{"단지명": name, "잠재력": 45} for name in
            ["유효", "타지역", "동명", "동명", "공통1", "공통2", "오류", "미확인"]]
    point = [37.429, 126.987]
    cache = {"과천시 유효": point, "과천시 타지역": [37.566, 126.978], "과천시 동명": point,
             "과천시 공통1": [37.43, 126.99], "과천시 공통2": [37.43, 126.99], "과천시 오류": [None, 127]}
    calls = []

    def lookup(queries):
        calls.append(queries)
        return {q: cache[q] for q in queries if q in cache}

    source = SimpleNamespace(identity_verified=True, regions=["과천시"])
    monkeypatch.setattr(api, "_kb", lambda: source)
    monkeypatch.setattr(api, "_code_of", lambda _: "4129000000")
    monkeypatch.setattr(db, "geo_get_many", lookup)
    monkeypatch.setattr(api, "_redev_candidates", lambda _: rows)
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    monkeypatch.setattr(api, "_signal_map", lambda: {"과천시": "WATCH"})
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-12-14")
    monkeypatch.setattr(api.md, "assessed_signal_labels", lambda _: {})
    db.kv_set("redev_cand:과천시", rows)
    candidates = api.redev_candidates("과천시")["candidates"]
    listings = api._build_listings({"재건축"})
    assert len(calls) == 2 and calls[0] == calls[1] and "과천시 동명" not in calls[0]
    assert [row["map_point"] for row in candidates] == [tuple(point)] + [None] * 7
    assert [(r["lat"], r["lng"]) for r in listings] == [tuple(point)] + [(None, None)] * 7
    assert all("map_point" not in row for row in rows)
    source.identity_verified = False
    assert api._redev_map_points({"과천시": rows}) == {}
    assert api._redev_map_points({"중구": rows, "과천시": None}) == {}
