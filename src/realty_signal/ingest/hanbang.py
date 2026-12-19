"""한방 아파트 매매 목록의 개인용 저빈도 수집 어댑터.

공개 모바일 화면의 조회 요청을 사용한다. 원천 응답에는 중개사·개인 연락처가
포함될 수 있으므로 화이트리스트로 정규화한 필드만 호출자에게 돌려준다.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.parse
import urllib.request

from realty_signal import jsonx
from realty_signal.services.listing_inventory import DIRECTIONS, source_id as listing_source_id

BASE = "https://m.karhanbang.com"
SOURCE_URL = f"{BASE}/mptl/main2"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; SignalAPT/1.0; personal-listing-watch)",
            "Accept": "application/json", "Referer": SOURCE_URL}
PAGE_SIZE = 90
MAX_PAGES = 12
_SOURCE_SIDO = {
    "서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시",
    "인천": "인천광역시", "광주": "광주광역시", "대전": "대전광역시",
    "울산": "울산광역시", "세종": "세종특별자치시", "경기": "경기도",
    "강원": "강원특별자치도", "충북": "충청북도", "충남": "충청남도",
    "전북": "전북특별자치도", "전남": "전라남도", "경북": "경상북도",
    "경남": "경상남도", "제주": "제주특별자치도",
}


def _request(path: str, payload: dict | None = None) -> dict:
    headers = {**_HEADERS}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = jsonx.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{BASE}{path}", data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - 고정 HTTPS 호스트
        data = jsonx.loads(response.read())
    if not isinstance(data, dict) or data.get("code") != 200 or data.get("data") is None:
        raise ValueError("한방 응답 형식 또는 상태가 예상과 다릅니다")
    return data


def _positive(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < 1_000_000_000 else None


def _rooms(value) -> int | None:
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if not isinstance(value, bool) and str(value).strip() == str(count) and 1 <= count <= 15 else None


def _locality(raw_name: str, district: str) -> tuple[str | None, str | None]:
    """Keep only a district-matched neighborhood from the source's second line."""
    for line in raw_name.replace("\\n", "\n").splitlines()[1:]:
        city, match, after = line.partition(district)
        if not match or not after.strip():
            continue
        locality = after.strip()
        if re.fullmatch(r"[가-힣][가-힣0-9]{0,11}(?:동|읍|면|리|[동로]?[0-9]{1,2}가)", locality):
            return locality, city.strip() or None
    return None, None


def normalize(row: dict) -> dict | None:
    """매매 아파트만 보존한다. 원문·연락처·이미지·상세주소는 절대 저장하지 않는다."""
    if row.get("atlfslKndCd") != "01" or row.get("dlngSeCd") != "A1":
        return None
    if row.get("useYn") not in (None, "Y") or row.get("delYn") == "Y":
        return None
    source_id = listing_source_id(row.get("atlfslBscInfoPk"))
    price = _positive(row.get("trdeAmt"))
    if not source_id or price is None or round(price) <= 0:
        return None
    raw_name = str(row.get("hsmpNm") or "")
    name = (raw_name.replace("\\n", "\n").splitlines() or [""])[0].strip()
    building = re.search(r"\s+([1-9][0-9]{0,3})동$", name) if row.get("bldgAptcmplIndctYn") == "Y" else None
    name = re.sub(r"\s+\d+(?:동|호)$", "", name)
    if not name:
        return None
    area = _positive(row.get("prvuseArea"))
    direction = row.get("drcNm")
    supply = _positive(row.get("splyArea"))
    if not area or not supply or not area < supply <= min(2000, area * 2.5):
        supply = None
    floor = row.get("flrCnt")
    try:
        floor = int(floor) if floor is not None else None
    except (TypeError, ValueError):
        floor = None
    lat, lng = _positive(row.get("atlfslLat")), _positive(row.get("atlfslLot"))
    if not (lat and 33 <= lat <= 39 and lng and 124 <= lng <= 132):
        lat = lng = None
    locality, locality_city = _locality(raw_name, str(row.get("sggNm") or "").strip())
    return {
        "hanbang_id": str(source_id), "hanbang_complex_id": listing_source_id(row.get("hsmpInfoPk")),
        "단지명": name, "지역": str(row.get("sggNm") or "").strip(),
        "동": locality, "_동표기시도": locality_city,
        **({"_building_no": building[1]} if building else {}),
        "호가": round(price), "전용면적": area, "평형": round(area / 3.3058, 1) if area else None,
        "방향": direction if direction in DIRECTIONS else None, "공급면적": supply,
        "층": floor, "방수": _rooms(row.get("roomCnt")), "lat": lat, "lng": lng,
        "등록일": row.get("atlfslTrsmDt"),
        "급매표시": row.get("atlfslSttsCd") == "02", "검증표시": row.get("atlfslVrfcYn") == "Y",
        "source": "hanbang",
    }


def _fetch_pages(location: dict, *, max_pages: int, page_size: int,
                 parcels: dict | None = None) -> tuple[list[dict], dict]:
    """검증된 한방 지역 코드로만 목록을 읽는다."""
    if not isinstance(location, dict) or not all(
        type(location.get(key)) is int and location[key] > 0
        for key in ("ctpvCdPk", "sggCdPk")
    ):
        raise ValueError("시도·시군구 코드가 없습니다")
    code = {"ctpv": location["ctpvCdPk"], "sgg": location["sggCdPk"], "emd": 0}
    seen, listings = {}, []
    withdrawn = set()
    zero_price = set()
    complete = False
    skipped = 0
    pages = 0
    interrupted = False
    for page in range(1, max_pages + 1):
        if page > 1:
            time.sleep(0.25)
        payload = {
            "atlfslKndCdList": ["01"],
            "dlngList": [{"types": ["A1"], "trdeMinAmt": 0}],
            "page": {"page": page, "size": page_size}, "rgnCode": [code],
            "atlfslBscInfoPkList": [],
            "searchSort": {"searchOrder": "01", "sortOrder": "DESC"},
            "ctpv": 0, "sgg": 0, "emd": 0,
        }
        try:
            try:
                groups = _request("/mptl/atlfsl/atlfslList", payload)["data"]
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code not in (502, 503, 504):
                    raise
                time.sleep(1)
                groups = _request("/mptl/atlfsl/atlfslList", payload)["data"]
            if not isinstance(groups, dict) or not all(isinstance(g, list) for g in groups.values()):
                raise ValueError("매물 목록 형식이 예상과 다릅니다")
            batch = [raw for group in groups.values() for raw in group]
            raw_count = len(batch)
            fresh, conflicts, page_zeros = {}, [], set()
            for raw in batch:
                if not isinstance(raw, dict):
                    raise ValueError("매물 행 형식 오류")
                item = normalize(raw)
                if item is None:
                    if raw.get("delYn") == "Y" or raw.get("useYn") == "N":
                        if raw.get("atlfslBscInfoPk"):
                            withdrawn.add(str(raw["atlfslBscInfoPk"]))
                        continue
                    # A confirmed zero asking price is not a page/network failure.
                    # Missing or malformed prices still require a retry.
                    ad_id = listing_source_id(raw.get("atlfslBscInfoPk"))
                    if (ad_id and raw.get("atlfslKndCd") == "01" and raw.get("dlngSeCd") == "A1"
                            and raw.get("useYn") == "Y" and raw.get("hsmpNm")
                            and raw.get("sggNm") == location.get("sggNm") and raw.get("sggNm")
                            and re.fullmatch(r"0(?:\.0+)?", str(raw.get("trdeAmt")).strip())):
                        page_zeros.add(ad_id)
                        continue
                    if not raw.get("atlfslKndCd") or not raw.get("dlngSeCd") or (
                            raw.get("atlfslKndCd") == "01" and raw.get("dlngSeCd") == "A1"):
                        # Do not lose the rest of the district to one incomplete listing.
                        skipped += 1
                    continue
                ad_id = item["hanbang_id"]
                # Only for local identity checks and existing pin verification. Never put an
                # address, block description or parcel in a listing or status.
                if parcels is not None and item.get("동") and item["동"] == raw.get("emdLiNm"):
                    lot = str(raw.get("lotno") or "").strip()
                    if re.fullmatch(r"(?:[가-힣]+리 )?[1-9][0-9]{0,4}(?:-[1-9][0-9]{0,4})?", lot):
                        parcels[ad_id] = lot if parcels.get(ad_id, lot) == lot else None
                    elif lot:
                        # A development site is not a legal parcel or a geocoding target.
                        key = (ad_id, "site")
                        parcels[key] = lot if parcels.get(key, lot) == lot else None
                previous = seen.get(ad_id) or fresh.get(ad_id)
                if previous is None:
                    fresh[ad_id] = item
                elif any(previous.get(k) != item.get(k) for k in
                         ("hanbang_complex_id", "단지명", "지역", "동", "_building_no", "전용면적",
                          "공급면적", "층", "방수", "방향", "호가")):
                    # A contradictory repeat cannot replace an observation or
                    # point to a single report. Quarantine both under the same ID.
                    previous["source_conflict"] = True
                    item["source_conflict"] = True
                    conflicts.append(item)
            listings.extend(conflicts)
            if page > 1 and raw_count and not fresh and not (page_zeros - zero_price) and any(
                r.get("delYn") != "Y" and r.get("useYn") != "N" for r in batch
            ):
                raise ValueError("다음 페이지의 새 매물을 확인하지 못했습니다")
        except Exception:
            if not listings:
                raise
            # Never publish a broken page as a completed region.
            interrupted = True
            break
        zero_price.update(page_zeros)
        if not fresh and not listings and skipped:
            raise ValueError("매매 필수 정보 누락")
        pages = page
        listings.extend(fresh.values())
        seen.update(fresh)
        if raw_count < page_size:
            complete = True
            break
    blocked = withdrawn | zero_price
    valid = [r for r in listings if r["hanbang_id"] not in blocked]
    if zero_price and not valid:
        raise ValueError("지역 내 유효한 호가가 없습니다")
    interrupted = interrupted or bool(skipped)
    return valid, {
        "withdrawn": sorted(withdrawn), "zero_price_ids": sorted(zero_price - withdrawn),
        "ok": True, "pages": pages, "complete": complete and not interrupted,
        "interrupted": interrupted, "skipped": skipped,
        "source_sgg": location.get("sggNm"), "source_ctpv": location.get("ctpvNm"),
        "capped": not complete and not interrupted,
    }


def fetch_region_with_status(lat: float, lng: float, *, max_pages: int = MAX_PAGES,
                             page_size: int = PAGE_SIZE, parcels: dict | None = None) -> tuple[list[dict], dict]:
    """좌표의 시군구를 아파트 매매로 페이지 조회한다. 제한 도달은 완전 수집이 아니다."""
    try:
        q = urllib.parse.urlencode({"lat": lat, "lng": lng})
        location = _request(f"/mptl/getInitLocInfo?{q}")["data"]["locInfo"]
    except Exception as exc:  # noqa: BLE001 - 좌표 조회 장애만 이름 조회로 대체한다
        return [], {"ok": False, "phase": "location", "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    try:
        return _fetch_pages(location, max_pages=max_pages, page_size=page_size, parcels=parcels)
    except Exception as exc:  # noqa: BLE001 - 장애와 정상 0건을 분리한다
        return [], {"ok": False, "phase": "list", "error": f"{type(exc).__name__}: {str(exc)[:120]}"}


def fetch_named_region_with_status(sido: str, sigungu: str, *, max_pages: int = MAX_PAGES,
                                   page_size: int = PAGE_SIZE, parcels: dict | None = None) -> tuple[list[dict], dict]:
    """좌표 조회 장애 시 한방의 이름→코드 API로 동일 시도·시군구만 재조회한다."""
    try:
        source_sido = _SOURCE_SIDO.get(sido)
        name = sigungu.removeprefix(f"{sido} ").strip()
        if not source_sido or not name:
            raise ValueError("지원하지 않는 시도·시군구입니다")
        q = urllib.parse.urlencode({"ctpvNm": source_sido, "sggNm": name})
        location = _request(f"/com/api/restapi/getsggcd?{q}")["data"]
        if not isinstance(location, dict) or location.get("ctpvNm") != source_sido or location.get("sggNm") != name:
            raise ValueError("한방 지역 코드 응답이 요청 지역과 다릅니다")
        return _fetch_pages(location, max_pages=max_pages, page_size=page_size, parcels=parcels)
    except Exception as exc:  # noqa: BLE001 - 장애와 정상 0건을 분리한다
        return [], {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
