"""MOLIT continuous cadastral map. Only an exact, ordinary building parcel may supply a pin."""
from functools import lru_cache
from http.client import HTTPException
import gzip
import json
import math
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from realty_signal import db, jsonx
from realty_signal.ingest import redev_addresses
from realty_signal.ingest.redev_location import locate, reference, site_key

_CACHE = "redev:parcel:v1:"
_DAY = 86400


def parcel(code, seq, town, main, sub, land, lot, dong):
    """Keep the unmasked lot text as a cross-check, never map 산 or a truncated sub-number."""
    if not site_key(code, seq, town, main, sub) or land != "1" or not dong:
        return None
    number = str(int(main)) + (f"-{int(sub)}" if int(sub) else "")
    if number != lot:
        return None
    return [seq, f"{code}{town.strip()}1{int(main):04d}{int(sub):04d}", dong]


def _number(pnu):
    return str(int(pnu[11:15])) + (f"-{int(pnu[15:])}" if int(pnu[15:]) else "")


def parcel_point(feature, pnu, dong, district_at):
    """An interior point on a wide cross-section, including for concave lots or courtyards."""
    try:
        props, geometry = feature["properties"], feature["geometry"]
        if (not re.fullmatch(r"[0-9]{10}1[0-9]{8}", pnu) or props["pnu"] != pnu or not dong
                or props["jibun"].strip() not in (_number(pnu) + "대", _number(pnu) + " 대")
                or not props["addr"].endswith(" " + dong + " " + _number(pnu))):
            return None
        return interior_point(geometry, pnu[:5], district_at)
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def interior_point(geometry, district, district_at):
    """An observed footprint must contain the rounded pin and agree with the district."""
    try:
        rings = geometry["coordinates"]
        if geometry["type"] == "MultiPolygon":
            rings, = rings
        elif geometry["type"] != "Polygon":
            return None
        if not rings or any(len(r) < 4 or r[0] != r[-1] for r in rings):
            return None
        if any(not (124 < x < 129 and 36 < y < 39) for r in rings for x, y in r):
            return None
        xs, ys = zip(*rings[0])
        height = max(ys) - min(ys)
        if not height or max(xs) - min(xs) > .012 or height > .01:
            return None
        spans = []
        for fraction in (.5, .375, .625, .25, .75):
            y = round(min(ys) + height * fraction, 6)
            cuts = sorted(x1 + (x2 - x1) * (y - y1) / (y2 - y1)
                          for ring in rings for (x1, y1), (x2, y2) in zip(ring, ring[1:])
                          if (y1 > y) != (y2 > y))
            if len(cuts) % 2:
                return None
            for left, right in zip(cuts[::2], cuts[1::2]):
                if right - left > .00002:
                    spans.append(((right - left) * (1 - abs(.5 - fraction)), y, round((left + right) / 2, 6)))
        if spans:
            _, lat, lng = max(spans)
            if district_at(lat, lng) == district:
                return (lat, lng)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    return None


def fetch_point(pnu, dong, key, domain, district_at):
    params = dict(service="data", request="GetFeature", version="2.0", data="LP_PA_CBND_BUBUN",
                  attrFilter="pnu:=:" + pnu, crs="EPSG:4326", format="json", size=3, key=key, domain=domain)
    # Never include the request URL (contains the key) in diagnostics.
    with urlopen("https://api.vworld.kr/req/data?" + urlencode(params), timeout=5) as res:
        raw = res.read(500_001)
        if len(raw) > 500_000:
            raise ValueError("oversized parcel response")
        data = jsonx.loads(raw)["response"]
    if data["status"] == "NOT_FOUND":
        return None
    if data["status"] != "OK":
        raise ValueError("cadastral service unavailable")
    features = data["result"]["featureCollection"]["features"]
    if len(features) != 1:
        return None
    return parcel_point(features[0], pnu, dong, district_at)


@lru_cache(maxsize=1)
def seed():
    try:
        with gzip.open(Path(__file__).with_name("redev_parcels.json.gz"), "rt", encoding="utf-8") as f:
            data = json.load(f)
        return data["sites"], data["lots"]
    except (OSError, EOFError, KeyError, ValueError, TypeError):
        return {}, {}


def identity(row, code, dong):
    """Rebind to the transaction key. Never rescue a conflict with a similarly named site."""
    if not code or not isinstance(row.get("연식"), int):
        return None
    raw = row.get("_parcel")
    if "_site" not in row:
        sites, _ = seed()
        # The caller has already checked label/year uniqueness in both snapshots.
        if not dong:
            return None
        matches = reference().get((code, row["단지명"], row["연식"]), {})
        if len(matches) == 1:
            pnu = sites.get(next(iter(matches)))
            if pnu and pnu.startswith(code):
                return pnu, dong
    elif isinstance(raw, (tuple, list)) and len(raw) == 3:
        seq, pnu, town = raw
        if (isinstance(pnu, str) and re.fullmatch(r"[0-9]{10}1[0-9]{8}", pnu)
                and pnu.startswith(code) and isinstance(town, str) and town and (not dong or dong == town)
                and row.get("_site") and site_key(code, seq, pnu[5:10], pnu[11:15], pnu[15:]) == row["_site"]):
            return pnu, town
    return None


def lookup(requests):
    if not requests:
        return {}
    _, lots = seed()
    missing = [_CACHE + pnu for pnu, _ in requests if pnu not in lots]
    cached = db.kv_get_many(missing, max_age=90 * _DAY) if missing else {}
    out = {}
    for pnu, dong in requests:
        record = lots.get(pnu) or cached.get(_CACHE + pnu)
        if (isinstance(record, list) and len(record) == 3 and record[0] == dong
                and all(type(v) in (float, int) and math.isfinite(v) for v in record[1:])
                and 36 < record[1] < 39 and 124 < record[2] < 129):
            out[pnu, dong] = tuple(record[1:])
    return out


def unlocated(codes):
    from realty_signal.ingest import redev_sync
    snapshots = db.kv_get_many(["redev_cand:" + region for region in codes], max_age=30 * _DAY)
    candidates = set()
    local = 0
    for region, code in codes.items():
        rows = snapshots.get("redev_cand:" + region)
        if not isinstance(rows, list):
            continue
        rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("단지명"), str)
                and isinstance(r.get("연식"), int) and r.get("_site")]
        for row, (dong, point, method) in zip(rows, locate(rows, code)):
            if point:
                local += 1
            elif not method:
                item = identity(row, code, dong)
                if item:
                    candidates.add((item, redev_addresses.identity(item, row.get("_road")), redev_sync.task(row, item)))
    return candidates, local


def refresh(codes, key, domain, district_at, *, public_key=None):
    """Hourly job only. Seeded locations work even without network access."""
    from contextlib import closing
    from realty_signal.ingest import redev_sync
    with closing(db.conn()) as conn, conn:
        conn.execute("DELETE FROM kv WHERE k GLOB ? AND ts<?",
                     (redev_sync.PREFIX + "*", int(time.time()) - 90 * _DAY))
    sources, local = unlocated(codes)
    collected = redev_sync.lookup({job for _, _, job in sources if job}, district_at)
    candidates = {(item, addr) for item, addr, job in sources if job not in collected}
    resolved = lookup({item for item, _ in candidates})
    resolved = {item: point for item, point in resolved.items() if district_at(*point) == item[0][:5]}
    candidates = {(item, addr) for item, addr in candidates if item not in resolved}
    addresses = {addr for _, addr in candidates if addr}
    try:
        status, verified = redev_addresses.refresh(addresses, public_key, district_at)
    except Exception as exc:
        # Address enrichment must not block the independent cadastral fallback.
        status, verified = {"status": "retry", "reason": type(exc).__name__}, {}
    pending = {item for item, addr in candidates if addr not in verified}
    recent = db.kv_get_many([_CACHE + p for p, _ in pending], max_age=7 * _DAY)
    todo = sorted((p, d) for p, d in pending if _CACHE + p not in recent)
    state = {"status": "ok", "pending": len(pending), "checked": 0, "added": 0,
             "indexed_sites": local, "known_parcels": len(resolved), "addresses": status,
             "geometry": {"known": len(collected), "last_check": db.kv_ts(redev_sync.HEALTH)}}
    if not key:
        state["status"] = "no_key"
        return state
    if not todo:
        return state
    # A gateway outage affects all parcels. Avoid one failed request per address / hour.
    outage = "redev:vworld:outage"
    previous = db.kv_get(outage, max_age=6 * 3600)
    if previous:
        return dict(state, status="backoff", reason=previous)
    # Rotate the starting address so one unavailable parcel cannot starve later ones.
    offset = int(time.time() // 3600) % len(todo)
    deadline = time.monotonic() + 15
    for pnu, dong in (todo[offset:] + todo[:offset])[:8]:
        if time.monotonic() >= deadline:
            break
        try:
            point = fetch_point(pnu, dong, key, domain, district_at)
        except (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError) as exc:
            if isinstance(exc, HTTPError):
                reason = f"http_{exc.code}"
            elif isinstance(exc, (HTTPException, OSError)):
                reason = "connection"
            else:
                reason = "response"
            state.update(status="retry", reason=reason)
            if (isinstance(exc, (HTTPException, ConnectionError, TimeoutError))
                    or reason in {"http_502", "http_503", "http_504", "http_429"}):
                db.kv_set(outage, reason)
            break
        db.kv_set(_CACHE + pnu, [dong, *point] if point else [])
        state["checked"] += 1
        if point:
            state["added"] += 1
            state["pending"] -= 1
    return state
