"""Exact road, building, boundary and scheduled recovery contracts."""
from http.client import RemoteDisconnected
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from urllib.error import HTTPError
import xml.etree.ElementTree as ET

import pytest

from realty_signal import api, db
from realty_signal.ingest import complex as cx, redev, redev_location as loc, redev_parcels as pc
from realty_signal.services import complex_prefetch

BUILD = run_path(str(Path(__file__).resolve().parents[1] / "scripts/data/redev_buildings.py"))


def test_new_trade_resolves_offline_after_migration_and_again_next_week(monkeypatch):
    # Actual public 1979 transaction address, absent from both older site and lot bundles.
    trade = ET.fromstring("""<item><aptNm>숭인상가</aptNm><buildYear>1979</buildYear>
        <aptSeq>11110-48</aptSeq><sggCd>11110</sggCd><umdCd>17500</umdCd><umdNm>숭인동</umdNm>
        <landCd>1</landCd><bonbun>0204</bonbun><bubun>0011</bubun><jibun>204-11</jibun>
        <roadNm>청계천로</roadNm><roadNmSggCd>11110</roadNmSggCd>
        <roadNmBonbun>00391</roadNmBonbun><roadNmBubun>00000</roadNmBubun>
        <dealAmount>54,000</dealAmount><excluUseAr>59</excluUseAr></item>""")
    calls = []
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes={"종로구": "1111000000"}, identity_verified=True))
    monkeypatch.setattr(api, "_code_of", lambda _: "1111000000")
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    monkeypatch.setattr(api.config, "public_data_key", lambda: "unused")
    monkeypatch.setattr(api.config, "vworld_key", lambda: "unused")
    monkeypatch.setattr(complex_prefetch, "_targets", lambda: {})
    monkeypatch.setattr(db, "building_get", lambda _: {})
    monkeypatch.setattr(cx, "_items", lambda *a, **kw: calls.append(a[3]) or [trade])
    monkeypatch.setattr(pc, "urlopen", lambda *a, **kw: pytest.fail("should use offline road data"))
    key = "redev_cand:종로구"
    db.kv_set(key, [{"단지명": "동명단지", "연식": 1980}] * 2)
    assert len(api._redev_candidates("종로구")) == 2 and not calls
    state = api._refresh_redev_job()
    assert state["completed"] == 1 and state["locations"]["indexed_sites"] == 1
    assert state["locations"]["pending"] == 0 and len(calls) == 6
    item, = api.redev_candidates("종로구")["candidates"]
    assert item["map_source"] == "building_road" and item["map_point"] == (37.572189, 127.020686)
    assert not {"_site", "_parcel", "_road"} & item.keys()
    assert api._refresh_redev_job()["completed"] == 0
    with db.conn() as conn:
        conn.execute("UPDATE kv SET ts=ts-? WHERE k=?", (8 * 86400, key))
    assert api._refresh_redev_job()["completed"] == 1 and len(calls) == 12
    row, = db.kv_get(key)
    assert not next(loc.locate([dict(row, _site="wrong")], "11110"))[1]
    assert not next(loc.locate([dict(row, _parcel=None)], "11110"))[1]
    assert not next(loc.locate([row], "11140"))[1]
    trade.find("roadNmBubun").text = "00001"
    assert not next(loc.locate(redev._trade_complexes("11110", "test"), "11110"))[1]


@pytest.mark.parametrize("error,reason", [
    (HTTPError("https://example.org/?key=secret", 502, "bad gateway", {}, None), "http_502"),
    (RemoteDisconnected("secret"), "connection"),
])
def test_upstream_outage_is_not_a_negative_parcel_and_recovers(monkeypatch, error, reason):
    pnu = "4129011000100410000"
    row = {"단지명": "새단지", "연식": 1987, "_site": loc.site_key("41290", "41290-999", "11000", "41", "0"),
           "_parcel": ["41290-999", pnu, "부림동"]}
    db.kv_set("redev_cand:과천시", [row])
    monkeypatch.setattr(pc, "seed", lambda: ({}, {}))
    calls = []

    def attempt(*args):
        calls.append(1)
        if len(calls) == 1:
            raise error
        return 37.4355, 126.9985

    monkeypatch.setattr(pc, "fetch_point", attempt)
    def run():
        return pc.refresh({"과천시": "41290"}, "secret", "example.org", lambda *_: "41290")

    failure = run()
    assert failure["reason"] == reason and "secret" not in str(failure)
    assert run()["status"] == "backoff" and len(calls) == 1
    assert db.kv_get(pc._CACHE + pnu) is None
    with db.conn() as conn:
        conn.execute("UPDATE kv SET ts=ts-21601 WHERE k='redev:vworld:outage'")
    assert run()["added"] == 1 and run()["pending"] == 0 and len(calls) == 2


def test_footprint_requires_exact_address_residential_building_and_district():
    pnu = "4129011000100410000"
    streets = {("중앙로", "15-1")}
    props = {"sido": "경기도", "sigungu": "과천시", "gu": "부림동", "rd_nm": "중앙로", "buld_no": "15-1",
             "buld_nm": "단지아파트", "buld_nm_dc": "101동", "gro_flo_co": "7", "bd_mgt_sn": pnu + "000001"}
    outer = [[126.998, 37.435], [126.999, 37.435], [126.999, 37.436], [126.998, 37.436], [126.998, 37.435]]
    geo = {"type": "Polygon", "coordinates": [outer]}
    boundary = {"properties": {"sig_cd": "41290"}, "geometry": geo}

    def match(code="41290", border=None, **changes):
        feature = {"properties": dict(props, **changes), "geometry": geo}
        return BUILD["footprint"]([feature], "41290", "부림동", "단지", pnu, streets, set(),
                                  lambda *_: code, boundary=border)

    assert match() == ([37.4355, 126.9985], "footprint_lot")
    assert not match(buld_no="15") and not match(gu="중앙동")
    assert not match(buld_nm_dc="관리동") and not match(bd_mgt_sn=pnu[:-1] + "2000001")
    assert not match("11110") and match("11110", boundary)[1] == "footprint_boundary"
    assert not match("11110", dict(boundary, properties={"sig_cd": "11110"}))
    hole = [[126.9982, 37.4352], [126.9988, 37.4352], [126.9988, 37.4358], [126.9982, 37.4358], [126.9982, 37.4352]]
    assert not match("11110", dict(boundary, geometry=dict(geo, coordinates=[outer, hole])))


def test_registry_rejects_another_lot_approval_year_and_non_residential():
    pnu = "4136026223106320001"
    row = dict(sigunguCd="41360", bjdongCd="26223", platGbCd="0", bun="0632", ji="0001",
               mainPurpsCdNm="공동주택", useAprDay="19900726", grndFlrCnt="5",
               newPlatPlc="경기도 남양주시 진건오남로 631 (오남읍 오남리)", bldNm="진주아파트", dongNm="제501동")
    street = "진건오남로", "631"
    def units(**changes):
        return BUILD["housing_units"]([dict(row, **changes)], pnu, 1990, "오남읍 오남리", {street})
    assert units() == {(street, "진주아파트", "501동")}
    assert not units(ji="0002") and not units(platGbCd="1") and not units(useAprDay="19890726")
    assert not units(mainPurpsCdNm="근린생활시설") and not units(newPlatPlc="진건오남로 631-1 (오남읍 오남리)")


def test_next_cohort_is_not_published_early_and_does_not_change_location_on_refresh(monkeypatch):
    from datetime import date

    # Official lot and road address agree, but the road layer carries another building-management lot.
    trade = ET.fromstring("""<item><aptNm>타워</aptNm><buildYear>1999</buildYear>
        <aptSeq>11380-34</aptSeq><sggCd>11380</sggCd><umdCd>10500</umdCd><umdNm>구산동</umdNm>
        <landCd>1</landCd><bonbun>0308</bonbun><bubun>0005</bubun><jibun>308-5</jibun>
        <roadNm>서오릉로27길</roadNm><roadNmSggCd>11380</roadNmSggCd>
        <roadNmBonbun>00026</roadNmBonbun><roadNmBubun>00006</roadNmBubun>
        <dealAmount>33,000</dealAmount><excluUseAr>59</excluUseAr></item>""")
    monkeypatch.setattr(db, "building_get", lambda _: {})
    monkeypatch.setattr(cx, "_items", lambda *a, **kw: [trade])
    monkeypatch.setattr(redev, "today_kst", lambda: date(2026, 12, 31))
    assert redev.rebuild_candidates("11380", "test") == []
    monkeypatch.setattr(redev, "today_kst", lambda: date(2027, 1, 1))
    row, = redev.rebuild_candidates("11380", "test")
    assert next(loc.locate([row], "11380")) == ("구산동", (37.616972, 126.903523), "parcel_boundary")
    assert not next(loc.locate([dict(row, _site=None)], "11380"))[1]
    assert not next(loc.locate([dict(row, 연식=1998)], "11380"))[1]
    assert not next(loc.locate([dict(row, _site=loc.site_key("11380", "11380-34", "10500", "308", "133"))],
                               "11380"))[1]
