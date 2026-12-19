"""Live public-format address checks with no external calls in the test suite."""
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET

import pytest

from realty_signal import api, db, jobs
from realty_signal.ingest import complex as cx, redev, redev_location as loc, redev_parcels as pc
from realty_signal.ingest import redev_addresses as addresses, redev_roads as roads
from realty_signal.services import complex_prefetch

PNU = "1114013900100620016"
ROAD = loc.road_key("11140", "필동3가", "필동로5길", "2", "0", "미주")
ADDRESS = (PNU, "필동3가", ROAD)
POINT = (37.556068, 126.995926)
# Only the public building fields from this real address, never shop identifiers.
ITEM = dict(signguCd="11140", ldongCd="1114013900", ldongNm="필동3가", lnoCd=PNU,
            plotSctCd="1", lnoMnno=62, lnoSlno=16, rdnm="서울특별시 중구 필동로5길",
            bldMnno=2, bldSlno="", bldMngNo=PNU+"018669", bldNm="미주",
            lon=126.99592572528, lat=37.5560681615063)


def age(key, days):
    with db.conn() as con:
        con.execute("UPDATE kv SET ts=ts-? WHERE k=?", (days * 86400, key))


def test_real_address_outside_all_bundles_survives_vworld_outage_on_both_maps(monkeypatch):
    trade = ET.fromstring("""<item><aptNm>미주</aptNm><buildYear>1976</buildYear>
        <aptSeq>11140-17</aptSeq><sggCd>11140</sggCd><umdCd>13900</umdCd><umdNm>필동3가</umdNm>
        <landCd>1</landCd><bonbun>0062</bonbun><bubun>0016</bubun><jibun>62-16</jibun>
        <roadNm>필동로5길</roadNm><roadNmSggCd>11140</roadNmSggCd>
        <roadNmBonbun>00002</roadNmBonbun><roadNmBubun>00000</roadNmBubun>
        <dealAmount>54,000</dealAmount><excluUseAr>59</excluUseAr></item>""")
    monkeypatch.setattr(cx, "_items", lambda *args, **kwargs: [trade])
    monkeypatch.setattr(db, "building_get", lambda _: {})
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes={"중구": "1114000000"}, identity_verified=True))
    monkeypatch.setattr(api, "_code_of", lambda _: "1114000000")
    monkeypatch.setattr(api, "_signal_map", lambda: {"중구": "WATCH"})
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-12-14")
    monkeypatch.setattr(api.md, "assessed_signal_labels", lambda _: {})
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {})
    monkeypatch.setattr(api.config, "public_data_key", lambda: "k%2By")
    monkeypatch.setattr(api.config, "vworld_key", lambda: "unavailable")
    monkeypatch.setattr(pc, "fetch_point", lambda *a: pytest.fail("must respect backoff"))
    db.kv_set("redev:vworld:outage", "http_502")
    row, = redev.rebuild_candidates("11140", "unused", background=True)
    assert row["_road"] == ROAD and ROAD not in loc.roads() and PNU not in pc.seed()[1]
    db.kv_set("redev_cand:중구", [row])
    calls = []

    def fetch(url, timeout):
        assert url.startswith(addresses._URL) and timeout <= 5
        params = parse_qs(urlsplit(url).query)
        assert params["key"] == [PNU] and params["serviceKey"] == ["k+y"]
        calls.append(1)
        data = {"header": {"resultCode": "00"}, "body": {"totalCount": 1,
                "items": [dict(ITEM, bizesNm="never store this field")]}}
        return BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(addresses.urllib.request, "urlopen", fetch)
    assert not api.redev_candidates("중구")["candidates"][0]["map_point"] and not calls
    state = api._refresh_redev_job()["locations"]
    assert state["addresses"]["added"] == 1 and state["pending"] == 0
    assert api._refresh_redev_job()["locations"]["addresses"]["checked"] == 0
    candidate, = api.redev_candidates("중구")["candidates"]
    listing, = api._build_listings({"재건축"})
    assert candidate["map_source"] == listing["ref"]["map_source"] == "public_address"
    assert candidate["map_point"] == (listing["lat"], listing["lng"]) == POINT
    assert calls == [1]
    for raw in (PNU, ROAD, '"_parcel"', '"_site"', '"_road"', "never store this field", "k+y"):
        assert raw not in json.dumps([candidate, listing, state, db.kv_get(addresses._key(ADDRESS))])
    for change in [dict(_site=None), dict(_road=None), dict(_road="1"*32), dict(_parcel=None)]:
        assert not api._located_redev({"중구": [dict(row, **change)]})["중구"][0]["map_point"]
    assert calls == [1]


@pytest.mark.parametrize("change", [
    dict(ldongCd="1114013000"), dict(lnoCd=PNU[:-1]+"9"), dict(plotSctCd="2"),
    dict(ldongNm="필동2가"), dict(signguCd="11110"), dict(bldMnno=3), dict(bldSlno=1),
    dict(bldNm="미주2차"), dict(bldMngNo="0"*25), dict(rdnm="서울특별시 중구 필동로3길"), dict(rdnm="경기도 중구 필동로5길"),
    dict(lnoSlno=0), dict(lat=37.4355, lon=126.9985), dict(lat=float("nan")),
])
def test_never_use_another_building_or_inconsistent_coordinates(change):
    assert not addresses.match(ADDRESS, [dict(ITEM, **change)], api._redev_district_at)


def test_must_be_one_distinct_building_and_one_point():
    assert addresses.match(ADDRESS, [ITEM, ITEM], api._redev_district_at) == POINT
    assert not addresses.match(ADDRESS, [ITEM, dict(ITEM, lat=37.5561)], api._redev_district_at)
    assert not addresses.match(ADDRESS, [ITEM, dict(ITEM, bldMngNo=PNU+"000001")], api._redev_district_at)


def test_refresh_keeps_old_point_on_errors_and_expires_without_success(monkeypatch):
    def run():
        return addresses.refresh([ADDRESS], "secret", api._redev_district_at)
    key = addresses._key(ADDRESS)
    monkeypatch.setattr(addresses, "fetch", lambda *a: [ITEM])
    assert run()[1][ADDRESS] == POINT
    age(key, 31)
    def fail(*_):
        raise HTTPError("https://example.org/key=secret", 502, "secret", {}, None)
    monkeypatch.setattr(addresses, "fetch", fail)
    state, points = run()
    assert state["reason"] == "http_502" and "secret" not in str(state) and points[ADDRESS] == POINT
    assert run()[0]["status"] == "backoff"
    age(addresses._PREFIX+"outage", 1)
    monkeypatch.setattr(addresses, "fetch", lambda *a: [dict(ITEM, lat=37.5561)])
    state, points = run()
    assert state["confirmed"] == 1 and points[ADDRESS][0] == 37.5561
    age(key, 31)
    monkeypatch.setattr(addresses, "fetch", lambda *a: [])
    assert run()[1][ADDRESS][0] == 37.5561 and run()[0]["checked"] == 0
    age(key, 60)
    assert ADDRESS not in run()[1] and db.kv_get(key) is None


def test_conflicting_update_retires_pin_and_network_failure_falls_through_to_vworld(monkeypatch):
    db.kv_set(addresses._key(ADDRESS), list(POINT))
    age(addresses._key(ADDRESS), 31)
    monkeypatch.setattr(addresses, "fetch", lambda *a: [dict(ITEM, bldNm="미주2차")])
    assert not addresses.refresh([ADDRESS], "test", api._redev_district_at)[1]
    assert not addresses.lookup([ADDRESS], api._redev_district_at)
    age(addresses._key(ADDRESS) + ":attempt", 8)
    row = {"단지명": "미주", "연식": 1976, "_road": ROAD, "_parcel": ["11140-17", PNU, "필동3가"],
           "_site": loc.site_key("11140", "11140-17", "13900", "62", "16")}
    db.kv_set("redev_cand:중구", [row])
    def timeout(*_):
        raise TimeoutError
    monkeypatch.setattr(addresses, "fetch", timeout)
    monkeypatch.setattr(pc, "fetch_point", lambda *a: POINT)
    state = pc.refresh({"중구": "11140"}, "test", "localhost", api._redev_district_at, public_key="test")
    assert state["addresses"]["status"] == "retry" and state["added"] == 1 and not state["pending"]


def test_no_data_partial_response_and_bounded_rotation(monkeypatch):
    monkeypatch.setattr(addresses.urllib.request, "urlopen", lambda *a, **k:
                        BytesIO(b'{"header":{"resultCode":"03","resultMsg":"NODATA_ERROR"}}'))
    assert addresses.fetch(PNU, "test") == []
    monkeypatch.setattr(addresses.urllib.request, "urlopen", lambda *a, **k:
                        BytesIO(b'{"header":{"resultCode":"00"},"body":{"totalCount":2,"items":[]}}'))
    with pytest.raises(addresses.IncompleteAddress):
        addresses.fetch(PNU, "test")
    ids = [(str(int(PNU) + i), "필동3가", ROAD) for i in range(13)]
    calls = []
    def check(pnu, key):
        calls.append(pnu)
        if pnu == PNU:
            raise addresses.IncompleteAddress
        return []
    monkeypatch.setattr(addresses, "fetch", check)
    for count in [8, 13, 13]:
        addresses.refresh(ids, "test", api._redev_district_at)
        assert len(calls) == count
    assert len(set(calls)) == 13


def test_road_release_is_atomic_unchanged_rollback_failure_and_reload(monkeypatch):
    version = ["20251212", "2025-12-12T14:30:37", "FILE_000000003561829"]
    monkeypatch.setattr(roads, "release", lambda: (version.copy(), 357392))
    sample = ["미동아파트", "서울특별시 서대문구 충정로7길 9 (충정로3가)", "126.964076", "37.563231"]
    entry = roads.road_index([sample], api._sigungu_identity_at)
    road = loc.road_key("11410", "충정로3가", "충정로7길", "9", "0", "미동")
    assert road in entry and road not in loc.roads()
    candidate = {"단지명": "미동", "연식": 1969, "_road": road,
                 "_site": loc.site_key("11410", "11410-3", "10200", "189", "8"),
                 "_parcel": ["11410-3", "1141010200101890008", "충정로3가"]}
    assert not next(loc.locate([candidate], "11410"))[1]
    assert not roads.road_index([sample, [*sample[:3], "37.56324"]], api._sigungu_identity_at)
    calls = []
    monkeypatch.setattr(roads, "_download", lambda *a: calls.append(1) or {**loc.roads(), **entry})
    assert jobs.run("redev_roads", api._refresh_redev_roads, interval=604800)["status"] == "complete"
    assert jobs.run("redev_roads", api._refresh_redev_roads, interval=604800)["status"] == "not_due_or_running"
    assert api._refresh_redev_roads()["status"] == "unchanged" and calls == [1]
    assert next(loc.locate([candidate], "11410")) == ("충정로3가", (37.563231, 126.964076), "building_road")
    saved = roads._path().read_bytes()
    version[0] = "20250101"
    assert not api._refresh_redev_roads()["ok"] and calls == [1]
    version[0] = "20261201"
    monkeypatch.setattr(roads, "_download", lambda *a: {})
    assert not api._refresh_redev_roads()["ok"]
    assert roads._path().read_bytes() == saved and roads.current()["roads"][road] == entry[road]
    monkeypatch.setattr(roads, "_download", lambda *a: loc.roads())
    assert api._refresh_redev_roads()["status"] == "published"
    assert road not in roads.current()["roads"]
    assert not next(loc.locate([candidate], "11410"))[1]
    roads._path().write_bytes(b"invalid")
    assert roads.current() is None


def test_portal_contract_denied_captcha_or_truncation_never_publishes(monkeypatch):
    version = ["20251212", "2025-12-12T14:30:37", "FILE_000000003561829"]
    meta = dict(status=True, atchFileId=version[2], fileDetailSn="1", dataSetFileDetailInfo=dict(
        dataNm=roads._TITLE + version[0], updtDt="2025-12-12 14:30:37.000", atchFileCo=357392))
    page = b"fn_fileDataDown('15156424', 'uddi:abcdef-123', '','1', '2')"
    replies = [page, json.dumps(meta).encode(), b'{"needCaptcha":true}']
    monkeypatch.setattr(roads, "urlopen", lambda *a, **kw: BytesIO(replies.pop(0)))
    assert roads.release() == (version, 357392)
    with pytest.raises(ValueError, match="unavailable"):
        roads._download(version, 357392, api._sigungu_identity_at)
    assert not replies
    monkeypatch.setattr(roads, "_portal", lambda *a: {"needCaptcha": False})
    payload = ("건물명,건물주소,경도,위도\n미동아파트,서울특별시 서대문구 충정로7길 9 (충정로3가),"
               "126.964076,37.563231\n").encode("utf-8-sig")
    def response(*args, **kwargs):
        f = BytesIO(payload)
        f.headers = {"Content-Length": str(len(payload))}
        return f
    monkeypatch.setattr(roads, "urlopen", response)
    with pytest.raises(ValueError, match="incomplete"):
        roads._download(version, 357392, api._sigungu_identity_at)
    assert len(roads._download(version, 1, api._sigungu_identity_at)) == 1
