"""Prepare public transaction summaries without storing user IDs or personal quotes."""
import logging
import os
import time

from realty_signal import config, db
from realty_signal.ingest import complex as cx, complex_grade, transaction_source
from realty_signal.services import market_data as md
from realty_signal.time_kst import now_kst, transaction_months

log = logging.getLogger("realty_signal")
DISTRICT_REFRESH_SECONDS = 24 * 3600
DISTRICTS = 12
COMPLEXES = 60


def _targets():
    # Prioritize districts people actually opened, including before this release.
    c = db.conn()
    try:
        recent = c.execute("SELECT k FROM kv WHERE k GLOB 'region_trade_prices:v2:*' "
                           "AND ts >= ? ORDER BY ts DESC LIMIT 40",
                           (int(time.time()) - 86400 * 3,)).fetchall()
    finally:
        c.close()
    result = {}

    def include(identity, name=None):
        if not identity or identity["code"][2:5] == "000":
            return
        code = identity["code"][:5]
        if code not in result and len(result) >= DISTRICTS:
            return
        _, names = result.setdefault(code, (identity, []))
        if name and name not in names:
            names.append(name)

    # Reserve daily preparation slots for verified favorites before browsing traffic.
    for ref, name in db.all_fav_complexes():
        include(db.verified_region_favorite_identity(ref), name.strip())
    for (key,) in recent:
        sample = db.kv_get(key)
        if isinstance(sample, dict) and not sample.get("prefetched"):
            include(md.current_region_identity(sample.get("region_id")))
    for region in db.all_fav_regions():
        include(md.current_region_identity(f"kb:{md.code_of(region)}"))
    return result


def _listed_names(identity):
    # Only observed names are used as hints. Never put asking prices, listing IDs,
    # or the owner in the public transaction summary.
    from realty_signal import api
    if not config.personal_listing_email():
        return []
    return [row["단지명"] for row in api._hanbang_verified_rows()
            if row.get("지역") == identity["name"] and row.get("시도") == identity["sido"]
            and not row.get("stale") and row.get("단지명")]


def prices_key(code, area, month):
    return f"region_trade_prices:v2:{code}:{area}:{month}"


def prices_result(identity, area, sample):
    return {**sample, "region": identity["name"], "region_id": identity["region_id"],
            "area": area, "computed_at": now_kst().isoformat(),
            "source": "국토교통부 아파트 매매 실거래 공개자료"}


def _prepare(identity, favorites, key, months):
    code, region = identity["code"][:5], identity["name"]
    sales = cx._items_parallel(cx._TRADE, code, key, months, background=True)
    recent_months = set(months[:6])
    recent = [it for it in sales if cx._ym_of(it).replace("-", "") in recent_months]
    names = []
    region_samples = {}
    for area in (84, 59):
        sample = complex_grade.region_trade_prices(code, key, area, items=recent)
        names.extend(row["name"] for row in sample["complexes"])
        cache_key = prices_key(code, area, months[0])
        if sample["count"] and not db.kv_get(cache_key, max_age=6 * 3600):
            region_samples[cache_key] = {**prices_result(identity, area, sample), "prefetched": True}

    # Only precompute unambiguous official names. A speculative fuzzy lookup must
    # never displace an existing result. Include additional recently traded homes.
    official = {cx._canon(row.findtext("aptNm") or "") for row in sales}
    # Give homes on the map a share of the bounded cache even in busy districts.
    listed = list(dict.fromkeys(name for name in _listed_names(identity) if cx._canon(name) in official))
    names = ([name for name in favorites if cx._canon(name) in official]
             + listed[:COMPLEXES // 2] + names + listed[COMPLEXES // 2:])
    names.extend((row.findtext("aptNm") or "").strip() for row in recent)
    names = list(dict.fromkeys(name for name in names if cx._canon(name)))[:COMPLEXES]
    if not names:
        raise cx.SourceUnavailable("no_candidates")
    rents = cx._items_parallel(cx._RENT, code, key, months[:12], background=True)
    results = cx.aggregate_many(sales, rents, names, through=months[0])
    if transaction_months(1)[0] != months[0] or not transaction_source.room_for_prefetch():
        raise cx.SourceUnavailable("prefetch_deferred")
    prepared_at = now_kst().isoformat()
    updates = {f"complex:{code}:{name}": {**data, "region": region, "prepared_at": prepared_at}
               for name, data in results.items()
               if data.get("identity_status") == "single_observed" and data.get("총거래")}
    if not updates:
        raise cx.SourceUnavailable("no_verified_candidates")
    db.put_complex_batch(updates, samples=region_samples)
    return len(updates)


def schedule(code):
    """On a new regional sample, start the same leased job without blocking the UI."""
    from realty_signal.services import listing_refresh
    if os.environ.get("PYTEST_CURRENT_TEST") or not config.public_data_key():
        return
    def due():
        marker = db.kv_get(f"prepared:year:v{cx.SCHEMA_VERSION}:{code}", max_age=DISTRICT_REFRESH_SECONDS)
        return marker != transaction_months(1)[0]

    listing_refresh._enqueue("complex_prefetch", due, run, interval=3600)


def run():
    key = config.public_data_key()
    if not key:
        return
    months = transaction_months(24)
    prepared = failed = districts = 0
    targets = _targets()
    up_to_date = 0
    for code, (identity, names) in targets.items():
        marker = f"prepared:year:v{cx.SCHEMA_VERSION}:{code}"
        if db.kv_get(marker, max_age=DISTRICT_REFRESH_SECONDS) == months[0]:
            up_to_date += 1
            continue
        if transaction_source.quota_blocked(key) or not transaction_source.room_for_prefetch():
            failed += 1
            break
        try:
            prepared += _prepare(identity, names, key, months)
        except cx.SourceUnavailable as exc:
            failed += 1
            if str(exc) in {"prefetch_storage", "prefetch_quota", "quota_exhausted"}:
                break
            continue
        db.kv_set(marker, months[0])
        districts += 1
    if targets:
        db.kv_set("health:complex_prefetch", {
            "through_month": months[0], "checked_at": int(time.time()),
            "pending": len(targets) - up_to_date - districts,
            "targeted": len(targets), "completed": up_to_date + districts,
        })
    if districts:
        log.info("complex_prefetch districts=%d prepared=%d", districts, prepared)
    if failed:
        log.warning("complex_prefetch deferred=%d prepared=%d", failed, prepared)
    return {"ok": not failed, "prepared": prepared, "districts": districts}
