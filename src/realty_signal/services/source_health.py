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
        "page_limited_region_count": _length(refresh.get("limited_regions")),
        "interrupted_region_count": _length(refresh.get("interrupted_regions")),
        "skipped_region_count": _count(refresh.get("skipped_regions")),
        "retry_at": _timestamp(refresh.get("retry_at")),
        "attempts_7d": len(states),
        "incomplete_7d": sum(state in ("failed", "partial") for state in states),
    }
