"""Offline building reference points for redevelopment candidates. No online lookup."""
from collections import Counter, defaultdict
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re


def site_key(code, seq, town, main, sub):
    """The district is current. aptSeq may retain a pre-reorganization prefix."""
    fields = (code, seq, town, main, sub)
    if not all(isinstance(v, str) for v in fields):
        return None
    code, seq, town, main, sub = (v.strip() for v in fields)
    if not (re.fullmatch(r"[0-9]{5}", code) and re.fullmatch(r"[0-9]{5}-[0-9]+", seq)
            and re.fullmatch(r"[0-9]{5}", town) and re.fullmatch(r"[0-9]{1,4}", main)
            and int(main) and re.fullmatch(r"[0-9]{1,4}", sub)):
        return None
    return sha256(f"{code}|{seq}|{town}|{int(main)}|{int(sub)}".encode()).hexdigest()[:32]


def road_key(code, dong, street, main, sub, title):
    """Bind a new transaction to an exact public building address, including its name."""
    if not all(isinstance(s, str) and s.strip() for s in (code, dong, street, main, sub, title)):
        return None
    if not (re.fullmatch(r"[0-9]{5}", code) and re.fullmatch(r"[0-9]{1,5}", main) and int(main)
            and re.fullmatch(r"[0-9]{1,5}", sub)):
        return None
    name = re.sub(r"\s+", "", title).removesuffix("아파트")
    if not name or "|" in name + dong + street:
        return None
    return sha256(f"{code}|{dong}|{street}|{int(main)}|{int(sub)}|{name}".encode()).hexdigest()[:32]


@lru_cache(maxsize=1)
def roads():
    try:
        with gzip.open(Path(__file__).with_name("redev_roads.json.gz"), "rt", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, EOFError, ValueError):
        return {}


def needs_identity(rows):
    """Old name-only rows with duplicate labels must be rebuilt, never zipped by order."""
    if not isinstance(rows, list):
        return False
    labels = [(row.get("단지명"), row.get("연식")) for row in rows
              if isinstance(row, dict) and "_site" not in row and isinstance(row.get("단지명"), str)
              and isinstance(row.get("연식"), int)]
    return len(set(labels)) != len(labels)


@lru_cache(maxsize=1)
def reference():
    groups = defaultdict(dict)
    try:
        with gzip.open(Path(__file__).with_name("redev_index.json.gz"), "rt", encoding="utf-8") as f:
            rows = json.load(f)["records"]
        for code, name, year, key, dong, point, method in rows:
            sites = groups[code, name, year]
            if not key or key in sites:
                sites[key] = (None, None, "conflict")
                continue
            sites[key] = (dong, tuple(point) if point else None, method)
    except (OSError, EOFError, KeyError, ValueError, TypeError):
        return {}
    return dict(groups)


@lru_cache(maxsize=1)
def verified_sites():
    """Additional offline evidence requires a current site ID and full road key."""
    try:
        with gzip.open(Path(__file__).with_name("redev_verified.json.gz"), "rt", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, EOFError, ValueError):
        return {}


def locate(rows, code):
    """Use the one-to-one legacy bridge only for snapshots that predate site keys."""
    from realty_signal.ingest.redev_roads import current
    road_index = None
    index = reference()
    counts = Counter((r["단지명"], r.get("연식")) for r in rows)
    for row in rows:
        name, year = row["단지명"], row.get("연식")
        matches = index.get((code, name, year), {})
        key = row.get("_site")
        if "_site" not in row and len(matches) == counts[name, year] == 1:
            key = next(iter(matches))
        result = matches.get(key) if isinstance(key, str) else None
        if not result and isinstance(key, str) and key and code:
            # Never overrule a conflict, a published building point or a legacy row.
            road = row.get("_road")
            raw = row.get("_parcel")
            if isinstance(road, str) and isinstance(raw, list) and len(raw) == 3:
                seq, pnu, dong = raw
                if not (isinstance(pnu, str) and re.fullmatch(r"[0-9]{10}1[0-9]{8}", pnu)
                        and pnu.startswith(code) and site_key(code, seq, pnu[5:10], pnu[11:15], pnu[15:]) == key):
                    yield None, None, None
                    continue
                verified = verified_sites().get(key)
                if (isinstance(verified, list) and len(verified) == 8
                        and verified[:5] == [code, name, year, dong, road]
                        and all(type(v) in (float, int) for v in verified[5:7])
                        and 36 < verified[5] < 39 and 124 < verified[6] < 129):
                    yield dong, tuple(verified[5:7]), verified[7]
                    continue
                if road_index is None:
                    snapshot = current()
                    road_index = snapshot["roads"] if snapshot else roads()
                point = road_index.get(road)
                if (isinstance(point, list) and len(point) == 4 and point[:2] == [code, dong]
                        and all(type(v) in (float, int) for v in point[2:])
                        and 36 < point[2] < 39 and 124 < point[3] < 129):
                    yield point[1], tuple(point[2:]), "building_road"
                    continue
        yield result or (None, None, None)
