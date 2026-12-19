"""Build offline map points using MOLIT transactions and open building coordinates.

See docs/REDEV-MAP-2026-12-19.md. Only a compact non-reversible join key, complex
label, locality, reference point and evidence category are packaged. No shop data.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from functools import lru_cache
import gzip
import io
import json
import math
from pathlib import Path
import re
import sqlite3
from statistics import median
import time
import zipfile

from realty_signal.ingest.redev_location import site_key

PROVINCE = {"서울특별시": "11", "인천광역시": "28", "경기도": "41"}
FIELDS = ("aptNm buildYear aptSeq sggCd umdNm jibun roadNm roadNmBonbun roadNmBubun "
          "roadNmSggCd roadNmbCd umdCd bonbun bubun").split()


def read_snapshot(path):
    """Read six complete cached months per candidate district. No fetch or DB writes."""
    from realty_signal import store
    from realty_signal.ingest import redev, transaction_source as ts
    from realty_signal.services.tier_rotation import districts
    from realty_signal.time_kst import today_kst, transaction_months

    verified = districts(store.load())
    transactions = {}
    months = transaction_months(6)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        names = {k.split(":", 1)[1] for k, in db.execute(
            "SELECT k FROM kv WHERE k GLOB 'redev_cand:*' AND ts>?", (time.time() - 30 * 86400,))}
        codes = {name: code for name, code in verified.items() if name in names}
        if names != set(codes):
            raise ValueError("unverified candidate district")
        for region, code in codes.items():
            unique = set()
            for ym in months:
                identity = ts.month_identity(redev._RTMS, code, ym)
                row = db.execute("SELECT v FROM kv WHERE k IN (?,?) ORDER BY ts DESC LIMIT 1",
                                 ("molit:z1:" + identity, "molit:raw:" + identity)).fetchone()
                if not row:
                    raise ValueError(f"missing month {code} {ym}")
                data = ts._read_month(json.loads(row[0]), identity, ym, connection=db)
                for item in data["items"]:
                    if not ts.cancelled(item) and int(item.findtext("buildYear") or 4000) <= today_kst().year - 28:
                        unique.add(tuple((item.findtext(field) or "").strip() for field in FIELDS))
            transactions[region] = sorted(unique)
    return codes, transactions, []


def number(main, sub):
    if not main.isdigit() or not int(main) or (sub and not sub.isdigit()):
        return ""
    return str(int(main)) + ("-" + str(int(sub)) if sub and int(sub) else "")


def road(address):
    parts = address.split()
    if len(parts) < 4 or parts[0] not in PROVINCE:
        return None
    for i in range(2, min(5, len(parts) - 1)):
        if parts[i].endswith(("로", "길")):
            match = re.fullmatch(r"(\d+(?:-\d+)?)(?:,|\(.*)?", parts[i+1])
            if match:
                return PROVINCE[parts[0]], parts[1], parts[i], match[1]
    return None


def title(name):
    # Keep phase numbers and block suffixes. A parcel can have several street entrances.
    return re.sub(r"[\s()·]", "", name).removesuffix("아파트")


def elevators(path, roads):
    result = defaultdict(set)
    with path.open(encoding="utf-8-sig") as f:
        for _, address, x, y in csv.reader(f):
            key = road(address)
            if key not in roads or not x or not y:
                continue
            locality = re.search(r"\(\s*([가-힣0-9]+(?:동|가|리))\s*[,)]", address)
            result[key].add(((float(y), float(x)), locality[1] if locality else None))
    return result


def shops(path, parcels):
    result = defaultdict(set)
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not any("_" + s + "_" in name for s in ("서울", "경기", "인천")):
                continue
            with io.TextIOWrapper(z.open(name), encoding="utf-8-sig") as f:
                rows = csv.reader(f)
                next(rows)
                for row in rows:
                    if row[20] != "1":  # do not alias mountain lots
                        continue
                    key = row[17], number(row[22], row[23])
                    if key in parcels and row[38] and row[37]:
                        result[key].add(((float(row[38]), float(row[37])), road(row[31]), title(row[30])))
    return result


def distance(a, b):
    return math.hypot((a[0] - b[0]) * 111200, (a[1] - b[1]) * 88400)


def representative(points):
    center = tuple(map(median, zip(*points)))
    return min(points, key=lambda p: (distance(p, center), p))


def choose(lifts, lots):
    """Use an observed building, never an interpolated or administrative center."""
    if not lifts and not lots:
        return None, None
    if lifts and lots:
        pairs = {p for p in lifts if any(distance(p, q) <= 150 for q in lots)}
        if not pairs:
            return None, "conflict"
        points, source = pairs, "building_pair"
    else:
        points, source = (lifts, "building_road") if lifts else (lots, "building_lot")
    point = representative(points)
    if any(distance(p, point) > 300 for p in points):
        return None, "conflict"
    return [round(v, 5) for v in point], source


def group_trades(codes, transactions):
    groups = defaultdict(set)
    for region, rows in transactions.items():
        code = codes[region]
        city = region.split("시 ")[0] + "시" if "시 " in region else region
        for name, year, seq, district, dong, lot, street, main, sub, road_code, _, umd, bon, bub in rows:
            if district != code:
                raise ValueError("inconsistent MOLIT district")
            key = site_key(code, seq, umd, bon, bub)
            addr = (code[:2], city, street, number(main, sub)) if street and road_code == code else None
            groups[code, name, int(year), key, dong, (code + umd, lot)].add(addr)
    return groups


def build(groups, lifts, current, previous, district_at):
    records = []
    owners = defaultdict(set)
    lots = defaultdict(set)
    for (*_, key, dong, parcel), streets in groups.items():
        lots[parcel].add(key)
        for addr in streets:
            if addr:
                owners[addr].add(parcel)
    shared = defaultdict(list)
    for (code, name, year, key, dong, parcel), streets in groups.items():
        def inside(pt):
            return (36 < pt[0] < 39 and 124 < pt[1] < 129 and district_at(*pt) == code)

        buildings = {pt for addr in streets if addr and dong and len(owners[addr]) == 1
                     for pt, locality in lifts.get(addr, ())
                     if (not locality or locality == dong.split()[-1]) and inside(pt)}
        # A point on a shared street number must also match the legal parcel.
        parcels = set()
        for source in (current, previous):
            parcels = {pt for pt, addr, _ in source.get(parcel, ())
                       if addr and (addr in streets or (streets == {None} and len(lots[parcel]) == 1))
                       and inside(pt)}
            if parcels:
                break
        if not parcels and not buildings and len(lots[parcel]) == 1 and title(name):
            for source in (current, previous):
                parcels = {pt for pt, addr, label in source.get(parcel, ())
                           if addr and title(name) == label and not owners.get(addr) and inside(pt)}
                if parcels:
                    break
        point, method = choose(buildings, parcels) if key and dong else (None, None)
        if point and not inside(point):
            point, method = None, "conflict"
        row = [code, name, year, key, dong, point, method]
        records.append(row)
        if point:
            shared[tuple(point)].append((parcel, row))
    for entries in shared.values():
        if len(entries) > 1:
            common = len({parcel for parcel, _ in entries}) == 1
            for _, row in entries:
                if common:
                    row[6] = "shared_address"
                else:
                    row[5:] = [None, "conflict"]
    return sorted(records, key=lambda r: tuple(r[:3]) + (r[3] or "",))


def main():
    from realty_signal.api import _sigungu_identity_at

    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path)
    source.add_argument("--trades", type=Path)
    for arg in ("elevators", "shops", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    codes, transactions, missing = read_snapshot(args.db) if args.db else json.loads(args.trades.read_text())
    if missing or not transactions or set(codes) != set(transactions):
        raise ValueError("incomplete transaction snapshot")
    groups = group_trades(codes, transactions)
    roads = {addr for values in groups.values() for addr in values if addr}
    parcels = {k[-1] for k in groups}
    records = build(groups, elevators(args.elevators, roads), shops(args.shops, parcels),
                    shops(args.previous, parcels) if args.previous else {},
                    lru_cache(None)(lambda lat, lng: (_sigungu_identity_at(lat, lng) or ("", "", ""))[2]))
    print(len(records), Counter(r[6] for r in records))
    data = json.dumps({"records": records}, ensure_ascii=False, separators=(",", ":")).encode()
    args.output.write_bytes(gzip.compress(data, mtime=0))


if __name__ == "__main__":
    main()
