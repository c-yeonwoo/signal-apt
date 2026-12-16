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
