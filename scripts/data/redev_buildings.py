"""Build offline road and verified footprint references, without any network calls."""
import argparse
from collections import Counter, defaultdict
import csv
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re

from realty_signal.api import _pip, _sigungu_identity_at
from realty_signal.ingest.redev_location import road_key, site_key
from realty_signal.ingest.redev_parcels import interior_point, parcel_point

PROVINCE = {"서울특별시": "11", "인천광역시": "28", "경기도": "41"}


@lru_cache(maxsize=4096)
def district(lat, lng):
    return (_sigungu_identity_at(lat, lng) or ("", "", ""))[2]


def road_index(rows):
    """Keep one independently located apartment per full address, never an address average."""
    addresses = defaultdict(set)
    for label, address, x, y in rows:
        parts = address.split()
        if not parts or parts[0] not in PROVINCE or not x or not y or not label.endswith("아파트"):
            continue
        m = re.search(r' ([^ ]+(?:로|길)) (\d+)(?:-(\d+))?\s*\(\s*([가-힣0-9]+동)\s*[,)]', address)
        if not m:
            continue
        street, main, sub, town = m.groups()
        lat, lng = round(float(y), 6), round(float(x), 6)
        region, _, code = _sigungu_identity_at(lat, lng) or ("", "", "")
        if not code.startswith(PROVINCE[parts[0]]) or not address.startswith(parts[0] + " " + region + " "):
            continue
        key = road_key(code, town, street, main, sub or "0", label)
        if key:
            addresses[code, town, street, main, sub].add((key, lat, lng))
    return {key: [code, town, lat, lng] for (code, town, *_), entries in addresses.items()
            if len(entries) == 1 for key, lat, lng in entries}


def _title(name):
    return re.sub(r"\s+", "", name).removesuffix("아파트")


def housing_units(rows, pnu, year, town, streets):
    """Registry lot + approval year + full road address + residential block, never by phase guess."""
    units = set()
    for row in rows:
        lot = row["sigunguCd"] + row["bjdongCd"] + {"0": "1", "1": "2"}.get(row["platGbCd"], "?")
        if (lot + row["bun"] + row["ji"] != pnu or row["mainPurpsCdNm"] != "공동주택"
                or row["useAprDay"][:4] != str(year) or int(row["grndFlrCnt"] or 0) < 3):
            continue
        for street in streets:
            if not row["newPlatPlc"].endswith(f" {street[0]} {street[1]} ({town})"):
                continue
            label, block = row["bldNm"], row["dongNm"].removeprefix("제")
            units.add((street, label, block))
    return units


def detailed_district(feature, code, point):
    """Use the official district, including its holes, for a disputed boundary pin."""
    if feature.get("properties", {}).get("sig_cd") != code:
        return False
    return contains(feature["geometry"], point)


def contains(geo, point):
    polygons = geo["coordinates"]
    if geo["type"] == "Polygon":
        polygons = [polygons]
    elif geo["type"] != "MultiPolygon":
        return False
    lat, lng = point
    return any(_pip(lng, lat, outer) and not any(_pip(lng, lat, hole) for hole in holes)
               for outer, *holes in polygons)


def footprint(features, code, town, name, pnu, streets, unique, district_at=district, units=(), boundary=None):
    """Match LT_C_SPBD by building address AND either original PNU or unique name."""
    choices = defaultdict(set)
    blocks = defaultdict(dict)
    for feature in features:
        props = feature["properties"]
        street = props["rd_nm"], props["buld_no"]
        label, block = props["buld_nm"].strip(), props["buld_nm_dc"].strip()
        if (street not in streets or props["gu"] != town.split()[0] or not props["sigungu"]
                or PROVINCE.get(props["sido"]) != code[:2]
                or re.search("상가|관리|경비|노인|경로|판매|유치원|주차|부속|공급실|어린이집|기계실", label + block)):
            continue
        building = props["bd_mgt_sn"]
        if not re.fullmatch(r"[0-9]{25}", building):
            continue
        exact = building[:19] == pnu
        registered = bool(label or block) and (street, label, block.removeprefix("제")) in units
        if not (exact or registered) and (street not in unique or not _title(label) or _title(label) != _title(name)):
            continue
        floors = int(props["gro_flo_co"] or 0)
        # A zero in the public layer can mean 'unknown'. Require a residential block in that case.
        point = interior_point(feature["geometry"], code, lambda *_: code)
        if not point:
            continue
        disputed = district_at(*point) != code
        if disputed and not (boundary and detailed_district(boundary, code, point)):
            continue
        if floors < 3 and not registered and not (floors == 0 and exact and block.endswith("동")):
            # Some layers report 1 for an entire complex. Only allow a shared road
            # reference if two labelled blocks independently match the same base lot.
            if (street in unique and label.endswith("아파트") and _title(label) == _title(name)
                    and building[:15] == pnu[:15] and re.fullmatch(r"[가-힣0-9A-Z]+동", block)):
                blocks[street, building[:19]][block] = point
            continue
        source = "footprint_register" if registered else ("footprint_lot" if exact else "footprint_road")
        choices[source].add(point)
    for group in blocks.values():
        if len(set(group.values())) > 1:
            choices["footprint_road"].update(group.values())
    if not choices:
        return None
    source = next(method for method in ("footprint_register", "footprint_lot", "footprint_road") if choices[method])
    points = choices[source]
    # Medoid is an observed point inside a building, even for a large complex.

    def distance(a, b):
        return ((a[0] - b[0]) * 111200) ** 2 + ((a[1] - b[1]) * 88400) ** 2
    center = min(points, key=lambda p: (sum(distance(p, q) for q in sorted(points)), p))
    if any(distance(center, p) > 500 ** 2 for p in points):
        return None
    if district_at(*center) != code:
        source = "footprint_boundary" if source != "footprint_road" else "road_boundary"
    return list(center), source


def supplement(records, snapshot, folder, registry=None, boundaries=None, parcels=None):
    codes, transactions, missing = snapshot
    if missing or not codes or codes.keys() != transactions.keys():
        raise ValueError("incomplete snapshot")
    lookup = {(r[0], r[1], r[2], r[3]): r for r in records}
    owners, groups = defaultdict(set), defaultdict(set)
    for region, rows in transactions.items():
        for name, year, seq, code, town, lot, street, main, sub, road_code, _, umd, bon, bub in rows:
            key = site_key(code, seq, umd, bon, bub)
            if not key or not town or not street or codes[region] != code or road_code != code:
                continue
            if not (main.isdigit() and int(main) and sub.isdigit()):
                continue
            address = street, str(int(main)) + ("-" + str(int(sub)) if int(sub) else "")
            owners[code, town, address].add(key)
            number = str(int(bon)) + ("-" + str(int(bub)) if int(bub) else "")
            if lot not in {number, "산" + number}:
                continue
            pnu = code + umd + ("2" if lot.startswith("산") else "1") + bon.zfill(4) + bub.zfill(4)
            groups[code, name, int(year), key, town, pnu].add(address)
    additions = defaultdict(list)
    taken = {tuple(r[5]) for r in records if r[5]}
    for (code, name, year, key, town, pnu), streets in groups.items():
        row = lookup.get((code, name, year, key))
        path = folder / (key + ".json")
        if (row and row[4] != town) or not path.exists():
            continue
        # Recheck old single-site points only where a precise, matching parcel is available.
        parcel = None
        if row and row[5]:
            lot = parcels / (pnu + ".json") if parcels else None
            if not lot or not lot.exists() or row[6] == "shared_address":
                continue
            parcel = json.loads(lot.read_text())
            if parcel["properties"]["pnu"] != pnu or contains(parcel["geometry"], row[5]):
                continue
        unique = {s for s in streets if len(owners[code, town, s]) == 1}
        register = registry / (key + ".json") if registry else None
        units = (housing_units(json.loads(register.read_text()), pnu, year, town, streets)
                 if register and register.exists() else set())
        boundary = (boundaries or {}).get(code)
        match = footprint(json.loads(path.read_text()), code, town, name, pnu, streets, unique,
                          units=units, boundary=boundary)
        # A residential registry entry need not identify a specific block. In that
        # case use only the exact ordinary lot, never an adjacent building.
        if not match and not row and units and parcels and boundary:
            lot = parcels / (pnu + ".json")
            if lot.exists():
                def district_for_lot(lat, lng):
                    return code if detailed_district(boundary, code, (lat, lng)) else None
                point = parcel_point(json.loads(lot.read_text()), pnu, town, district_for_lot)
                if point and district(*point) != code:
                    match = list(point), "parcel_boundary"
        if parcel and (not match or match[1] != "footprint_lot" or not contains(parcel["geometry"], match[0])):
            continue
        if match and tuple(match[0]) not in taken:
            additions[tuple(match[0])].append((pnu, [code, name, year, key, town, *match]))
    for entries in additions.values():
        if len({pnu for pnu, _ in entries}) != 1:
            continue
        for _, row in entries:
            if len(entries) > 1:
                if any(item[6].endswith("_boundary") for _, item in entries):
                    continue
                row[6] = "shared_address"
            lookup[tuple(row[:4])] = row
    return sorted(lookup.values(), key=lambda r: tuple(r[:4]))


def save(path, obj):
    payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    path.write_bytes(gzip.compress(payload, mtime=0))


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--elevators", type=Path)
    args.add_argument("--trades", type=Path)
    args.add_argument("--footprints", type=Path)
    args.add_argument("--boundaries", type=Path)
    args.add_argument("--parcels", type=Path)
    args.add_argument("--registry", type=Path)
    args.add_argument("--base", type=Path)
    args.add_argument("--output", type=Path, required=True)
    opts = args.parse_args()
    if not opts.elevators and not (opts.base and opts.trades and opts.footprints):
        args.error("provide --elevators or --base, --trades and --footprints")
    if opts.elevators:
        with opts.elevators.open(encoding="utf-8-sig") as src:
            roads = road_index(csv.reader(src))
        print("verified addresses", len(roads))
        save(opts.output, roads)
    else:
        with gzip.open(opts.base, "rt") as src:
            base = json.load(src)["records"]
        boundaries = {}
        if opts.boundaries:
            with gzip.open(opts.boundaries, "rt") as f:
                boundaries = json.load(f)
        data = supplement(base, json.loads(opts.trades.read_text()), opts.footprints, opts.registry, boundaries, opts.parcels)
        print("buildings", Counter(r[6] for r in data))
        save(opts.output, {"records": data})
