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
