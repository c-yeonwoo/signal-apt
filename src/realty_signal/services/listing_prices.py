"""Cached same-area evidence for listing cards; no source I/O or LLM calls."""

from bisect import bisect_left
from math import isfinite

from realty_signal import db
from realty_signal.area import area_group
from realty_signal.ingest.complex import current_summary, listing_prices_key, _canon
from realty_signal.services import quote_check, property_analysis
from realty_signal.services import listing_price_history
from realty_signal.services.listing_inventory import SALE_KINDS, ad_identity, source_id


_SOURCE_COMPLEX_FIELDS = {"baroezip": "complex_no", "hanbang": "hanbang_complex_id"}


def _asking_group(row):
    """Only compare verified, exact-area, same-provider current asking samples."""
    source = row.get("source")
    ref = row.get("ref") or {}
    complex_id = source_id(ref.get(_SOURCE_COMPLEX_FIELDS.get(source, "")))
    code = row.get("지역코드")
    area = ref.get("전용면적") or row.get("전용면적")
    try:
        area = area_group(area)
    except (TypeError, ValueError):
        return None
    if (row.get("유형") not in SALE_KINDS or source not in _SOURCE_COMPLEX_FIELDS
            or not complex_id or row.get("지역식별상태") != "matched"
            or row.get("source_conflict") or row.get("stale") or row.get("degraded")
            or row.get("refresh_failed") or row.get("preserved") or row.get("refresh_due")
            or not isinstance(code, str) or len(code) != 5 or not code.isdigit()
            or row.get("price_kind") != "asking"):
        return None
    return (source, code, str(complex_id), area)


def _asking_price(row):
    value = row.get("총액") or (row.get("ref") or {}).get("호가")
    try:
        if isinstance(value, bool):
            return None
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) and value > 0 else None


def _attach_asking_comparison(rows: list[dict], cohort_rows: list[dict]) -> list[dict]:
    cohorts = {}
    for row in cohort_rows:
        group = _asking_group(row)
        identity = ad_identity(row)
        price = _asking_price(row)
        if group and identity and price is not None:
            # collapse() has already selected one current record for each proven source ID.
            cohorts.setdefault(group, {})[identity] = price
    ordered_cohorts = {group: sorted(prices.values()) for group, prices in cohorts.items()}
    result = []
    for row in rows:
        group, identity, price = _asking_group(row), ad_identity(row), _asking_price(row)
        evidence = {"상태": "보류", "표본수": 0, "중앙값": None, "호가차이율": None,
                    "price_kind": "source_asking_sample", "scope": "same_provider_complex_area",
                    "공급사": row.get("source")}
        if group and identity and price is not None:
            ordered = ordered_cohorts.get(group, [])
            excluded = cohorts.get(group, {}).get(identity)
            count = len(ordered) - (excluded is not None)
            if count >= 3:
                # One current source identity is excluded, including when another listing
                # has the same asking price. The sorted cohort is built only once.
                cut = bisect_left(ordered, excluded) if excluded is not None else len(ordered)
                def peer_at(index):
                    return ordered[index + (index >= cut)] if excluded is not None else ordered[index]
                mid = count // 2
                median = peer_at(mid) if count % 2 else (peer_at(mid - 1) + peer_at(mid)) / 2
                evidence.update({"상태": "관측비교", "표본수": count, "중앙값": median,
                                 "호가차이율": round((price - median) / median * 100, 1)})
        result.append({**row, "asking_comparison": evidence})
    return result


def _cache_key(row):
    code, name = row.get("지역코드"), row.get("단지명")
    if (not isinstance(code, str) or len(code) != 5 or not code.isdigit()
            or not isinstance(name, str) or not name.strip()
            or row.get("지역식별상태") != "matched" or row.get("source_conflict")):
        return None
    return f"complex:{code}:{name}"


def _cached_details(keys):
    ttl = quote_check.MAX_SOURCE_AGE_DAYS * 86400
    details = db.kv_get_many(sorted(keys), max_age=ttl, keep_identity_holds=True)
    missing = []
    for key in keys:
        previous = details.get(key)
        if quote_check.ambiguous_identity(previous):
            details[key] = {"identity_status": "ambiguous"}
        elif not current_summary(previous):
            missing.append(key)
    if not missing:
        return details
    try:
        books = db.kv_get_many(sorted({listing_prices_key(key.split(":", 2)[1])
                                       for key in missing}), max_age=ttl)
    except Exception:
        return details
    for key in missing:
        _, code, name = key.split(":", 2)
        book = books.get(listing_prices_key(code))
        if not current_summary(book) or book.get("code") != code or not isinstance(book.get("homes"), dict):
            continue
        canonical = _canon(name)
        if canonical and canonical not in book["homes"]:
            # Successfully checked this district, but no unique, exact identity.
            # This is neither an upstream failure nor proof of zero sales.
            details[key] = {"schema_version": book["schema_version"], "through_month": book["through_month"],
                            "status": "no_exact_trade"}
            continue
        home = book["homes"].get(canonical)
        if (not canonical or not isinstance(home, dict) or not isinstance(home.get("단지명"), str)
                or _canon(home["단지명"]) != canonical or not isinstance(home.get("평형별"), list)):
            continue
        details[key] = {**home, "schema_version": book["schema_version"], "through_month": book["through_month"],
                        "identity_status": "single_observed", "exact_name": True, "price_only": True}
    return details


def cached_price_detail(row):
    """Price evidence only. Never use this snapshot to infer rents or long-term trends."""
    key = _cache_key(row)
    if not key:
        return None
    try:
        detail = _cached_details([key]).get(key)
    except Exception:
        return None
    return detail if current_summary(detail) or quote_check.ambiguous_identity(detail) else None


def attach(rows: list[dict], *, cohort_rows: list[dict] | None = None) -> list[dict]:
    """Read each complex once in bounded batches, then use the report's exact assessor."""
    keys = {_cache_key(row) for row in rows if row.get("유형") in SALE_KINDS}
    keys.discard(None)
    try:
        details = _cached_details(keys)
    except Exception:  # Cache failure must not hide collected listings.
        details = {}
    out = []
    for row in rows:
        if row.get("유형") not in SALE_KINDS:
            out.append(row)
            continue
        detail = details.get(_cache_key(row))
        if not current_summary(detail) and not quote_check.ambiguous_identity(detail):
            detail = {"status": "unavailable"}
        comparison = quote_check.assess_listing(detail, property_analysis.snapshot(row))
        out.append({**row, "price_comparison": comparison})
    out = listing_price_history.attach(out)
    result = _attach_asking_comparison(out, cohort_rows if cohort_rows is not None else rows)
    for row in result:
        price = row.get("price_comparison") or {}
        if price.get("가격대"):
            row["price_screen"] = quote_check.price_screen(price, property_analysis.snapshot(row))
    return result
