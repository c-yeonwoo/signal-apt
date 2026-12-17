"""Weekly price direction and a faster, volume-conditioned observation.

No purchase grades or notifications. A run starts on its confirmation date,
never on a retrospectively recoloured historical chart boundary.
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


def price_phase(recent: float, previous: float) -> str:
    # Decimal source values on exact boundaries can drift through a rolling mean.
    recent, delta = round(float(recent), 12), round(float(recent - previous), 12)
    if abs(recent) < .03:
        return "관망"
    if recent >= .03:
        return "후퇴기" if delta < -.02 else "상승기"
    return "회복기" if delta > .02 else "침체기"


@lru_cache(maxsize=512)
def volume_months(day: date) -> tuple[str, ...]:
    """Oldest first. Completed contract months with a reporting buffer in KST."""
    end = day.replace(day=1) - timedelta(days=1)
    months = []
    while len(months) < 15:
        lag = 65 if end < date(2020, 3, 1) else 35
        if (day - end).days >= lag:
            months.append(end.strftime("%Y%m"))
        end = end.replace(day=1) - timedelta(days=1)
    return tuple(reversed(months))


def volume_at(counts: dict, day: date) -> dict | None:
    months = volume_months(day)
    values = [counts.get(month) for month in months]
    if not all(type(n) is int and n >= 0 for n in values):
        return None
    baseline = sum(values[:12])
    if not baseline:
        return None
    recent = sum(values[-3:])
    ratio = recent * 4 / baseline
    return {"start": months[-3], "end": months[-1], "baseline_start": months[0],
            "baseline_end": months[11], "total": recent, "baseline_total": baseline,
            "ratio": ratio, "activity": "위축" if ratio < .8 else "활발" if ratio >= 1.2 else "보통"}


def confirmations(phase: str, volume: dict | None) -> int:
    if volume and ((volume["ratio"] < .8 and phase in ("후퇴기", "침체기"))
                   or (volume["ratio"] >= 1.2 and phase in ("상승기", "회복기"))):
        return 2
    return 4


def observation_cutoff(asof: date, today: date) -> date:
    return min(today, asof + timedelta(days=4) if asof.weekday() == 0 else asof)


def confirmed_flow(sale, span: int, *, today: date, counts: dict | None = None) -> dict | None:
    """Only the recent run and the last confirmed run can affect the display.

    Replay each run with the volume available by that observation's Friday.
    A later monthly release must not shorten an earlier confirmation retroactively.
    """
    means = sale.rolling(span).mean()
    first = 2 * span - 1
    end = len(sale) - 1
    values = means.to_numpy()
    dates = sale.index
    if end < first:
        return None

    def at(i):
        return price_phase(values[i], values[i - span])

    def evidence(i):
        if not counts:
            return None
        day = dates[i].date()
        return volume_at(counts, observation_cutoff(day, today))

    current = evidence(end)
    result = {"span": span, "recent": round(float(values[end]), 3),
              "previous": round(float(values[end - span]), 3), "candidate": at(end),
              "required": confirmations(at(end), current), "phase": None}
    while end >= first:
        phase = at(end)
        start = end
        while start > first and at(start - 1) == phase:
            start -= 1
        if end == len(sale) - 1:
            result.update(count=end - start + 1, since=dates[start].date().isoformat())
        # Four aligned readings always qualify, without needing volume.
        for i in range(start + 1, min(end + 1, start + 4)):
            required = confirmations(phase, evidence(i))
            if i - start + 1 >= required:
                result.update(phase=phase, confirmed_on=dates[i].date().isoformat(),
                              confirmed_after=i - start + 1)
                return result
        end = start - 1
    return result


def early_change(sale, today: date, monthly: dict | None) -> tuple[dict, dict | None]:
    counts = (monthly or {}).get("counts", {})
    volume = volume_at(counts, observation_cutoff(sale.index[-1].date(), today))
    if volume:
        volume.update(source=monthly["source"], checked_on=monthly["checked_on"])
    # A partial or expired current window cannot retain a previous volume shortcut.
    return confirmed_flow(sale, 8, today=today, counts=counts if volume else None), volume
