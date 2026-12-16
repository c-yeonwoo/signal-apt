"""개인화 — 관심피드 · 동네 리포트 · 체크리스트 · 대출 시나리오."""

from __future__ import annotations

from fastapi import APIRouter, Body, Request, Query

router = APIRouter(tags=["personal"])


@router.get("/api/myfeed")
def myfeed(request: Request):
    from realty_signal import api as app_api
    return app_api.myfeed(request)


@router.get("/api/neighborhood/{region}")
def neighborhood(request: Request, region: str):
    from realty_signal import api as app_api
    return app_api.neighborhood(request, region)


@router.get("/api/neighborhood-compare")
def neighborhood_compare(request: Request, a: str, b: str):
    from realty_signal import api as app_api
    return app_api.neighborhood_compare(request, a, b)


@router.post("/api/checklist/{region}")
def save_checklist(request: Request, region: str, data: dict = Body(...)):
    from realty_signal import api as app_api
    return app_api.save_checklist(request, region, data)


@router.get("/api/loan-scenarios")
def loan_scenarios(request: Request, capital: float | None = None, income: float | None = None,
                   rate: float | None = Query(None, ge=0, le=1), years: int = Query(30, ge=1, le=50),
                   price: float | None = None):
    from realty_signal import api as app_api
    return app_api.loan_scenarios(request, capital, income, rate, years, price)


@router.get("/api/buying-power")
def buying_power_get(request: Request, capital: float | None = None, income: float | None = None,
                     existing_debt_annual: float | None = None, homes: int | None = None,
                     first_time: bool | None = None, region: str | None = None,
                     region_code: str | None = None,
                     regulated: bool | None = None, dispose: bool | None = None,
                     temp_two_home: bool | None = None, big_area: bool | None = None,
                     apply_bangongje: bool | None = None,
                     ltv: float | None = None, rate: float | None = None,
                     rate_type: str | None = None, years: int | None = None,
                     reserve_cash: float | None = None, monthly_budget: float | None = None,
                     clear_monthly_budget: bool = False):
    from realty_signal import api as app_api
    return app_api.buying_power_statement(
        request, capital=capital, income=income, existing_debt_annual=existing_debt_annual,
        homes=homes, first_time=first_time, region=region, region_code=region_code,
        regulated=regulated,
        dispose=dispose, temp_two_home=temp_two_home, big_area=big_area,
        apply_bangongje=apply_bangongje,
        ltv=ltv, rate=rate, rate_type=rate_type, years=years,
        reserve_cash=reserve_cash, monthly_budget=monthly_budget, clear_monthly_budget=clear_monthly_budget)


@router.get("/api/buying-power/scenario")
def price_scenario(request: Request, price: float = Query(ge=0, le=5_000_000),
                   region: str | None = None, region_code: str | None = None,
                   ltv: float | None = Query(None, ge=0, le=1),
                   rate: float = Query(0.04, ge=0, le=1), years: int = Query(30, ge=1, le=50)):
    from realty_signal import api as app_api, buying_power, db
    profile = db.profile_get(app_api._uid(request)) or {}
    name, sido, code, status = (app_api._finance_region_choice(region, region_code)
                                if region or region_code else app_api._default_finance_region(request, profile))
    p = app_api._buyer_params(profile, region=name, ltv=ltv, rate=rate, years=years, sido=sido)
    return {**buying_power.for_price(price, p), "ready": p.capital > 0,
            "안내": buying_power.notes(p, price), "지역식별": status, "지역코드": code}


@router.post("/api/buying-power/confirm")
def buying_power_confirm(request: Request, data: dict = Body(default={})):
    from realty_signal import api as app_api
    return app_api.buying_power_confirm(request, data)


@router.get("/api/shortlist")
def shortlist(request: Request, limit: int = 3, budget: float | None = None):
    from realty_signal import api as app_api
    return app_api.shortlist(request, limit, budget)


@router.get("/api/imjang/course")
def imjang_course(request: Request, on: str | None = None, start: str = "10:00",
                  stop_min: int = 50, limit: int = 3):
    from realty_signal import api as app_api
    return app_api.imjang_course(request, on=on, start=start, stop_min=stop_min, limit=limit)


@router.get("/api/imjang/visits")
def imjang_visits(request: Request, limit: int = 50):
    from realty_signal import api as app_api
    return app_api.imjang_visits(request, limit)


@router.post("/api/imjang/visit")
def imjang_visit_save(request: Request, data: dict = Body(default={})):
    from realty_signal import api as app_api
    return app_api.imjang_visit_save(request, data)


@router.delete("/api/imjang/visit/{visit_id}")
def imjang_visit_delete(request: Request, visit_id: int):
    from realty_signal import api as app_api
    return app_api.imjang_visit_delete(request, visit_id)


@router.get("/api/notify-status")
def notify_status(request: Request):
    """알림이 왜 안 오는지 — 채널별 사유와 조치."""
    from realty_signal.routes import deps
    from realty_signal.services import notify_status as ns

    return ns.status(deps.uid(request))


@router.get("/api/telegram/status")
def telegram_status(request: Request):
    from realty_signal import api as app_api
    return app_api.telegram_status(request)


@router.post("/api/telegram/link")
def telegram_link(request: Request):
    from realty_signal import api as app_api
    return app_api.telegram_link(request)


@router.post("/api/telegram/check")
def telegram_check(request: Request):
    from realty_signal import api as app_api
    return app_api.telegram_check(request)


@router.post("/api/telegram/unlink")
def telegram_unlink(request: Request):
    from realty_signal import api as app_api
    return app_api.telegram_unlink(request)


@router.post("/api/telegram/test")
def telegram_test(request: Request):
    from realty_signal import api as app_api
    return app_api.telegram_test(request)
