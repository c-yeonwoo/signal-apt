"""Build a small parcel supplement. Inputs are local public transactions and per-PNU GeoJSON."""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path

from realty_signal.api import _sigungu_identity_at
from realty_signal.ingest.redev_location import reference, site_key
from realty_signal.ingest.redev_parcels import parcel, parcel_point


def build(snapshot, folder, extra):
    codes, tx, missing = snapshot
    if missing or set(codes) != set(tx) or not tx:
        raise ValueError("incomplete trade snapshot")
    sources = defaultdict(set)
    for pnu, town in extra.items():
        sources[pnu].add(town)
    bindings = defaultdict(set)
    for region, rows in tx.items():
        for row in rows:
            name, year, seq, code, town, lot = row[:6]
            if codes[region] != code:
                raise ValueError("district mismatch")
            umd, main, sub = row[11:14]
            address = parcel(code, seq, umd, main, sub, "1", lot, town)
            if not address:
                continue
            key = site_key(code, seq, umd, main, sub)
            current = reference().get((code, name, int(year)), {}).get(key)
            if current != (town, None, None):
                continue
            sources[address[1]].add(town)
            bindings[key].add(address[1])

    lots = {}
    pins = defaultdict(set)
    for pnu, towns in sorted(sources.items()):
        if len(towns) != 1 or len(pnu) != 19 or not pnu.isascii() or not pnu.isdigit():
            continue
        path = folder / f"{pnu}.json"
        if not path.exists():
            continue
        town, = towns
        point = parcel_point(json.loads(path.read_text()), pnu, town,
                             lambda lat, lng: (_sigungu_identity_at(lat, lng) or ("", "", ""))[2])
        if point:
            pins[point].add(pnu)
            lots[pnu] = [town, *point]
    lots = {k: v for k, v in lots.items() if len(pins[tuple(v[1:])]) == 1}
    sites = {k: next(iter(v)) for k, v in sorted(bindings.items()) if len(v) == 1 and v <= lots.keys()}
    print("sites", len(sites), "parcels", len(lots), "shared", Counter(Counter(sites.values()).values()))
    return {"sites": sites, "lots": lots}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trades", type=Path, required=True)
    parser.add_argument("--features", type=Path, required=True)
    parser.add_argument("--extra", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(json.loads(args.trades.read_text()), args.features,
                   json.loads(args.extra.read_text()) if args.extra else {})
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
    args.output.write_bytes(gzip.compress(raw, mtime=0))
