"""Real public reference snapshot and edge cases for the two redevelopment maps."""
from collections import Counter
import gzip
import json
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from realty_signal import api, db
from realty_signal.ingest import complex as cx, redev, redev_location as locations


@pytest.fixture
def builder():
    return run_path(str(Path(__file__).resolve().parents[1] / "scripts/data/redev_index.py"))


def test_public_snapshot_points_inside_boundaries_and_shared_points_are_explicit():
    with gzip.open(Path(__file__).parent / "fixtures/redev_districts.json.gz", "rt") as f:
        boundaries = json.load(f)
    detailed = run_path(str(Path(__file__).resolve().parents[1] / "scripts/data/redev_buildings.py"))["detailed_district"]
    seen = Counter()
    points = []
    for (code, name, year), group in locations.reference().items():
        for key, (dong, point, method) in group.items():
            assert key and dong and name and isinstance(year, int)
            if point:
                if method in {"footprint_boundary", "road_boundary", "parcel_boundary"}:
                    assert detailed(boundaries[code], code, point)
                else:
                    assert api._sigungu_identity_at(*point)[2] == code
                seen[point] += 1
                points.append((point, method))
    assert len(seen) > 2000
    assert all((n == "shared_address") == (seen[p] > 1) for p, n in points)


def test_real_duplicate_title_cannot_be_resolved_by_cache_order():
    row = {"단지명": "주공2", "연식": 1992}
    assert list(locations.locate([row], "11350")) == [(None, None, None)]
    sites = locations.reference()["11350", "주공2", 1992]
    rows = [dict(row, _site=key) for key in reversed(sites)]
    located = list(locations.locate(rows, "11350"))
    assert {r[0] for r in located} == {"월계동", "중계동"}
    assert len({r[1] for r in located}) == 2
    assert located == list(reversed(sites.values()))
    assert not any(r[1] for r in locations.locate(rows, "11110"))


def test_current_and_legacy_candidates_have_same_public_point_and_no_private_key(monkeypatch):
    row = {"단지명": "주공8", "연식": 1983}
    key = locations.site_key("41290", "41290-19", "11000", "0041", "0000")
    assert key == locations.site_key("41290", "41290-19", "11000", "41", "0")
    assert key != locations.site_key("41290", "41290-19", "11000", "41", "1")
    assert locations.site_key("41290", "", "11000", "41", "0") is None
    kb = SimpleNamespace(codes={"과천시": "4129000000"}, identity_verified=True)
    monkeypatch.setattr(api, "_kb", lambda: kb)
    monkeypatch.setattr(db, "geo_get_many", lambda _: pytest.fail("unexpected name lookup"))
    def resolve(rows):
        return api._located_redev({"과천시": rows})["과천시"]
    [legacy] = resolve([row])
    [mapped] = resolve([dict(row, _site=key)])
    assert legacy == mapped
    assert mapped["동"] == "부림동" and mapped["map_source"] == "building_pair"
    assert mapped["map_point"] == pytest.approx((37.4358, 126.99897), abs=.0001)
    assert "_site" not in mapped and "map_point" not in row
    for bad in [None, "", [], "123"]:
        assert not resolve([dict(row, _site=bad)])[0]["map_point"]
    assert not any(r["map_point"] for r in resolve([row, row]))
    kb.identity_verified = False
    assert not resolve([dict(row, _site=key)])[0]["map_point"]


def test_conflicting_trade_address_never_falls_back_to_title(monkeypatch):
    def trade(lot):
        return ET.fromstring(f"""<item><sggCd>41290</sggCd><umdCd>11000</umdCd>
            <aptNm>주공8</aptNm><aptSeq>41290-19</aptSeq><buildYear>1983</buildYear>
            <bonbun>{lot}</bonbun><bubun>0000</bubun><excluUseAr>59.8</excluUseAr>
            <dealAmount>50,000</dealAmount></item>""")
    rows = [trade(41)]
    monkeypatch.setattr(cx, "_items", lambda *args, **kwargs: rows)
    def collect():
        return redev._trade_complexes("41290", "test", months=1)
    assert list(locations.locate(collect(), "41290"))[0][1]
    rows.append(trade(42))
    assert collect()[0]["_site"] is None
    assert list(locations.locate(collect(), "41290")) == [(None, None, None)]


def test_exact_road_subnumber_district_and_conflicting_sources(builder):
    road, build = builder["road"], builder["build"]
    addr = road("경기도 과천시 별양로 180 (부림동)")
    assert addr != road("경기도 과천시 별양로 180-1 (부림동)")
    assert addr != road("경기도 과천시 별양로 180번길")
    parcel = ("4129011000", "41")
    groups = {("41290", "단지", 1990, "key", "부림동", parcel): {addr}}
    point = (37.4358, 126.99897)
    def pick(lifts, shops, code="41290"):
        return build(groups, {addr: lifts}, {parcel: shops}, {}, lambda *args: code)[0][5:]
    assert pick([(point, "중앙동")], []) == [None, None]
    assert pick([(point, "부림동")], [], "11110") == [None, None]
    assert pick([(point, "부림동")], [((37.45, 127.), addr, "")]) == [None, "conflict"]
    assert pick([], [(point, ("41", "과천시", "별양로", "181"), "다른단지")]) == [None, None]
    assert pick([(point, "부림동")], [(point, addr, "")]) == [list(point), "building_pair"]
    other = ("41290", "두번째", 1991, "key2", "부림동", parcel)
    groups[other] = {addr}
    assert all(r[6] == "shared_address" for r in build(
        groups, {addr: [(point, "부림동")]}, {}, {}, lambda *a: "41290"))
    groups[(*other[:-1], ("4129011000", "42"))] = groups.pop(other)
    assert all(not r[5] for r in build(groups, {addr: [(point, "부림동")]}, {}, {}, lambda *a: "41290"))
