"""단지 · 저평가 · 비교 · 임장 · 중개."""

from __future__ import annotations

from fastapi import APIRouter, Body, Request

router = APIRouter(tags=["complex"])


def _api():
    from realty_signal import api as app_api
    return app_api


@router.get("/api/complex-grades/{region}")
def complex_grades(region: str):
    return _api().complex_grades(region)


def _atlas_sample(data, months):
    """Expose aggregate fields only. Old, incomplete or mixed cohorts stay blank."""
    def stats(cell):
        count, amount = cell.get("count"), cell.get("median_manwon")
        if type(count) is not int or count < 0:
            return None
        if count >= 10 and (type(amount) is not int or amount <= 0):
            return None
        return {"count": count, "median_manwon": amount if count >= 10 else None}

    sample, bars = stats(data), data.get("monthly")
    if not sample or not isinstance(bars, list) or len(bars) != len(months):
        return None
    series = []
    for ym, cell in zip(months, bars):
        if not isinstance(cell, dict) or cell.get("month") != ym or not (values := stats(cell)):
            return None
        series.append({"month": ym, **values})
    if sum(cell["count"] for cell in series) != sample["count"]:
        return None
    return {**sample, "monthly": series}


@router.get("/api/district-atlas")
def district_atlas(sido: str, area: int):
    """Only prepared public aggregates. No fan-out to MOLIT or household data on a map view."""
    from collections import Counter
    from datetime import datetime
    from fastapi import HTTPException
    from realty_signal import db
    from realty_signal.services import market_data as md
    from realty_signal.services.complex_prefetch import DISTRICT_REFRESH_SECONDS, prices_key
    from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES
    from realty_signal.time_kst import now_kst, transaction_months

    if sido not in {"11", "41", "28"} or area not in {59, 84}:
        raise HTTPException(422, "unsupported map scope")
    months = transaction_months(6)
    kb = md.kb()
    rows = {}
    if kb.identity_verified:
        codes = Counter(str(kb.codes.get(name) or "") for name in kb.regions)
        refs = {prices_key(code[:5], area, months[0]): "kb:" + code
                for code, n in codes.items()
                if n == 1 and len(code) == 10 and code.isdigit() and code.startswith(sido)
                and code.endswith("00000") and code[2:5] != "000" and code[:5] not in INCHEON_RETIRED_CODES}
        # Show dated district snapshots for one preparation cycle. Opening a
        # district still revalidates its more detailed evidence after six hours.
        for key, row in db.kv_get_many(list(refs), max_age=DISTRICT_REFRESH_SECONDS).items():
            if (key in refs and isinstance(row, dict) and row.get("region_id") == refs[key] and row.get("area") == area
                    and row.get("requested_months") == [months[-1], months[0]]
                    and row.get("status") == "ready" and isinstance(row.get("atlas"), dict)):
                sample = _atlas_sample(row["atlas"], months[::-1])
                if sample:
                    try:
                        stamp = now_kst(datetime.fromisoformat(row["computed_at"]))
                    except (KeyError, ValueError, TypeError, OverflowError):
                        continue
                    if 0 <= (now_kst() - stamp).total_seconds() <= DISTRICT_REFRESH_SECONDS:
                        rows[refs[key]] = {**sample, "computed_at": stamp.isoformat()}
    return {"sido": sido, "area": area, "months": list(reversed(months)), "rows": rows}


@router.get("/api/region-trade-prices/{region_ref}")
def region_trade_prices(region_ref: str, area: int = 84):
    return _api().region_trade_prices(region_ref, area)


@router.get("/api/region-asks/{region_ref}")
def region_asks(request: Request, region_ref: str, area: int = 84):
    from fastapi.responses import JSONResponse
    from realty_signal.routes import deps
    from realty_signal.services import listing_refresh, market_data, property_analysis

    def reply(status, items=None):
        return JSONResponse({"status": status, "region_id": region_ref, "area": area, "items": items or []},
                            headers={"Cache-Control": "private, no-store"})

    if not deps.personal_listings_allowed(request):
        return reply("personal_only")
    identity = market_data.current_region_identity(region_ref)
    if area not in (59, 84) or not identity or identity["code"][2:5] == "000":
        return reply("unverified")
    api = _api()
    kinds = set(property_analysis.PRIVATE)
    listing_refresh.schedule(kinds, private_allowed=True)
    rows, _ = api._assembled_listings(kinds, include_private=True)
    items = property_analysis.district_asks(rows, identity, area, api._LISTING_PRICE_MAX_AGE)
    return reply("ready" if items else "no_match", items)


@router.get("/api/undervalued")
def undervalued():
    return _api().undervalued()


@router.get("/api/complex-search")
def complex_search(q: str):
    return _api().complex_search(q)


@router.get("/api/addr-search")
def addr_search(q: str):
    return _api().addr_search(q)


@router.get("/api/complex/{region}/{name}")
def complex_detail(region: str, name: str):
    from datetime import date
    from realty_signal.services.quote_check import MAX_SOURCE_AGE_DAYS
    from realty_signal.time_kst import today_kst

    detail = _api().complex_detail(region, name)
    today = today_kst()

    def usable(row):
        sample = row.get("비교거래") or {}
        try:
            age = (today - date.fromisoformat(sample["기준일"])).days
        except (KeyError, TypeError, ValueError):
            return False
        return (0 <= age <= MAX_SOURCE_AGE_DAYS and sample.get("상태") == "관측"
                and (sample.get("건수") or 0) >= 3 and (sample.get("중앙값") or 0) > 0)

    if (detail.get("identity_status") == "single_observed" and not detail.get("degraded")
            and detail.get("exact_name") is not False
            and detail.get("status") in (None, "ready", "ok") and detail.get("평형별")):
        return {**detail, "평형별": [{**p, "reference_ready": usable(p)} for p in detail["평형별"]]}
    return detail


@router.get("/api/complex/{region}/{name}/asking")
def complex_asking(request: Request, region: str, name: str, region_ref: str):
    from fastapi.responses import JSONResponse
    from realty_signal.routes import deps
    from realty_signal.services import listing_refresh, market_data, property_analysis

    def reply(status, items=None):
        return JSONResponse({"status": status, "items": items or []},
                            headers={"Cache-Control": "private, no-store"})

    if not deps.personal_listings_allowed(request):
        return reply("personal_only")
    identity = market_data.current_region_identity(region_ref)
    if (not identity or identity["name"] != region or identity["code"][2:5] == "000"
            or not name.strip()):
        return reply("unverified")
    api = _api()
    kinds = set(property_analysis.PRIVATE)
    listing_refresh.schedule(kinds, private_allowed=True)
    rows, _ = api._assembled_listings(kinds, include_private=True)
    items = property_analysis.complex_asks(rows, identity["code"][:5], name, api._LISTING_PRICE_MAX_AGE)
    return reply("ready" if items else "no_match", items)


@router.post("/api/complex/{region}/{name}/quote-check")
def complex_quote_check(region: str, name: str, data: dict = Body(...)):
    return _api().complex_quote_check(region, name, data)


@router.get("/api/complex/{region}/{name}/building")
def complex_building(region: str, name: str):
    return _api().complex_building(region, name)


@router.get("/api/complex-backtest")
def complex_backtest_api(request: Request):
    from realty_signal.routes import deps
    if not deps.personal_listings_allowed(request):
        return {"ready": False, "reason": "personal_only"}
    return _api().complex_backtest_api()


@router.post("/api/complex-backtest/run")
def complex_backtest_run(request: Request):
    from realty_signal.routes import deps
    if err := deps.require_admin(request):
        return err
    if not deps.personal_listings_allowed(request):
        return {"ready": False, "reason": "personal_only"}
    return _api().complex_backtest_run(request)


@router.post("/api/compare-recommend")
def compare_recommend_api(request: Request, data: dict = Body(...)):
    return _api().compare_recommend_api(request, data)


@router.post("/api/compare-insight")
def compare_insight_api(request: Request, data: dict = Body(...)):
    return _api().compare_insight_api(request, data)


@router.get("/api/imjang/{region}/{name}")
def imjang_report(region: str, name: str):
    return _api().imjang_report(region, name)


@router.get("/api/agents/{region}/{name}")
def agents_nearby(region: str, name: str):
    return _api().agents_nearby(region, name)
