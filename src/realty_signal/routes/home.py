"""홈 대시보드 전용 — 이번 주 변화 · 다음 할 일 · 이번 주 이슈.

셋 다 "이번 주"라는 한 가지 시점에 묶여 있어 한 파일에 둔다.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from realty_signal import db
from realty_signal.routes import deps

router = APIRouter(tags=["home"])
log = logging.getLogger("realty_signal.routes.home")

NEWS_WINDOW_DAYS = 7      # 홈은 아카이브가 아니다 — 이번 주치만 본다


@router.get("/api/weekly-change")
def weekly_change(request: Request):
    """지난주 KB 대비 이번 주에 바뀐 것. ★ 관심지역을 앞으로 뺀다."""
    from realty_signal import weekly

    uid = deps.uid(request)
    favs = set(db.actionable_region_favs(uid)) if uid else set()
    try:
        out = weekly.for_user(favs)
        # KB 원시 등급의 재계산 변화는 현재 안전 판정과 다를 수 있다.
        # 캐시된 weekly 행은 수정하지 않고 응답에서만 현재성 확인 결과를 붙인다.
        try:
            from realty_signal import api as app_api
            current = app_api._display_signal_map()
            out["current_check_ready"] = True
        except Exception:  # noqa: BLE001 - 현재 판정 실패 시 과거 등급을 현재 변화로 승격하지 않는다.
            current = {}
            out["current_check_ready"] = False
        for section in ("signals", "mine", "rest"):
            out[section] = [{**row, "current_verified": row.get("to") in {
                "STRONG_BUY", "BUY", "WATCH", "NEUTRAL", "SELL_RISK"}
                and current.get(row.get("region")) == row.get("to")}
                            for row in out.get(section) or []]
        # 배너가 "왜 멈췄는지" 를 말하려면 수집 건강 상태가 같이 와야 한다
        try:
            from realty_signal import api as app_api
            out["kb_fetch"] = app_api.kb_fetch_health()
            if out.get("as_of") and not out.get("kb_window", {}).get("current"):
                out["publication"] = app_api.kb_publication(out["as_of"], app_api.today_kst())
        except Exception:  # noqa: BLE001 — 부가 정보라 실패해도 본문은 낸다
            pass
        # 자리를 비운 동안 놓친 것 — '이번 주 변화' 는 직전 1주만 보므로 따로 계산한다
        if uid:
            out["comeback"] = _comeback_for(
                uid, favs, out.get("as_of"), current if out["current_check_ready"] else None)
            try:
                from realty_signal.services import decision_log
                out["holds"] = decision_log.changes(uid)
            except Exception as exc:  # noqa: BLE001
                log.warning("보류 비교 실패: %s", exc)
                out["holds"] = None
        return out
    except Exception as e:  # noqa: BLE001
        log.error("주간 변화 계산 실패: %s", e)
        # 실패를 '변화 없음'으로 보이게 하면 고장을 몇 주씩 못 본다
        return {"ready": False, "blocked_reason": "주간 변화를 계산하지 못했습니다. 잠시 후 다시 확인해 주세요.",
                "signals": [], "movers": [], "mine": [], "rest": [], "my_movers": []}


def _comeback_for(uid: int, favs: set[str], as_of: str | None,
                  current_signals: dict[str, str] | None = None) -> dict:
    """복귀 브리핑을 계산한다. 기준점 이동은 브라우저의 열람 확인 뒤에 별도 처리한다."""
    from realty_signal.services import comeback, market_data as md

    if not as_of:
        return {"ready": False, "reason": "no_as_of"}
    try:
        kb_dates = sorted({str(d.date()) for d in md.kb().long["date"].unique()})
        out = comeback.compute(uid, favs, as_of, kb_dates, current_signals=current_signals)
    except Exception as e:  # noqa: BLE001
        log.error("복귀 브리핑 실패 uid=%s: %s", uid, e)
        return {"ready": False, "reason": "error", "detail": "복귀 브리핑을 불러오지 못했습니다. 잠시 후 다시 확인해 주세요."}
    return out


@router.post("/api/weekly-change/seen")
def weekly_change_seen(request: Request, data: dict | None = Body(default=None)):
    """브라우저가 주간 카드를 실제로 본 뒤에만 복귀 기준점을 전진한다."""
    from realty_signal.services import comeback, market_data as md

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    as_of = str((data or {}).get("as_of") or "")
    current = str(md.kb().last_date.date())
    if not as_of or as_of != current:
        # 화면이 그려진 뒤 데이터가 갱신됐으면, 새 주차까지 보았다고 처리하면 안 된다.
        return JSONResponse({"ok": False, "reason": "stale_response"}, status_code=409)
    comeback.mark_seen(uid, as_of)
    return {"ok": True, "as_of": as_of}


@router.get("/api/budget-watch")
def budget_watch(request: Request):
    """내 예산 안에 새로 들어온 매물 — 진짜 굿뉴스.

    '새로 들어옴' 을 신규 등장 / 가격 인하 / 매수력 상향으로 **구분해서** 낸다.
    뭉개면 거짓이 된다.
    """
    from realty_signal import api as app_api, buying_power
    from realty_signal.services import budget_watch as bw

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ready": False, "reason": "login_required"}, status_code=401)
    try:
        profile = db.profile_get(uid) or {}
        confirmed = buying_power.validated_confirmed_power(profile)
        if confirmed is None:
            stale = bool((profile.get("매수력") or {}).get("최대매수가"))
            return {"ready": False, "reason": "reconfirm_required" if stale else "no_budget",
                    "message": ("매수력을 다시 확정하면 예산 안에 들어온 매물을 알려드립니다."
                                if stale else "매수력을 확정하면 예산 안에 들어온 매물을 알려드립니다.")}
        budget = confirmed[0]
        rows = app_api._build_listings({"경매", "급매", "찐매물", "청약", "재건축"},
                                       include_private=deps.personal_listings_allowed(request))
        return bw.compute(uid, rows, float(budget))
    except Exception as e:  # noqa: BLE001
        log.error("예산 변화 계산 실패 uid=%s: %s", uid, e)
        return {"ready": False, "reason": "error", "detail": "예산 변화를 불러오지 못했습니다. 잠시 후 다시 확인해 주세요."}


@router.post("/api/budget-watch/seen")
def budget_watch_seen(request: Request):
    """예산 매물 카드가 보인 뒤에만 다음 비교 기준점을 저장한다."""
    from realty_signal import api as app_api, buying_power
    from realty_signal.services import budget_watch as bw

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    profile = db.profile_get(uid) or {}
    confirmed = buying_power.validated_confirmed_power(profile)
    if confirmed is None:
        return {"ok": False, "reason": "reconfirm_required"}
    budget = confirmed[0]
    rows = app_api._build_listings({"경매", "급매", "찐매물", "청약", "재건축"},
                                   include_private=deps.personal_listings_allowed(request))
    bw.mark_seen(uid, rows, float(budget))
    return {"ok": True}


@router.get("/api/complex-watch")
def complex_watch(request: Request):
    """관심단지가 움직였나 — 지역 등급이 아니라 **내가 찍어 둔 단지**.

    실거래 캐시만 읽는다. 만료·미수집 단지는 백그라운드 사전 집계 또는 상세 조회로 갱신한다.
    """
    from realty_signal import buying_power
    from realty_signal.services import complex_watch as cw

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ready": False, "reason": "login_required"}, status_code=401)

    try:
        favs = cw.favorites_of(uid)
        if not favs:
            return {"ready": False, "reason": "no_favorites",
                    "message": "관심단지를 ★ 로 등록하면 그 단지의 실거래 변화를 알려드립니다."}
        confirmed = buying_power.validated_confirmed_power(db.profile_get(uid) or {})
        budget = confirmed[0] if confirmed else None
        out = cw.compute(uid, favs, cw.cache_loader(),
                         budget=float(budget) if budget else None)
        out.pop("_snaps", None)       # 기준점은 열람 확인 API 에서만 전진한다
        return out
    except Exception as e:  # noqa: BLE001
        log.error("관심단지 변화 계산 실패 uid=%s: %s", uid, e)
        return {"ready": False, "reason": "error", "detail": "관심단지 변화를 불러오지 못했습니다. 잠시 후 다시 확인해 주세요."}


@router.post("/api/complex-watch/seen")
def complex_watch_seen(request: Request, data: dict | None = Body(default=None)):
    """관심단지 카드가 보인 뒤에만 실거래 비교 기준점을 저장한다."""
    from realty_signal import buying_power
    from realty_signal.services import complex_watch as cw

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    favs = cw.favorites_of(uid)
    if not favs:
        return {"ok": False, "reason": "no_favorites"}
    confirmed = buying_power.validated_confirmed_power(db.profile_get(uid) or {})
    budget = confirmed[0] if confirmed else None
    out = cw.compute(uid, favs, cw.cache_loader(),
                     budget=float(budget) if budget else None)
    if not data or data.get("revision") != out.get("revision"):
        return JSONResponse({"ok": False, "reason": "view_changed"}, status_code=409)
    cw.mark_seen(uid, out.get("_snaps", {}))
    return {"ok": True}


@router.get("/api/threshold-watch")
def threshold_watch(request: Request):
    """다음 주에 뒤집힐 수 있는 지역 — **예측이 아니라 임계까지의 거리.**

    등급이 계단 함수라 몇 달 정지했다가 한꺼번에 뒤집힌다. 그 '남은 거리'를 보여준다.
    as_of 단위로 캐시 — 117개 지역 × 지표를 매 조회마다 다시 재지 않는다.
    """
    from realty_signal.services import market_data as md, threshold_watch as tw

    uid = deps.uid(request)
    favs = set(db.actionable_region_favs(uid)) if uid else set()
    try:
        kb = md.kb()
        as_of = str(kb.last_date.date())
        # 스키마가 바뀌면 옛 캐시가 조용히 살아남아 ★ 가 안 붙는 식으로 어긋난다 → 버전을 키에 넣는다
        key = f"threshold_watch:v{tw.CACHE_VER}:{as_of}"
        cached = db.kv_get(key)
        if not (isinstance(cached, dict) and cached.get("as_of") == as_of):
            cached = tw.compute(kb, md.signal_config())
            db.kv_set(key, cached)
        # ★ 표시는 사용자마다 다르므로 캐시 뒤에 다시 입힌다
        items = []
        for x in cached.get("items", []):
            mine_regions = [r for r in (x.get("members") or [x.get("scope")]) if r in favs]
            items.append({**x, "mine": bool(mine_regions), "my_regions": mine_regions})
        items.sort(key=lambda x: (not x["mine"], x["weeks_away"]))
        return {**cached, "items": items, "mine": [x for x in items if x["mine"]],
                "count": len(items)}
    except Exception as e:  # noqa: BLE001
        log.error("임계 근접 계산 실패: %s", e)
        return {"as_of": None, "items": [], "mine": [], "count": 0,
                "blocked_reason": "임계 근접을 계산하지 못했습니다. 잠시 후 다시 확인해 주세요."}


@router.get("/api/action-plan")
def action_plan(request: Request):
    """다음에 할 일 — 텔레그램 브리핑과 같은 판단(`briefing.actions`)."""
    from realty_signal import briefing

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    try:
        return {"ok": True, **briefing.plan(uid)}
    except Exception as e:  # noqa: BLE001
        log.error("액션플랜 실패 uid=%s: %s", uid, e)
        return {"ok": False, "reason": "error", "detail": "다음 할 일을 불러오지 못했습니다. 잠시 후 다시 확인해 주세요.", "actions": []}


@router.get("/api/asks")
def asks(request: Request):
    """상한 안에서 현금이 맞는 확인된 호가. 추정 단지는 넣지 않는다."""
    from realty_signal import briefing, buying_power

    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    profile = db.profile_get(uid) or {}
    params = buying_power.params_from_profile(profile)
    budget = buying_power.max_purchase(params)[0] if params.capital > 0 else 0
    if not budget:
        return {"ready": False, "reason": "no_budget", "asks": [],
                "message": "살 수 있는 가격을 저장하면 맞는 매물을 보여 드립니다."}
    picked = briefing.asks_within(uid, profile, float(budget))
    slim = []
    for row in picked:
        lines = row.get("lines") or {}
        slim.append({
            "단지명": row.get("단지명"), "지역": row.get("지역"), "유형": row.get("유형"),
            "총액": row.get("총액"), "평형": row.get("평형"), "key": row.get("key"),
            "lines": lines, "자금": {"가능": (row.get("자금") or {}).get("가능")},
        })
    return {"ready": bool(slim), "budget": round(float(budget)), "asks": slim,
            "message": "" if slim else "예산 안에 맞는 매물이 없습니다. 아래에서 같은 돈으로 사는 방법을 비교합니다."}


@router.get("/api/weekly-issues")
def weekly_issues(days: int = NEWS_WINDOW_DAYS):
    """이번 주 부동산 이슈 — 최근 N일 뉴스 + 요약.

    뉴스 탭을 없앤 이유가 그대로 규칙이 된다: 며칠 지난 기사는 맥락이 아니라 소음이라
    창(window)을 좁게 고정하고, 항목마다 **언제 기사인지**를 같이 낸다.
    """
    from realty_signal import api as app_api

    days = max(1, min(int(days or NEWS_WINDOW_DAYS), 30))
    unavailable = False
    try:
        result = app_api.news()
        unavailable = result.get("unavailable")
        failed = result.get("last_refresh_ok") is False
    except Exception as exc:  # noqa: BLE001
        log.warning("뉴스 갱신 실패(캐시로 진행) %s", type(exc).__name__)
        failed = True
    items = db.news_since(None, days, 12)
    out = {"days": days, "items": items, "count": len(items), "refresh_failed": failed}
    if failed:
        out["blocked_reason"] = ("뉴스 갱신이 지연돼 이전에 확인한 기사만 표시합니다." if items
                                 else "새 기사를 확인하지 못했습니다. 잠시 후 다시 확인해 주세요.")
        if unavailable:
            out["blocked_reason"] = "뉴스 수집이 연결되지 않았습니다." + (" 이전에 확인한 기사만 표시합니다." if items else "")
        return out
    if not items:
        out["blocked_reason"] = f"최근 {days}일 안에 발행된 주택시장 관련 기사를 찾지 못했습니다."
        return out
    try:
        s = app_api.news_summary(None, days)
        if s.get("enough"):
            out["summary"] = s.get("summary")
            out["mock"] = bool(s.get("mock"))
    except Exception as e:  # noqa: BLE001
        log.warning("뉴스 요약 실패: %s", e)
    return out
