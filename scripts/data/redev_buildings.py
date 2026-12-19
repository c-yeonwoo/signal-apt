"""Build offline road and verified footprint references, without any network calls."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path

from realty_signal.district_geometry import _sigungu_identity_at
from realty_signal.ingest.redev_location import site_key
from realty_signal.ingest.redev_parcels import parcel_point
from realty_signal.ingest.redev_roads import road_index
from realty_signal.ingest.redev_geometry import contains, detailed_district, district, footprint, housing_units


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
            roads = road_index(csv.reader(src), _sigungu_identity_at)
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
