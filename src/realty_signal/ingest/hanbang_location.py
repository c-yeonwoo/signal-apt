"""Resolve only out-of-district Hanbang pins, once per complex during ingestion."""

from __future__ import annotations

import http.client
import re

from realty_signal.ingest import kakao_places


# The provider still identifies these by development block. Cross-checked
# against current road/building records on 2026-12-18. Never alias by name
# alone or store a fixed coordinate. Revalidate the building on each scan.
_BLOCK_BUILDINGS = {
    ("경기", "화성시 동탄구", "영천동", "10030178", "동탄2신도시1차동원로얄듀크"):
        ("879", "동탄역동원로얄듀크1차"),
    ("경기", "화성시 동탄구", "영천동", "10030172", "동탄파크자이"):
        ("892", "동탄파크자이"),
}


def _name(value):
    text = re.sub(r"\s+(?:[0-9]{0,4}[A-Z]|[0-9]{1,4}|[가나다라마바사아자차카타파하])동$",
                  "", str(value or "").strip())
    text = re.sub(r"\((?:주상복합|실버주택)\)$", "", text)
    return "".join(text.split()).removesuffix("아파트")


class ComplexLocator:
    """Keep only the verified point and its origin on the daily listing snapshot."""

    def __init__(self, key, district_at, *, max_requests=60):
        self.key = key
        self.district_at = district_at
        self.remaining = max_requests
        self.cache = {}
        self.failures = 0

    def resolve(self, item, parcel=None):
        sido, region, dong = item.get("시도"), item.get("지역"), item.get("동")
        cid, name = item.get("hanbang_complex_id"), _name(item.get("단지명"))
        if not (self.key and sido and region and dong and cid and name):
            return None
        lot_suffix = re.fullmatch(r"(.+)\(([0-9]+(?:-[0-9]+)?)\)", name)
        if lot_suffix:
            if lot_suffix[2] != parcel:
                return None
            name = lot_suffix[1]
        if not re.fullmatch(r"[가-힣a-zA-Z0-9·.\-]{1,60}", name) or re.search(r"\d{7}", name):
            return None
        identity = (sido, region, dong, cid, name)
        if identity in _BLOCK_BUILDINGS:
            expected, name = _BLOCK_BUILDINGS[identity]
            if parcel and parcel != expected:
                return None
            parcel = expected
        cache_key = (identity, parcel)
        if cache_key not in self.cache:
            try:
                self.cache[cache_key] = self._lookup(sido, region, dong, name, parcel)
            except (OSError, http.client.HTTPException, ValueError, TypeError, LookupError, AttributeError, OverflowError):
                # A slow or unavailable map service must not abort a listing scan.
                self.failures += 1
                self.cache[cache_key] = None
        return self.cache[cache_key]

    def _search(self, endpoint, **params):
        if self.remaining <= 0 or self.failures >= 3:
            return []
        self.remaining -= 1
        data = kakao_places._get(f"/v2/local/search/{endpoint}.json", params, self.key)
        docs = data["documents"]
        if not isinstance(docs, list) or any(not isinstance(doc, dict) for doc in docs):
            raise ValueError("invalid place response")
        return docs

    def _lookup(self, sido, region, dong, name, parcel):
        prefix = f"{sido} {region.removeprefix(sido + ' ')} {dong}"
        verified_address = None
        if parcel:
            query = f"{prefix} {parcel}"
            docs = self._search("address", query=query, analyze_type="exact")
            if docs:
                if len(docs) != 1:
                    return None
                doc = docs[0]
                addr, road = doc.get("address") or {}, doc.get("road_address") or {}
                if addr.get("address_name") != query or not addr.get("b_code"):
                    return None
                verified_address = query
                building = _name(road.get("building_name"))
                if building in (name, name + "아파트오피스텔"):
                    return self._point(doc, region, sido, addr.get("b_code"))
        # A development block or an old parcel can be absent from the address
        # directory. A top search hit, similar name or commercial tenant is unsafe.
        docs = self._search("keyword", query=f"{prefix} {name}아파트", size=15)
        matches = [doc for doc in docs
                   if doc.get("category_name", "").split(" > ")[-1] == "아파트"
                   and _name(doc.get("place_name")) == name
                   and doc.get("address_name", "").rpartition(" ")[0] == prefix]
        if len(matches) == 1 and (not verified_address or matches[0]["address_name"] == verified_address):
            return self._point(matches[0], region, sido)
        return None

    def _point(self, doc, region, sido, b_code=None):
        lat, lng = float(doc["y"]), float(doc["x"])
        if not kakao_places.valid_point(lat, lng):
            return None
        identity = self.district_at(lat, lng)
        if not identity or identity[:2] != (region, sido):
            return None
        if b_code is not None and str(b_code)[:5] != identity[2]:
            return None
        return lat, lng
