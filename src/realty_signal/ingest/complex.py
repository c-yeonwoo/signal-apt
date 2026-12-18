"""단지 deep-dive — 국토부 실거래(매매+전세)로 단지별 시세 추이·평형별·전세가율·갭.

거래 직전 의사결정의 마지막 단계: "이 단지, 이 평형, 지금 얼마/전세가율/갭".
매매=RTMSDataSvcAptTradeDev, 전세=RTMSDataSvcAptRent (둘 다 시군구·월 단위 → 단지명 매칭).
"""

from __future__ import annotations

import difflib
import math
import re
import statistics
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from realty_signal.area import area_group, area_hundredths
from realty_signal.auction import _recent_yms
from realty_signal.time_kst import today_kst, transaction_months

_TRADE = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
_RENT = "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
_PYEONG = 3.3058
SCHEMA_VERSION = 7  # 전용면적 0.1㎡ 십진 반올림 및 유효 거래만 집계


class SourceUnavailable(RuntimeError):
    pass


def _items_parallel(base: str, lawd5: str, key: str, yms: list[str], *, background=False, cache_only=False) -> list:
    """여러 월(ym)의 실거래를 병렬 조회 — 순차 36콜(수십초)을 몇 초로 단축."""
    out: list = []
    def load(ym):
        if cache_only:
            return _items(base, lawd5, key, ym, background=True, cache_only=True)
        if background:
            return _items(base, lawd5, key, ym, background=True)
        return _items(base, lawd5, key, ym)

    with ThreadPoolExecutor(max_workers=2 if background else 4) as ex:
        for items in ex.map(load, yms):
            if any((row.findtext("sggCd") or lawd5).strip() != lawd5 for row in items):
                raise SourceUnavailable("inconsistent_district")
            out.extend(items)
    if base == _TRADE and len(yms) >= 16 and not lawd5.startswith("11"):
        from realty_signal.services.cycle_volume import save_district
        import sqlite3
        try:
            save_district(lawd5, yms, out)
        except sqlite3.Error:
            # Optional aggregate cache must not prevent a successful complex lookup.
            pass
    return out


def _items(base: str, lawd5: str, key: str, ym: str, *, background=False, cache_only=False) -> list:
    from realty_signal.ingest.transaction_source import fetch_items
    result = fetch_items(base, lawd5, key, ym, background=background, cache_only=cache_only)
    if result["status"] != "ok":
        raise SourceUnavailable(result["error"])
    from realty_signal.ingest.transaction_source import cancelled
    rows = [row for row in result["items"] if not cancelled(row)]
    today = today_kst()
    if any(not _valid_contract(row, ym, today) for row in rows):
        raise SourceUnavailable("inconsistent_contract_date")
    return rows


def _valid_contract(row, ym: str, today: date) -> bool:
    """Do not silently mix adjacent months, impossible dates or future contracts."""
    if _ym_of(row).replace("-", "") != ym:
        return False
    try:
        day = date(int(ym[:4]), int(ym[4:]), _day_of(row))
    except ValueError:
        return False
    return day <= today


def listing_prices_key(code):
    return f"listing_prices:{code}"


def current_summary(data) -> bool:
    return (isinstance(data, dict) and data.get("schema_version") == SCHEMA_VERSION
            and data.get("through_month") == today_kst().strftime("%Y-%m"))


# 국토부 구표기 ↔ 통용 표기 철자 통일(정규화로 흡수 → 별개 단지 오매칭 없이 변형만 일치)
_SPELL = {"맨숀": "맨션", "빠트": "파트", "아빠트": "아파트"}
_ROMAN = {"Ⅰ": "1", "Ⅱ": "2", "Ⅲ": "3", "Ⅳ": "4", "Ⅴ": "5", "Ⅵ": "6"}


def _canon(s: str) -> str:
    """비교용 표준형 — 로마숫자→아라비아, 영문 블록 구분 유지, 철자변형 통일, '마을' 표기차 흡수."""
    for a, b in _ROMAN.items():
        s = s.replace(a, b)
    n = re.sub(r"[^가-힣a-z0-9]", "", s.casefold().replace("아파트", ""))
    for a, b in _SPELL.items():
        n = n.replace(a, b)
    return n.replace("마을", "")   # '강선마을8단지'(국토부) ↔ '강선8단지'(통용) 정렬


def _match(nm: str, target_canon: str) -> bool:
    """단지명 매칭 — 표준형 정확·부분포함이 기본. 철자변형은 정규화로 흡수.

    숫자(동·단지 번호)가 양쪽에 있고 다르면 불일치(주공1 vs 주공10 방지),
    그 외 미세 변형만 높은 유사도(0.9)로 안전 허용(다성/주성 같은 별개 단지는 배제).
    """
    n = _canon(nm)
    if not n:
        return False
    # 숫자(동·단지 번호)가 양쪽에 있고 다르면 먼저 불일치 처리 — '주공1'이 '주공10'에 부분포함돼 오매칭되는 것 방지
    dn, dt = re.findall(r"\d+", n), re.findall(r"\d+", target_canon)
    if dn and dt and dn != dt:
        return False
    if n == target_canon or target_canon in n or n in target_canon:
        return True
    # 시공사명 순서만 다른 경우('강선8단지럭키롯데' ↔ '강선8단지롯데럭키') — 단지번호 일치 하 문자 멀티셋 동일이면 허용
    if sorted(n) == sorted(target_canon):
        return True
    return difflib.SequenceMatcher(None, n, target_canon).ratio() >= 0.9


def _amt(it, tag: str) -> float | None:
    try:
        value = float((it.findtext(tag) or "").replace(",", "").strip())
        return value if math.isfinite(value) else None
    except (ValueError, AttributeError):
        return None


def _ym_of(it) -> str:
    y, m = (it.findtext("dealYear") or "").strip(), (it.findtext("dealMonth") or "").strip()
    return f"{y}-{int(m):02d}" if y and m.isdigit() else ""


def _day_of(it) -> int:
    try:
        day = int((it.findtext("dealDay") or "").strip())
        return day if 1 <= day <= 31 else 0
    except ValueError:
        return 0


def comparison_evidence(trades: list[dict], *, asof: date | None = None, months=6) -> dict:
    """Same-area brokered sales. Listing books may retain a longer sample for explicit fallback."""
    today = asof or today_kst()
    anchor = today.year * 12 + today.month
    recent = []
    for t in trades:
        try:
            y, m = (int(x) for x in t["ym"].split("-"))
        except (AttributeError, KeyError, ValueError):
            continue
        if 1 <= m <= 12 and 0 <= anchor - (y * 12 + m) < months:
            recent.append(t)
    direct = [t for t in recent if t.get("dealing") == "직거래"]
    usable = [t for t in recent if t.get("dealing") == "중개거래"]
    unknown = len(recent) - len(usable) - len(direct)
    if not usable:
        return {"상태": "거래유형미상" if unknown else "직거래만" if direct else "최근거래없음",
                "건수": 0, "거래유형미상건수": unknown,
                "중앙값": None, "최저": None, "최고": None,
                "직거래제외": len(direct), "층미통제": True, "층별표본": [],
                "기준일": today.isoformat()}
    prices = [t["amt"] for t in usable]
    floors = [t["floor"] for t in usable if t.get("floor") is not None]
    return {"상태": "표본적음" if len(usable) < 3 else "관측",
            "건수": len(usable), "중앙값": round(statistics.median(prices)),
            "최저": round(min(prices)), "최고": round(max(prices)),
            "거래월범위": f"{min(t['ym'] for t in usable)}~{max(t['ym'] for t in usable)}",
            "층범위": [min(floors), max(floors)] if floors else None,
            "층미상건수": len(usable) - len(floors), "층미통제": True,
            "층별표본": [{"층": t.get("floor"), "가격": t["amt"], "거래월": t["ym"],
                      "준공연도": t.get("built"),
                      **({"tower": t["tower"]} if t.get("tower") else {}),
                      **({"area100": area_hundredths(t["area"])} if t.get("area") else {})}
                     for t in usable],
            "거래유형미상건수": unknown,
            "직거래제외": len(direct), "기준일": today.isoformat()}


def fetch_complex(lawd5: str, apt_name: str, key: str,
                  trade_months: int = 24, rent_months: int = 12, *, completed_only=False) -> dict:
    """단지 실거래 종합. {매매추이(월별 평단가)·평형별(매매·전세·전세가율·갭)·요약}."""
    cn = _canon(apt_name)
    if not cn:
        return {}
    window = _recent_yms if completed_only else transaction_months
    months = window(max(trade_months, rent_months))
    trades = _items_parallel(_TRADE, lawd5, key, months[:trade_months])
    rents = _items_parallel(_RENT, lawd5, key, months[:rent_months])
    if window(1)[0] != months[0]:
        raise SourceUnavailable("month_changed")
    return aggregate_many(trades, rents, [apt_name], through=months[0])[apt_name]


def aggregate_many(trades, rents, names, *, through=None):
    """One district index for the same exact-first matching used by interactive reads."""
    def index(rows):
        grouped = {}
        for row in rows:
            canonical = _canon(row.findtext("aptNm") or "")
            if canonical:
                grouped.setdefault(canonical, []).append(row)
        return grouped

    def select(grouped, target):
        if target in grouped:
            return grouped[target]
        if not target:
            return []
        return [it for group in grouped.values() if _match(group[0].findtext("aptNm"), target)
                for it in group]

    sales, leases = index(trades), index(rents)
    month = through or transaction_months(1)[0]
    period = month[:4] + "-" + month[4:]
    results = {}
    open_period = today_kst().strftime("%Y-%m")
    for name in names:
        target = _canon(name)
        sale = select(sales, target)
        # A similar rental name without a shared address is not proof of a matching lease.
        lease = leases.get(target, []) if target in sales else []
        data = _aggregate(name, sale, lease)
        data["through_month"] = period
        # Show the latest filings, but don't score a partially reported month as a trend.
        if period == open_period and data.get("총거래"):
            sealed_sales = [r for r in sale if _ym_of(r) != period]
            sealed_leases = [r for r in lease if _ym_of(r) != period]
            if len(sealed_sales) != len(sale) or len(sealed_leases) != len(lease):
                basis = _aggregate(name, sealed_sales, sealed_leases)
                data["completed_basis"] = {
                    "총거래": basis.get("총거래", 0), "추세pct": basis.get("추세pct"),
                    "최근평단가": basis.get("최근평단가"),
                    "평형별": [{k: p.get(k) for k in ("매매건수", "전세가율")}
                            for p in basis.get("평형별", [])],
                    "매매추이": basis["매매추이"],
                }
        results[name] = data
    return results


def _aggregate(apt_name, trade_items, rent_items, *, comparison_months=6, tower_keys=None):
    identities = {(it.findtext("aptSeq") or "").strip() for it in trade_items}
    identities.discard("")
    addresses = {((it.findtext("umdNm") or "").strip(), (it.findtext("jibun") or "").strip())
                 for it in trade_items + rent_items if it.findtext("umdNm") and it.findtext("jibun")}
    dongs = {(it.findtext("umdNm") or "").strip() for it in trade_items + rent_items}
    dongs.discard("")
    if len(identities) > 1 or len(addresses) > 1 or len(dongs) > 1:
        return {"단지명": apt_name, "status": "ambiguous", "identity_status": "ambiguous",
                "message": "같은 이름에 여러 단지·주소가 연결됩니다. 정확한 주소를 확인하기 전 가격을 합치지 않습니다.",
                "매매추이": [], "평형별": [], "schema_version": SCHEMA_VERSION}
    identity_confirmed = bool(identities or addresses)
    trades: list[dict] = []
    for it in trade_items:
        area, amt = _amt(it, "excluUseAr"), _amt(it, "dealAmount")
        if not area or not 0.05 <= area <= 2000 or not amt or amt <= 0:
            continue
        try:
            floor = int((it.findtext("floor") or "").strip())
            if not 1 <= floor <= 200:
                floor = None
        except ValueError:
            floor = None
        year = (it.findtext("buildYear") or "").strip()
        month = _ym_of(it)
        built = int(year) if re.fullmatch(r"[0-9]{4}", year) else 0
        if not month or not month[:4].isdigit() or not 1900 <= built <= int(month[:4]):
            built = None
        trades.append({"built": built, "ym": month, "day": _day_of(it), "area": area, "amt": amt,
                       "tower": tower_keys.get(it) if tower_keys else None,
                       "floor": floor, "dealing": (it.findtext("dealingGbn") or "").strip(),
                       "pyeong": round(area / _PYEONG), "ppy": amt / (area / _PYEONG)})
    rents: list[dict] = []
    for it in rent_items:
        mr = _amt(it, "monthlyRent")
        if mr != 0:  # 전세만 (월세 제외)
            continue
        area, dep = _amt(it, "excluUseAr"), _amt(it, "deposit")
        if not area or not 0.05 <= area <= 2000 or not dep or dep <= 0:
            continue
        rents.append({"ym": _ym_of(it), "day": _day_of(it), "area": area, "pyeong": round(area / _PYEONG), "deposit": dep})
    if not trades:
        return {"단지명": apt_name, "매매추이": [], "평형별": [], "거래없음": True,
                "schema_version": SCHEMA_VERSION, "source_id": "molit_aggregate"}

    # 월별 평균 평단가(전체 추이)
    by_ym: dict = {}
    for t in trades:
        if t["ym"]:
            by_ym.setdefault(t["ym"], []).append(t["ppy"])
    추이 = [{"ym": k, "평단가": round(sum(v) / len(v)), "건수": len(v)} for k, v in sorted(by_ym.items())]

    # 평형별 집계 (최근 매매 + 전세 → 전세가율·갭)
    def _recent(rows, kk):
        return sorted(rows, key=lambda r: (r["ym"], r.get("day", 0)))[-1][kk] if rows else None

    by_area, rents_by_area = defaultdict(list), defaultdict(list)
    for trade in trades:
        by_area[area_group(trade["area"])].append(trade)
    for lease in rents:
        rents_by_area[area_group(lease["area"])].append(lease)
    평형별 = []
    for area, ts in sorted(by_area.items()):
        py = round(area / _PYEONG)
        rs = rents_by_area.get(area, [])
        recent_amt = _recent(ts, "amt")
        recent_dep = _recent(rs, "deposit")
        def month_index(ym):
            year, month = map(int, ym.split("-"))
            return year * 12 + month
        trade_ym = max((t["ym"] for t in ts), default="")
        rent_ym = max((r["ym"] for r in rs), default="")
        comparable = bool(trade_ym and rent_ym and abs(month_index(trade_ym)-month_index(rent_ym)) <= 3)
        if not comparable:
            recent_dep = None
        jeonse_ratio = round(recent_dep / recent_amt * 100) if (recent_amt and recent_dep) else None
        평형별.append({
            "평형": py, "전용㎡": area,
            "최근매매": recent_amt and round(recent_amt), "평단가": round(sum(t["ppy"] for t in ts) / len(ts)),
            "매매건수": len(ts), "최근전세": recent_dep and round(recent_dep),
            "비교거래": (comparison_evidence(ts, months=comparison_months) if identity_confirmed else
                       {"상태": "단지미확인", "건수": 0, "중앙값": None, "층미통제": True}),
            "전세가율": jeonse_ratio, "갭": (recent_amt and recent_dep) and round(recent_amt - recent_dep),
            "비교기준": "전용면적 0.1㎡ 반올림 일치·최근 거래월 차이 3개월 이내; 층·상태는 미통제",
            "비교가능": comparable, "매매기준월": trade_ym, "전세기준월": rent_ym,
        })
    평형별.sort(key=lambda x: x["평형"])

    last = 추이[-1]["평단가"] if 추이 else None
    first = 추이[0]["평단가"] if 추이 else None
    return {
        "단지명": apt_name, "매매추이": 추이, "평형별": 평형별, "schema_version": SCHEMA_VERSION,
        "trade_dong": next(iter(dongs)) if len(dongs) == 1 else None,
        "apt_seq": next(iter(identities), None),
        "exact_name": bool(trade_items) and all(
            _canon(it.findtext("aptNm") or "") == _canon(apt_name) for it in trade_items),
        "identity_status": "single_observed" if identity_confirmed else "unverified",
        "source_id": "molit_aggregate",
        "최근평단가": last, "총거래": len(trades),
        "추세pct": round((last / first - 1) * 100, 1) if (first and last) else None,
        "기간": f"{추이[0]['ym']}~{추이[-1]['ym']}" if 추이 else None,
    }
