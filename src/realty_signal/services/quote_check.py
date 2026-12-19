"""사용자 입력 호가와 동일 단지·전용면적의 관측 거래분포 비교.

호가는 사용자가 입력한 별도 사실이며 국토부 비교거래 표본에 합치지 않는다.
가격 차이는 거래 조건·층·집 상태가 다른 관측값과의 산술 차이일 뿐 할인율/적정가가 아니다.
"""

from __future__ import annotations

from datetime import date
from math import isfinite
import re
from statistics import median as median_of, quantiles

from realty_signal.area import area_group, area_hundredths
from realty_signal.services import price_adjustment
from realty_signal.services.price_adjustment import select_window
from realty_signal.time_kst import today_kst

VERSION = "same-area-brokered-v15"
MAX_SOURCE_AGE_DAYS = 7


def validate_input(asking: float, exclusive_m2: float) -> tuple[float, float]:
    """원천 조회 전에 잘못된 입력을 거른다."""
    try:
        if isinstance(asking, bool) or isinstance(exclusive_m2, bool):
            raise ValueError
        asking, exclusive_m2 = float(asking), float(exclusive_m2)
    except (TypeError, ValueError):
        raise ValueError("호가와 전용면적을 숫자로 입력해 주세요") from None
    if not all(isfinite(v) and v > 0 for v in (asking, exclusive_m2)):
        raise ValueError("호가와 전용면적은 0보다 큰 유한한 숫자여야 합니다")
    return asking, exclusive_m2


def validate_floor(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        floor = float(value)
    except (TypeError, ValueError):
        raise ValueError("층은 1 이상의 정수로 입력해 주세요") from None
    if not isfinite(floor) or floor != int(floor) or not 1 <= floor <= 200:
        raise ValueError("층은 1~200 사이의 정수로 입력해 주세요")
    return int(floor)


def _price_band(rows: list[dict], asof: date) -> dict | None:
    """Observed central half, not a prediction interval. Require one reported vintage."""
    if len(rows) < 5:
        return None
    years, months = set(), set()
    for sample in rows:
        year = sample.get("준공연도")
        try:
            month = date.fromisoformat(sample["거래월"] + "-01")
        except (TypeError, KeyError, ValueError):
            return None
        age = (asof.year - month.year) * 12 + asof.month - month.month
        if type(year) is not int or not 1900 <= year <= month.year or not 0 <= age < 6:
            return None
        years.add(year)
        months.add(age)
    if len(years) != 1 or len(months) < 2 or min(months) >= 3:
        return None
    lo, _, hi = quantiles([s["가격"] for s in rows], n=4, method="inclusive")
    return {"하단": lo, "상단": hi, "준공연도": years.pop(), "거래월수": len(months)}


def price_screen(price: dict, listing: dict) -> dict | None:
    """Require both trade and independent asking evidence. No inference of urgency."""
    band = price.get("가격대")
    # One provider complex can span several official complexes on the same
    # parcel. Its other asks cannot independently corroborate a price screen.
    if (not band or price.get("mixed_area") or price.get("match_method") in ("building_apt_seq", "parcel_area_apt_seq")
            or (price.get("비교개월") or 0) > 6 or price.get("상태") != "관측비교" or not price.get("입력층")
            or listing.get("region_identity_status") != "matched"
            or not listing.get("collected_at") or not listing.get("complex_source_id")
            or any(listing.get(k) for k in ("stale", "source_conflict", "refresh_due",
                                            "refresh_failed", "degraded", "preserved"))):
        return None
    ask = listing.get("asking_manwon")
    if price.get("match_method") in ("registry_alias", "project_history"):
        return None
    if not ask or ask >= band["하단"] or ask * 100 > price["중앙값"] * 95:
        return None
    peers = listing.get("asking_comparison") or {}
    cut = listing.get("price_reduction") or {}
    reasons = []
    if (peers.get("상태") == "관측비교" and peers.get("표본수", 0) >= 3
            and peers.get("공급사") == listing.get("source") and peers.get("중앙값")
            and ask * 100 <= peers["중앙값"] * 97):
        reasons.append("다른 호가 중앙값보다 3% 이상 낮음")
    if (cut.get("상태") == "수집호가인하관측" and cut.get("현재호가") == ask
            and cut.get("이전호가") and ask * 100 <= cut["이전호가"] * 97):
        reasons.append("이 매물의 이전 호가보다 3% 이상 하락")
    return {"candidate": True, "reasons": reasons} if reasons else None


def ambiguous_identity(detail) -> bool:
    return isinstance(detail, dict) and "ambiguous" in (detail.get("status"), detail.get("identity_status"))


def _other_floor_reference(comp, asof):
    """Actual six-month range only. Never compute a gap, ranking or candidate from it."""
    samples = []
    for trade in comp.get("층별표본") or []:
        month = date.fromisoformat(trade["거래월"] + "-01")
        age = (asof.year - month.year) * 12 + asof.month - month.month
        if (0 <= age < 6 and type(trade.get("층")) is int and 1 <= trade["층"] <= 200
                and type(trade.get("가격")) in (int, float) and isfinite(trade["가격"]) and trade["가격"] > 0
                and type(trade.get("준공연도")) is int and 1900 <= trade["준공연도"] <= month.year):
            samples.append(trade)
    if len(samples) < 3 or len({t["준공연도"] for t in samples}) != 1:
        return {}
    prices = [t["가격"] for t in samples]
    floors = [t["층"] for t in samples]
    return {"전체층참고": {"건수": len(samples), "최저": min(prices), "최고": max(prices),
                        "층범위": [min(floors), max(floors)], "기준일": asof.isoformat()}}


def assess(detail: dict, *, asking: float, exclusive_m2: float, floor: int | None = None,
           samples: list[dict] | None = None, adjustment_code: str | None = None) -> dict:
    """관측 비교는 3건 이상으로 제한하고 별도 추정 범위를 구분한다."""
    asking, exclusive_m2 = validate_input(asking, exclusive_m2)
    floor = validate_floor(floor)

    base = {"입력호가": round(asking), "전용㎡": area_group(exclusive_m2),
            "source_id": "molit_aggregate", "price_kind": "user_entered_asking",
            "비교기준": "동일 단지·전용면적 0.1㎡·최근 6개월 중개거래; 층·상태·시점 미보정" if floor is None
                    else "동일 단지·전용면적 0.1㎡·최근 6개월 중개거래·입력 층 ±2층; 상태·시점 미보정",
            "입력층": floor,
            "안내": ["호가는 사용자가 입력한 값이며 공공 실거래에 섞지 않습니다.",
                   "거래가격 차이는 할인율·적정가·실투자금·매수 권고가 아닙니다."]}

    def hold(reason: str) -> dict:
        return {**base, "상태": "보류", "이유": reason, "중앙값": None,
                "호가차액": None, "호가차이율": None, "표본수": 0}

    from realty_signal.ingest.complex import SCHEMA_VERSION
    if ambiguous_identity(detail):
        reason = {
            "provider_conflict": "한방의 같은 단지번호에 서로 다른 주소나 단지명이 있어요.",
            "parcel_unresolved": "이 지번의 거래가 어느 단지에 속하는지 구분하기 어려워요.",
            "name_id_conflict": "단지명으로 찾은 단지번호와 주소로 찾은 단지번호가 달라요.",
            "parcel_mismatch": "단지명은 같지만 매물과 국토부 실거래의 지번이 달라요.",
        }.get(detail.get("identity_reason"), "같은 이름에 여러 단지나 주소가 있어 거래를 합치지 않았습니다.")
        return {**hold(reason), "evidence_status": "ambiguous"}
    if detail.get("through_month") and detail["through_month"] != today_kst().strftime("%Y-%m"):
        return hold("이번 달 실거래가 갱신되면 비교할 수 있습니다.")
    if detail.get("schema_version", SCHEMA_VERSION) != SCHEMA_VERSION:
        return hold("거래유형을 구분한 최신 실거래를 다시 확인해 주세요.")
    months = detail.get("history_months") if detail.get("price_only") or detail.get("status") == "no_exact_trade" else None
    if type(months) is not int or not 1 <= months <= 12:
        months = 6
    if detail.get("status") == "no_exact_trade":
        return {**hold(f"최근 {months}개월 자료에서 같은 단지로 확인된 거래를 찾지 못했습니다."),
                "evidence_status": "no_exact_trade"}
    if detail.get("status") == "unavailable":
        return hold("이 단지의 실거래 자료가 아직 준비되지 않았습니다.")
    if detail.get("status") in {"failed", "stale"} or detail.get("degraded"):
        return hold("단지 실거래 원천이 지연되거나 식별이 불명확합니다.")
    if detail.get("exact_name") is False and not detail.get("verified_seq"):
        return hold("단지명이 정확히 일치하지 않아 실거래를 연결하지 않았습니다.")
    if detail.get("identity_status") != "single_observed":
        return hold("단지 주소·식별자를 확인하기 전에는 가격을 연결하지 않습니다.")
    row = next((p for p in detail.get("평형별") or []
                if p.get("전용㎡") is not None and area_group(p["전용㎡"]) == base["전용㎡"]), None)
    if row is None:
        return hold("같은 전용면적의 거래 표본이 없습니다.")
    comp = row.get("비교거래") or {}
    thin = comp.get("상태") == "표본적음" and comp.get("건수") == 2 and len(comp.get("층별표본") or []) == 2
    if not thin and (comp.get("상태") != "관측" or (comp.get("건수") or 0) < 3):
        return {**hold(f"최근 {months}개월 비교거래가 3건 미만이거나 거래유형이 확인되지 않습니다."),
                "표본수": comp.get("건수") or 0}
    try:
        asof = date.fromisoformat(comp["기준일"])
    except (KeyError, TypeError, ValueError):
        return hold("비교거래의 산정 기준일을 확인할 수 없습니다.")
    if not 0 <= (today_kst() - asof).days <= MAX_SOURCE_AGE_DAYS:
        return hold("비교거래 근거가 갱신되지 않았습니다.")
    observed = comp
    band = None
    adjusted = sparse = None
    rows = comp.get("층별표본") or []
    if detail.get("observations_only"):
        size = area_hundredths(exclusive_m2)
        rows = [t for t in rows if t.get("area100") == size]
        if not floor or len(rows) < 3:
            return hold("같은 차수·세부 면적에서 비교할 수 있는 거래가 부족합니다.")
    if floor and detail.get("price_only") and detail.get("apt_seq"):
        # Original nearby observed prices and their samples remain independently auditable.
        size = area_hundredths(exclusive_m2)
        if any(t.get("area100") is not None and t["area100"] != size for t in rows):
            base["mixed_area"] = True
        if (not detail.get("observations_only") and adjustment_code
                and adjustment_code == detail.get("district_code")
                and (detail.get("verified_seq") or detail.get("range_only"))):
            try:
                args = (rows, exclusive_m2, floor, asof, months,
                        price_adjustment.district_factors(today_kst()).get(adjustment_code))
                ref = None if detail.get("range_only") else price_adjustment.reference(*args)
                if not ref:
                    sparse = price_adjustment.reference(*args, sparse=True)
                    if sparse and detail.get("range_only"):
                        sparse["missing_parcel"] = True
            except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
                ref = None  # A broken optional index must not hide the observed comparison.
            if ref and ref["price"] > 0:
                adjusted = {**ref, "gap_pct": round(100 * (asking / ref["price"] - 1), 1)}
    if thin:
        result = {**hold(f"최근 {months}개월 비교거래가 3건 미만이거나 거래유형이 확인되지 않습니다."), "표본수": 2}
        if sparse:
            result.update(sparse=sparse, 비교기준일=comp["기준일"])
        return result
    if floor is not None or months != 6:
        rows = [t for t in rows if (floor is None or
                (type(t.get("층")) is int and 1 <= t["층"] <= 200 and abs(t["층"] - floor) <= 2))
                and type(t.get("가격")) in (int, float) and isfinite(t["가격"]) and t["가격"] > 0]
        if detail.get("exact_name") is True or detail.get("verified_seq"):
            try:
                rows, window = select_window(rows, asof, months=months)
            except (KeyError, TypeError, ValueError):
                return hold("거래월을 확인한 뒤 다시 비교해 주세요.")
            if floor is None and window > 6:
                return hold("층 정보가 없어 6개월보다 오래된 거래는 비교하지 않습니다.")
            base["비교개월"] = window
            basis = f"{floor}층 기준 위아래 2층" if floor is not None else "전체 층"
            scope = "같은 차수·세부 면적(0.01㎡)" if detail.get("observations_only") else "같은 단지·전용면적(0.1㎡)"
            base["비교기준"] = f"{scope} · {basis} · 최근 {window}개월 중개거래"
        if len(rows) < 3:
            reference = (_other_floor_reference(comp, asof) if floor and detail.get("price_only")
                         and not detail.get("observations_only") else {})
            if adjusted:
                reference.update(adjusted=adjusted, 비교기준일=comp["기준일"])
            elif sparse:
                reference.update(sparse=sparse, 비교기준일=comp["기준일"])
            reason = ("같은 층대의 최근 6개월 거래가 없어 과거 가격만으로 비교하지 않습니다."
                      if not rows and months > 6 and base.get("비교개월") == 6 else
                      "입력 층 ±2층의 최근 비교거래가 3건 미만입니다. 전체 층 결과로 대신하지 않습니다.")
            return {**hold(reason), "표본수": len(rows), **reference}
        years = {t["준공연도"] for t in rows if type(t.get("준공연도")) is int}
        if len(years) > 1:
            return hold("준공연도가 다른 거래가 섞여 있어 같은 연식의 가격을 확인해야 합니다.")
        if base.get("비교개월", 6) > 6:
            if not detail.get("apt_seq") or not all(type(t.get("준공연도")) is int for t in rows):
                return hold("과거 거래의 단지번호와 준공연도가 모두 확인돼야 기간을 넓힐 수 있습니다.")
            base["historical_reference"] = True
        elif floor is not None and base.get("비교개월") and not base.get("mixed_area"):
            band = _price_band(rows, asof)
        prices = [t["가격"] for t in rows]
        observed = {"중앙값": median_of(prices), "최저": min(prices), "최고": max(prices),
                    "건수": len(rows), "거래월범위": f"{min(t['거래월'] for t in rows)}~{max(t['거래월'] for t in rows)}"}
    median = observed.get("중앙값")
    if type(median) not in (int, float) or not isfinite(median) or median <= 0:
        return hold("비교거래 중앙값이 유효하지 않습니다.")
    if samples is not None:
        samples.extend(rows)
    if adjusted:
        base["adjusted"] = adjusted
    diff = asking - median
    return {**base, "상태": "관측비교", "이유": None,
            "중앙값": round(median), "범위": [observed.get("최저"), observed.get("최고")],
            "표본수": observed["건수"], "거래월범위": observed.get("거래월범위"),
            "호가차액": round(diff), "호가차이율": round(diff / median * 100, 1),
            "층미통제": floor is None, "가격대": band, "거래유형미상건수": comp.get("거래유형미상건수") or 0,
            "비교기준일": comp["기준일"]}


def _same_locality(listed: str, observed: str) -> bool:
    """Hanbang can stop at 읍/면 while MOLIT also supplies a space-separated 리."""
    if not isinstance(listed, str) or not isinstance(observed, str):
        return False
    listed, observed = listed.strip(), observed.strip()
    if listed == observed:
        return True
    if not re.fullmatch(r"[가-힣0-9]+[읍면]", listed):
        return False
    parts = observed.split()
    return (len(parts) == 2 and parts[0] == listed
            and bool(re.fullmatch(r"[가-힣0-9]+리", parts[1])))


def _recover_rounded_area(detail, result, area, floor, asking, code):
    """84.949 and 84.95 share a fine key but can fall into different 0.1 m² buckets."""
    if (not code or code != detail.get("district_code") or not detail.get("verified_seq")
            or not detail.get("price_only") or not detail.get("apt_seq") or not floor
            or result.get("adjusted") or result.get("sparse") or result.get("상태") != "보류"
            or result.get("evidence_status") or detail.get("identity_status") != "single_observed"
            or detail.get("status") or detail.get("degraded") or not detail.get("through_month")):
        return
    from realty_signal.ingest.complex import current_summary
    if not current_summary(detail):
        return
    size = area_hundredths(area)
    if size % 10 != 5:
        return
    rows, dates, groups, years = [], set(), set(), set()
    adjacent = {area_group(size/100), area_group((size-1)/100)}
    for block in detail.get("평형별") or []:
        key = area_group(block["전용㎡"])
        if key not in adjacent:
            continue
        comp = block["비교거래"]
        samples = comp.get("층별표본") or []
        if comp.get("상태") not in ("관측", "표본적음") or len(samples) != comp.get("건수"):
            continue
        for t in samples:
            if t.get("area100") == size:
                years.add(t.get("준공연도"))
                dates.add(comp["기준일"])
                groups.add(key)
                rows.append(t)
    if (len(rows) < 2 or len(dates) != 1 or len(years) != 1 or None in years
            or groups == {area_group(area)}):
        return
    asof = date.fromisoformat(next(iter(dates)))
    if not 0 <= (today_kst() - asof).days <= MAX_SOURCE_AGE_DAYS:
        return
    args = (rows, area, floor, asof, detail["history_months"],
            price_adjustment.district_factors(today_kst()).get(code))
    ref = price_adjustment.reference(*args)
    if ref and ref["price"] > 0:
        result["adjusted"] = {**ref, "gap_pct": round(100 * (asking/ref["price"] - 1), 1)}
    else:
        band = price_adjustment.reference(*args, sparse=True)
        if not band:
            return
        result["sparse"] = band
    result.update(rounded_area=True, 비교기준일=asof.isoformat(), 이유="0.01㎡ 기준으로 대조한 거래만 추정에 사용했어요.")


def _recover_history(detail, result, area, floor, code):
    from realty_signal.ingest.complex import current_summary

    months = detail.get("available_months")
    missing_lot = detail.get("range_only")
    if (not months or not code or code != detail.get("district_code") or not current_summary(detail)
            or not detail.get("price_only") or not (detail.get("verified_seq") or missing_lot)
            or not detail.get("apt_seq")
            or detail.get("status") or detail.get("degraded") or not floor or result.get("evidence_status")
            or detail.get("identity_status") != "single_observed"
            or result.get("상태") != "보류" or result.get("adjusted") or result.get("sparse")):
        return
    rows, dates = [], set()
    for block in detail["평형별"]:
        evidence = block["비교거래"]
        dates.add(evidence["기준일"])
        if len(evidence["층별표본"]) != evidence["건수"]:
            return
        rows.extend(evidence["층별표본"])
    if len(dates) != 1:
        return
    asof = date.fromisoformat(dates.pop())
    if not 0 <= (today_kst() - asof).days <= MAX_SOURCE_AGE_DAYS:
        return
    for item in detail.get("older_sales", ()):
        if len(item) not in (5, 6):  # version 6 has no tower key
            return
        month, level, price, year, size = item[:5]
        rows.append({"거래월": month, "층": level, "가격": price, "준공연도": year, "area100": size,
                     "tower": item[5] if len(item) == 6 else None})
    factors = price_adjustment.district_factors(today_kst()).get(code)
    band = price_adjustment.local_band(rows, area, floor, asof, months, factors, tower=detail.get("_target_tower"))
    if not band and detail.get("verified_seq"):
        args = rows, area, floor, asof, months, factors
        band = (price_adjustment.supported_band(*args)
                or price_adjustment.checked_floor_band(*args, tower=detail.get("_target_tower")))
    if band and detail.get("alternative_address"):
        if band["first"] == band["last"] or price_adjustment._age(band["last"], asof) >= 12:
            return
        if detail.get("registry_only"):
            if band["similar"] or band["count"] < 3 or price_adjustment._age(band["last"], asof) >= 6:
                return
            band["registry_name"] = True
        if detail.get("rounded_signature"):
            band["rounded_signature"] = True
        if detail.get("prefix_differs"):
            if band["similar"] or band["count"] < 3:
                return
            band["prefix_differs"] = True
        band["address_check"] = detail["alternative_address"]
    elif band and missing_lot:
        if band["similar"] or band["first"] == band["last"] or price_adjustment._age(band["last"], asof) >= 9:
            return
        band["missing_parcel"] = True
    if band:
        basis = "유사 전용면적" if band["similar"] else "동일 세부 면적"
        if band.get("support") in {"pooled", "adjacent_size", "corroborated"}:
            basis = "다른 평형 환산"
        identity = "단지 후보" if band.get("address_check") else "동일 단지"
        method = "인근 층 · 시점 보정" if floor > 30 else "층과 시점 보정"
        result.update(sparse=band, 비교기준일=asof.isoformat(),
                      비교기준=f"{identity} · {basis} · 최근 {band['months']}개월 중개거래 · {method}",
                      이유="비교할 거래가 드물어 범위만 추정했어요.")
    elif not price_adjustment.floor_factor(floor):
        result["hold_group"] = "floor"
    else:
        size = area_hundredths(area)
        count = sum(price_adjustment._close_area(size, r.get("area100")) for r in rows)
        result["hold_group"] = "no_sales" if not count else "one_sale" if count == 1 else "quality"


def assess_listing(detail: dict, listing: dict, *, samples: list[dict] | None = None) -> dict:
    """Shared listing/report contract; never treat a collected asking price as user input."""
    meta = {"comparison_version": VERSION, "price_kind": "source_asking",
            "source_id": "molit_aggregate", "안내": [
                "수집 호가는 공공 실거래 표본에 섞지 않습니다.",
                "거래가격 차이는 할인율·적정가·매수 권고가 아닙니다."]}
    def held(reason):
        return {**meta, "상태": "보류", "이유": reason, "표본수": 0,
                "중앙값": None, "호가차액": None, "호가차이율": None}

    if listing.get("kind") not in {"일반매물", "급매", "찐매물"}:
        return {**held("매매 호가가 아닌 가격은 같은 방식으로 비교하지 않습니다."),
                "price_kind": "non_sale_price"}
    if listing.get("source_conflict") or listing.get("region_identity_status") == "held":
        return held("매물의 단지·지역·면적 식별을 먼저 확인해야 합니다.")
    if (not ambiguous_identity(detail) and listing.get("dong") and detail.get("trade_dong")
            and not _same_locality(listing["dong"], detail["trade_dong"])):
        return {**held("매물과 실거래의 읍·면·동이 달라 가격을 연결하지 않았습니다."),
                "evidence_status": "locality_mismatch"}
    if listing.get("stale"):
        return held("지난 수집 호가입니다. 현재 호가를 확인한 뒤 비교하세요.")
    try:
        asking, area = validate_input(listing.get("asking_manwon"), listing.get("exclusive_m2"))
    except ValueError:
        return held("호가 또는 전용면적이 없어 실거래와 비교할 수 없습니다.")
    try:
        floor = validate_floor(listing.get("floor"))
    except ValueError:
        return held("층 정보가 잘못되어 같은 층대의 거래와 비교할 수 없습니다.")
    try:
        trusted = (listing.get("source") == "hanbang" and listing.get("region_identity_status") == "matched"
                   and not any(listing.get(k) for k in ("preserved", "refresh_due", "refresh_failed", "degraded")))
        result = assess(detail, asking=asking, exclusive_m2=area, floor=floor, samples=samples,
                        adjustment_code=listing.get("region_code") if trusted else None)
    except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
        return held("비교거래 자료의 형식을 확인할 수 없습니다. 리포트에서 자료를 다시 확인하세요.")
    if detail.get("observations_only") and result.get("상태") == "보류":
        result["hold_group"] = "quality"
    if trusted and not listing.get("location_conflict") and not detail.get("observations_only"):
        try:
            _recover_rounded_area(detail, result, area, floor, asking, listing.get("region_code"))
            _recover_history(detail, result, area, floor, listing.get("region_code"))
            alternative = detail.get("_range_candidate")
            if (alternative and result.get("상태") == "보류"
                    and not result.get("adjusted") and not result.get("sparse")):
                estimate = held("단지와 주소를 다시 확인해 주세요.")
                _recover_history(alternative, estimate, area, floor, listing.get("region_code"))
                if estimate.get("sparse"):
                    estimate.update(입력층=floor, 입력호가=asking, match_method="area_signature",
                                    history_months=alternative["available_months"], evidence_status="address_check",
                                    이유="법정동·단지명·면적을 대조했어요. 주소 확인 전에는 추정 범위만 보세요.")
                    return estimate
            if detail.get("verified_seq") and detail.get("registry"):
                verified = detail["registry"]
                from realty_signal.services import parcel_registry
                if parcel_registry.current(verified):
                    result["registry"] = {k: verified[k] for k in ("asof", "checked")}
                    if verified.get("road"):
                        result["registry"]["road"] = True
        except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
            pass  # Optional cross-bucket check must preserve the original decision.
    if detail.get("price_only"):
        result.setdefault("evidence_status", "district_checked")
        result["match_method"] = ("name_dong_area" if result.get("sparse", {}).get("missing_parcel")
                                  else detail.get("match_method"))
    if detail.get("history_months"):
        result["history_months"] = detail.get("available_months") or detail["history_months"]
    if (result.get("상태") == "보류" and not result.get("adjusted") and not result.get("sparse")
            and (result.get("evidence_status") in {"ambiguous", "locality_mismatch", "no_exact_trade"}
                 or (detail.get("price_only") and not detail.get("verified_seq")))):
        result["hold_group"] = "identity"
    return {**result, **meta}
