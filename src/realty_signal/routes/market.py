"""시장 시그널 · 타이밍 · 강도 · 메타 · 시계열."""

from __future__ import annotations

import gzip
import json
from math import isfinite
import re
import sqlite3

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from realty_signal import config, db, store
from realty_signal.routes import deps
from realty_signal.services import market_data as md
from realty_signal.time_kst import today_kst
from realty_signal.signals.freshness import kb_window

router = APIRouter(tags=["market"])


@router.get("/live")
def live():
    return {"live": True}


@router.get("/startup")
def startup():
    """Gate traffic on the local assets and session store, independent of KB publication."""
    from contextlib import closing
    from realty_signal.api import CLIENT_ASSETS, WEB_DIR
    try:
        if not all((WEB_DIR / file).stat().st_size for file in CLIENT_ASSETS):
            raise ValueError("missing web asset")
        with closing(db.conn()) as c:
            c.execute("SELECT uid FROM sessions LIMIT 1").fetchone()
            c.execute("SELECT k FROM kv LIMIT 1").fetchone()
    except Exception:
        return JSONResponse({"started": False}, status_code=503)
    return {"started": True}


@router.get("/ready")
def ready():
    try:
        c = db.conn()
        c.execute("SELECT 1")
        c.close()
        fresh = md.data_age_days()
        kb_source_fresh = kb_window(md.kb().last_date.date(), today_kst())["current"]
        ok = store.CACHE_FILE.exists() and fresh is not None and fresh <= 14
        return JSONResponse({"ready": ok, "kb_source_fresh_for_signal": kb_source_fresh},
                            status_code=200 if ok else 503)
    except Exception:
        return JSONResponse({"ready": False, "kb_source_fresh_for_signal": False}, status_code=503)


@router.get("/api/operations")
def operations(request: Request):
    if err := deps.require_admin(request):
        return err
    from realty_signal import backup, jobs, llm
    from realty_signal.services import public_trade_refresh, report_narrative, storage_health
    from realty_signal.ingest.pipeline import cache_health
    job_status = jobs.status()
    from realty_signal.time_kst import transaction_months
    private = deps.personal_listings_allowed(request)

    def coverage(key):
        data = db.kv_get(key, max_age=2 * 3600)
        if not isinstance(data, dict) or data.get("through_month") != transaction_months(1)[0]:
            return None
        return {k: data.get(k) for k in ("checked_at", "through_month", "targeted", "completed", "pending")}

    return {"jobs": job_status, "recent_jobs": jobs.recent(), "storage": storage_health.status(),
            "public_trade_refresh": db.kv_get(public_trade_refresh.HEALTH, max_age=3600),
            "trade_coverage": coverage("health:complex_prefetch"),
            "listing_price_coverage": coverage("health:listing_prices") if private else None,
            "backup": {"configured": backup.enabled(),
                       "upload_job": next((job for job in job_status if job["name"] == "backup"), None)},
            "llm": llm.usage_summary(),
            "report_explanations": report_narrative.operations_summary(),
            "sources": cache_health(include_private=private)}


@router.get("/api/operations/region-audit")
def operations_region_audit(request: Request):
    """Admin-only, read-only aggregate of current and legacy region keys."""
    if err := deps.require_admin(request):
        return err
    from realty_signal import region_identity_audit
    try:
        report = region_identity_audit.audit(db.DB, store.load())
    except (FileNotFoundError, ValueError, OSError, sqlite3.DatabaseError):
        return JSONResponse({"ok": False, "reason": "audit_unavailable"}, status_code=503)
    return JSONResponse(report, headers={"Cache-Control": "private, no-store"})

_METRIC_LABEL = {
    "jeonse_supply": "전세수급지수",
    "buyer_demand": "매수세우위",
    "buyer_superiority": "매수우위지수",
    "sale_change": "매매증감%",
    "jeonse_change": "전세증감%",
}
_SEOUL_AGG = {"강남11개구", "강북14개구"}


def _region_group(region: str, code: str | None) -> str:
    if region in _SEOUL_AGG or (code and code.startswith("11")):
        return "서울"
    if code and code.startswith("41"):
        return "경기"
    if code and code.startswith("28"):
        return "인천"
    return "지방·광역"


def _file_mtime(p) -> int | None:
    try:
        return int(p.stat().st_mtime)
    except Exception:
        return None


def _listing_refresh_summary(path) -> dict:
    """Expose only the outcome of a private listing scan, never its cache path or raw errors."""
    from realty_signal import api as app_api

    from realty_signal.services.source_health import summary
    import time
    refresh = app_api._radar_refresh_status(path)
    result = summary(refresh, time.time())
    if path == app_api.HANBANG_FILE:
        for field in ("page_size", "max_pages"):
            value = refresh.get(field)
            if type(value) is int and 0 < value <= 1000:
                result[field] = value
        result["complete_regions"] = len(refresh.get("complete_regions") or [])
    return result


@router.post("/api/refresh")
def refresh(request: Request):
    if err := deps.require_admin(request):
        return err
    from realty_signal import api as app_api
    return app_api._do_refresh()


@router.get("/api/issued-performance")
def issued_performance():
    from realty_signal.services.issued_performance import report
    return report(md.kb())


@router.get("/api/backtest")
def backtest():
    return {**md.backtest(), "data_age_days": round(md.data_age_days() or 0, 1)}


@router.get("/api/meta")
def meta():
    from realty_signal.services import listing_refresh
    listing_refresh.schedule_market()
    kb = md.kb()
    c = md.signal_config()
    from realty_signal.brain.config_store import active_meta
    from realty_signal.services.signal_assessment import GUARD_VERSION
    cfg_meta = active_meta()
    jeonse_zones = [
        {"from": 0, "to": c.jeonse_oversupply, "label": "공급우위", "color": "#3b82f6",
         "desc": "전세 공급이 수요보다 많음. 전세가 안정·약세."},
        {"from": c.jeonse_oversupply, "to": c.jeonse_tight, "label": "보통", "color": "#64748b",
         "desc": "전세 수급 균형 구간."},
        {"from": c.jeonse_tight, "to": c.jeonse_crunch, "label": "타이트", "color": "#eab308",
         "desc": "전세 매물이 마르기 시작. 전세난 전환 관찰 구간."},
        {"from": c.jeonse_crunch, "to": c.jeonse_spillover, "label": "전세수급 높음", "color": "#f97316",
         "desc": "전세수급지수가 높은 구간. 실제 매매 전환은 미확인."},
        {"from": c.jeonse_spillover, "to": 200, "label": "전세수급 매우 높음", "color": "#ef4444",
         "desc": "앱의 전세 압력 최상위 구간. 실제 매매 전환·가격 상승은 미확인."},
    ]
    return {
        "regions": kb.regions,
        "metrics": [{"key": k, "label": _METRIC_LABEL.get(k, k)} for k in kb.metrics],
        "last_date": str(kb.last_date.date()),
        "kb_revision": db.kv_ts("last_kb_fetch"),
        "signal_config_version": cfg_meta.get("version", "v1"),
        "signal_guard_version": GUARD_VERSION,
        "rotation_revision": ".".join(map(str, md.rotation_revision())),
        "zones": {
            "jeonse_supply": jeonse_zones,
            "buyer_demand_buy": c.demand_buy,
            "buyer_idx_strong": c.buyeridx_strong,
            "momentum_up": c.momentum_up,
        },
    }


@router.get("/api/freshness")
def freshness(request: Request):
    from realty_signal import api as app_api
    from realty_signal.services.source_health import candidate_summary
    kb_data = md.kb()
    news_state = db.kv_get("news_refresh_v2") or {}
    presale = db.kv_get("presale_fetch_status") or {}
    if not isinstance(presale, dict):
        presale = {}
    prefetch = db.kv_get("health:complex_prefetch", max_age=2*3600) or {}
    from realty_signal.time_kst import transaction_months
    trade_state = None
    if isinstance(prefetch, dict) and prefetch.get("through_month") == transaction_months(1)[0]:
        trade_state = "delayed" if prefetch.get("pending") else "ready"
    last_date = str(kb_data.last_date.date())
    qs = getattr(app_api, "QUICKSALE_FILE", store.CACHE_DIR / "quicksale.json")
    cert = getattr(app_api, "CERTIFIED_FILE", store.CACHE_DIR / "certified.json")
    hanbang = getattr(app_api, "HANBANG_FILE", store.CACHE_DIR / "hanbang_general.json")
    from realty_signal.ingest.external import hank_snapshot
    private = deps.personal_listings_allowed(request)
    auction = hank_snapshot() if private or not config.is_prod() else {}
    zones = db.kv_get("health:redev_zones") or {}
    candidates = db.kv_get("health:redev_candidates", max_age=7200) or {}
    sources = [
        {"key": "signal", "label": "시장 시그널 (KB 매매·전세·수급)", "asof": last_date,
         "ts": db.kv_ts("last_kb_fetch"), "cycle": "발표일에는 새 조사일까지 30분 간격 확인 · 이후 지연 시 6시간 간격",
         "note": "KB국민은행 주간 시계열로 전세수급·매수우위·매매모멘텀·국면을 산출. 기준일이 곧 분석 기준입니다."},
        {"key": "trade", "label": "국토부 실거래", "ts": db.kv_max_ts("complex:"),
         "cycle": "우선 단지 매일 갱신 · 최대 7일 캐시", "prefetch_state": trade_state,
         "note": "최근 본 지역과 관심지역의 주요 단지를 미리 집계합니다. 매매 24개월·전세 12개월에 이번 달 신고분을 포함하며 추가 신고와 취소로 바뀔 수 있습니다."},
        {"key": "quicksale", "label": "급매 스캔", "ts": _file_mtime(qs),
         "cycle": "하루 1회 자동", "note": "매수 신호 지역과 관심지역의 공급사 급매 표시입니다. 시세 대비 가격 차이는 별도로 확인하세요."},
        {"key": "certified", "label": "찐매물 스캔", "ts": _file_mtime(cert),
         "cycle": "하루 1회 자동", "note": "바로이집에 등록된 인증 매물의 호가입니다."},
        {"key": "hanbang", "label": "일반 아파트 매매", "ts": _file_mtime(hanbang),
         "cycle": "하루 1회 · 지역별 최신순",
         "note": "관심지역·관심단지 소재지 최대 16곳과 매수·강력매수 지역의 한방 매매 호가입니다. 관심·매수 지역 모두 시군구별 최대 1,080건입니다. 현재 판매 여부는 중개사에게 확인하세요."},
        {"key": "auction", "label": "경매 물건 · 행크옥션", **auction,
         "cycle": "12시간", "note": "서울·경기 진행 아파트 중 유찰 1회 이하 목록입니다. 직접 등록한 물건은 제외합니다."},
        {"key": "presale", "label": "청약", "ts": db.kv_ts("presale_snapshot_v2"),
         "last_refresh_ok": presale.get("ok") if type(presale.get("ok")) is bool else None,
         "last_attempt_at": db.kv_ts("presale_fetch_status"),
         "cycle": "조회 시 6시간 단위",
         "note": "청약홈 갱신 실패 시 최대 7일 전 자료를 표시하며 5분 뒤부터 다시 조회합니다."},
        {"key": "redev", "label": "서울 정비구역", "ts": db.kv_ts("redev_zones"),
         "max_age_seconds": 90 * 86400, "cycle": "매주 자동 확인 · 최대 90일 보관",
         "last_refresh_ok": False if db.kv_get("redev_zones_retry", max_age=300) else zones.get("ok"),
         "note": (f"중복 제외 {zones['count']:,}건 · " if zones.get("count") else "") + "서울시 정비구역의 명칭·위치·면적입니다. 추진 단계는 서울시 정비사업 정보몽땅에서 확인하세요."},
        {"key": "redev_candidates", "label": "재건축 후보", "ts": db.kv_max_ts("redev_cand:"),
         "max_age_seconds": 30 * 86400, "cycle": "7일마다 재계산 · 새 주소는 매시간 확인",
         **candidate_summary(candidates)},
        {"key": "gongsi", "label": "공동주택 공시가격 조회", "ts": db.kv_max_ts("gongsi:"),
         "max_age_seconds": 90 * 86400, "cycle": "조회 시 · 90일 캐시",
         "note": "최근 조회 시각입니다. 공시 기준일과 다를 수 있습니다."},
        {"key": "news", "label": "부동산 뉴스", "ts": news_state.get("last_success"),
         "last_refresh_ok": news_state.get("ok"), "last_attempt_at": news_state.get("attempted_at"),
         "unavailable": bool(news_state.get("unavailable")),
         "max_age_seconds": 3600, "cycle": "조회 시 · 1시간 캐시",
         "note": "네이버 뉴스 5개 주제를 모두 확인한 시각입니다. 실패하면 5분 뒤부터 다시 조회합니다."},
        {"key": "volume", "label": "국토부 거래량", "ts": _file_mtime(store.VOLUME_FILE),
         "cycle": "운영자가 수집할 때", "note": "시군구별 월간 거래 건수를 집계합니다."},
        {"key": "strength", "label": "시장강도 프록시",
         "ts": _file_mtime(store.CACHE_DIR / "market_strength.json"),
         "cycle": "KB 갱신 시 자동", "note": "공공 거래량비만 반영한 참고 프록시. 시그널·개인 외부 매물 제외."},
    ]
    from realty_signal.ingest import pipeline
    if not private:
        restricted = {"quicksale", "certified", "hanbang"}
        if config.is_prod():
            restricted.add("auction")
        sources = [source for source in sources if source["key"] not in restricted]
    else:
        private_paths = {"quicksale": qs, "certified": cert, "hanbang": hanbang}
        for source in sources:
            if path := private_paths.get(source["key"]):
                source.update(_listing_refresh_summary(path))
    return {"기준일": last_date, "now": int(__import__("time").time()),
            "kb_window": kb_window(kb_data.last_date.date(), today_kst()),
            "sources": sources, "pipeline": pipeline.cache_health(include_private=private),
            "kb_identity": {"verified": kb_data.identity_verified,
                            "collision_sensitive": [name for name in ("중구", "인천 중구")
                                                    if name in kb_data.regions and not kb_data.identity_verified]},
            # 수집이 멈췄을 때 '왜' 를 화면이 말할 수 있어야 한다. 로그를 볼 수 없는 사용자도 본다.
            "publication": app_api.kb_publication(last_date, today_kst()),
            "kb_fetch": app_api.kb_fetch_health()}


@router.get("/api/signals")
def signals(only: str | None = None):
    import json
    import logging
    df = md.signals_df()
    recs = json.loads(df.to_json(orient="records", force_ascii=False))
    codes = md.kb().codes
    try:
        labels = md.assessed_signal_labels(today_kst().isoformat())
    except Exception as exc:  # noqa: BLE001 — 화면 판정은 원시 등급으로 되돌리지 않는다.
        logging.getLogger("realty_signal").warning("signal assessment unavailable: %s", exc)
        labels = {}
    for r in recs:
        r["group"] = _region_group(r["region"], codes.get(r["region"]))
        label = labels.get(r["region"]) or {}
        r.update(label)
        if label.get("assessment_status") != "ready" or label.get("display_signal") not in {
            "STRONG_BUY", "BUY", "WATCH", "NEUTRAL", "SELL_RISK"}:
            r["display_signal"] = "HELD"
            r["assessment_status"] = "held"
    if only:
        keep = {s.strip().upper() for s in only.split(",")}
        return [r for r in recs if r["display_signal"] in keep]
    return recs


@router.get("/api/timing")
def timing_api(region: str | None = None):
    if not region or not region.strip():
        return JSONResponse({"error": "region required"}, status_code=400)
    from realty_signal import api as app_api
    return app_api._region_timing_row(region.strip())


@router.get("/api/strength")
def strength_api(region: str | None = None):
    from realty_signal.ingest import pipeline
    data = pipeline.load_market_strength()
    regions = data.get("regions") or {}
    if not regions:
        try:
            data = pipeline.build_market_strength()
            regions = data.get("regions") or {}
        except Exception:  # noqa: BLE001
            regions = {}
    if region and region.strip():
        r = region.strip()
        hit = regions.get(r)
        if not hit:
            ent = pipeline.region_entity(r)
            return {**ent.to_dict(), "status": "ready" if ent.market_strength is not None else "unavailable",
                    "reason": None if ent.market_strength is not None else "관측 거래량비가 없어 시장강도를 산출하지 않았습니다."}
        return {"region": r, **hit, "asof": hit.get("거래량기준일"),
                "source": data.get("source"), "status": "ready"}
    top = sorted(regions.items(), key=lambda kv: kv[1].get("시장강도") or 0, reverse=True)[:30]
    return {"asof": data.get("asof"), "source": data.get("source"),
            "regions": [{"region": k, **v} for k, v in top]}


@router.get("/api/pipeline/health")
def pipeline_health(request: Request):
    from realty_signal.ingest import pipeline
    # The quick-sale cache is personal-only; public health must not reveal its
    # existence, freshness, or local cache path.
    return pipeline.cache_health(include_private=deps.personal_listings_allowed(request))


@router.get("/api/regime")
def regime():
    r = dict(md.regime())
    r.pop("regions", None)
    return r


@router.get("/api/macro")
def macro():
    return store.load_macro()


@router.get("/api/signal-history/{region}")
def signal_hist(region: str):
    from realty_signal.signals.engine import signal_history
    return {"intervals": signal_history(md.kb(), region, md.signal_config())}


@router.get("/api/series/{region}")
def series(region: str):
    kb = md.kb()
    if region not in kb.regions:
        raise HTTPException(404, f"unknown region: {region}")
    from realty_signal.signals.engine import price_index_from, supply_parent

    # Match the assessment's source for unobserved demand, never for local prices.
    source = region
    if kb.identity_verified and kb.series(region, "jeonse_supply").empty:
        parent = supply_parent(kb, region, set(kb.regions))
        if parent and not kb.series(parent, "jeonse_supply").empty:
            source = parent
    out = {"region": region, "metrics": {}}
    for m in kb.metrics:
        origin = source if m in {"jeonse_supply", "buyer_superiority", "buyer_demand"} else region
        s = kb.series(origin, m)
        out["metrics"][m] = {
            "label": _METRIC_LABEL.get(m, m),
            "source_region": origin,
            "dates": [str(d.date()) for d in s.index],
            "values": [round(float(v), 3) for v in s.values],
        }
    pidx = price_index_from(kb.series(region, "sale_change"))
    if not pidx.empty:
        out["metrics"]["price_index"] = {
            "label": "매매가격지수",
            "source_region": region,
            "dates": [str(d.date()) for d in pidx.index],
            "values": [round(float(v), 1) for v in pidx.values],
        }
    vol = store.load_volumes().get(region)
    if vol:
        out["volume"] = vol
    return out


@router.get("/api/listings/sale-version")
def sale_version(request: Request):
    from realty_signal import api as app_api
    version = app_api.sale_source_version() if deps.personal_listings_allowed(request) else None
    return JSONResponse({"version": version}, headers={"Cache-Control": "private, no-store"})


def _accepts_gzip(header):
    for item in header.lower().split(","):
        name, _, params = item.strip().partition(";")
        if name.strip() == "gzip":
            if not params:
                return True
            key, _, value = params.partition("=")
            try:
                return key.strip() == "q" and 0 < float(value) <= 1
            except ValueError:
                return False
    return False


@router.get("/api/listings/all")
def listings_all(request: Request, types: str = "경매,급매,청약", view: str = "full"):
    from realty_signal import api as app_api
    data = app_api.listings_all(request, types, view)
    if view != "card":
        return data
    # The map payload already consists of JSON values. Avoid recursively encoding
    # thousands of nested dictionaries twice on every authenticated map visit.
    headers = {"Cache-Control": "private, no-store", "Vary": "Accept-Encoding"}
    try:
        body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (ValueError, TypeError):
        from fastapi.encoders import jsonable_encoder
        body = app_api.SafeJSONResponse(jsonable_encoder(data)).body
    if len(body) >= 4096 and _accepts_gzip(request.headers.get("accept-encoding", "")):
        body = gzip.compress(body, compresslevel=1, mtime=0)
        headers["Content-Encoding"] = "gzip"
    return Response(body, media_type="application/json", headers=headers)


@router.get("/api/listing-analysis")
def listing_analysis(request: Request, key: str, stage: str = "full", cache_only: bool = False):
    """선택 매물을 서버 스냅샷에서 재조회하고 개인 매물 권한을 검사한다."""
    from realty_signal import api as app_api
    from realty_signal.services import property_analysis as analysis

    if stage not in {"base", "full"}:
        raise HTTPException(422, "매물 식별자 또는 조회 단계가 올바르지 않습니다.")
    allowed = deps.personal_listings_allowed(request)
    try:
        row = analysis.resolve(key, private_allowed=allowed)
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 분석할 수 있습니다.") from exc
    except LookupError as exc:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    profile_unavailable = False
    try:
        profile = db.profile_get(deps.uid(request)) or {}
    except Exception:  # noqa: BLE001 — 개인 자금 저장소 장애로 가격 근거까지 숨기지 않는다.
        profile = {}
        profile_unavailable = True
    if stage == "base":
        listing = analysis.snapshot(row)
        out = {"listing": listing, "buyer_fit": analysis.buyer_fit(listing, profile), "status": "base"}
    else:
        detail = None
        if row.get("지역") and row.get("단지명"):
            try:
                detail = (app_api.complex_detail(row["지역"], row["단지명"], cache_only=True)
                          if cache_only else app_api.complex_detail(row["지역"], row["단지명"]))
            except Exception:  # noqa: BLE001
                detail = {"status": "failed", "degraded": True}
        zones = []
        try:
            cached = db.kv_get("redev_zones", max_age=90 * 86400)
            if isinstance(cached, list):
                zones = cached
        except Exception:  # noqa: BLE001
            zones = []
        schedule = analysis.official_schedule(row.get("단지명"), zones)
        out = {"status": "ready", **analysis.build(row, detail, profile=profile, schedule=schedule)}
        if (detail and detail.get("status") in {"unavailable", "stale", "failed"}
                and not out["price"].get("evidence_status")):
            out["partial_failures"] = ["trade_cache_unavailable" if cache_only else
                                       "trade_source_unavailable"]
        if not profile_unavailable:
            try:
                from realty_signal.services import buyer_decision
                fit = out.get("buyer_fit") or {}
                finance_ready = fit.get("status") in {"within", "above"}
                listing = out["listing"]
                area = listing.get("exclusive_m2")
                finance_ready = (finance_ready and listing.get("region_identity_status") == "matched"
                                 and bool(area) and area <= 2000)
                params = app_api._buyer_params(profile, big_area=area > 85) if finance_ready else None
                decision_row = dict(row)
                # 원천·과거 카드의 자금/예산내 값은 이 리포트의 현재 가정이 아니다.
                decision_row.pop("자금", None)
                decision_row.pop("예산내", None)
                if finance_ready:
                    from realty_signal import buying_power
                    scenario = buying_power.for_price(listing["asking_manwon"], params)
                    decision_row["자금"] = scenario
                    out["finance"] = {"cash": scenario["필요현금"], "monthly": scenario["총월상환"],
                                      "monthly_plus_one": scenario["총월상환금리상승"],
                                      "monthly_limit": scenario["월한도비교"], "loan": scenario["대출"],
                                      "rate": params.rate, "years": params.term(), "shortfall": scenario["부족"],
                                      "needs_income": scenario["확인필요"], "engine": scenario["계산버전"],
                                      "policy": scenario["정책검증"]["status"]}
                packet = buyer_decision.annotate(
                    decision_row, params, uid=deps.uid(request), sido_of=app_api._sido_of)
                if not finance_ready:
                    packet["lines"]["cash"] = fit.get("reason") or "전용면적과 지역을 확인한 뒤 자금을 비교할 수 있습니다."
                out["lines"] = packet["lines"]
                out["decision"] = packet["decision"]
            except Exception:  # noqa: BLE001
                pass
    if allowed and stage == "full" and row.get("유형") in analysis.PRIVATE:
        from realty_signal.services.listing_price_history import timeline
        out["listing"]["asking_history"] = timeline(row)
    if profile_unavailable:
        out["buyer_fit"] = {"status": "unknown", "reason": "내 자금 프로필을 불러오지 못했습니다. 가격 근거와 별도로 다시 확인하세요."}
        out.setdefault("partial_failures", []).append("buyer_profile_unavailable")
    return JSONResponse(out, headers={"Cache-Control": "private, no-store"})


@router.get("/api/listing-location")
def listing_location(request: Request, key: str):
    """같은 개인 권한을 검사한 뒤 표시 좌표 기준 입지 근거를 조회한다."""
    from realty_signal.services import listing_location as location
    from realty_signal.services import property_analysis as analysis

    try:
        row = analysis.resolve(key, private_allowed=deps.personal_listings_allowed(request))
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 분석할 수 있습니다.") from exc
    except LookupError as exc:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    profile = db.profile_get(deps.uid(request)) or {}
    uid = deps.uid(request)
    entrance = db.entrance_get(uid, key) if uid else None
    return JSONResponse(location.cached_build(row, profile, entrance, uid=uid),
                        headers={"Cache-Control": "private, no-store"})


@router.get("/api/listing-kapt")
def listing_kapt(request: Request, key: str):
    """단지명·시군구가 유일하게 일치할 때만 공식 K-APT 정보를 제공한다."""
    from realty_signal import api as app_api
    from realty_signal.ingest import kapt
    from realty_signal.services import property_analysis as analysis

    try:
        row = analysis.resolve(key, private_allowed=deps.personal_listings_allowed(request))
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 조회할 수 있습니다.") from exc
    except LookupError as exc:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    sigungu = app_api._code_of(row.get("지역") or "")[:5]
    return JSONResponse(kapt.lookup(row.get("단지명") or "", sigungu),
                        headers={"Cache-Control": "private, no-store"})


@router.put("/api/listing-entrance")
def listing_entrance_set(request: Request, data: dict = Body(...)):
    from realty_signal.services import listing_entrance as entrance
    from realty_signal.services import property_analysis as analysis

    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    key = data.get("key")
    try:
        row = analysis.resolve(key, private_allowed=deps.personal_listings_allowed(request))
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 지정할 수 있습니다.") from exc
    except LookupError as exc:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    try:
        lat, lng = entrance.validate(row, data.get("lat"), data.get("lng"))
    except ValueError as exc:
        raise HTTPException(422, "출입구 후보는 매물 표시 위치에서 800m 이내의 유효한 좌표로 지정해 주세요.") from exc
    db.entrance_set(uid, key, lat, lng)
    return JSONResponse({"ok": True, "status": "user_marked_candidate"},
                        headers={"Cache-Control": "private, no-store"})


@router.delete("/api/listing-entrance")
def listing_entrance_delete(request: Request, key: str):
    from realty_signal.services import property_analysis as analysis

    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    try:
        analysis.resolve(key, private_allowed=deps.personal_listings_allowed(request))
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 삭제할 수 있습니다.") from exc
    except LookupError:
        # 더 이상 수집되지 않는 매물이라도 사용자의 저장 좌표는 지울 수 있어야 한다.
        pass
    db.entrance_delete(uid, key)
    return JSONResponse({"ok": True}, headers={"Cache-Control": "private, no-store"})


@router.post("/api/listing-compare")
def listing_compare(request: Request, keys: list[str] = Body(embed=True)):
    """매물 ID만 받아 현재 수집분을 다시 찾고, 개인 권한을 항목별로 검증한다."""
    from realty_signal import api as app_api
    from realty_signal.services import listing_compare as compare
    from realty_signal.services import property_analysis as analysis

    if len(keys) not in (2, 3) or len(set(keys)) != len(keys):
        raise HTTPException(422, "서로 다른 매물 2~3개를 선택해 주세요.")
    rows = []
    for key in keys:
        try:
            rows.append(analysis.resolve(key, private_allowed=deps.personal_listings_allowed(request)))
        except ValueError as exc:
            raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
        except PermissionError as exc:
            raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 비교할 수 있습니다.") from exc
        except LookupError as exc:
            raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    if len({row.get("ad_token") or row["key"] for row in rows}) != len(rows):
        raise HTTPException(422, "같은 광고가 두 번 선택됐어요. 다른 매물을 선택해 주세요.")
    if any(row.get("유형") not in analysis.PRIVATE for row in rows):
        raise HTTPException(422, "매매 후보끼리만 호가·예산을 비교할 수 있습니다. 경매는 입찰 상한을 따로 계산하세요.")
    profile = db.profile_get(deps.uid(request)) or {}
    return JSONResponse(compare.build(rows, app_api.complex_detail, profile),
                        headers={"Cache-Control": "private, no-store"})


@router.get("/api/listing-discovery")
def listing_discovery(request: Request, key: str):
    """현재 수집 매물의 대안과 기존 뉴스 KB 문자열 일치 후보를 온디맨드로 보여준다."""
    from realty_signal import api as app_api
    from realty_signal.services import listing_discovery as discovery
    from realty_signal.services import property_analysis as analysis

    allowed = deps.personal_listings_allowed(request)
    try:
        row = analysis.resolve(key, private_allowed=allowed)
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 탐색할 수 있습니다.") from exc
    except LookupError as exc:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    profile = db.profile_get(deps.uid(request)) or {}
    fit = analysis.buyer_fit(analysis.snapshot(row), profile)
    budget = fit.get("budget_manwon") if fit["status"] in {"within", "above"} else None
    candidates = app_api._build_listings({"일반매물", "급매", "찐매물"}, include_private=allowed) if allowed else []
    out = {"alternatives": discovery.alternatives(row, candidates, budget),
           "headlines": discovery.news(row, db.news_list(None, limit=300)),
           "news_note": "헤드라인 문자열 일치는 단지 관련성·개발사업 단계·가격 영향을 입증하지 않습니다.",
           "source_note": "대안은 현재 수집분의 가격·면적 유사성 기준이며 매물 상태를 보증하지 않습니다."}
    return JSONResponse(out, headers={"Cache-Control": "private, no-store"})


@router.get("/api/listing-discovery/commute")
def listing_discovery_commute(request: Request, key: str):
    """현재 수집 대안에 한정해 사용자 요청 시에만 통근 안내시간을 조회한다."""
    from realty_signal import api as app_api, config
    from realty_signal.services import listing_discovery as discovery
    from realty_signal.services import property_analysis as analysis

    allowed = deps.personal_listings_allowed(request)
    try:
        row = analysis.resolve(key, private_allowed=allowed)
    except ValueError as exc:
        raise HTTPException(422, "매물 식별자가 올바르지 않습니다.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 탐색할 수 있습니다.") from exc
    except LookupError as exc:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다.") from exc
    uid = deps.uid(request)
    profile = db.profile_get(uid) or {}
    candidates = app_api._build_listings({"일반매물", "급매", "찐매물"}, include_private=True) if allowed else []
    fit = analysis.buyer_fit(analysis.snapshot(row), profile)
    budget = fit.get("budget_manwon") if fit["status"] in {"within", "above"} else None
    selected = discovery.alternatives(row, candidates, budget)
    by_key = {candidate.get("key"): candidate for candidate in candidates}
    rows = [by_key[x["listing"]["key"]] for x in selected if x["listing"]["key"] in by_key]
    entrance_get = (lambda item_key: db.entrance_get(uid, item_key)) if uid else None
    result = discovery.commute_candidates(row, rows, profile, config.kakao_key(), entrance_get)
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.get("/api/listing-watch")
def listing_watch_get(request: Request):
    from realty_signal import api as app_api
    from realty_signal.services import listing_watch as watch

    uid = deps.uid(request)
    private_allowed = deps.personal_listings_allowed(request)
    saved = db.listing_watch_list(uid)
    if not private_allowed:
        restricted = config.restricted_listing_kinds()
        saved = [row for row in saved if row["kind"] not in restricted]
    targets = db.listing_watch_price_targets(uid)
    for row in saved:
        if row["kind"] in watch.PRIVATE:
            row["target_price"] = targets.get(row["key"])
    kinds = {row["kind"] for row in saved}
    # 대안은 저장한 유형뿐 아니라 다른 급매·찐매물도 비교한다. 비소유자에게는 절대 읽지 않는다.
    if kinds & watch.PRIVATE and private_allowed:
        kinds |= watch.PRIVATE
    if kinds == watch.PRIVATE and private_allowed:
        current, _ = app_api._assembled_listings(kinds, include_private=True)
    else:
        current = app_api._build_listings(kinds, include_private=private_allowed) if kinds else []
        if current:
            from realty_signal.services.listing_inventory import collapse
            from realty_signal.services.listing_prices import attach as attach_prices
            current = collapse(current)
            current = attach_prices(current, cohort_rows=current)
    profile = db.profile_get(uid) or {}
    from realty_signal import buying_power
    from realty_signal.services import property_analysis
    confirmed = buying_power.validated_confirmed_power(profile)
    for row in current:
        if row.get("유형") in watch.PRIVATE:
            row["budget_fit"] = property_analysis.buyer_fit(
                property_analysis.snapshot(row), profile, confirmed_power=confirmed)
    return {"items": watch.build(saved, current)}


@router.post("/api/listing-locality")
def listing_locality_save(request: Request, data: dict = Body(...)):
    """Save an owner-supplied neighborhood for a currently collected sale listing."""
    from realty_signal.services import property_analysis as analysis

    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    if not deps.personal_listings_allowed(request):
        raise HTTPException(403, "개인용 매물 접근권이 필요합니다.")
    key, dong = data.get("key"), data.get("dong")
    if (not isinstance(key, str) or not 1 <= len(key) <= 180
            or key.split(":", 1)[0] not in analysis.PRIVATE
            or not isinstance(dong, str) or not re.fullmatch(r"[가-힣][가-힣0-9]{0,11}(?:동|읍|면|리)", dong.strip())):
        raise HTTPException(422, "매물과 동 이름을 확인해 주세요.")
    try:
        row = analysis.resolve(key, private_allowed=True)
    except (ValueError, LookupError) as exc:
        raise HTTPException(404, "현재 수집 매물을 찾지 못했습니다.") from exc
    if row.get("지역식별상태") != "matched" or not row.get("시도") or not row.get("지역"):
        raise HTTPException(422, "매물의 시·군·구 식별을 먼저 확인해야 합니다.")
    db.listing_locality_set(uid, key, dong.strip())
    return JSONResponse({"ok": True, "dong": dong.strip(), "source": "user_entered"},
                        headers={"Cache-Control": "private, no-store"})


@router.post("/api/listing-watch")
def listing_watch_add(request: Request, data: dict = Body(...)):
    from realty_signal import api as app_api
    from realty_signal.services import listing_watch as watch

    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    key = data.get("key")
    if not isinstance(key, str) or len(key) > 180 or ":" not in key:
        raise HTTPException(422, "매물 식별자를 확인해 주세요.")
    kind = key.split(":", 1)[0]
    if kind not in watch.WATCHABLE:
        raise HTTPException(422, "이 유형은 매물 찜을 지원하지 않습니다.")
    if kind in config.restricted_listing_kinds() and not deps.personal_listings_allowed(request):
        raise HTTPException(403, "개인용 외부 매물은 소유 계정에서만 저장할 수 있습니다.")
    current = app_api._build_listings({kind}, include_private=deps.personal_listings_allowed(request))
    if kind in watch.PRIVATE:
        from realty_signal.services.listing_inventory import collapse
        current = collapse(current)
    row = next((r for r in current if r["key"] == key), None)
    if row is None:
        raise HTTPException(404, "현재 수집 범위에서 매물을 찾지 못했습니다. 새로고침 후 다시 시도해 주세요.")
    if not row.get("단지명"):
        raise HTTPException(422, "단지명이 없는 매물은 찜할 수 없습니다.")
    complex_key = None
    code = row.get("지역코드")
    if (kind in watch.PRIVATE and row.get("지역식별상태") == "matched"
            and isinstance(code, str) and len(code) == 5 and code.isdigit()
            and row.get("단지명") and "|" not in row["단지명"]):
        complex_key = f"kb:{code}00000|{row['단지명']}"
        legacy_key = f"{row['지역']}|{row['단지명']}"
        if row.get("지역") not in db.AMBIGUOUS_LEGACY_REGION_KEYS and any(
                f["kind"] == "complex" and f["key"] == legacy_key for f in db.fav_list(uid)):
            complex_key = legacy_key
    db.listing_watch_add(uid, row, complex_key=complex_key)
    return {"ok": True}


@router.delete("/api/listing-watch")
def listing_watch_remove(request: Request, key: str):
    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    if not key or len(key) > 180:
        raise HTTPException(422, "매물 식별자를 확인해 주세요.")
    db.listing_watch_remove(uid, key)
    return {"ok": True}


@router.put("/api/listing-watch/price-target")
def listing_watch_price_target_set(request: Request, data: dict = Body(...)):
    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    key = data.get("key")
    target = data.get("target_manwon")
    if not isinstance(key, str) or not 1 <= len(key) <= 180:
        raise HTTPException(422, "매물 식별자를 확인해 주세요.")
    if type(target) not in (int, float) or not isfinite(target) or not 0 < target < 1_000_000_000:
        raise HTTPException(422, "목표 호가를 만원 단위의 양수로 입력해 주세요.")
    if not deps.personal_listings_allowed(request):
        raise HTTPException(403, "개인용 매물은 소유 계정에서만 추적할 수 있습니다.")
    if not db.listing_watch_price_target_set(uid, key, float(target)):
        raise HTTPException(404, "찜한 매매 매물을 찾지 못했습니다.")
    return {"ok": True, "target_manwon": float(target)}


@router.delete("/api/listing-watch/price-target")
def listing_watch_price_target_remove(request: Request, key: str):
    uid = deps.uid(request)
    if not uid:
        raise HTTPException(401, "로그인이 필요합니다.")
    if not key or len(key) > 180:
        raise HTTPException(422, "매물 식별자를 확인해 주세요.")
    db.listing_watch_price_target_remove(uid, key)
    return {"ok": True}


@router.get("/api/listing-costs")
def listing_costs(
    request: Request,
    price: float,
    region: str | None = None,
    area: float | None = None,
    pyeong: float | None = None,
    homes: int | None = None,
    first_time: bool | None = None,
    moving: float | None = None,
    interior: float | None = None,
):
    """매물 호가·실거래가 기준 매수 부대비용(취득세·중개·법무·이사·인테리어).

    쿼리 생략 시 로그인 프로필의 주택수·생애최초를 기본값으로 쓴다.
    interior 미지정=평당 기본, interior=0=인테리어 제외.
    """
    from realty_signal import transaction_costs as tc

    if price is None or price <= 0:
        return JSONResponse({"error": "price required"}, status_code=400)

    uid_ = deps.uid(request)
    profile = (db.profile_get(uid_) if uid_ else None) or {}
    conf = (profile.get("매수력") or {}).get("가정") or {}
    stored_homes = profile.get("주택수")
    if stored_homes is None or stored_homes == "":
        stored_homes = conf.get("주택수")
    home_count_entered = homes is not None or (stored_homes is not None and stored_homes != "")

    def _pick_homes() -> int:
        if homes is not None:
            return int(homes)
        v = profile.get("주택수")
        if v is None or v == "":
            v = conf.get("주택수")
        return int(v or 0)

    def _pick_ft() -> bool:
        if first_time is not None:
            return bool(first_time)
        v = profile.get("생애최초")
        if v is None or v == "":
            v = conf.get("생애최초")
        return bool(v)

    result = tc.estimate(
        price,
        region=(region or "").strip() or None,
        exclusive_m2=area,
        pyeong=pyeong,
        homes=_pick_homes(),
        first_time=_pick_ft(),
        moving=moving,
        interior=interior,
    )
    from realty_signal import regulation
    result["assumption_checks"] = {
        "home_count_entered": home_count_entered,
        "policy_status": regulation.policy_manifest()["status"],
    }
    return result
