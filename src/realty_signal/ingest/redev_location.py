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


def locate(rows, code):
    """Use the one-to-one legacy bridge only for snapshots that predate site keys."""
    index = reference()
    counts = Counter((r["단지명"], r.get("연식")) for r in rows)
    for row in rows:
        name, year = row["단지명"], row.get("연식")
        matches = index.get((code, name, year), {})
        key = row.get("_site")
        if "_site" not in row and len(matches) == counts[name, year] == 1:
            key = next(iter(matches))
        result = matches.get(key) if isinstance(key, str) else None
        yield result or (None, None, None)
