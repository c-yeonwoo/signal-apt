"""Collection outcomes. Only bounded totals and timestamps leave the source cache."""
import math

DAY = 86400


def _timestamp(value):
    if type(value) in (float, int) and math.isfinite(value) and value > 0:
        return int(value)
    return None


def _count(value):
    return value if type(value) is int and 0 <= value < 1000000 else 0


def _length(value):
    return len(value) if isinstance(value, list) else 0


def record_scan(previous, status):
    """A page cap is the planned sample, never a reason to keep crawling."""
    result = dict(status)
    attempt = _timestamp(status.get("attempted_at"))
    if not attempt:
        return result
    partial = _count(status.get("failed_requests")) or _length(status.get("interrupted_regions"))
    incomplete = status.get("ok") is False or bool(partial)
    limited = bool(_length(status.get("limited_regions")) or _count(status.get("skipped_regions")))
    state = ("failed" if status.get("ok") is False else "partial" if partial else
             "limited" if limited else "ok" if status.get("ok") is True else "unknown")
    if incomplete:
        misses = min(4, _count(previous.get("consecutive_misses")) + 1)
        result.update(consecutive_misses=misses, retry_at=attempt + (1, 2, 4, 6)[misses-1] * 3600)
        if partial and _count(status.get("summary_only_regions")) == partial:
            result["retry_at"] = attempt + DAY
    history = previous.get("attempts")
    attempts = [entry for entry in history if isinstance(entry, list) and len(entry) == 2
                and _timestamp(entry[0]) and attempt - 7 * DAY <= entry[0] < attempt
                and entry[1] in ("ok", "limited", "partial", "failed", "unknown")] if isinstance(history, list) else []
    result["attempts"] = attempts[-167:] + [[attempt, state]]
    return result


def summary(refresh, now):
    attempts = refresh.get("attempts")
    states = [entry[1] for entry in attempts if isinstance(entry, list) and len(entry) == 2
              and _timestamp(entry[0]) and now - 7 * DAY <= entry[0] <= now] if isinstance(attempts, list) else []
    return {
        "last_attempt_at": _timestamp(refresh.get("attempted_at")),
        "last_refresh_ok": refresh.get("ok") if type(refresh.get("ok")) is bool else None,
        "failed_region_count": _count(refresh.get("failed_requests")),
        "summary_only_count": min(_count(refresh.get("summary_only_regions")),
                                  _count(refresh.get("failed_requests"))),
        "page_limited_region_count": _length(refresh.get("limited_regions")),
        "interrupted_region_count": _length(refresh.get("interrupted_regions")),
        "skipped_region_count": _count(refresh.get("skipped_regions")),
        "retry_at": _timestamp(refresh.get("retry_at")),
        "attempts_7d": len(states),
        "incomplete_7d": sum(state in ("failed", "partial") for state in states),
    }


def candidate_delay(error):
    """Only retain fixed categories. Source errors can contain addresses or keys."""
    if error in {"prefetch_quota", "quota_exhausted"}:
        return "quota"
    if error in {"prefetch_storage", "archive_storage"}:
        return "storage"
    if error == "no_usable_trades":
        return "no_sample"
    if error in {"inconsistent_district", "inconsistent_contract_date", "incomplete_pages",
                 "inconsistent_pages", "repeated_page", "month_changed"}:
        return "incomplete"
    return "unavailable"


def candidate_summary(state):
    """Pending includes both unattempted districts and unsuccessful attempts."""
    if not isinstance(state, dict):
        state = {}
    pending = _count(state.get("pending"))
    failed = min(pending, _count(state.get("failed")))
    reasons = state.get("reasons")
    descriptions = {"quota": "자동 수집 한도 도달", "storage": "저장 공간 부족",
                    "no_sample": "거래 표본 부족", "incomplete": "거래 내역 검증 필요",
                    "unavailable": "자료 확인 지연"}
    notes = [f"갱신 대기 {pending}곳"] if pending else []
    if failed and isinstance(reasons, dict):
        notes.extend(f"{label} {n}곳" for key, label in descriptions.items()
                     if 0 < (n := _count(reasons.get(key))) <= failed)
    return {"last_refresh_ok": state.get("ok") if type(state.get("ok")) is bool else None,
            "pending_count": pending, "failed_count": failed,
            "note": " · ".join(notes + ["최근 계산한 지역 기준이며 사업 확정 여부와는 다릅니다."])}
