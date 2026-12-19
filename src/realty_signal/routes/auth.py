"""인증 · 프로필 · 즐겨찾기 · 사용량 · 이벤트."""

from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Request
from fastapi.responses import JSONResponse

from realty_signal import auth, config, db
from realty_signal.routes import deps
from realty_signal.services import access_guard, market_data as md

router = APIRouter(tags=["auth"])


@router.post("/api/auth/signup")
def auth_signup(data: dict = Body(...), *, blocked=Depends(access_guard.check)):
    if isinstance(blocked, JSONResponse):
        return blocked
    token, err = auth.signup(
        data.get("email", ""),
        data.get("pw", ""),
        accept_tos=data.get("accept_tos") is True,
        invite_code=data.get("invite_code") or data.get("invite"),
    )
    if err:
        return JSONResponse({"ok": False, "error": err}, status_code=400)
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.COOKIE, token, httponly=True, secure=config.is_prod(),
                 samesite="lax", max_age=db.SESSION_MAX_AGE)
    return r


@router.post("/api/auth/login")
def auth_login(data: dict = Body(...), *, blocked=Depends(access_guard.check)):
    if isinstance(blocked, JSONResponse):
        return blocked
    token, err = auth.login(data.get("email", ""), data.get("pw", ""))
    if err:
        return JSONResponse({"ok": False, "error": err}, status_code=401)
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.COOKIE, token, httponly=True, secure=config.is_prod(),
                 samesite="lax", max_age=db.SESSION_MAX_AGE)
    return r


@router.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.logout(request.cookies.get(auth.COOKIE))
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE)
    return r


@router.post("/api/account/logout-all")
def logout_all(request: Request):
    uid = deps.uid(request)
    if uid is None:
        return JSONResponse({"ok": False}, status_code=401)
    db.revoke_access(uid)
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE)
    return response


@router.post("/api/auth/forgot-password")
def auth_forgot_password(data: dict = Body(...), *, blocked=Depends(access_guard.check)):
    """메일로만 전달한다. 발송 불가 시 계정 조회와 토큰 발급도 하지 않는다."""
    if isinstance(blocked, JSONResponse):
        return blocked
    from realty_signal import mailer
    config.load_env()
    if not mailer.smtp_configured():
        return JSONResponse({"ok": False, "error": "이메일 복구를 잠시 이용할 수 없습니다. 운영자에게 문의해 주세요."},
                            status_code=503)
    token, msg = auth.request_password_reset(data.get("email", ""))
    out: dict = {"ok": True, "message": msg}
    if not token:
        return out
    base = config.app_base_url()
    link = f"{base}/#reset={token}"
    body = (
        "Signal APT 비밀번호 재설정\n\n"
        f"아래 링크를 1시간 이내에 열어 새 비밀번호를 설정하세요.\n{link}\n\n"
        "요청하지 않았다면 이 메일을 무시하세요.\n"
    )
    try:
        mailer.send_email(data.get("email", "").strip().lower(), "[Signal APT] 비밀번호 재설정", body)
    except Exception:  # 동일 응답으로 가입 여부를 드러내지 않는다.
        import logging
        logging.getLogger("realty_signal").warning("비밀번호 재설정 메일 발송 실패")
    return out


@router.post("/api/auth/reset-password")
def auth_reset_password(data: dict = Body(...), *, blocked=Depends(access_guard.check)):
    if isinstance(blocked, JSONResponse):
        return blocked
    err = auth.reset_password(data.get("token", ""), data.get("pw", ""))
    if err:
        return JSONResponse({"ok": False, "error": err}, status_code=400)
    return {"ok": True, "message": "비밀번호가 변경되었습니다. 로그인해 주세요."}


def _client_profile(uid: int) -> dict:
    # Preserve server-owned links in storage, including legacy signup metadata.
    return {k: v for k, v in db.profile_get(uid).items() if k not in {"telegram", "invite_code"}}


@router.get("/api/auth/me")
def auth_me(request: Request):
    token = request.cookies.get(auth.COOKIE)
    u = auth.current_user(token)
    if not u:
        from realty_signal import mailer

        return JSONResponse({"auth": False, "signup": config.signup_mode(),
                             "public_history": not config.is_prod(), "recovery": mailer.smtp_configured()}, status_code=401)
    profile = _client_profile(u["id"])
    return {"auth": True, "session_scope": auth.session_scope(token),
            "email": u["email"], "profile": profile,
            "onboarded": bool(profile),
            "private_access": config.personal_listing_allowed(u["email"]),
            "auction_access": not config.is_prod() or config.personal_listing_allowed(u["email"]),
            "admin": (u["email"] or "").lower() in config.admin_whitelist(),
            "features": config.rollout_flags()}


@router.get("/api/profile")
def profile_get(request: Request):
    return _client_profile(deps.uid(request))


@router.put("/api/profile")
def profile_put(request: Request, data: dict = Body(...)):
    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    db.profile_set_from_client(uid, data)
    return {"ok": True}


@router.post("/api/report/ai")
def report_ai(request: Request, data: dict = Body(...)):
    from realty_signal import ai_report
    config.load_env()
    if not ai_report.available():
        return {"available": False}
    uid = deps.uid(request)
    if not uid:
        return {"available": False}
    opus = deps.is_opus_user(request)
    unlimited = opus or deps.is_admin(request)
    ust = deps.usage_status(uid, "report", unlimited=unlimited)
    model = ai_report.OPUS if opus else ai_report.SONNET
    tier = "opus" if opus else "sonnet"
    profile = ai_report.profile_inputs(db.profile_get(uid))
    from realty_signal import api as app_api
    summary = app_api.conclusion(request)  # 클라이언트가 조작한 금융·시장 수치를 근거로 쓰지 않는다.
    favorites = deps.fav_context(uid)
    try:
        wk = md.kb().last_date.strftime("%G-W%V")
    except Exception:  # noqa: BLE001
        wk = "na"
    from realty_signal.services.buyer_decision import cache_payload, fingerprint
    news = db.news_recent_for_ai(12)
    sig = fingerprint(cache_payload([profile, summary, favorites, news, model, "buyer-explanation-v4"]))
    ckey = f"aireport:{uid}:{wk}:{sig}"
    cached = db.kv_get(ckey, max_age=14 * 86400)
    if cached is not None:
        return {**cached, "cached": True, "usage": ust}
    ok, ust = deps.usage_reserve(uid, "report", unlimited=unlimited)
    if not ok:
        return {"available": False, "reason": "limit", "usage": ust}
    report = ai_report.generate(profile, summary, news=news, favorites=favorites, model=model, uid=uid)
    if not report:
        return {"available": False}
    ust = deps.usage_status(uid, "report", unlimited=unlimited)
    out = {"available": True, "report": report, "news_used": len(news), "tier": tier, "usage": ust}
    db.kv_set(ckey, {k: v for k, v in out.items() if k != "usage"})
    return out


@router.get("/api/usage")
def usage_get(request: Request):
    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    unlimited = deps.is_opus_user(request) or deps.is_admin(request)
    return {
        "ok": True,
        "report": deps.usage_status(uid, "report", unlimited=unlimited),
    }


@router.get("/api/favorites")
def favorites_get(request: Request):
    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    favorites = db.fav_list(uid)
    for favorite in favorites:
        if favorite["kind"] == "region":
            favorite["region_identity"] = _favorite_region_identity(favorite["key"])
        elif favorite["kind"] == "complex":
            favorite["complex_identity"] = db.complex_favorite_region(favorite["key"].partition("|")[0])
    return {"favorites": favorites}


def _favorite_region_identity(region: str) -> dict:
    """과거 관심지역은 보존하되, 현행 시그널/알림으로 오해하지 않게 한다."""
    from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES

    if region in db.AMBIGUOUS_LEGACY_REGION_KEYS:
        return {"status": "needs_reselection",
                "message": f"이름만 저장된 {region}의 시·도와 현행 구역을 확인할 수 없습니다. 시그널 목록에서 현행 지역을 다시 선택해 주세요."}

    if region.startswith("kb:"):
        try:
            identity = md.current_region_identity(region)
            code = region[3:]
            if code[:5] in INCHEON_RETIRED_CODES:
                return {"status": "needs_reselection",
                        "message": "2026-07 인천 구역 개편 전 코드입니다. 현행 지역을 다시 선택해 주세요."}
            if identity:
                return {"status": "ready", "name": identity["name"], "region_id": region,
                        "label": f'{identity["sido"]} · {identity["name"]}', "message": ""}
        except Exception:  # noqa: BLE001 — 인증된 지역 자료를 읽을 수 없으면 보류한다.
            pass
        return {"status": "unverified", "message": "지역 코드를 확인하지 못해 관심 알림 판정을 보류합니다."}

    try:
        kb = md.kb()
        code = str((kb.codes or {}).get(region) or "")
        if code[:5] in INCHEON_RETIRED_CODES:
            return {"status": "needs_reselection",
                    "message": "2026-07 인천 구역 개편 전 지역입니다. 새 관심지역을 직접 선택해 주세요."}
        if not kb.identity_verified or not code:
            return {"status": "unverified", "message": "지역 코드 확인 전이라 관심 알림 판정을 보류합니다."}
        if region not in kb.regions:
            return {"status": "no_current_series", "message": "현재 KB 시그널 자료에 없는 지역입니다. 새 지역을 확인해 주세요."}
        identity = md.current_region_identity(f"kb:{code}")
        if not identity or identity["name"] != region:
            return {"status": "unverified", "message": "지역 코드가 다른 지역과 겹쳐 관심 알림 판정을 보류합니다."}
        return {"status": "ready", "name": region, "region_id": f"kb:{code}",
                "label": f'{identity["sido"]} · {region}', "message": ""}
    except Exception:  # noqa: BLE001 — KB 장애도 과거 키를 정상으로 단정하지 않는다
        return {"status": "unverified", "message": "지역 자료를 확인하지 못해 관심 알림 판정을 보류합니다."}


def _warm_complex_after_favorite(region: str, name: str) -> None:
    """등록 응답은 즉시 돌리고, 실거래 수집은 뒤에서 처리한다."""
    from realty_signal import api as app_api

    app_api.warm_favorite_complex(region, name)


def _complex_favorite_error(key: object) -> str | None:
    """단지 실거래를 실제로 조회할 수 있는 시군구인지 먼저 확인한다."""
    if not isinstance(key, str) or "|" not in key:
        return "단지와 시군구를 다시 선택해 주세요."
    region, name = (part.strip() for part in key.split("|", 1))
    if not region or not name:
        return "단지와 시군구를 다시 선택해 주세요."
    if region in db.AMBIGUOUS_LEGACY_REGION_KEYS:
        return ("이름만 적힌 중구는 서울·개편 전 인천을 구별할 수 없어 관심단지로 새로 등록할 수 없습니다."
                if region == "중구" else f"이름만 적힌 {region}는 시·도를 확인할 수 없어 관심단지로 새로 등록할 수 없습니다.")
    if region.startswith("kb:"):
        return None if db.complex_favorite_region(region)["status"] == "ready" else "현재 지역 코드를 확인할 수 없습니다. 현행 지역을 다시 선택해 주세요."
    try:
        code = md.code_of(region)
    except Exception:  # noqa: BLE001
        return "실거래 지역을 확인할 수 없습니다. 시군구를 다시 선택해 주세요."
    if not isinstance(code, str) or len(code) < 5 or not code[:5].isdigit():
        return "실거래 지역을 확인할 수 없습니다. 시군구를 다시 선택해 주세요."
    if code[2:5] == "000":
        return f"‘{region}’ 같은 시·도 단위로는 단지 실거래를 추적할 수 없습니다. 시군구를 선택해 주세요."
    return None


@router.post("/api/favorites")
def favorites_add(request: Request, background_tasks: BackgroundTasks, data: dict = Body(...)):
    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    kind, key = data.get("kind", "region"), data.get("key", "")
    if kind == "region" and (not isinstance(key, str) or not 1 <= len(key) <= 80):
        return JSONResponse({"ok": False, "error": "invalid_region", "message": "지역을 다시 선택해 주세요."},
                            status_code=422)
    if kind == "region" and key in db.AMBIGUOUS_LEGACY_REGION_KEYS:
        return JSONResponse({"ok": False, "error": "ambiguous_region",
                             "message": f"{key}는 이름만으로 등록할 수 없습니다. 시그널 목록에서 지역을 다시 선택해 주세요."},
                            status_code=422)
    if kind == "region":
        identity = _favorite_region_identity(key)
        if identity["status"] == "needs_reselection":
            return JSONResponse({"ok": False, "error": "retired_region",
                                 "message": "이 지역은 2026-07 인천 구역 개편 전 이름입니다. 현행 지역을 선택해 주세요."},
                                status_code=422)
        if identity["status"] != "ready":
            return JSONResponse({"ok": False, "error": "unverified_region",
                                 "message": "현재 지역 코드를 확인할 수 없습니다. 지역을 다시 선택해 주세요."},
                                status_code=422)
        key = identity["region_id"]
    if kind == "complex":
        error = _complex_favorite_error(key)
        if error:
            return JSONResponse(
                {"ok": False, "error": "untrackable_complex", "message": error},
                status_code=422,
            )
        region, name = (part.strip() for part in key.split("|", 1))
        if not region.startswith("kb:"):
            identity = _favorite_region_identity(region)
            if identity["status"] != "ready":
                return JSONResponse({"ok": False, "error": "unverified_complex_region",
                                     "message": "현행 지역 코드를 확인할 수 없습니다. 시·군·구를 다시 선택해 주세요."},
                                    status_code=422)
            region = identity["region_id"]
        key = f"{region}|{name}"
    db.fav_add(uid, kind, key, identity["label"] if kind == "region" else data.get("label", ""))
    if kind == "complex" and "|" in key:
        region, name = key.split("|", 1)
        if region and name:
            background_tasks.add_task(_warm_complex_after_favorite, region, name)
            return {"ok": True, "key": key, "warming": "queued"}
    return {"ok": True, "key": key} if kind == "region" else {"ok": True}


@router.delete("/api/favorites")
def favorites_del(request: Request, kind: str, key: str):
    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    db.fav_remove(uid, kind, key)
    return {"ok": True}


@router.post("/api/events")
def track_event(request: Request, data: dict = Body(...)):
    uid = deps.uid(request)
    if not uid:
        return JSONResponse({"ok": False, "reason": "login_required"}, status_code=401)
    name = data["name"].strip() if isinstance(data.get("name"), str) else ""
    props = data.get("props") if isinstance(data.get("props"), dict) else {}
    ok = db.event_log(uid, name, props)
    if not ok:
        return JSONResponse({"ok": False, "error": "invalid_event"}, status_code=400)
    return {"ok": True}


@router.get("/api/admin/events")
def admin_events(request: Request, days: int = 30):
    if not deps.is_admin(request):
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    return {"ok": True, "days": days, "counts": db.event_counts(days),
            "report_feedback": db.report_feedback_counts(days)}
