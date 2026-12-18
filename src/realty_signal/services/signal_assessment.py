"""Evidence-linked market labels. Legacy grades remain available for audit."""

from __future__ import annotations

from dataclasses import asdict
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import math
import time

import pandas as pd

from realty_signal import db
from realty_signal.ingest.kb_weekly import KBWeekly
from realty_signal.signals.engine import SignalConfig
from realty_signal.signals.freshness import kb_window
from realty_signal.time_kst import today_kst
from realty_signal.time_kst import KST

VERSION = "signal-assessment-v1"
GUARD_VERSION = "source-and-price-v6"
INCHEON_RETIRED_CODES = frozenset({"28110", "28140", "28170", "28260"})
LABELS = {"STRONG_BUY": "강력매수", "BUY": "매수", "WATCH": "관망",
          "NEUTRAL": "중립", "SELL_RISK": "매도주의"}


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _hash(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _last_four(series: pd.Series, asof: date) -> tuple[list[dict], bool]:
    if series.empty:
        return [], False
    series = series[series.index <= pd.Timestamp(asof)].tail(4)
    items = [{"date": str(stamp.date()), "value": _finite(value)} for stamp, value in series.items()]
    if len(items) != 4 or any(item["value"] is None for item in items):
        return items, False
    days = [pd.Timestamp(item["date"]) for item in items]
    return items, days[-1].date() == asof and all((b - a).days == 7 for a, b in zip(days, days[1:]))


def _watch_detail(sales, inputs, asof, config, volume_ratio) -> dict:
    """Explain WATCH using unrounded KB observations. This never grants a buy vote."""
    end = pd.Timestamp(asof)
    current = float(sales.loc[:end].tail(4).mean())
    js, bs = (float(inputs[key].loc[end]) for key in ("jeonse_supply", "buyer_superiority"))
    votes = int(js >= config.jeonse_crunch) + int(bs >= config.buyeridx_strong) + int(current >= config.momentum_up)
    price = f"매매가격이 최근 4주 동안 주당 평균 {abs(current):.3f}%"
    if current <= config.momentum_down:
        return {"code": "decline", "label": "하락 경계",
                "reason": f"{price} 내렸어요. 하락 기준은 주당 {abs(config.momentum_down):g}%예요."}
    if current < 0 and volume_ratio is not None and 0 <= volume_ratio <= .8:
        return {"code": "decline", "label": "하락 경계",
                "reason": f"{price} 내렸어요. 최근 3개월 월평균 거래량은 직전 12개월의 {volume_ratio:.2f}배예요."}
    # Proximity is limited to one missing vote, never two near misses.
    if votes == 1 and 0 <= current < config.momentum_up and current >= config.momentum_up - .02 - 1e-12:
        gap = config.momentum_up - current
        distance = "0.0001%p 미만" if gap < .0001 else f"{gap:.4f}%p"
        driver = "전세수급" if js >= config.jeonse_crunch else "매수심리"
        return {"code": "near", "label": "매수 근접",
                "reason": f"{driver} 조건만 충족했어요. 최근 4주 매매가격의 주당 평균 상승률은 "
                          f"기준 +{config.momentum_up:g}%까지 {distance} 남았어요."}
    prior = end - pd.Timedelta(days=7)
    window = sales.loc[:end].tail(5)
    if (current > 0 and votes < 2 and len(window) == 5
            and window.index.equals(pd.date_range(end=end, periods=5, freq="7D"))
            and all(prior in series.index for series in inputs.values())):
        prev = float(window.iloc[:4].mean())
        prev_votes = (int(inputs["jeonse_supply"].loc[prior] >= config.jeonse_crunch)
                      + int(inputs["buyer_superiority"].loc[prior] >= config.buyeridx_strong)
                      + int(prev >= config.momentum_up))
        if prev_votes >= 2 and prev > current:
            return {"code": "cooling", "label": "상승세 둔화",
                    "reason": f"지난주에는 매수 조건 {prev_votes}개를 충족했어요. 4주 평균 상승률이 주당 {prev:.3f}%에서 {current:.3f}%로 낮아졌어요."}
    return {"code": "neutral", "label": "중립 관망",
            "reason": f"매수 조건 3개 중 {votes}개를 충족했어요. 최근 4주 매매가격 변동률은 주당 평균 {current:+.3f}%예요."}


def _metric(reason_id: str, label: str, value: float | None, unit: str,
            threshold: float, passing: bool, source: str, role: str = "driver") -> dict:
    return {"reason_id": reason_id, "label": label, "value": value, "unit": unit,
            "threshold": threshold, "passing": passing, "role": role,
            "source_region": source, "inherited": False}


def _held_summary(flags: list[str], asof: date, today: date) -> str:
    if "region_boundary_obsolete" in flags:
        return ("2026-07 인천 행정구역 개편 전 권역의 통계입니다. 새 구역으로 과거 값을 임의 분할하지 않으며, "
                "현재 매수·매도 판정으로 사용하지 않습니다.")
    if "source_stale" in flags:
        return (f"KB {asof.isoformat()} 관측 후 {(today - asof).days}일이 지났습니다. "
                "새 기준일을 확인하기 전에는 과거 매수·매도 등급을 현재 판단으로 사용하지 않습니다.")
    if "region_identity_ambiguous" in flags:
        return "같은 이름의 다른 지역과 자료 출처를 구분할 수 없어 지역 판정을 보류합니다."
    if "market_inputs_missing" in flags or "market_inputs_stale" in flags:
        return "전세수급·매수심리 자료가 없거나 가격 기준일과 맞지 않아 지역 판정을 보류합니다."
    if "market_inputs_mismatch" in flags:
        return "저장된 전세수급·매수심리 수치가 같은 날짜의 KB 원본과 달라 지역 판정을 보류합니다."
    if "sale_weeks_incomplete" in flags:
        return "최근 4주 가격 자료가 이어지지 않아 지역 판정을 보류합니다."
    if "grade_rule_mismatch" in flags:
        return "저장된 매수 등급과 전세수급·매수심리·최근 4주 가격의 세 조건이 맞지 않아 지역 판정을 보류합니다."
    if "price_direction_conflict" in flags:
        return "기존 매수 규칙과 최근 가격 하락이 충돌해 지역 판정을 보류합니다."
    return "자료 또는 가격 방향을 확인한 뒤 판단합니다."


def build(kb: KBWeekly, row: dict, config: SignalConfig, *,
          asof: date | None = None, today: date | None = None) -> dict:
    """Create a deterministic assessment without reading or writing issuance history."""
    asof = asof or kb.last_date.date()
    today = today or today_kst()
    region = str(row["region"])
    code = str((kb.codes or {}).get(region) or "")
    boundary_obsolete = today >= date(2026, 7, 1) and code[:5] in INCHEON_RETIRED_CODES
    # 이름만 보존한 과거 캐시는 코드가 있어도 어느 중구의 가격 행인지 증명하지 못한다.
    collision_sensitive = region in {"중구", "인천 중구"}
    parent_conflict = ((region == "중구" and not code.startswith("11"))
                       or (region == "인천 중구" and not code.startswith("28")))
    ambiguous = parent_conflict or (collision_sensitive and not kb.identity_verified)
    region_id = (f"ambiguous:{region}" if ambiguous else
                 f"kb:{code}" if code and kb.identity_verified else f"unverified:{region}")
    sales = kb.series(region, "sale_change")
    weeks, complete = _last_four(sales, asof)
    momentum = round(sum(x["value"] for x in weeks) / 4, 4) if complete else None
    js, bs = _finite(row.get("전세수급")), _finite(row.get("매수우위지수"))
    source = row.get("수급출처")
    if not isinstance(source, str) or not source.strip():
        source = region
    source_series = {metric: kb.series(source, metric)
                     for metric in ("jeonse_supply", "buyer_superiority")}
    input_dates_current = all(
        not series.empty and series.index[-1].date() == asof
        for series in source_series.values()
    )
    # evaluate() publishes these inputs rounded to one decimal. An older/corrupt
    # signal row must not be explained using a different revision of the KB cache.
    source_values = {metric: (_finite(series.iloc[-1]) if not series.empty else None)
                     for metric, series in source_series.items()}
    input_values_match = all(
        value is not None and original is not None
        and abs(value - round(original, 1)) < 0.000001
        for value, original in ((js, source_values["jeonse_supply"]),
                                (bs, source_values["buyer_superiority"]))
    )
    reasons = [
        _metric("jeonse_pressure", "전세수급 압력", js, "지수", config.jeonse_crunch,
                js is not None and js >= config.jeonse_crunch, source),
        _metric("buyer_interest", "매수심리의 자체 관찰선", bs, "지수", config.buyeridx_strong,
                bs is not None and bs >= config.buyeridx_strong, source),
        _metric("sale_momentum", "최근 4주 주간 매매변동률 평균", momentum, "%/주", config.momentum_up,
                momentum is not None and momentum >= config.momentum_up, region),
    ]
    # Do not print a rounded-up pass in the checklist next to a near-miss.
    if row.get("signal") == "WATCH" and complete and input_values_match:
        for reason, value in zip(reasons, (source_values["jeonse_supply"],
                                           source_values["buyer_superiority"],
                                           float(sales.loc[:pd.Timestamp(asof)].tail(4).mean()))):
            if reason["passing"] != (value >= reason["threshold"]):
                reason.update(value=value, passing=value >= reason["threshold"])
    for reason in reasons[:2]:
        reason["inherited"] = source != region
    if bs is not None and bs < 100:
        reasons.append({"reason_id": "buyer_balance", "role": "limitation",
                        "label": "KB 응답 균형선 100 미만", "value": bs, "unit": "지수",
                        "threshold": 100, "passing": False, "source_region": source,
                        "inherited": source != region})
    risk_flags = []
    if not complete:
        risk_flags.append("sale_weeks_incomplete")
    if js is None or bs is None:
        risk_flags.append("market_inputs_missing")
    elif not input_dates_current:
        risk_flags.append("market_inputs_stale")
    elif not input_values_match:
        risk_flags.append("market_inputs_mismatch")
    if ambiguous:
        risk_flags.append("region_identity_ambiguous")
    if boundary_obsolete:
        risk_flags.append("region_boundary_obsolete")
    if not kb_window(asof, today)["current"]:
        risk_flags.append("source_stale")
    raw = str(row.get("signal") or "NEUTRAL")
    driver_met = sum(bool(reason["passing"]) for reason in reasons[:3])
    expected_buy_grade = "STRONG_BUY" if driver_met == 3 else "BUY" if driver_met == 2 else None
    if raw in {"BUY", "STRONG_BUY"} and complete and js is not None and bs is not None:
        if raw != expected_buy_grade:
            risk_flags.append("grade_rule_mismatch")
    if raw in {"BUY", "STRONG_BUY"} and momentum is not None and momentum < 0:
        risk_flags.append("price_direction_conflict")
    if momentum is not None and momentum < 0:
        reasons.append({"reason_id": "price_direction_conflict", "role": "counterevidence",
                        "label": "최근 4주 주간 매매변동률 평균은 음수입니다",
                        "value": momentum, "unit": "%/주", "source_region": region})
    supply = _finite(row.get("공급압력"))
    if supply is not None and supply >= config.supply_glut:
        reasons.append(_metric("supply_pressure", "입주물량 부담", supply, "배",
                               config.supply_glut, True, region, "counterevidence"))
    overlay = row.get("매도보정")
    if raw == "SELL_RISK" and isinstance(overlay, dict) and overlay.get("applied"):
        for factor in overlay.get("factors") or []:
            if not isinstance(factor, dict) or factor.get("id") in {"sale_decline", "supply_pressure"}:
                continue  # 가격 하락·공급 부담은 위의 관측 근거와 중복 표시하지 않는다.
            factor_id = factor.get("id")
            if factor_id not in {"transaction_volume_low", "lower_tier_surge",
                                 "regional_cycle_late", "national_rate_rising"}:
                continue
            reasons.append({"reason_id": factor_id, "role": "counterevidence",
                            "label": factor["label"], "value": factor.get("value"),
                            "unit": factor.get("unit"), "passing": True,
                            "weight": factor.get("weight"),
                            "source_region": "전국" if factor_id == "national_rate_rising" else region,
                            "inherited": False})
    status = "held" if risk_flags else "ready"
    watch = (_watch_detail(sales, source_series, asof, config, _finite(row.get("거래량비")))
             if status == "ready" and raw == "WATCH" else None)
    config_hash = _hash(asdict(config))
    basis = {"version": VERSION, "guard_version": GUARD_VERSION, "region_id": region_id,
             "asof": asof.isoformat(), "config_hash": config_hash, "raw_grade": raw,
             "buy_rule": {"passed": driver_met, "total": 3,
                          "strong_buy_min": 3, "buy_min": 2,
                          "expected_grade": expected_buy_grade},
             "reasons": reasons, "price_weeks": weeks, "risk_flags": risk_flags}
    if raw == "SELL_RISK" and isinstance(overlay, dict) and overlay.get("applied"):
        basis["sell_overlay"] = {"score": overlay.get("score"),
                                 "threshold": overlay.get("threshold"),
                                 "factor_ids": [factor.get("id") for factor in overlay.get("factors") or []
                                                if isinstance(factor, dict)]}
    sell_cautions = [reason["label"] for reason in reasons
                     if reason["role"] == "counterevidence"]
    ready_summary = (f"지역 시장 신호는 매도주의입니다. 주요 근거: {' · '.join(sell_cautions[:3])}. "
                     "개별 매도 지시나 미래 가격 하락 확률은 아닙니다."
                     if raw == "SELL_RISK" and sell_cautions else
                     f"지역 시장 신호는 {LABELS.get(raw, '판단 보류')}입니다. "
                     "개별 매물의 적정 가격이나 미래 수익을 뜻하지 않습니다.")
    return {**basis, "assessment_id": _hash(basis), "region": region,
            **({"watch_detail": watch} if watch else {}),
            "display_grade": LABELS.get(raw, "판단 보류") if status == "ready" else "판단 보류",
            "assessment_status": status,
            "summary": _held_summary(risk_flags, asof, today) if status == "held" else ready_summary,
            "scope_note": (f"전세수급과 매수심리는 {source} 권역 자료를 함께 사용합니다."
                           if source != region else "이 지역 자료를 사용합니다."),
            "change": {"type": "first_observation", "previous_grade": None, "changed_reasons": []}}


def last_published(assessments: list[dict]) -> dict[str, dict]:
    """Display only. Match an actual issuance before adding change annotations.

    Age alone may hide a sound grade. Never search backwards past a correction
    or a quality hold, and never treat a raw rule output as an issued grade.
    """
    pending = {a["region_id"]: a for a in assessments
               if a["assessment_status"] == "held" and a["risk_flags"] == ["source_stale"]
               and a["region_id"].startswith("kb:")}
    if not pending:
        return {}
    asof = next(iter(pending.values()))["asof"]
    sql = "SELECT region_id, id, data FROM signal_assessments WHERE asof=?"
    params = [asof]
    if len(pending) == 1:
        sql += " AND region_id=?"
        params.append(next(iter(pending)))
    result = {}
    c = db.conn()
    try:
        for ref, key, raw in c.execute(sql + " ORDER BY issued_at DESC, id DESC", params):
            if ref not in pending:
                continue
            try:
                issued = json.loads(raw)
            except (ValueError, TypeError):
                issued = None
            if not isinstance(issued, dict):
                pending.pop(ref)
                continue
            if issued.get("assessment_status") == "held" and issued.get("risk_flags") == ["source_stale"]:
                continue
            now = pending.pop(ref)
            grade = issued.get("raw_grade")
            if (issued.get("assessment_id") != key or issued.get("assessment_status") != "ready"
                    or issued.get("risk_flags") != [] or not isinstance(grade, str) or grade not in LABELS
                    or issued.get("display_grade") != LABELS[grade]
                    or any(issued.get(field) != now.get(field) for field in (
                        "region_id", "region", "asof", "version", "guard_version", "config_hash",
                        "raw_grade", "buy_rule", "reasons", "price_weeks", "sell_overlay"))):
                continue
            result[ref] = {"assessment_id": key, "region_id": ref, "asof": asof, "grade": grade,
                           "passed_drivers": [r["reason_id"] for r in issued["reasons"]
                                              if r["role"] == "driver" and r["passing"]]}
            if grade == "WATCH" and isinstance(issued.get("watch_detail"), dict):
                result[ref]["watch_detail"] = issued["watch_detail"]
    finally:
        c.close()
    return result


def listing_reference(label: dict, asof: str) -> dict | None:
    """Compact display metadata only. Never replace a listing's actionable grade."""
    ref = label.get("region_id")
    if (not isinstance(ref, str) or not ref.startswith("kb:") or len(ref) != 13
            or not ref[3:].isdigit() or not asof or label.get("asof") != asof):
        return None
    previous = label.get("assessment_status") == "held"
    if previous:
        issued = label.get("last_published")
        if (label.get("risk_flags") != ["source_stale"] or label.get("display_signal") != "HELD"
                or not isinstance(issued, dict) or not issued.get("assessment_id")
                or issued.get("region_id") != ref or issued.get("asof") != asof):
            return None
        grade = issued.get("grade")
    elif label.get("assessment_status") == "ready":
        grade = label.get("display_signal")
    else:
        return None
    if not isinstance(grade, str) or grade not in LABELS:
        return None
    result = {"region_id": ref, "asof": asof, "grade": grade, "previous": previous}
    watch = (issued if previous else label).get("watch_detail")
    if grade == "WATCH" and isinstance(watch, dict) and watch.get("code"):
        result["watch_code"] = watch["code"]
    return result


def _previous(c, region_id: str, asof: str, current_id: str) -> dict | None:
    hit = c.execute("SELECT data FROM signal_assessments WHERE region_id=? AND asof<=? AND id<>? "
                    "ORDER BY asof DESC, issued_at DESC, id DESC LIMIT 1", (region_id, asof, current_id)).fetchone()
    return json.loads(hit[0]) if hit else None


def with_previous(assessment: dict) -> dict:
    c = db.conn()
    try:
        previous = _previous(c, assessment["region_id"], assessment["asof"], assessment["assessment_id"])
    finally:
        c.close()
    if previous is None:
        return assessment
    current = deepcopy(assessment)
    old_reasons = {r["reason_id"]: r for r in previous.get("reasons", [])}
    for reason in current["reasons"]:
        prior = old_reasons.get(reason["reason_id"])
        if prior:
            reason["previous_value"] = prior.get("value")
            reason["previous_passing"] = prior.get("passing")
    changed = [r["reason_id"] for r in current["reasons"]
               if r.get("value") != (old_reasons.get(r["reason_id"]) or {}).get("value")
               or r.get("passing") != (old_reasons.get(r["reason_id"]) or {}).get("passing")]
    grade_changed = current["raw_grade"] != previous.get("raw_grade")
    if grade_changed:
        changed.append("grade")
    safety_changed = (current["assessment_status"] != previous.get("assessment_status")
                      or current["risk_flags"] != previous.get("risk_flags"))
    if safety_changed:
        changed.append("safety_status")
    method_changed = any(current[k] != previous.get(k) for k in ("version", "config_hash", "guard_version"))
    same_asof = current["asof"] == previous.get("asof")
    freshness_only = (same_asof and set(changed) == {"safety_status"}
                      and (set(current["risk_flags"]) ^ set(previous.get("risk_flags") or [])) == {"source_stale"})
    explanation_only = (same_asof and not method_changed and not grade_changed and not safety_changed
                        and previous.get("sell_overlay") is None and current.get("sell_overlay") is not None
                        and all(reason["reason_id"] not in old_reasons for reason in current["reasons"]
                                if reason["reason_id"] in changed))
    current["change"] = {
        "type": "mixed_change" if method_changed and changed else "method_change" if method_changed
                else "freshness_change" if freshness_only else "explanation_change" if explanation_only
                else "source_revision" if same_asof and changed
                else "market_change" if changed else "unchanged",
        "previous_grade": previous.get("display_grade"), "changed_reasons": changed,
        "previous_assessment_id": previous.get("assessment_id"),
    }
    return current


def issue_many(assessments: list[dict]) -> int:
    """Append only the assessments actually issued by the refresh pipeline."""
    c = db.conn()
    try:
        issued_at = time.time_ns()
        rows = [(item["assessment_id"], item["region_id"], item["region"], item["asof"],
                 issued_at, json.dumps(item, ensure_ascii=False, allow_nan=False)) for item in assessments]
        c.executemany("INSERT OR IGNORE INTO signal_assessments VALUES(?,?,?,?,?,?)", rows)
        c.commit()
        return c.total_changes
    finally:
        c.close()


def issued_history(region_id: str, *, limit: int = 6) -> list[dict]:
    """Read actual issued rows, newest issuance first; never reconstruct past grades."""
    if not region_id.startswith("kb:") or not 1 <= limit <= 20:
        return []
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT asof, issued_at, data FROM signal_assessments WHERE region_id=? "
            "ORDER BY issued_at DESC, id DESC LIMIT ?", (region_id, limit + 1)
        ).fetchall()
    finally:
        c.close()
    history = []
    for asof, issued_at, raw in rows:
        try:
            item = json.loads(raw)
            if item.get("region_id") != region_id or item.get("asof") != asof:
                continue
            issued = datetime.fromtimestamp(issued_at / 1_000_000_000, timezone.utc).astimezone(KST)
        except (TypeError, ValueError, OverflowError, json.JSONDecodeError):
            continue
        reasons = item.get("reasons") if isinstance(item.get("reasons"), list) else []
        rule = item.get("buy_rule") if isinstance(item.get("buy_rule"), dict) else {}
        flags = item.get("risk_flags") if isinstance(item.get("risk_flags"), list) else []
        drivers = [reason for reason in reasons
                   if isinstance(reason, dict) and reason.get("role") == "driver"]
        cautions = [reason.get("label") for reason in reasons
                    if isinstance(reason, dict) and reason.get("role") in {"counterevidence", "limitation"}
                    and isinstance(reason.get("label"), str)]
        history.append({
            "asof": asof, "issued_at": issued.isoformat(timespec="minutes"),
            "grade": (item.get("display_grade") if item.get("assessment_status") == "ready"
                      else "판단 보류"),
            "status": item.get("assessment_status"),
            "passed": rule.get("passed"),
            "drivers": [{"label": reason.get("label"), "passing": reason.get("passing")}
                        for reason in drivers[:3]],
            "cautions": cautions[:2],
            "risk_flags": flags[:3],
            "method": f"{item.get('version', '')}:{item.get('config_hash', '')}:{item.get('guard_version', '')}",
        })
    for index, entry in enumerate(history[:limit]):
        previous = history[index + 1] if index + 1 < len(history) else None
        if previous is None:
            change = "first_record"
        elif entry["method"] != previous["method"]:
            change = "method_change"
        elif entry["asof"] == previous["asof"]:
            change = ("safety_change" if entry["status"] != previous["status"]
                      and entry["drivers"] == previous["drivers"] else "source_revision")
        elif entry["asof"] < previous["asof"]:
            change = "backfilled_observation"
        elif (entry["grade"], entry["status"]) != (previous["grade"], previous["status"]):
            change = "grade_change"
        else:
            change = "new_observation"
        entry["change"] = change
        del entry["method"]
    return history[:limit]
