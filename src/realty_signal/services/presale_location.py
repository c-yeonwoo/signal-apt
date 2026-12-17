"""Locate a public notice on selection, never a free-form client search."""

import re
import time
from collections import OrderedDict
from threading import Lock

from realty_signal import config
from realty_signal.ingest import kakao_places
from realty_signal.services.presale_documents import _cached, _ensure, _find

_CACHE = OrderedDict()
_LOCKS = [Lock() for _ in range(8)]
_CACHE_LOCK = Lock()
_LOT = re.compile(r"^(.+?(?:동\d?가|[리동읍면가]))\s+(산\s*)?(\d{1,5}(?:-\d{1,5})?)(?:번지)?(?=\s|$|[,(])")
_AREA = re.compile(
    r"^(\S+\s+(?:\S+[시군구]\s+){1,2}(?:\S+[읍면]\s+)?\S+(?:동\d?가|[리동읍면]))(?=\s|$|[,（(])"
)
_ROAD = re.compile(r"^(.+?(?:로|길))\s+(\d{1,5}(?:-\d{1,5})?)(?=\s|$|[,(])")


def _canonical(address):
    parts = address.replace("특례시", "시").split()
    if not parts:
        return ""
    province = parts[0]
    parts[0] = {
        "전라북도": "전북",
        "전라남도": "전남",
        "충청북도": "충북",
        "충청남도": "충남",
        "경상북도": "경북",
        "경상남도": "경남",
    }.get(province, province[:2])
    return re.sub(r" 산 (?=\d+(?:-\d+)?$)", " 산", " ".join(parts))


def _queries(address):
    normalized = " ".join(address.replace("특례시", "시").split())
    lot = _LOT.match(normalized)
    road = _ROAD.match(normalized)
    if lot:
        yield lot[1] + " " + ("산" if lot[2] else "") + lot[3], "REGION_ADDR"
    elif road:
        yield road[1] + " " + road[2], "ROAD_ADDR"
    area = _AREA.match(normalized)
    if area and not re.match(r"^\s*[,·/]", normalized[area.end() :]):
        yield area[1], "REGION"


def _resolve(address, key):
    for q, kind in _queries(address):
        data = kakao_places._get(
            "/v2/local/search/address.json", {"query": q, "size": 5, "analyze_type": "exact"}, key
        )
        hits = []
        for d in data.get("documents", []):
            if d.get("address_type") != kind or _canonical(d.get("address_name") or "") != _canonical(q):
                continue
            lat, lng = kakao_places._number(d.get("y")), kakao_places._number(d.get("x"))
            if kakao_places.valid_point(lat, lng):
                hits.append([lat, lng])
        if len(hits) == 1:
            return {
                "status": "ready",
                "point": hits[0],
                "address": q,
                "precision": "area" if kind == "REGION" else "address",
            }
    return {"status": "unavailable"}


def locate(house, notice):
    row = _find("APT", house, notice)
    address = (row or {}).get("주소") or ""
    if not address or len(address) > 300:
        return {"status": "unavailable"}
    result = _locate(row, address)
    current = _find("APT", house, notice)
    if not current or current.get("주소") != address or current.get("단지명") != row.get("단지명"):
        return {"status": "unavailable"}
    return result


def _locate(row, address):
    if "공공분양" in (row.get("단지명") or ""):
        doc = _cached(row)
        if not doc and not list(_queries(address)):
            doc = _ensure(row, wait=6)
        if doc and doc.get("status") == "pending":
            return {"status": "pending"}
        if doc and doc.get("meta", {}).get("point"):
            return {"status": "ready", "point": doc["meta"]["point"], "address": address, "precision": "site"}
    if not config.kakao_key():
        return {"status": "unavailable"}
    # As with nearby places, reuse only briefly in process memory.
    with _LOCKS[hash(address) % len(_LOCKS)]:
        with _CACHE_LOCK:
            entry = _CACHE.get(address)
            if entry and entry[0] > time.monotonic():
                return entry[1]
        try:
            result = _resolve(address, config.kakao_key())
        except Exception:
            result = {"status": "unavailable"}
        with _CACHE_LOCK:
            _CACHE[address] = (time.monotonic() + (900 if result["status"] == "ready" else 60), result)
            if len(_CACHE) > 256:
                _CACHE.popitem(last=False)
        return result
