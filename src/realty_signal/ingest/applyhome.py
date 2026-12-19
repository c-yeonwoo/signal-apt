"""청약홈(한국부동산원) APT 분양정보 — 평형별 분양가·청약일정·특별공급 (data.go.kr 키).

odcloud ApplyhomeInfoDetailSvc:
  - getAPTLttotPblancDetail : 공고 단위 (단지·지역·일정·사업주체)
  - getAPTLttotPblancMdl    : 주택형(평형)별 분양가·공급세대·특공유형  (관리번호로 join)

주택형별 분양가(Mdl)는 단지 상세·개인 조건 조회와 공개 공고문 납부표 검산에 사용한다.
"""

from __future__ import annotations

from datetime import date
import math
import re
import urllib.parse
import urllib.request

from realty_signal import jsonx

_BASE = "https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1/"
_HDR = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}


def _get(ep: str, params: dict) -> dict:
    url = _BASE + ep + "?" + urllib.parse.urlencode(params, safe=":[]")
    return jsonx.loads(urllib.request.urlopen(  # noqa: S310
        urllib.request.Request(url, headers=_HDR), timeout=30).read())


def _pages(endpoint: str, params: dict) -> list[dict]:
    """Only publish a complete, stable set. totalCount may include unfiltered rows."""
    rows, seen = [], set()
    expected = None
    for page in range(1, 51):
        result = _get(endpoint, {**params, "page": page})
        batch = result.get("data")
        if not isinstance(batch, list) or any(not isinstance(item, dict) for item in batch):
            raise ValueError("invalid presale response")
        if int(result.get("page", page)) != page or int(result.get("currentCount", len(batch))) != len(batch):
            raise ValueError("invalid presale page")
        # APT has years of nationwide history. A simultaneous zero total and zero
        # rows means the feed is unavailable, even when HTTP returned 200.
        if (endpoint == "getAPTLttotPblancDetail" and not batch
                and result.get("totalCount") is not None and int(result["totalCount"]) == 0):
            raise ValueError("empty nationwide APT feed")
        if result.get("matchCount") is not None:
            count = int(result["matchCount"])
            if expected is not None and expected != count:
                raise ValueError("presale result changed during pagination")
            expected = count
        size = int(result.get("perPage") or params["perPage"])
        if size < 1 or len(batch) > size:
            raise ValueError("invalid presale page size")
        for item in batch:
            identity = (str(item.get("HOUSE_MANAGE_NO")), str(item.get("PBLANC_NO")),
                        str(item.get("MODEL_NO") or item.get("HOUSE_TY") or ""))
            if identity in seen:
                raise ValueError("duplicate presale record")
            seen.add(identity)
        rows.extend(batch)
        if expected is not None:
            if len(rows) == expected:
                return rows
            if len(rows) > expected or not batch:
                raise ValueError("incomplete presale response")
        elif len(batch) < size:
            return rows
    raise ValueError("presale pagination limit exceeded")


def _sigungu(addr: str) -> str:
    """주소 → 시군구 (시+구 / 시 / 군 / 구). 시도 토큰은 건너뜀."""
    a = re.sub(r"^\S*(특별자치시|특별자치도|특별시|광역시|도)\s*", "", addr or "")
    m = re.search(r"(\S+시\s+\S+구|\S+시|\S+군|\S+구)", a)
    return " ".join(m.group(1).replace("특례시", "시").split()) if m else ""


def fetch_pblanc(since: str, source="APT") -> list[dict]:
    """모집공고일 >= since(YYYY-MM-DD). 임의공급은 8자리로 조회한다."""
    if source not in ("APT", "Remndr", "OPT"):
        raise ValueError("unknown feed")
    if source == "OPT":
        since = since.replace("-", "")
    params = {"page": 1, "perPage": 500, "serviceKey": _KEY,
              "cond[RCRIT_PBLANC_DE::GTE]": since}
    rows = _pages(f"get{source}LttotPblancDetail", params)
    return parse_notices(rows, source)


def _iso(value):
    raw = str(value or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{8}", raw):
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def rank_windows(d):
    result = {}
    for rank in (1, 2):
        for area, code, old in (("해당지역", "CRSPAREA", "CRSPAREA_RCEPT_PD"),
                                ("경기지역", "ETC_GG", "ETC_GG_RCPTDE_PD"),
                                ("기타지역", "ETC_AREA", "ETC_AREA_RCPTDE_PD")):
            stem = f"GNRL_RNK{rank}_"
            start, end = d.get(stem+code+"_RCPTDE"), d.get(stem+code+"_ENDDE")
            if not start and not end:
                legacy = str(d.get(stem+old) or "").strip().split("~")
                if len(legacy) in (1, 2) and all(_iso(day) for day in legacy):
                    start, end = legacy[0], legacy[-1]
            a, b = _iso(start), _iso(end)
            if (start and not a) or (end and not b) or (a and b and a > b):
                continue
            if a or b:
                result[f"{rank}순위 {area}"] = {"시작": a, "종료": b}
    return result


def parse_notices(rows, source="APT"):
    """Pure provider adapter. Never reconstruct a missing rank from the overall window."""
    from realty_signal.services.presale_evidence import closed_routes, explicit_cancellation

    out = []
    for d in rows:
        if not str(d.get("HOUSE_MANAGE_NO") or "").isdigit() or not str(d.get("PBLANC_NO") or "").isdigit():
            raise ValueError("missing presale identity")
        addr = d.get("HSSPLY_ADRES") or ""
        windows = rank_windows(d) if source == "APT" else {}
        group = d.get("HOUSE_SECD_NM")
        detail = d.get("HOUSE_DTL_SECD_NM")
        prefix = "RCEPT" if source == "APT" else (
            "GNRL_RCEPT" if d.get("GNRL_RCEPT_BGNDE") or d.get("GNRL_RCEPT_ENDDE") else "SUBSCRPT_RCEPT")
        out.append({
            "관리번호": str(d["HOUSE_MANAGE_NO"]),
            "공고번호": str(d["PBLANC_NO"]),
            "단지명": d.get("HOUSE_NM"),
            "주소": addr,
            "시도": d.get("SUBSCRPT_AREA_CODE_NM"),
            "시군구": _sigungu(addr),
            "마감경로": closed_routes(d.get("HOUSE_NM")),
            "공고취소": explicit_cancellation(d.get("HOUSE_NM")) or d.get("cancelled") is True,
            "정정대상": str(d.get("previous_notice") or ""),
            "원천유형": source, "공급유형": group, "주택상세": detail,
            "주택구분": detail or group,
            "분양구분": d.get("RENT_SECD_NM"),          # 분양주택/임대
            "총세대": d.get("TOT_SUPLY_HSHLDCO"),
            "모집공고일": _iso(d.get("RCRIT_PBLANC_DE")),
            "특공접수시작": _iso(d.get("SPSPLY_RCEPT_BGNDE")),
            "특공접수마감": _iso(d.get("SPSPLY_RCEPT_ENDDE")),
            "청약접수시작": _iso(d.get(prefix+"_BGNDE")),
            "청약접수마감": _iso(d.get(prefix+"_ENDDE")),
            "순위별기간": windows,
            "순위별접수": {k: v["시작"] for k,v in windows.items() if v["시작"]},
            "당첨발표": _iso(d.get("PRZWNER_PRESNATN_DE")),
            "계약시작": _iso(d.get("CNTRCT_CNCLS_BGNDE")),
            "계약종료": _iso(d.get("CNTRCT_CNCLS_ENDDE")),
            "입주예정": d.get("MVN_PREARNGE_YM"),
            "사업주체": d.get("BSNS_MBY_NM"),
            "시공사": d.get("CNSTRCT_ENTRPS_NM"),
            "규제지역": d.get("MDAT_TRGET_AREA_SECD"),  # 조정대상지역 Y/N
            "투기과열": d.get("SPECLT_RDN_EARTH_AT"),
            "url": d.get("PBLANC_URL"),
            "홈페이지": d.get("HMPG_ADRES"),
        })
    # An explicit replacement only applies within this house and never to itself.
    replaced = {(r["관리번호"], r["정정대상"]) for r in out
                if r["정정대상"].isdigit() and r["정정대상"] != r["공고번호"]}
    unique = {}
    for row in out:
        key = (row["관리번호"], row["공고번호"])
        if key in replaced:
            continue
        old = unique.get(key)
        if old and old != row:
            if not old["모집공고일"] or not row["모집공고일"] or old["모집공고일"] == row["모집공고일"]:
                raise ValueError("unresolved notice revision")
            if old["모집공고일"] > row["모집공고일"]:
                continue
        unique[key] = row
    # Only an explicit correction marker with the same house, address, round and
    # a later publication date supersedes a different id without a provider link.
    def revision_key(row):
        title = re.sub(r"^[\[(]정정(?:공고)?[\])]\s*", "", (row["단지명"] or "").strip())
        return row["관리번호"], row["주소"], title, row["공급유형"]
    revised = {}
    for row in unique.values():
        key = revision_key(row)
        if key[1] and key[2] and key[2] != row["단지명"].strip() and row["모집공고일"]:
            revised[key] = max(revised.get(key, ""), row["모집공고일"])
    return [r for r in unique.values() if not r["공고취소"] and
            (not r["모집공고일"] or r["모집공고일"] >= revised.get(revision_key(r), ""))]


_SPEC = [("생애최초", "LFE_FRST_HSHLDCO"), ("신혼부부", "NWWDS_HSHLDCO"),
         ("다자녀", "MNYCH_HSHLDCO"), ("노부모", "OLD_PARNTS_SUPORT_HSHLDCO"),
         ("청년", "YGMN_HSHLDCO"), ("기관추천", "INSTT_RECOMEND_HSHLDCO"),
         ("신생아", "NWBB_HSHLDCO")]


def fetch_types(house_manage_no: str, announcement: str | None = None, source="APT") -> list[dict]:
    """단지의 주택형(평형)별 분양가·공급세대·특별공급 유형."""
    params = {"page": 1, "perPage": 100, "serviceKey": _KEY,
              "cond[HOUSE_MANAGE_NO::EQ]": str(house_manage_no)}
    if announcement:
        params["cond[PBLANC_NO::EQ]"] = str(announcement)
    if source not in ("APT", "Remndr", "OPT"):
        raise ValueError("unknown feed")
    rows = _pages(f"get{source}LttotPblancMdl", params)
    return parse_types(rows, house_manage_no, announcement)


def parse_types(rows, house_manage_no, announcement):
    """Keep reported household counts distinct from missing data."""
    rows = list(rows)
    if (not announcement and len({str(m.get("PBLANC_NO")) for m in rows}) > 1):
        raise ValueError("multiple notices require an announcement number")
    if any((announcement and str(m.get("PBLANC_NO")) != str(announcement)) or
           (m.get("HOUSE_MANAGE_NO") is not None and str(m["HOUSE_MANAGE_NO"]) != str(house_manage_no))
           for m in rows):
        raise ValueError("model notice mismatch")
    out = []
    for m in rows:
        try:
            분양가 = int(str(m.get("LTTOT_TOP_AMOUNT") or 0).replace(",", ""))        # 만원
            면적 = float(m.get("SUPLY_AR") or 0)               # 공급면적 ㎡
        except (ValueError, TypeError) as exc:
            raise ValueError("invalid model amount or area") from exc
        if 분양가 < 0 or not math.isfinite(면적) or 면적 < 0:
            raise ValueError("invalid model amount or area")
        평 = 면적 / 3.3058 if 면적 else 0
        특공 = {nm: int(m.get(f) or 0) for nm, f in _SPEC if int(m.get(f) or 0) > 0}
        out.append({
            "모델번호": str(m.get("MODEL_NO") or ""),
            "생애최초": int(m["LFE_FRST_HSHLDCO"]) if str(m.get("LFE_FRST_HSHLDCO")).isdigit() else None,
            "일반공급": int(m["SUPLY_HSHLDCO"]) if str(m.get("SUPLY_HSHLDCO")).isdigit() else None,
            "특별공급": int(m["SPSPLY_HSHLDCO"]) if str(m.get("SPSPLY_HSHLDCO")).isdigit() else None,
            "주택형": m.get("HOUSE_TY"),
            "공급면적": round(면적, 1),
            "평": round(평, 1),
            "분양가": 분양가 or None,
            "분양평단가": round(분양가 / 평) if (분양가 and 평) else None,  # 만/평
            "일반세대": int(m.get("SUPLY_HSHLDCO") or 0),
            "특공세대": int(m.get("SPSPLY_HSHLDCO") or 0),
            "특공유형": 특공,
        })
    out.sort(key=lambda x: x["공급면적"])
    return out


# config.public_data_key() 를 모듈 로드시 주입 (api/store 에서 set)
_KEY = ""


def set_key(key: str) -> None:
    global _KEY
    _KEY = key
