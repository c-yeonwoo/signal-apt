"""Parcel pin safety, generation boundary and hourly refresh with no reads hitting VWorld."""
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET

from realty_signal import api, db
from realty_signal.ingest import complex as cx, redev, redev_parcels as pc
from realty_signal.ingest.redev_location import reference, site_key

PNU = "4129011000100410000"
OUTER = [[126.998, 37.435], [126.999, 37.435], [126.999, 37.436], [126.998, 37.436], [126.998, 37.435]]


def feature(*rings):
    return {"geometry": {"type": "MultiPolygon", "coordinates": [[OUTER, *rings]]},
            "properties": {"pnu": PNU, "jibun": "41 대", "addr": "경기도 과천시 부림동 41"}}


def district(lat, lng):
    return (api._sigungu_identity_at(lat, lng) or (None, None, None))[2]


def test_packaged_parcels_have_matching_district_and_unique_site():
    sites, lots = pc.seed()
    assert len(sites) >= 210 and len(lots) > len(sites)
    available = {key: (code, dong) for (code, _, _), rows in reference().items()
                 for key, (dong, pt, method) in rows.items() if not pt and not method}
    for key, pnu in sites.items():
        assert (pnu[:5], lots[pnu][0]) == available[key]
    for pnu, (dong, lat, lng) in lots.items():
        assert dong and len(pnu) == 19 and pnu[10] == "1" and pnu[:5] == district(lat, lng)
    assert len({tuple(row[1:]) for row in lots.values()}) == len(lots)


def test_pin_never_in_courtyard_wrong_district_or_wrong_lot():
    hole = [[126.9982, 37.4352], [126.9988, 37.4352], [126.9988, 37.4358],
            [126.9982, 37.4358], [126.9982, 37.4352]]
    def point(f, dong="부림동", code=district):
        return pc.parcel_point(f, PNU, dong, code)
    pos = point(feature(hole))
    assert pos and api._pip(*reversed(pos), OUTER) and not api._pip(*reversed(pos), hole)
    assert not point(feature(), "중앙동")
    assert not point(feature(), code=lambda *_: "11110")
    for field, value in [("jibun", "41답"), ("addr", "과천시 부림동 41-1"), ("pnu", PNU[:-1] + "1")]:
        f = feature()
        f["properties"][field] = value
        assert not point(f)
    assert not point(feature(OUTER[:-1]))
    f = feature()
    f["geometry"]["coordinates"].append([OUTER])
    assert not point(f)
    assert not pc.parcel("41290", "41290-99", "11000", "0041", "0", "2", "산41", "부림동")
    assert not pc.parcel("41290", "41290-99", "11000", "0041", "1", "1", "41", "부림동")


def new_row(n=41):
    return {"단지명": "추가후보", "연식": 1987,
            "_site": site_key("41290", "41290-99", "11000", str(n), "0"),
            "_parcel": pc.parcel("41290", "41290-99", "11000", str(n), "0", "1", str(n), "부림동")}


def test_hourly_job_updates_new_trade_on_both_maps_without_disclosing_pnu(monkeypatch):
    from realty_signal.services import complex_prefetch
    item = ET.fromstring("""<item><aptNm>추가후보</aptNm><buildYear>1987</buildYear>
        <aptSeq>41290-99</aptSeq><sggCd>41290</sggCd><umdCd>11000</umdCd><umdNm>부림동</umdNm>
        <landCd>1</landCd><bonbun>0041</bonbun><bubun>0000</bubun><jibun>41</jibun>
        <dealAmount>54,000</dealAmount><excluUseAr>59</excluUseAr></item>""")
    monkeypatch.setattr(cx, "_items", lambda *a, **kw: [item])
    monkeypatch.setattr(pc, "seed", lambda: ({}, {}))
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes={"과천시": "4129000000"}, identity_verified=True))
    monkeypatch.setattr(api, "_code_of", lambda r: "4129000000")
    monkeypatch.setattr(api, "_signal_map", lambda: {"과천시": "WATCH"})
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-12-14")
    monkeypatch.setattr(api.md, "assessed_signal_labels", lambda _: {})
    monkeypatch.setattr(api.config, "vworld_key", lambda: "test")
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {})
    monkeypatch.setattr(db, "building_get", lambda _: {})
    [row] = redev.rebuild_candidates("41290", "test", background=True)
    assert row["_parcel"] == new_row()["_parcel"]
    db.kv_set("redev_cand:과천시", [row])
    calls = []

    def fetch(url, timeout):
        params = parse_qs(urlsplit(url).query)
        assert params["attrFilter"] == ["pnu:=:" + PNU] and timeout <= 5
        calls.append(1)
        if len(calls) == 1:
            raise OSError("fail once")
        return BytesIO(json.dumps({"response": {"status": "OK", "result": {
            "featureCollection": {"features": [feature()]}}}}).encode())

    monkeypatch.setattr(pc, "urlopen", fetch)
    assert not api._located_redev({"과천시": [row]})["과천시"][0]["map_point"]
    assert not calls
    assert api._refresh_redev_job()["locations"]["status"] == "retry"
    assert api._refresh_redev_job()["locations"]["added"] == 1
    assert api._refresh_redev_job()["locations"]["pending"] == 0
    [cand] = api.redev_candidates("과천시")["candidates"]
    [listing] = api._build_listings({"재건축"})
    assert cand["map_source"] == listing["ref"]["map_source"] == "parcel"
    assert cand["map_point"] == (listing["lat"], listing["lng"]) == (37.4355, 126.9985)
    for field in ["_site", "_parcel", PNU]:
        assert field not in json.dumps([cand, listing])
    assert len(calls) == 2
    changed = dict(row, _site=new_row(42)["_site"])
    assert not api._located_redev({"과천시": [changed]})["과천시"][0]["map_point"]
    assert not api._located_redev({"과천시": [dict(row, _site=None)]})["과천시"][0]["map_point"]


def test_new_parcel_from_reserve_and_cooldown_on_miss(monkeypatch):
    rows = [new_row(i) for i in range(41, 52)]
    monkeypatch.setattr(pc, "seed", lambda: ({}, {PNU: ["부림동", 37.4355, 126.9985]}))
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes={"과천시": "4129000000"}, identity_verified=True))
    assert api._located_redev({"과천시": rows})["과천시"][0]["map_source"] == "parcel"
    calls = []
    monkeypatch.setattr(pc, "fetch_point", lambda p, *_: calls.append(p))
    db.kv_set("redev_cand:과천시", rows)
    def run():
        return pc.refresh({"과천시": "41290"}, "test", "localhost", district)
    assert run()["checked"] == 8
    assert run()["checked"] == 2
    assert run()["checked"] == 0
    assert len(set(calls)) == 10 and PNU not in calls
    assert pc.refresh({"과천시": "41290"}, None, "", district)["status"] == "no_key"


def test_refresh_resolves_legacy_parent_into_verified_districts_only(monkeypatch):
    from realty_signal.services import complex_prefetch
    codes = {"부천시": "4119000000", "부천시 원미구": "4119200000", "부천시 오정구": "4119600000",
             "안산시": "4127000000", "안산시 상록구": "4127100000", "과천시": "4129000000",
             "성남시 수정구": "4113100000"}
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes=codes, identity_verified=True))
    monkeypatch.setattr(api, "_code_of", codes.get)
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {
        "41270": ({"name": "안산시"}, []), "41290": ({"name": "과천시"}, [])})
    db.kv_set("redev_cand:부천시", [])
    db.kv_set("redev_cand:부천시 원미구", [])
    calls = []

    def collect(region, *, background):
        assert background
        calls.append(region)
        return []

    monkeypatch.setattr(api, "_redev_candidates", collect)
    state = api._refresh_redev_job()
    assert state["ok"] and state["targets"] == 4 and state["pending"] == 0
    assert sorted(calls) == sorted(["안산시 상록구", "부천시 오정구", "과천시"])
    assert db.kv_get("redev_cand:부천시") == []
