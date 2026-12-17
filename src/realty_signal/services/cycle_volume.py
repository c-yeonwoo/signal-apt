"""Public contract counts for the short price view. No external I/O on a page read."""
from __future__ import annotations

from collections import Counter
from datetime import date
import json
import time
import urllib.parse
import urllib.request

from realty_signal import db
from realty_signal.services.signal_assessment import INCHEON_RETIRED_CODES
from realty_signal.time_kst import previous_months, today_kst

SEOUL_KEY = "cycle:seoul:v1"
SEOUL_URL = "https://land.seoul.go.kr/land/rtms/"
MAX_AGE = 3 * 86400
# No sales before the new district existed is missing history, not zero volume.
FIRST_CONTRACT_MONTH = {
    **dict.fromkeys(("41591", "41593", "41595", "41597"), "202602"),
    **dict.fromkeys(("28125", "28155", "28275", "28290"), "202607"),
}


def seoul_codes(kb) -> dict[str, str]:
    if not kb.identity_verified:
        return {}
    codes = {name: code[:5] for name, code in kb.codes.items()
             if code and len(code) == 10 and code.isdigit() and code.startswith("11")
             and code.endswith("00000")}
    if (codes.get("서울") != "11000" or len(codes) != 26
            or len(set(codes.values())) != 26 or not codes.keys() <= set(kb.regions)):
        return {}
    return codes


def _fetch(code: str, months: list[str]) -> dict[str, int]:
    data = urllib.parse.urlencode({"selectSigungu": code, "changeBgnde": months[0],
                                  "changeEndde": months[-1]}).encode()
    req = urllib.request.Request(SEOUL_URL + "getAptDealQntyList.do", data=data,
                                 headers={"Referer": SEOUL_URL + "aptTrend.do"})
    with urllib.request.urlopen(req, timeout=18) as response:
        rows = json.load(response)["result"]
    counts = {}
    for row in rows:
        if row["trGbnNm"].strip() != "매매":
            continue
        month, value = row["statYm"], str(row["dealCnt"])
        if month in counts or not value.isdecimal():
            raise ValueError("invalid monthly sale total")
        counts[month] = int(value)
    if set(counts) != set(months):
        raise ValueError("incomplete monthly sales")
    return counts


def refresh_seoul():
    """Publish all 26 series together, only after checking the independent city sum."""
    from realty_signal.services.market_data import kb

    codes = seoul_codes(kb())
    if not codes:
        return {"ok": False}
    months = previous_months(36)[::-1]
    series = {}
    for code in sorted(codes.values()):
        if series:
            time.sleep(1)
        series[code] = _fetch(code, months)
    if months != previous_months(36)[::-1] or any(
            series["11000"][ym] != sum(row[ym] for code, row in series.items() if code != "11000")
            for ym in months):
        return {"ok": False}
    db.kv_set(SEOUL_KEY, {"checked_on": today_kst().isoformat(), "codes": codes, "series": series})
    return {"ok": True}


def save_district(code: str, months: list[str], rows: list) -> None:
    """Reuse a completed 24-month MOLIT batch. Rejected/failed pages never reach here."""
    from realty_signal.ingest.complex import _ym_of
    from realty_signal.ingest.transaction_source import cancelled

    if (len(months) < 16 or len(set(months)) != len(months)
            or not code.isdigit() or len(code) != 5 or code[2:] == "000"
            or code.startswith("11") or code in INCHEON_RETIRED_CODES):
        return
    counts = {month: 0 for month in months if month >= FIRST_CONTRACT_MONTH.get(code, "")}
    for row in rows:
        if cancelled(row):
            continue
        month = _ym_of(row).replace("-", "")
        if (row.findtext("sggCd") or "").strip() != code or month not in counts:
            return
        counts[month] += 1
    db.kv_set("cycle:molit:v1:" + code, {"checked_on": today_kst().isoformat(),
                                         "code": code, "counts": counts})


def _cached(key: str, today: date):
    item = db.kv_get_many([key], max_age=MAX_AGE).get(key)
    if not isinstance(item, dict):
        return None
    try:
        age = (today - date.fromisoformat(item["checked_on"])).days
    except (KeyError, TypeError, ValueError):
        return None
    return item if 0 <= age <= 3 else None


def monthly_for(kb, region: str, today: date) -> dict | None:
    if not getattr(kb, "identity_verified", False):
        return None
    code = str(kb.codes.get(region) or "")
    if not (len(code) == 10 and code.isdigit() and code.endswith("00000")):
        return None
    if code.startswith("11"):
        item = _cached(SEOUL_KEY, today)
        codes = seoul_codes(kb)
        if not item or not codes or item.get("codes") != codes or not isinstance(item.get("series"), dict):
            return None
        counts = item["series"].get(code[:5])
        source = "서울부동산정보광장"
    else:
        if (code[2:5] == "000" or code[:5] in INCHEON_RETIRED_CODES
                or Counter(kb.codes.values())[code] != 1
                or any(name.startswith(region + " ") for name in kb.codes)):
            return None
        item = _cached("cycle:molit:v1:" + code[:5], today)
        if not item or item.get("code") != code[:5]:
            return None
        counts = item.get("counts")
        source = "국토교통부"
    if isinstance(counts, dict):
        return {"source": source, "checked_on": item["checked_on"], "counts": counts}
    return None
