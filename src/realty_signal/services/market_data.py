"""시장 데이터 캐시 서비스 — KB / 시그널 / 국면 / 백테스트.

api.py 의 @lru_cache 헬퍼를 분리해 라우터·엔진이 공유한다.
"""

from __future__ import annotations

import json
import time
from functools import lru_cache

from realty_signal import db, store
from realty_signal.time_kst import today_kst
from realty_signal.signals.engine import SignalConfig, evaluate

SIDO_LABELS = {"11": "서울", "26": "부산", "27": "대구", "28": "인천", "29": "광주",
               "30": "대전", "31": "울산", "36": "세종", "41": "경기", "42": "강원",
               "43": "충북", "44": "충남", "45": "전북", "46": "전남", "47": "경북",
               "48": "경남", "50": "제주", "51": "강원", "52": "전북"}


def signal_config() -> SignalConfig:
    from realty_signal.brain.config_store import active_config
    return active_config()


@lru_cache(maxsize=1)
def kb():
    return store.load()


@lru_cache(maxsize=1)
def codes_nospace():
    return {k.replace(" ", ""): v for k, v in (kb().codes or {}).items()}


def code_of(region: str) -> str:
    if not region:
        return ""
    codes = kb().codes or {}
    return codes.get(region) or codes_nospace().get(region.replace(" ", ""), "")


def region_for_ref(ref: str) -> str | None:
    """Resolve a verified KB ID; legacy display names remain read-only compatible."""
    source = kb()
    if ref.startswith("kb:"):
        code = ref[3:]
        if not source.identity_verified or not code.isdigit():
            return None
        present = set(source.regions)
        matches = [name for name, value in source.codes.items()
                   if str(value) == code and name in present]
        return matches[0] if len(matches) == 1 else None
    return ref if ref in source.regions else None


def current_region_identity(ref: str) -> dict | None:
    """Resolve a current, source-proven KB code for user-entered region assumptions."""
    from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES

    if not isinstance(ref, str) or not ref.startswith("kb:"):
        return None
    code = ref[3:]
    sido = SIDO_LABELS.get(code[:2])
    if len(code) != 10 or not code.isdigit() or code[:5] in INCHEON_RETIRED_CODES or not sido:
        return None
    name = region_for_ref(ref)
    if name is None:
        return None
    return {"region_id": ref, "code": code, "name": name,
            "sido": sido}


@lru_cache(maxsize=1)
def _rotation_stamps(tick):
    from realty_signal.services import tier_rotation as tr
    return (db.kv_ts(tr.KEY), db.kv_ts(tr.HISTORY), db.kv_ts(tr.cycle_volume.SEOUL_KEY))


def rotation_revision():
    return (today_kst(), *_rotation_stamps(int(time.monotonic() // 10)))


@lru_cache(maxsize=2)
def _rotation(revision):
    from realty_signal.services import tier_rotation as tr
    import sqlite3

    try:
        return tr.build(kb(), revision[0])
    except (KeyError, TypeError, ValueError, AttributeError, sqlite3.Error, OverflowError):
        # A damaged optional cache must not prevent basic signals from loading.
        return {}


def rotation():
    return _rotation(rotation_revision())


def regime():
    """Metro ranks for existing maps/filters. No price rotation alters a buyer grade."""
    from realty_signal.services.tier_rotation import summaries
    scopes = rotation()
    metro = scopes.get("수도권", {})
    return {**metro, "regions": metro.get("regions", {}), "scopes": summaries(scopes),
            "phase": metro.get("warning", {}).get("label") if metro.get("status") == "ready" else None}


def signals_df():
    return _signals_df(rotation_revision())


@lru_cache(maxsize=2)
def _signals_df(revision):
    ranks = _rotation(revision).get("수도권", {}).get("regions", {})
    return evaluate(kb(), signal_config(), store.load_supply(), store.load_macro(),
                    store.load_volumes(), {"regions": ranks})


def clear_rotation():
    _rotation_stamps.cache_clear()
    _rotation.cache_clear()
    _signals_df.cache_clear()
    assessed_signal_labels.cache_clear()


@lru_cache(maxsize=1)
def backtest():
    from realty_signal.signals.engine import backtest_summary
    return backtest_summary(kb(), signal_config())


@lru_cache(maxsize=1)
def alert_track_record():
    """signal_changes 알림 로그를 이후 12주 가격으로 채점한 성적표 (Phase 5)."""
    from realty_signal import db
    from realty_signal.brain import alert_track

    changes = db.kv_get("signal_changes") or []
    return alert_track.track_record(kb(), changes)


def signal_map() -> dict:
    df = signals_df()
    return dict(zip(df["region"], df["signal"]))


@lru_cache(maxsize=2)
def assessed_signal_labels(today: str) -> dict[str, dict]:
    """Daily display status for every region; raw signal stays unchanged."""
    from datetime import date
    from realty_signal.services import signal_assessment

    kb_data = kb()
    config = signal_config()
    labels = {}
    assessments = []
    for row in json.loads(signals_df().to_json(orient="records", force_ascii=False)):
        assessment = signal_assessment.build(kb_data, row, config, today=date.fromisoformat(today))
        assessments.append(assessment)
        labels[row["region"]] = {
            "display_signal": row["signal"] if assessment["assessment_status"] == "ready" else "HELD",
            "assessment_status": assessment["assessment_status"],
            "assessment_id": assessment["assessment_id"],
            "asof": assessment["asof"],
            "region_id": assessment["region_id"],
            "risk_flags": assessment["risk_flags"],
            **({"watch_detail": assessment["watch_detail"]} if assessment.get("watch_detail") else {}),
            # Use the same verified criteria as the full report. Do not round and re-grade in JS.
            "passed_drivers": ([r["reason_id"] for r in assessment.get("reasons", [])
                                if r.get("role") == "driver" and r.get("passing")]
                               if assessment["assessment_status"] == "ready" else []),
        }
    published = signal_assessment.last_published(assessments)
    for assessment in assessments:
        if assessment["risk_flags"] == ["source_stale"] and assessment["region_id"] in published:
            labels[assessment["region"]]["last_published"] = published[assessment["region_id"]]
    return labels


def data_age_days() -> float | None:
    try:
        from datetime import datetime, time
        from realty_signal.time_kst import KST, now_kst

        observed = datetime.combine(kb().last_date.date(), time.min, tzinfo=KST)
        return (now_kst() - observed).total_seconds() / 86400
    except Exception:
        return None


def clear_caches() -> None:
    from realty_signal.signals.engine import clear_backtest_caches
    from realty_signal.services.price_adjustment import district_factors

    kb.cache_clear()
    district_factors.cache_clear()
    clear_rotation()
    backtest.cache_clear()
    codes_nospace.cache_clear()
    alert_track_record.cache_clear()
    assessed_signal_labels.cache_clear()
    # 가격지수·시장 기준선은 engine 모듈 전역에 남는다 — KB 가 바뀌면 같이 버려야 한다
    clear_backtest_caches()
