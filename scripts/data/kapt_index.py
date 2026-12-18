"""Build an address-free parcel index from the public K-apt basic information workbook."""
import argparse
from collections import defaultdict
from datetime import datetime
import gzip
import json
from pathlib import Path
import re

from openpyxl import load_workbook

from realty_signal import store
from realty_signal.ingest.complex import _canon
from realty_signal.services.complex_identity import parcel_key, road_key
from realty_signal.services.tier_rotation import districts

PROVINCES = {"서울특별시": "11", "경기도": "41", "인천광역시": "28"}


def build(rows, codes, *, roads=None):
    regions = {(code[:2], name.replace("시 ", "")): code for name, code in codes.items()}
    official = {code: name for name, code in codes.items()}
    owners, street_owners = defaultdict(set), defaultdict(set)
    homes = {}
    for row in rows:
        province, region, town, dong, kid, name, kind, address = row[:8]
        code = regions.get((PROVINCES.get(province), region))
        if not code or not dong or not address or kind not in ("아파트", "주상복합"):
            continue
        locality = " ".join(filter(None, (town, dong)))
        prefix = f"{province} {region} {locality} "
        street_prefix = " ".join(filter(None, (province, official[code], town))) + " "
        street = (row[9] or "").strip()
        road = None
        if street.startswith(street_prefix):
            label, _, number = street[len(street_prefix):].rpartition(" ")
            road = road_key(code, locality, label, number)
        tokens = []
        for part in address.split(","):
            part = part.strip()
            if not part.startswith(prefix):
                break
            lot = part[len(prefix):].split(" ", 1)[0]
            match = re.fullmatch(r"(\d+)(?:-(\d*))?", lot)
            if not match:
                break
            number, sub = int(match[1]), int(match[2] or 0)
            token = parcel_key(code, locality, str(number) + (f"-{sub}" if sub else ""))
            if not token:
                break
            tokens.append(token)
        if road:
            # Ambiguous, incomplete and multi-site K-apt records cannot identify an old lot.
            street_owners[road].add((kid, tokens[0] if len(tokens) == 1 and "," not in address else None))
        for token in tokens:
            owners[token].add(kid)
        if not tokens or len(tokens) != len(address.split(",")) or not re.fullmatch(r"A[0-9]+", kid or ""):
            continue
        try:
            approved = datetime.strptime(row[11], "%Y%m%d").strftime("%Y%m%d")
            count = float(row[14])
            if not count.is_integer() or count < 1 or not _canon(name):
                continue
        except (TypeError, ValueError):
            continue
        homes[kid] = (kid, _canon(name), approved, int(count)) if kid not in homes else None
    parcels = {t: homes[k] for t, ids in owners.items() if len(ids) == 1
               for k in ids if homes.get(k)}
    if roads is not None:
        for road, entries in street_owners.items():
            if len(entries) == 1:
                kid, token = next(iter(entries))
                if token in parcels and parcels[token][0] == kid:
                    roads[road] = token
    return parcels


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    args = parser.parse_args()
    stamp = datetime.strptime(args.workbook.name, "%Y%m%d_단지_기본정보.xlsx").date()
    wb = load_workbook(args.workbook, read_only=True, data_only=True)
    sheet = wb.active
    sheet.reset_dimensions()  # the published workbook advertises only cell A1
    rows = sheet.iter_rows(max_col=15, values_only=True)
    next(rows)
    if next(rows) != ("시도", "시군구", "읍면", "동리", "단지코드", "단지명", "단지분류", "법정동주소",
                      "우편번호", "도로명주소", "분양형태", "사용승인일", "가입일", "동수", "세대수"):
        raise ValueError("K-apt columns changed")
    roads = {}
    index = build(rows, districts(store.load()), roads=roads)
    wb.close()
    if len(index) < 7000:
        raise ValueError("incomplete capital region index")
    out = Path(__file__).resolve().parents[2] / "src/realty_signal/ingest/kapt_index.json.gz"
    payload = json.dumps({"asof": stamp.isoformat(), "parcels": index, "roads": roads},
                         sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    out.write_bytes(gzip.compress(payload, mtime=0))
    print(stamp, len(index), "parcels", len(set(v[0] for v in index.values())), "complexes")
