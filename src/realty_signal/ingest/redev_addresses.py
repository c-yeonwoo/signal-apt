"""Incremental public building index for exact, previously unmapped transaction addresses."""
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
from http.client import HTTPException
import re
import time
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode
import urllib.request

from realty_signal import db, jsonx
from realty_signal.ingest.redev_location import road_key
from realty_signal.ingest.redev_roads import PROVINCE
from realty_signal.ingest.transaction_source import room_for_prefetch

_PREFIX = "redev:address:v1:"
_DAY = 86400
_URL = "https://apis.data.go.kr/B553077/api/open/sdsc2/storeListInPnu"


def identity(parcel, road):
    if (isinstance(parcel, tuple) and len(parcel) == 2 and isinstance(road, str)
            and re.fullmatch("[0-9a-f]{32}", road)
            and isinstance(parcel[1], str) and parcel[1] and "|" not in parcel[1]):
        return (*parcel, road)
    return None


def _key(address):
    return _PREFIX + sha256("|".join(address).encode()).hexdigest()[:32]


def lookup(addresses, district_at):
    keys = {_key(item): item for item in addresses}
    points = {}
    for key, value in db.kv_get_many(list(keys), max_age=90 * _DAY).items():
        if (isinstance(value, list) and len(value) == 2 and all(type(v) in (int, float) for v in value)
                and 36 < value[0] < 39 and 124 < value[1] < 129 and district_at(*value) == keys[key][0][:5]):
            points[keys[key]] = tuple(value)
    return points


class IncompleteAddress(ValueError):
    """A partial lot is never a negative match or grounds to replace a prior pin."""


def fetch(pnu, key):
    params = urlencode(dict(serviceKey=unquote(key), key=pnu, numOfRows=100, pageNo=1, type="json"))
    with urllib.request.urlopen(_URL + "?" + params, timeout=5) as response:
        raw = response.read(500_001)
    if len(raw) > 500_000:
        raise ValueError("oversized address response")
    data = jsonx.loads(raw)
    code = data["header"]["resultCode"]
    if code == "03" and data["header"].get("resultMsg") == "NODATA_ERROR":
        return []
    if code != "00":
        raise ValueError("address service unavailable")
    body = data["body"]
    items = body["items"]
    if (not isinstance(items, list) or type(body["totalCount"]) is not int
            or body["totalCount"] != len(items) or len(items) > 100):
        raise IncompleteAddress("incomplete address response")
    return items


def match(address, items, district_at):
    """Require independent agreement of lot, building number, name, street and district."""
    pnu, dong, road = address
    choices = set()
    for item in items:
        if (item["lnoCd"] != pnu or item["ldongCd"] != pnu[:10] or item["ldongNm"] != dong
                or item["signguCd"] != pnu[:5] or item["plotSctCd"] != "1"
                or int(item["lnoMnno"]) != int(pnu[11:15]) or int(item["lnoSlno"] or 0) != int(pnu[15:])):
            return None
        number = item.get("bldMngNo") or ""
        if not re.fullmatch(pnu + "[0-9]{6}", number):
            continue
        street = (item.get("rdnm") or "").split()
        if len(street) < 3 or PROVINCE.get(street[0]) != pnu[:2]:
            continue
        candidate = road_key(pnu[:5], dong, street[-1], str(item["bldMnno"]),
                             str(item["bldSlno"] or 0), item.get("bldNm"))
        if candidate != road:
            continue
        lat, lng = round(float(item["lat"]), 6), round(float(item["lon"]), 6)
        if not (36 < lat < 39 and 124 < lng < 129 and district_at(lat, lng) == pnu[:5]):
            return None
        choices.add((number, lat, lng))
    if len(choices) == 1:
        _, lat, lng = choices.pop()
        return lat, lng
    return None


def refresh(addresses, key, district_at):
    """Called only by the leased hourly job. Cache verified coordinates, never businesses."""
    state = {"status": "ok", "checked": 0, "added": 0, "confirmed": 0, "held": 0}
    with closing(db.conn()) as c, c:
        c.execute("DELETE FROM kv WHERE k GLOB ? AND ts<?", (_PREFIX + "*", int(time.time()) - 90 * _DAY))
    existing = lookup(addresses, district_at)
    state["known"] = len(existing)
    if not addresses:
        return state, existing
    if not key or not room_for_prefetch():
        return dict(state, status="no_key" if not key else "storage"), existing
    outage = _PREFIX + "outage"
    if db.kv_get(outage, max_age=6 * 3600):
        return dict(state, status="backoff"), existing
    recent = db.kv_get_many([_key(a) for a in addresses], max_age=30 * _DAY)
    retries = db.kv_get_many([_key(a) + ":attempt" for a in addresses], max_age=7 * _DAY)
    deferred = db.kv_get_many([_key(a) + ":retry" for a in addresses], max_age=_DAY)
    pending = defaultdict(list)
    for address in sorted(addresses, key=lambda a: (a in existing, a)):
        token = _key(address)
        if ((address in existing and token in recent) or token + ":attempt" in retries
                or token + ":retry" in deferred):
            continue
        pending[address[0]].append(address)
    deadline = time.monotonic() + 15
    for pnu, group in list(pending.items())[:8]:
        if time.monotonic() >= deadline:
            break
        try:
            items = fetch(pnu, key)
            points = {a: match(a, items, district_at) for a in group}
        except IncompleteAddress:
            for address in group:
                db.kv_set(_key(address) + ":retry", True)
            state["held"] += len(group)
            continue
        except (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
            state.update(status="retry", reason=f"http_{exc.code}" if isinstance(exc, HTTPError)
                         else "connection" if isinstance(exc, (OSError, HTTPException)) else "response")
            db.kv_set(outage, True)
            if state["reason"] == "response":
                for address in group:
                    db.kv_set(_key(address) + ":retry", True)
            break
        state["checked"] += 1
        for address, point in points.items():
            if point:
                state["confirmed" if address in existing else "added"] += 1
                db.kv_set(_key(address), list(point))
                existing[address] = point
            else:
                state["held"] += 1
                db.kv_set(_key(address) + ":attempt", True)
                if items and address in existing:
                    db.kv_set(_key(address), [])
                    existing.pop(address)
    return state, existing
