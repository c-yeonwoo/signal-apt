"""매수 전략 — 결론 · 갈아타기 · 청약 · 급매."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from realty_signal.services.presale_strategy import Strategy

router = APIRouter(tags=["strategy"])


def _api():
    from realty_signal import api as app_api
    return app_api


@router.get("/api/presale")
def presale_list(request: Request):
    from realty_signal import db
    rows = _api().presale_list(request)
    failed = (db.kv_get("presale_fetch_status") or {}).get("ok") is False
    stale = failed or any(r.get("stale") for r in rows)
    return JSONResponse(rows, status_code=503 if failed and not rows else 200, headers={
        "Cache-Control": "private, no-store",
        "X-Presale-Source": "unavailable" if failed and not rows else "stale" if stale else "ready",
    })


@router.get("/api/presale/calendar")
def presale_calendar(request: Request):
    from realty_signal import db
    api = _api()
    rows = api.presale_list(request)
    status = db.kv_get("presale_fetch_status") or {}
    ok = status.get("ok") is True and not any(r.get("stale") for r in rows)
    return JSONResponse({"items": rows, "today": api.today_kst().isoformat(),
                         "source": "ready" if ok else "stale" if rows else "unavailable",
                         "checked_at": status.get("ts") if ok else db.kv_ts("presale_snapshot_v2")},
                        headers={"Cache-Control": "private, no-store"})


def _plan_key(request):
    from realty_signal.routes import deps
    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401)
    return f"private:presale_strategy:{uid}"


@router.get("/api/presale/strategy")
def read_plan(request: Request):
    from realty_signal import db
    return {"plan": db.kv_get(_plan_key(request))}


@router.put("/api/presale/strategy")
def save_plan(request: Request, plan: Strategy):
    from realty_signal import db
    db.kv_set(_plan_key(request), plan.model_dump())
    return {"plan": plan.model_dump()}


@router.delete("/api/presale/strategy")
def clear_plan(request: Request):
    from realty_signal import db
    key = _plan_key(request)
    c = db.conn()
    try:
        with c:
            c.execute("DELETE FROM kv WHERE k=?", (key,))
    finally:
        c.close()
    return {"plan": None}


@router.post("/api/presale/strategy/preview")
def preview_plan(request: Request, plan: Strategy):
    """Read public data without replacing the account's saved search."""
    from realty_signal.services.presale_discovery import discover
    _plan_key(request)
    return discover(plan)


@router.get("/api/presale/strategy/matches")
def plan_matches(request: Request):
    from realty_signal import db
    from realty_signal.services.presale_discovery import discover
    plan = db.kv_get(_plan_key(request))
    if not plan:
        raise HTTPException(404, "저장된 조건이 없습니다.")
    return discover(Strategy.model_validate(plan))


@router.get("/api/presale/location")
def presale_location(request: Request, house: str = Query(pattern=r"^[0-9]{1,20}$"),
                     notice: str = Query(pattern=r"^[0-9]{1,20}$")):
    from realty_signal.services.presale_location import locate
    _plan_key(request)
    return JSONResponse(locate(house, notice), headers={"Cache-Control": "private, no-store"})


@router.get("/api/presale/document")
def presale_document(request: Request, source: Literal["APT", "Remndr", "OPT"],
                     house: str = Query(pattern=r"^[0-9]{1,20}$"),
                     notice: str = Query(pattern=r"^[0-9]{1,20}$"),
                     model: str = Query(pattern=r"^[0-9]{1,10}$")):
    from realty_signal.services.presale_documents import lookup
    _plan_key(request)
    return JSONResponse(lookup(source, house, notice, model), headers={"Cache-Control": "private, no-store"})


@router.get("/api/presale/peers")
def presale_peers(request: Request, house: str = Query(pattern=r"^[0-9]{1,20}$"),
                  notice: str = Query(pattern=r"^[0-9]{1,20}$"), area: int = Query(ge=1, le=500)):
    from realty_signal.services.presale_peers import compare
    _plan_key(request)
    return compare(house, notice, area)


@router.get("/api/presale/{manage_no}/types")
def presale_types(manage_no: str, announcement: str | None = None):
    return _api().presale_types(manage_no, announcement)


@router.get("/api/levers")
def levers(request: Request, price: float | None = None, jeonse: float | None = None,
           contribution: float | None = None, auction_price: float | None = None,
           auction_state: str | None = None):
    """같은 자본의 실거주·갭·경매·재건축. 승자 점수는 없다."""
    from realty_signal import db
    from realty_signal.routes import deps
    from realty_signal.services import levers as board

    for name, value in (("price", price), ("jeonse", jeonse), ("contribution", contribution),
                        ("auction_price", auction_price)):
        if value is not None and value < 0:
            from fastapi import HTTPException
            raise HTTPException(422, f"{name}는 0 이상이어야 합니다.")
    profile = db.profile_get(deps.uid(request)) or {}
    params = _api()._buyer_params(profile)
    return board.compare(params, price=price, jeonse=jeonse, contribution=contribution,
                         auction_price=auction_price, auction_state=auction_state)


class BuyerInputs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    income: float | None = Field(default=None, ge=0)
    rate: float | None = Field(default=None, ge=0, le=1)
    years: int | None = Field(default=None, ge=1, le=50)
    ltv: float | None = Field(default=None, ge=0, le=1)
    pyeong: float | None = Field(default=None, gt=0, le=1000)


class ConclusionInputs(BuyerInputs):
    capital: float | None = Field(default=None, ge=0)
    prefer_strong: bool = True


class TradeupInputs(BuyerInputs):
    current_region: str = Field(min_length=1, max_length=80)
    current_value: float = Field(gt=0)
    loan_balance: float = Field(default=0, ge=0)
    extra_cash: float = Field(default=0, ge=0)


@router.post("/api/conclusion")
def conclusion_post(request: Request, data: ConclusionInputs):
    return conclusion(request, **data.model_dump(exclude_none=True))


@router.post("/api/tradeup")
def tradeup_post(request: Request, data: TradeupInputs):
    return tradeup(request, **data.model_dump(exclude_none=True))


@router.get("/api/conclusion")
def conclusion(request: Request, capital: float | None = None, ltv: float | None = None,
               pyeong: float | None = None, income: float | None = None,
               rate: float | None = None, years: int | None = None,
               prefer_strong: bool = True):
    """매수력 정본 + 통합 매물 추천. capital 없으면 프로필/확정 매수력 사용."""
    return _api().conclusion(
        request, capital=capital, ltv=ltv, pyeong=pyeong, income=income,
        rate=rate, years=years, prefer_strong=prefer_strong)


@router.get("/api/tradeup")
def tradeup(request: Request, current_region: str, current_value: float, loan_balance: float = 0,
            extra_cash: float = 0, ltv: float = 0.7, income: float | None = None,
            rate: float = 0.04, years: int = 30, pyeong: float = 25.7):
    return _api().tradeup(current_region, current_value, loan_balance, extra_cash,
                          ltv, income, rate, years, pyeong, request=request)


@router.get("/api/quicksale")
def quicksale(request: Request):
    from realty_signal.routes import deps
    if not deps.personal_listings_allowed(request):
        return {"ready": False, "state": "personal_only", "listings": [], "reason": "personal_only"}
    return _api().quicksale()


@router.post("/api/quicksale/refresh")
def quicksale_refresh(request: Request, data: dict = Body(default={})):
    from realty_signal.routes import deps
    if err := deps.require_admin(request):
        return err
    if not deps.personal_listings_allowed(request):
        return {"ok": False, "reason": "personal_only"}
    return _api().quicksale_refresh(data)


@router.get("/api/certified")
def certified(request: Request):
    from realty_signal.routes import deps
    if not deps.personal_listings_allowed(request):
        return {"ready": False, "state": "personal_only", "listings": [], "reason": "personal_only"}
    return _api().certified()


@router.post("/api/certified/refresh")
def certified_refresh(request: Request, data: dict = Body(default={})):
    from realty_signal.routes import deps
    if err := deps.require_admin(request):
        return err
    if not deps.personal_listings_allowed(request):
        return {"ok": False, "reason": "personal_only"}
    return _api().certified_refresh(data)


@router.get("/api/general-listings")
def general_listings(request: Request):
    from realty_signal.routes import deps
    if not deps.personal_listings_allowed(request):
        return {"ready": False, "state": "personal_only", "listings": [], "reason": "personal_only"}
    return _api().hanbang()


@router.post("/api/general-listings/refresh")
def general_listings_refresh(request: Request, data: dict = Body(default={})):
    from realty_signal.routes import deps
    if not deps.personal_listings_allowed(request):
        return {"ok": False, "reason": "personal_only"}
    return _api().hanbang_refresh(data)
