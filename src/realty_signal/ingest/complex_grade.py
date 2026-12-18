"""단지단위 급지 — 국토부 실거래 단지별 평단가로 '지역 내 상급/하급'을 산출.

baroezip 급지지도가 하던 일을 우리 공공데이터(국토부 실거래)로 합법 재현한다.
시군구(LAWD 5자리) 내 단지별 평단가 분포를 만들고, 단지가 지역 내 몇 % 상위인지
→ 급지 1~5(1=최상급)로 매핑한다. 시군구 평단가 급지(regime)와 직교하는 '미시 급지'.
"""

from __future__ import annotations

from collections import defaultdict
from math import isfinite
import statistics

from realty_signal.auction import _recent_yms
from realty_signal.ingest.complex import _canon, _TRADE as _BASE, _PYEONG


def _collect(lawd5: str, key: str, months: int = 6) -> list[tuple[str, float]]:
    """Rank only unambiguous complexes and valid prices from the requested district."""
    from realty_signal.ingest.complex import _items, SourceUnavailable

    grouped = defaultdict(list)
    identities = defaultdict(set)
    addresses = defaultdict(set)
    labels = {}
    for ym in _recent_yms(months):
        for it in _items(_BASE, lawd5, key, ym):
            if (it.findtext("sggCd") or lawd5).strip() != lawd5:
                raise SourceUnavailable("inconsistent_district")
            label = (it.findtext("aptNm") or "").strip()
            name = _canon(label)
            if not name:
                continue
            seq = (it.findtext("aptSeq") or "").strip()
            dong = (it.findtext("umdNm") or "").strip()
            lot = (it.findtext("jibun") or "").strip()
            if seq:
                identities[name].add(seq)
            if dong and lot:
                addresses[name].add((dong, lot))
            if not seq and not (dong and lot):
                continue
            try:
                area = float(it.findtext("excluUseAr"))
                amount = int((it.findtext("dealAmount") or "").replace(",", "").strip())
            except (ValueError, TypeError):
                continue
            if not isfinite(area) or not 0.05 <= area <= 2000 or amount <= 0:
                continue
            labels.setdefault(name, label)
            grouped[name].append(amount / (area / _PYEONG))
    rows = [(labels[name], statistics.fmean(prices)) for name, prices in grouped.items()
            if len(identities[name]) <= 1 and len(addresses[name]) <= 1]
    return sorted(rows, key=lambda row: (-row[1], row[0]))


def _grade(pct: float) -> int:
    """상위 백분위(0=최상) → 급지 1~5."""
    return 1 if pct < 0.10 else 2 if pct < 0.30 else 3 if pct < 0.70 else 4 if pct < 0.90 else 5


def region_grades(lawd5: str, key: str, months: int = 6) -> list[dict]:
    """시군구 단지별 급지 랭킹 — [{단지, 평단가, 급지, 상위, 중앙대비}] (비싼 순)."""
    rows = _collect(lawd5, key, months)
    n = len(rows)
    if not n:
        return []
    med = statistics.median(p for _, p in rows)
    out = []
    rank = 0
    for i, (nm, p) in enumerate(rows):
        if i and p != rows[i - 1][1]:
            rank = i
        out.append({
            "단지": nm, "평단가": round(p), "급지": _grade(rank / n),
            "상위": round(rank / n * 100),
            "중앙대비": round((p / med - 1) * 100) if med else None,
        })
    return out


def grade_in_region(name: str, ranked: list[dict]) -> dict | None:
    """랭킹에서 단지명에 해당하는 급지 항목 찾기 (정규화 매칭)."""
    cn = _canon(name or "")
    if not cn or not ranked:
        return None
    matches = [row for row in ranked if _canon(row["단지"]) == cn]
    return matches[0] if len(matches) == 1 else None


def region_median_pyeong(lawd5: str, key: str, months: int = 6) -> float | None:
    """시군구 단지 평단가 중앙값(만/평) — 청약 분양가 메리트 비교용."""
    rows = _collect(lawd5, key, months)
    if not rows:
        return None
    return round(statistics.median(p for _, p in rows))


def region_trade_prices(lawd5: str, key: str, target_area: int, months: int = 6, *, items=None) -> dict:
    """Reported apartment sales including the open month in one exclusive-area band, not an appraisal.

    The shared MOLIT source excludes cancelled deals. We deliberately do not mix
    59㎡ and 84㎡ apartments or use a listing asking price as a transaction.
    """
    from realty_signal.ingest.complex import _items_parallel, _valid_contract, _ym_of
    from realty_signal.ingest.transaction_source import cancelled
    from realty_signal.time_kst import today_kst, transaction_months

    requested = transaction_months(months)
    today = today_kst()
    monthly = {ym: [] for ym in reversed(requested)}
    strata = {}
    prices: list[int] = []
    observed: list[str] = []
    identities: dict[str, set] = {}
    samples: dict[str, list[int]] = {}
    labels: dict[str, str] = {}
    if items is None:
        items = _items_parallel(_BASE, lawd5, key, requested)
        if transaction_months(1)[0] != requested[0]:
            from realty_signal.ingest.complex import SourceUnavailable
            raise SourceUnavailable("month_changed")
    for it in items:
        try:
            area = float(it.findtext("excluUseAr"))
            amount = int((it.findtext("dealAmount") or "").replace(",", "").strip())
        except (ValueError, TypeError, OverflowError):
            continue
        name = (it.findtext("aptNm") or "").strip()
        normalized = "".join(name.split())
        dong = (it.findtext("umdNm") or "").strip()
        land = (it.findtext("jibun") or "").strip()
        seq = (it.findtext("aptSeq") or "").strip()
        # Include other sizes in the identity check. A name can span two addresses.
        if normalized:
            identities.setdefault(normalized, set()).add((seq, dong, land))
            labels.setdefault(normalized, name)
        if not (abs(area - target_area) <= 5 and amount > 0):
            continue
        prices.append(amount)
        # The map uses a narrower, explicit band than the broad discovery list.
        if (target_area - 1 <= area < target_area + 1
                and (it.findtext("sggCd") or "").strip() == lawd5
                and (it.findtext("dealingGbn") or "").strip() == "중개거래"
                and not cancelled(it)):
            ym = _ym_of(it).replace("-", "")
            if ym in monthly and _valid_contract(it, ym, today):
                monthly[ym].append(amount)
        # Match transaction timing, exact area type, building vintage and floor band.
        # Only aggregate brokered trades. No address or unit-level data leaves this module.
        if int(area) == target_area and (it.findtext("dealingGbn") or "").strip() == "중개거래":
            try:
                built = int(it.findtext("buildYear"))
                floor = int(it.findtext("floor"))
                year, month = int(it.findtext("dealYear")), int(it.findtext("dealMonth"))
                block = requested.index(f"{year:04d}{month:02d}") // 3
            except (ValueError, TypeError):
                pass
            else:
                if 1900 <= built <= year and 0 < floor <= 150:
                    band = 0 if floor <= 3 else 1 if floor <= 10 else 2
                    strata.setdefault(f"{block}:{built // 10}:{band}", []).append(amount)
        if (normalized and (seq or (dong and land))
                and (it.findtext("dealingGbn") or "").strip() == "중개거래"):
            samples.setdefault(normalized, []).append(amount)
        year, month = (it.findtext("dealYear") or "").strip(), (it.findtext("dealMonth") or "").strip()
        if year.isdigit() and month.isdigit():
            observed.append(f"{year}-{int(month):02d}")
    count = len(prices)
    candidates = [
        {"name": labels[name], "dong": next(iter(identities[name]))[1],
         "count": len(values), "median_manwon": round(statistics.median(values))}
        for name, values in samples.items()
        if len(values) >= 3 and len(identities[name]) == 1
    ]
    candidates.sort(key=lambda item: (-item["count"], item["name"]))

    def sample(values):
        return {"count": len(values),
                "median_manwon": round(statistics.median(values)) if len(values) >= 10 else None}

    return {
        "atlas": {**sample([v for values in monthly.values() for v in values]),
                  "monthly": [{"month": ym, **sample(values)} for ym, values in monthly.items()]},
        "complexes": candidates[:5] if count >= 5 else [],
        "status": "ready" if count >= 5 else "insufficient_sample",
        "count": count,
        "median_manwon": round(statistics.median(prices)) if count >= 5 else None,
        "peer_cells": {key: [len(vals), round(statistics.median(vals))]
                       for key, vals in strata.items() if len(vals) >= 3},
        "area_band_m2": [target_area - 5, target_area + 5],
        "through_month": requested[0][:4] + "-" + requested[0][4:],
        "requested_months": [requested[-1], requested[0]],
        "observed_months": [min(observed), max(observed)] if observed else None,
    }
