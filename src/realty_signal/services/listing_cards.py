"""Sale map index. Scope only the already authorized, deduplicated inventory."""
from dataclasses import dataclass
import hashlib
import json
import math

from fastapi import HTTPException
from realty_signal.services import property_analysis

_CARD = """key 유형 단지명 지역 시도 동 동출처 지역코드 시그널 판정상태 지역신호보류사유 지역식별상태
지역급지 총액 평형 전용면적 층 lat lng 기회도 asof source stale source_conflict degraded refresh_due
refresh_failed location_source location_conflict listing_aliases supplier_flags source_labels
source_record_count ad_label""".split()
_FIELDS = {
    "ref": ("전용면적", "층", "complex_no", "hanbang_complex_id"),
    "region_signal": ("region_id", "asof", "grade", "previous", "watch_code"),
    "price_screen": ("candidate",),
    "budget_fit": ("status", "reason_code"),
    "price_reduction": ("상태", "차이율", "관측횟수", "확인시각"),
    "asking_comparison": ("상태", "호가차이율", "표본수", "layout_peers"),
    "price_comparison": ("상태", "이유", "호가차이율", "표본수", "비교개월", "입력층", "mixed_area",
                         "match_method", "history_months", "hold_group", "rounded_area"),
}
_PRICE = {
    "전체층참고": ("건수",),
    "adjusted": ("price", "count", "gap_pct", "nearby_count"),
    "sparse": ("low", "high", "count", "address_check", "missing_parcel", "extended",
               "months", "support", "similar", "same_tower_count", "trend_pairs"),
}


def _pick(row, keys):
    return {k: row[k] for k in keys if k in row and row[k] is not None}


def project(row):
    """Keep evidence used for map labels, sorting and comparisons. Reports resolve by key."""
    card = _pick(row, _CARD)
    for name, fields in _FIELDS.items():
        if isinstance(row.get(name), dict):
            card[name] = _pick(row[name], fields)
    if "price_comparison" in card:
        price = row["price_comparison"]
        if price.get("registry"):
            card["price_comparison"]["registry"] = True
        for name, fields in _PRICE.items():
            if isinstance(price.get(name), dict) and price[name]:
                card["price_comparison"][name] = _pick(price[name], fields)
    return card


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def district(row):
    return (str(row.get("시도") or "").strip(), str(row.get("지역") or "").strip())


@dataclass(frozen=True)
class Scope:
    regions: frozenset
    area: int | None
    low: int | None
    high: int | None
    limit: int | None
    offset: int
    revision: str | None

    def matches(self, row):
        if self.regions and district(row) not in self.regions:
            return False
        if self.area and row.get("유형") in property_analysis.PRIVATE:
            size = (row.get("ref") or {}).get("전용면적")
            area = _number(row.get("전용면적") if size is None else size)
            if area is None or abs(area - self.area) > 5:
                return False
        if self.low is not None or self.high is not None:
            price = _number(row.get("총액"))
            if price is None or price < (self.low or 0) or (self.high is not None and price > self.high):
                return False
        return True

    def select(self, rows, sale_version):
        regions = sorted({district(row) for row in rows if row.get("지역")})
        selected = [r for r in rows if self.matches(r)]
        meta = {"available_regions": [{"sido": s, "region": r} for s, r in regions],
                "scoped": bool(self.regions or self.area or self.low is not None or self.high is not None)}
        if self.limit:
            # A page boundary cannot silently skip or repeat listings after publication.
            digest = hashlib.sha256(json.dumps([sale_version, [r["key"] for r in selected]]).encode()).hexdigest()[:24]
            if self.offset and self.revision != digest:
                raise HTTPException(409, "목록이 바뀌었습니다. 첫 페이지부터 다시 조회해 주세요.")
            end = self.offset + self.limit
            meta["page"] = {"offset": self.offset, "total": len(selected), "revision": digest,
                            "next_offset": end if end < len(selected) else None}
            selected = selected[self.offset:end]
        return selected, meta


def parse(params):
    """Use the same city/district pair and inclusive area tolerance as the map."""
    def integer(key, minimum, maximum):
        if key not in params:
            return None
        value = params[key]
        if not value.isascii() or not value.isdigit() or len(value) > 10 or not minimum <= int(value) <= maximum:
            raise ValueError(key)
        return int(value)

    try:
        pairs = params.getlist("region")
        if len(pairs) > 100:
            raise ValueError("region")
        regions = set()
        for raw in pairs:
            if len(raw) > 160:
                raise ValueError("region")
            pair = json.loads(raw)
            if (not isinstance(pair, list) or len(pair) != 2 or
                    not all(isinstance(x, str) for x in pair) or not pair[1].strip()):
                raise ValueError("region")
            regions.add(tuple(x.strip() for x in pair))
        low, high = integer("min_price", 0, 10**9), integer("max_price", 0, 10**9)
        limit, offset = integer("limit", 1, 50), integer("offset", 0, 10**7) or 0
        if (low is not None and high is not None and low > high) or (offset and not limit):
            raise ValueError("range")
        return Scope(frozenset(regions), integer("area", 1, 2000), low, high, limit, offset, params.get("revision"))
    except ValueError as exc:
        raise HTTPException(422, "지역·면적·가격·페이지 조건을 확인해 주세요.") from exc
