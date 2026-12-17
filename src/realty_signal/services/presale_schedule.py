"""Calendar facts from APT notices. Missing pages and missing dates are not cancellations."""

from collections import Counter
from datetime import date
from urllib.parse import urlsplit

WINDOWS = (("특별공급", "특공접수시작", "특공접수마감"),
           ("청약 접수", "청약접수시작", "청약접수마감"),
           ("계약", "계약시작", "계약종료"))


def valid_day(value):
    try:
        return value if date.fromisoformat(value).isoformat() == value else None
    except (TypeError, ValueError):
        return None


def ranked_days(row: dict) -> dict[str, str]:
    """Do not infer a rank or area from a generic reception period."""
    return {label: day for label, day in (row.get("순위별접수") or {}).items()
            if valid_day(day) and "일반 " + label not in (row.get("마감경로") or ())}


def open_rank_windows(row: dict) -> dict:
    """Keep the source dates intact for audit, but suppress explicitly closed routes."""
    closed = row.get("마감경로") or ()
    return {name: period for name, period in (row.get("순위별기간") or {}).items()
            if "일반 " + name not in closed}


def milestones(row: dict) -> list[dict]:
    ranked = ranked_days(row)
    by_rank_day = {}
    for name, day in ranked.items():
        rank, _, area = name.partition(" ")
        window = (row.get("순위별기간") or {}).get(name)
        if not area or window:
            continue
        by_rank_day.setdefault((rank, day), []).append(area)
    for name, window in open_rank_windows(row).items():
        rank, _, area = name.partition(" ")
        a, b = valid_day(window.get("시작")), valid_day(window.get("종료"))
        if a:
            by_rank_day.setdefault((rank, a), []).append(area+(" 시작" if a != b else ""))
        if b and b != a:
            by_rank_day.setdefault((rank, b), []).append(area+" 마감")
    events = [{"date": day, "label": rank + " · " + "·".join(areas)}
              for (rank, day), areas in by_rank_day.items()]
    for label, begin, end in WINDOWS:
        first, last = valid_day(row.get(begin)), valid_day(row.get(end))
        if first and last and first > last:
            continue
        if label == "청약 접수":
            if row.get("순위별기간") or row.get("마감경로"):
                continue
            # Generic bounds can coincide with the special or rank-specific dates.
            known = {e["date"] for e in events}
            if first in known:
                first = None
            if last in known:
                last = None
        if first:
            events.append({"date": first, "label": label + (" 당일" if first == last else " 시작")})
        if last and last != first:
            events.append({"date": last, "label": label + " 마감"})
    if result := valid_day(row.get("당첨발표")):
        events.append({"date": result, "label": "당첨 발표"})
    return sorted(events, key=lambda e: e["date"])


def notice_url(raw) -> str | None:
    try:
        parsed = urlsplit(str(raw or ""))
        if (parsed.scheme == "https" and parsed.hostname in {"www.applyhome.co.kr", "applyhome.co.kr"}
                and not parsed.username and not parsed.password and parsed.port in (None, 443)):
            return parsed.geturl()
    except ValueError:
        pass
    return None


def identify(items: list[dict]) -> list[dict]:
    counts = Counter(str(row.get("관리번호")) for row in items)
    result = []
    for row in items:
        house, notice = str(row.get("관리번호") or ""), str(row.get("공고번호") or "")
        if not house:
            result.append(dict(row))
            continue
        old = f"청약:{house}"
        key = f"{old}:{notice}" if notice else old
        result.append({**row, "key": key, "legacy_key": old if counts[house] == 1 and notice else None,
                       "일정": milestones(row), "url": notice_url(row.get("url"))})
    return result
