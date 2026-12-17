"""Lazy, public, same-dong sales comparison. No user balance or loan is accepted."""

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from statistics import median

from realty_signal import config, db
from realty_signal.ingest import complex as cx, transaction_source
from realty_signal.time_kst import now_kst, transaction_months


def summarize(items, dong, area, months, today):
    samples = defaultdict(list)
    for trade in items:
        if transaction_source.cancelled(trade) or (trade.findtext("dealingGbn") or "").strip() != "중개거래":
            continue
        if (trade.findtext("umdNm") or "").strip() != dong:
            continue
        try:
            size = Decimal(trade.findtext("excluUseAr") or "")
            price = int((trade.findtext("dealAmount") or "").replace(",", ""))
            day = date(*(int(trade.findtext(k)) for k in ("dealYear", "dealMonth", "dealDay")))
        except (InvalidOperation, TypeError, ValueError, OverflowError):
            continue
        if not size.is_finite() or not area <= size < area + 1 or price <= 0:
            continue
        if day > today or day.strftime("%Y%m") not in months:
            continue
        name = (trade.findtext("aptNm") or "").strip()
        seq = (trade.findtext("aptSeq") or "").strip()
        land = (trade.findtext("jibun") or "").strip()
        if name and (seq or land):
            samples[(name, seq, land)].append((price, day))
    rows = []
    for (name, _, _), deals in samples.items():
        if len(deals) >= 3:
            rows.append(
                {
                    "name": name,
                    "count": len(deals),
                    "through": max(d for _, d in deals).isoformat(),
                    "median": median(p for p, _ in deals),
                }
            )
    rows.sort(key=lambda item: (-item["count"], item["name"]))
    return {
        "status": "ready" if rows else "insufficient",
        "items": rows[:5],
        "area": area,
        "dong": dong,
        "since": months[-1][:4] + "-" + months[-1][4:],
        "through": today.isoformat(),
    }


def _collect(code, dong, area, months):
    key = config.public_data_key()
    if not key:
        raise cx.SourceUnavailable("key_missing")
    items = cx._items_parallel(cx._TRADE, code, key, months)
    now = now_kst()
    if transaction_months(1, now)[0] != months[0]:
        raise cx.SourceUnavailable("month_changed")
    return summarize(items, dong, area, months, now.date())


def compare(house, notice, area):
    from realty_signal import api
    from realty_signal.services.presale_discovery import _batch

    source = db.kv_get("presale_snapshot_v2", max_age=3600) or {}
    if (db.kv_get("presale_fetch_status") or {}).get("ok") is not True:
        return {"status": "unavailable"}
    rows = [
        r
        for r in source.get("items", [])
        if r.get("관리번호") == house
        and r.get("공고번호") == notice
        and not r.get("stale")
        and not r.get("공고취소")
    ]
    if len(rows) != 1:
        return {"status": "unavailable"}
    row = rows[0]
    address = row.get("주소") or ""
    # A district-wide price or the name of a development zone is not a neighbourhood.
    location = api._address_region_identity(address)
    if not location or not api._same_presale_district(location, row):
        return {"status": "location"}
    parts = address.split()[1 + len(row["지역"].split()) :]
    if (
        not parts
        or not re.fullmatch(r"[가-힣0-9]+(?:동|가|읍|면)", parts[0])
        or any(re.fullmatch(r"[가-힣0-9]+(?:동|가|읍|면)", p.strip(",")) for p in parts[1:])
    ):
        return {"status": "location"}
    dong, code = parts[0], location["code"][:5]
    months = transaction_months(6)
    cache_key = f"presale_sales:v1:{code}:{dong}:{area}:{months[0]}"
    # A timed-out wait does not cancel the shared six-month collection.
    result = _batch(
        {"peers": (cache_key, _collect, (code, dong, area, months))},
        pending_result={"status": "pending"},
    )
    return result.get("peers", {"status": "unavailable"})
