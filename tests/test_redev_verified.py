"""Replay the 143 previously unlocated public transaction identities, without network calls."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from realty_signal import api, db
from realty_signal.ingest import redev_location as loc, redev_parcels as pc

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name):
    with gzip.open(FIXTURES / ("redev_" + name + ".json.gz"), "rt") as f:
        return json.load(f)


@pytest.fixture
def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(FIXTURES.parents[1]))
    from scripts.data import redev_verified
    return redev_verified


def candidate(row):
    name, year, seq, code, town, lot, street, main, sub, _, _, umd, bon, bub, land = row
    return dict(단지명=name, 연식=int(year), _site=loc.site_key(code, seq, umd, bon, bub),
                _parcel=pc.parcel(code, seq, umd, bon, bub, land, lot, town),
                _road=loc.road_key(code, town, street, main, sub, name))


def test_offline_replay_and_map_agreement(monkeypatch, builder):
    groups = defaultdict(list)
    for row in fixture("replay"):
        groups[row[3]].append(candidate(row))
    codes = {code: code + "00000" for code in groups}
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes=codes, identity_verified=True))
    monkeypatch.setattr(api, "_signal_map", lambda: dict.fromkeys(groups, "WATCH"))
    monkeypatch.setattr(api, "_display_signal_map", lambda: {})
    monkeypatch.setattr(api, "_code_of", codes.get)
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_timing_asof", lambda: "2026-12-14")
    monkeypatch.setattr(api.md, "assessed_signal_labels", lambda _: {})
    monkeypatch.setattr(pc, "fetch_point", lambda *args: pytest.fail("must not call VWorld"))
    monkeypatch.setattr(loc, "roads", lambda: {})
    for code, group in groups.items():
        db.kv_set("redev_cand:" + code, group)
    boundaries = fixture("districts")
    regional = []
    for code in groups:
        for row in api.redev_candidates(code)["candidates"]:
            method, point = row["map_source"], row["map_point"]
            assert point and not {"_site", "_road", "_parcel"}.intersection(row)
            if method.endswith("_boundary"):
                assert builder.buildings.detailed_district(boundaries[code], code, point)
            else:
                assert api._redev_district_at(*point) == code
            regional.append((code, row["단지명"], method, point))
    assert len({entry[3] for entry in regional}) == 143
    assert Counter(entry[2] for entry in regional) == {
        "parcel": 122, "footprint_register": 11, "footprint_lot": 1, "footprint_boundary": 4,
        "parcel_boundary": 2, "footprint_attached": 2, "project_parcel": 1}
    combined = api._build_listings({"재건축"})
    assert Counter(regional) == Counter((r["지역"], r["단지명"], r["ref"]["map_source"],
                                        (r["lat"], r["lng"])) for r in combined)
    assert pc.refresh(dict(zip(groups, groups)), "unused", "", api._redev_district_at)["pending"] == 0


def test_extra_evidence_cannot_be_used_by_title_or_after_an_address_change(monkeypatch):
    monkeypatch.setattr(loc, "roads", lambda: {})
    for row in fixture("replay"):
        item = candidate(row)
        if item["_site"] not in loc.verified_sites():
            continue
        assert next(loc.locate([item], row[3]))[1]
        for other in [dict(단지명=item["단지명"], 연식=item["연식"]), dict(item, _road="changed"),
                      dict(item, _site=None), dict(item, _parcel=None), dict(item, 연식=2000),
                      dict(item, _parcel=[item["_parcel"][0], "0" * 19, row[4]])]:
            assert next(loc.locate([other], row[3]))[1] is None


@pytest.mark.parametrize("name", ["현대A", "현대파인빌리지(204동)"])
def test_attached_requires_same_title_block_floor_and_polygon(builder, tmp_path, name):
    row = next(r for r in fixture("replay") if r[0] == name)
    titles, attachments, features, lot = fixture("attached")[name]
    path = tmp_path / (lot["properties"]["pnu"] + ".json")
    path.write_text(json.dumps(lot))
    pnu = candidate(row)["_parcel"][1]

    def match(title=titles[0], attachment=attachments[0], label=name):
        return builder.attached_point([label, *row[1:]], pnu, [title], [attachment], features, tmp_path)

    point, method = match()
    v = loc.verified_sites()[candidate(row)["_site"]]
    assert [*point, method] == v[5:] and method == "footprint_attached"
    assert not match(label="현대B" if name == "현대A" else "현대파인빌리지(205동)")
    assert not match(title=dict(titles[0], grndFlrCnt="8"))
    for field in ["mgmBldrgstPk", "atchBjdongCd", "atchSigunguCd", "atchJi", "newPlatPlc"]:
        assert not match(attachment=dict(attachments[0], **{field: "0000"}))
    path.write_text(json.dumps(dict(lot, geometry=features[0]["geometry"])))
    assert not match()


def test_project_reference_only_for_reviewed_notice_and_exact_ordinary_lot(builder):
    row = next(r for r in fixture("replay") if r[0] == "우성4차")
    pnu = candidate(row)["_parcel"][1]
    feature = {"properties": {"pnu": pnu, "addr": "경기도 의왕시 삼동 244-1", "jibun": "244-1답"},
               "geometry": {"type": "Polygon", "coordinates": [[[126.9558, 37.3206], [126.9560, 37.3206],
                    [126.9560, 37.3209], [126.9558, 37.3209], [126.9558, 37.3206]]]}}
    assert pc.parcel_point(feature, pnu, row[4], api._redev_district_at) is None
    assert builder.notice_point(row, pnu, feature)[1] == "project_parcel"
    assert not builder.notice_point(["우성", *row[1:]], pnu, feature)
    assert not builder.notice_point(row, pnu[:-1] + "2", feature)
    feature["properties"]["addr"] += "0"
    assert not builder.notice_point(row, pnu, feature)
