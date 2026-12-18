"""2~3개 선택 매물의 동일 기준 비교. 우열 점수 없이 관측과 누락을 나란히 놓는다."""

from __future__ import annotations

from realty_signal.services import property_analysis


def build(rows: list[dict], detail_get, profile: dict | None = None) -> dict:
    if not 2 <= len(rows) <= 3:
        raise ValueError("comparison_requires_two_or_three")
    if any(row.get("유형") not in property_analysis.PRIVATE for row in rows):
        raise ValueError("comparison_requires_sale_listings")
    budget = None
    details: dict[tuple[str, str], dict] = {}
    items = []
    for row in rows:
        region, name = row.get("지역"), row.get("단지명")
        identity = (region, name)
        if region and name and identity not in details:
            try:
                # The comparison must use the same snapshot as the listing report.
                # Never block all columns on a cold 24-month trade and rent fetch.
                details[identity] = detail_get(region, name, cache_only=True) or {}
            except Exception:  # noqa: BLE001 - 해당 단지 가격만 보류
                details[identity] = {"status": "failed", "degraded": True}
        report = property_analysis.build(row, details.get(identity), profile=profile)
        listing, price = report["listing"], report["price"]
        asking, area = listing["asking_manwon"], listing["exclusive_m2"]
        quote_usable = not (listing["stale"] or listing["source_conflict"])
        fit = report["buyer_fit"]
        if fit["status"] in {"within", "above"}:
            budget = fit["budget_manwon"]
        items.append({"listing": listing, "price": price,
                      "asking_per_m2_manwon": round(asking / area, 1) if quote_usable and asking and area else None,
                      "budget_fit": fit["status"],
                      "building": report["building"], "evidence": report["evidence"]})
    warnings = []
    areas = [x["listing"]["exclusive_m2"] for x in items]
    if None in areas or max(areas) - min(areas) > 1:
        warnings.append("전용면적이 달라 총 호가만으로 저렴한 매물을 고를 수 없습니다.")
    dates = {x["listing"]["collected_at"] for x in items}
    if len(dates) > 1 or None in dates:
        warnings.append("매물 수집 시점이 서로 다르거나 확인되지 않았습니다.")
    if any(x["listing"]["stale"] or x["listing"]["source_conflict"] for x in items):
        warnings.append("지난 호가·원천 충돌 가격은 현재 호가 및 ㎡당 호가 비교에서 제외했습니다.")
    prices = [x["price"] for x in items]
    held = sum(1 for p in prices if p.get("상태") != "관측비교" and not p.get("adjusted") and not p.get("sparse"))
    if held:
        warnings.append(f"{held}건은 가격 근거가 부족해 호가 차이를 계산하지 않았습니다.")
    basis = "수집한 매물 호가와 단지별 국토부 중개거래를 비교합니다."
    if any(p.get("sparse") for p in prices):
        basis += " 거래가 드문 단지는 참고 범위만 표시하며 할인율을 계산하지 않습니다."
    bands = [p["sparse"] for p in prices if p.get("sparse")]
    if any(b.get("address_check") for b in bands):
        warnings.append("주소 재확인 표시는 단지 후보의 거래입니다. 매물 지번과 단지명을 확인하세요.")
    if any(b.get("support") in {"adjacent_size", "pooled", "corroborated"} for b in bands):
        basis += " 다른 평형의 거래를 면적에 맞춰 환산한 범위가 있어요. 평면·향이 다를 수 있어요."
    elif any(b.get("similar") for b in bands):
        basis += " 유사 면적 추정 범위는 면적 차이 1% 이내(최대 0.8㎡) 거래를 환산합니다."
    if any(p.get("adjusted") for p in prices):
        basis += " 보정 참고가는 세부 면적이 같은 거래에 층 차이와 KB 지역 가격 변동을 반영한 추정값입니다."
    if any(p.get("mixed_area") and not p.get("adjusted") and p.get("상태") == "관측비교" for p in prices):
        basis += " 유사 면적은 전용면적을 0.1㎡로 반올림할 때 같은 거래입니다."
    if any(x["budget_fit"] == "unknown" for x in items):
        warnings.append("일부 매물은 자금 가정·지역 코드·호가 시점을 확인하지 못해 예산 비교를 보류했습니다.")
    return {"items": items, "budget_manwon": budget, "warnings": warnings,
            "basis": basis,
            "not_compared": ["동·향·수리 상태", "주차·관리비", "현장 출입구·통학 배정", "세금·대출 승인"]}
