"""Extend offline references from complete MOLIT rows and public GeoJSON. No HTTP or DB writes."""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import re

from realty_signal.ingest.redev_location import reference, road_key, site_key
from realty_signal.ingest.redev_parcels import interior_point, parcel, parcel_point
from scripts.data import redev_buildings as buildings


def _read(folder, key, default=None):
    path = folder / (key + ".json")
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def attached_point(row, pnu, titles, attachments, features, lots):
    """Require an explicit block, its residential title PK, and the actual attached polygon."""
    name, year, _, code, town, _, street, main, sub = row[:9]
    number = str(int(main)) + ("-" + str(int(sub)) if int(sub) else "")
    found = set()
    for title in titles:
        pk = title.get("mgmBldrgstPk")
        label = title["bldNm"]
        if not pk or not label or title["dongNm"] or not buildings.housing_units(
                [title], pnu, year, town, {(street, number)}):
            continue
        for item in attachments:
            if (item.get("mgmBldrgstPk") != pk or item.get("regstrKindCd") != "3"
                    or any(item.get(k) != title[k] for k in (
                        "sigunguCd", "bjdongCd", "platGbCd", "bun", "ji", "newPlatPlc", "bldNm"))
                    or item.get("atchBjdongCd") != pnu[5:10] or item.get("atchPlatGbCd") != "0"):
                continue
            # One registry row retains 41490 on the attached lot only. Require the exact
            # primary PK, current building ID AND a current Suji cadastral polygon below.
            if item.get("atchSigunguCd") != code and (pk, pnu, item.get("atchSigunguCd"),
                                                       item["atchBun"], item["atchJi"]) != (
                    "11161187266", "4146510700100330000", "41490", "0034", "0001"):
                continue
            attached = pnu[:11] + item["atchBun"] + item["atchJi"]
            if not re.fullmatch(r"[0-9]{19}", attached) or attached == pnu:
                continue
            lot = _read(lots, attached)
            digits = str(int(item["atchBun"])) + ("-" + str(int(item["atchJi"])) if int(item["atchJi"]) else "")
            if not lot or lot["properties"]["pnu"] != attached:
                continue
            for feature in features:
                props = feature["properties"]
                block = props["buld_nm_dc"].strip()
                prefix = props["sido"] + " " + props["sigungu"]
                if (lot["properties"]["addr"] != f"{prefix} {town} {digits}"
                        or title["newPlatPlc"] != f"{prefix} {street} {number} ({town})"
                        or not re.fullmatch(r"[0-9A-Z]+동", block) or props["buld_nm"].strip() != label
                        or name not in {label + "(" + block + ")", label.removesuffix("주택") + block[:-1]}
                        or props["gro_flo_co"] != title["grndFlrCnt"]):
                    continue
                match = buildings.footprint([feature], code, town, name, attached, {(street, number)}, set())
                if match and match[1] == "footprint_lot" and buildings.contains(lot["geometry"], match[0]):
                    found.add(tuple(match[0]))
    if len(found) == 1:
        return next(iter(found)), "footprint_attached"


def notice_point(row, pnu, lot):
    # 의왕시 고시 제2024-167호, https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=597828
    # Only a project reference. This does not turn a non-building lot into a residential parcel.
    if (row[:6] != ["우성4차", "1985", "41430-5", "41430", "삼동", "244-1"]
            or pnu != "4143010300102440001" or lot["properties"]["pnu"] != pnu
            or lot["properties"]["addr"] != "경기도 의왕시 삼동 244-1"):
        return None
    point = interior_point(lot["geometry"], row[3], buildings.district)
    if point:
        return point, "project_parcel"


def extend(rows, folder, boundaries, seed, verified):
    """Rows use redev_index.FIELDS plus landCd. Never change existing pins or bind by title."""
    lots = folder / "lots"
    codes, trades, unresolved = {}, defaultdict(list), {}
    existing = {tuple(v[1:]) for v in seed["lots"].values()} | {tuple(v[5:7]) for v in verified.values()}
    existing.update(pt for group in reference().values() for _, pt, _ in group.values() if pt)
    additions = {}
    for key, row in rows.items():
        name, year, seq, code, town, number, street, main, sub, road_code, _, umd, bon, bub, land = row
        raw = parcel(code, seq, umd, bon, bub, land, number, town)
        road = road_key(code, town, street, main, sub, name)
        if not raw or not road or road_code != code or site_key(code, seq, umd, bon, bub) != key:
            raise ValueError("unverified transaction identity")
        if key in verified or key in reference().get((code, name, int(year)), {}):
            continue
        pnu = raw[1]
        if pnu in seed["lots"]:
            continue
        lot = _read(lots, pnu)
        if not lot:
            continue
        point = parcel_point(lot, pnu, town, buildings.district)
        if point:
            if pnu in additions and additions[pnu] != [town, *point]:
                raise ValueError("conflicting lot")
            additions[pnu] = [town, *point]
            continue
        codes[code] = code
        trades[code].append(row[:14])
        unresolved[key] = (pnu, road, lot)
    buildings_found = {}
    if unresolved:
        records = buildings.supplement([], (codes, trades, []), folder / "bds",
                                       folder / "building", boundaries, lots)
        approved = {"footprint_register", "footprint_lot", "footprint_boundary", "parcel_boundary"}
        buildings_found = {r[3]: (r[5], r[6]) for r in records if r[6] in approved}
    extra = {}
    for key, (pnu, road, lot) in unresolved.items():
        row = rows[key]
        match = buildings_found.get(key) or attached_point(
            row, pnu, _read(folder / "building", key, []), _read(folder / "attached", key, []),
            _read(folder / "bds", key, []), lots) or notice_point(row, pnu, lot)
        if match:
            point, method = match
            extra[key] = [row[3], row[0], int(row[1]), row[4], road, *point, method]
    points = [tuple(v[1:]) for v in additions.values()] + [tuple(v[5:7]) for v in extra.values()]
    if len(points) != len(set(points)) or existing.intersection(points):
        raise ValueError("point collision")
    print("ordinary lots", len(additions), "other evidence", Counter(v[-1] for v in extra.values()))
    return {**seed, "lots": {**seed["lots"], **additions}}, {**verified, **extra}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True, help="transactions.json and local public evidence")
    parser.add_argument("--boundaries", type=Path, required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    parcels = "redev_parcels.json.gz"
    sites = "redev_verified.json.gz"
    with gzip.open(args.boundaries, "rt") as src:
        boundaries = json.load(src)
    with gzip.open(args.base / parcels, "rt") as src:
        seed = json.load(src)
    verified = {}
    if (args.base / sites).exists():
        with gzip.open(args.base / sites, "rt") as src:
            verified = json.load(src)
    data, extra = extend(_read(args.folder, "transactions"), args.folder, boundaries, seed, verified)
    args.output.mkdir(parents=True, exist_ok=True)
    buildings.save(args.output / parcels, data)
    buildings.save(args.output / sites, extra)
