"""Cached same-area evidence for listing cards; no source I/O or LLM calls."""

from bisect import bisect_left
from collections import defaultdict
from math import isfinite

from realty_signal import db
from realty_signal.area import area_hundredths
from realty_signal.ingest.complex import current_summary, listing_prices_key, _canon
from realty_signal.services import quote_check, property_analysis, price_adjustment
from realty_signal.services import complex_identity, listing_price_history, parcel_registry, project_history
from realty_signal.services.listing_inventory import DIRECTIONS, SALE_KINDS, ad_identity, source_id


_SOURCE_COMPLEX_FIELDS = {"baroezip": "complex_no", "hanbang": "hanbang_complex_id"}


def _asking_group(row):
    """Only compare verified, exact-area, same-provider current asking samples."""
    source = row.get("source")
    ref = row.get("ref") or {}
    complex_id = source_id(ref.get(_SOURCE_COMPLEX_FIELDS.get(source, "")))
    code = row.get("지역코드")
    area = ref.get("전용면적") or row.get("전용면적")
    try:
        area = area_hundredths(area)
    except (TypeError, ValueError):
        return None
    if (row.get("유형") not in SALE_KINDS or source not in _SOURCE_COMPLEX_FIELDS
            or not complex_id or row.get("지역식별상태") != "matched"
            or row.get("source_conflict") or row.get("_parcel_conflict") or row.get("stale") or row.get("degraded")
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


def _layout_group(row, group):
    """Listing facts only. No inferred floor plan, contract premium or cross-provider ID."""
    ref = row.get("ref") or {}
    rooms, facing = ref.get("방수"), ref.get("방향")
    if (not group or group[0] != "hanbang" or row.get("location_conflict")
            or type(rooms) is not int or not 1 <= rooms <= 15 or facing not in DIRECTIONS):
        return None
    try:
        supply = area_hundredths(ref.get("공급면적"))
    except ValueError:
        return None
    if group[-1] < supply <= group[-1] * 2.5:
        return (*group, supply, rooms, facing)
    return None


def _peer_stats(prices, ordered, identity, price):
    # Exclude only this advertisement, including when others have the same asking price.
    excluded = prices.get(identity)
    count = len(ordered) - (excluded is not None)
    if count < 3:
        return None
    cut = bisect_left(ordered, excluded) if excluded is not None else len(ordered)

    def peer_at(index):
        return ordered[index + (index >= cut)]

    mid = count // 2
    median = peer_at(mid) if count % 2 else (peer_at(mid - 1) + peer_at(mid)) / 2
    return {"표본수": count, "중앙값": median, "호가차이율": round((price - median) / median * 100, 1)}


def _attach_asking_comparison(rows: list[dict], cohort_rows: list[dict]) -> list[dict]:
    cohorts = {}
    for row in cohort_rows:
        group = _asking_group(row)
        identity = ad_identity(row)
        price = _asking_price(row)
        if group and identity and price is not None:
            # collapse() has already selected one current record for each proven source ID.
            cohorts.setdefault(group, {})[identity] = price
            if layout := _layout_group(row, group):
                cohorts.setdefault(layout, {})[identity] = price
    ordered_cohorts = {group: sorted(prices.values()) for group, prices in cohorts.items()}
    result = []
    for row in rows:
        group, identity, price = _asking_group(row), ad_identity(row), _asking_price(row)
        evidence = {"상태": "보류", "표본수": 0, "중앙값": None, "호가차이율": None,
                    "price_kind": "source_asking_sample", "scope": "same_provider_complex_area",
                    "공급사": row.get("source")}
        if group and identity and price is not None:
            stats = _peer_stats(cohorts.get(group, {}), ordered_cohorts.get(group, []), identity, price)
            if stats:
                evidence.update(stats, 상태="관측비교")
                layout = _layout_group(row, group)
                if layout in cohorts:
                    similar = _peer_stats(cohorts[layout], ordered_cohorts[layout], identity, price)
                    if similar:
                        evidence["layout_peers"] = similar
        result.append({**row, "asking_comparison": evidence})
    return result


def _cache_key(row):
    code, name = row.get("지역코드"), row.get("단지명")
    if (not isinstance(code, str) or len(code) != 5 or not code.isdigit()
            or not isinstance(name, str) or not name.strip()
            or row.get("지역식별상태") != "matched" or row.get("source_conflict")):
        return None
    return f"complex:{code}:{name}"


def _provider_id(row):
    if row.get("source") == "hanbang":
        return source_id((row.get("ref") or {}).get("hanbang_complex_id"))
    return None


def _resolve_primary(row, previous, book):
    """Resolve each provider complex independently, even when names coincide."""
    ambiguous = {"identity_status": "ambiguous"}
    if row.get("_parcel_conflict"):
        return {**ambiguous, "identity_reason": "provider_conflict"}
    prior_hold = quote_check.ambiguous_identity(previous)
    previous = ambiguous if prior_hold else previous if current_summary(previous) else None
    code = row.get("지역코드")
    if (not current_summary(book) or book.get("code") != code
            or not isinstance(book.get("homes"), dict)):
        return previous
    name = row["단지명"]
    canonical = _canon(name)
    if not canonical:
        return previous
    base = {"schema_version": book["schema_version"], "through_month": book["through_month"]}
    home = book["homes"].get(canonical)
    verified = name_size = False
    building_match = area_match = registry_alias = False
    if book.get("book_version") in (2, 3, 4, 5, 6, complex_identity.BOOK_VERSION):
        records, parcels = book.get("by_seq"), book.get("parcels")
        if not isinstance(records, dict) or not isinstance(parcels, dict):
            return previous
        base["history_months"] = book.get("history_months")
        base["district_code"] = code
        if book["book_version"] >= 6:
            base["available_months"] = book.get("available_months")
        token = row.get("_parcel_key") if _provider_id(row) and row.get("동") else None
        seq = home if isinstance(home, str) else None
        road_seq = (book.get("road_parcels") or {}).get(token) if token and token not in parcels else None
        if road_seq:
            candidate = records.get(road_seq) or {}
            registry = candidate.get("registry")
            if (prior_hold or row.get("location_conflict") or row.get("동출처") == "직접 입력"
                    or row.get("지역식별상태") != "matched" or canonical in book.get("ambiguous_names", {})
                    or (seq and seq != road_seq) or candidate.get("apt_seq") != road_seq
                    or parcels.get(candidate.get("parcel_key")) != road_seq
                    or not parcel_registry.current(registry) or not registry.get("road")
                    or registry.get("name") != canonical
                    or not quote_check._same_locality(row["동"], candidate.get("trade_dong"))
                    or not complex_identity.compatible_phases(name, candidate["단지명"])):
                return ambiguous
            verified, registry_alias, home = True, True, candidate
        elif token and token in parcels:
            matched = parcels[token]
            if not matched and row.get("_building_key"):
                matched = (book.get("buildings") or {}).get(row["_building_key"])
                building_match = bool(matched)
            elif (not matched and seq and not prior_hold and not row.get("location_conflict")
                  and row.get("지역식별상태") == "matched"):
                # Never bypass an unresolved building, conflicting ID or parcel.
                sizes = (book.get("shared_sizes") or {}).get(token, {})
                area = (row.get("ref") or {}).get("전용면적")
                if area and sizes.get(str(area_hundredths(area))) == seq:
                    matched, area_match = seq, True
            if not matched:
                return {**ambiguous, "identity_reason": "parcel_unresolved"}
            if seq and seq != matched:
                return {**ambiguous, "identity_reason": "name_id_conflict"}
            candidate = records.get(matched)
            if (not isinstance(candidate, dict) or candidate.get("apt_seq") != matched
                    or candidate.get("parcel_key") != token
                    or not quote_check._same_locality(row["동"], candidate.get("trade_dong"))):
                return ambiguous
            if seq != matched and not complex_identity.compatible_names(name, candidate.get("단지명") or ""):
                registry = candidate.get("registry")
                if (seq or prior_hold or canonical in (book.get("ambiguous_names") or {})
                        or row.get("location_conflict") or row.get("동출처") == "직접 입력"
                        or row.get("지역식별상태") != "matched"):
                    return ambiguous
                if building_match:
                    if (not (row.get("ref") or {}).get("층")
                            or any(row.get(k) for k in ("refresh_due", "refresh_failed", "degraded",
                                                        "preserved", "stale", "source_conflict"))
                            or not complex_identity.paired_phase(row, book, token, matched)):
                        return ambiguous
                    base["observations_only"] = True
                elif (parcels[token] != matched or not parcel_registry.current(registry)
                      or registry.get("name") != canonical
                      or not complex_identity.compatible_phases(name, candidate["단지명"])):
                    return ambiguous
                else:
                    registry_alias = True
            verified, home = True, candidate
        else:
            if prior_hold or canonical in (book.get("ambiguous_names") or {}):
                return ambiguous
            home = records.get(seq)
            if token and home and home.get("parcel_key") and token != home["parcel_key"]:
                return {**ambiguous, "identity_reason": "parcel_mismatch"}
            # Never substitute a name for a conflicting or explicit parcel.
            # With a missing lot, allow only a separate range, not a point estimate.
            if (not token and seq and home and _provider_id(row) and not row.get("location_conflict")
                    and (not row.get("_building_key") or row.get("_project_key"))
                    and row.get("동출처") != "직접 입력"
                    and row.get("동") and row["동"] == home.get("trade_dong")
                    and row.get("지역식별상태") == "matched" and home.get("apt_seq") == seq
                    and _canon(home["단지명"]) == canonical and home.get("parcel_key")
                    and parcels.get(home["parcel_key"]) == seq):
                name_size = True  # reference() additionally requires exact size across distinct months.
        if (previous and previous.get("apt_seq") and home and home.get("apt_seq")
                and previous["apt_seq"] != home["apt_seq"]):
            return ambiguous
    elif previous or book.get("book_version") is not None:
        return previous
    if not home:
        # An empty or fuzzy deep dive must not mask a completed district lookup.
        if previous and previous.get("평형별") and previous.get("exact_name") is not False:
            return previous
        return {**base, "status": "no_exact_trade"}
    if (not isinstance(home, dict) or not isinstance(home.get("단지명"), str)
            or not isinstance(home.get("평형별"), list)):
        return previous
    exact = _canon(home["단지명"]) == canonical
    if not verified and not exact and not (home.get("apt_seq") and
            book["homes"].get(canonical) == home["apt_seq"]):
        return previous
    if not verified and home.get("registry"):
        home = {k: v for k, v in home.items() if k != "registry"}
    return {**home, **base, "_target_tower": row.get("_building_key") if verified else None,
            "range_only": name_size, "identity_status": "single_observed",
            "exact_name": exact or not verified,
            "verified_seq": verified, "match_method": ("registry_alias" if registry_alias else
                                                       "parcel_area_apt_seq" if area_match else
                                                       "building_apt_seq" if building_match else
                                                       "parcel_apt_seq" if verified else "exact_name"),
            "price_only": True}


def _range_index(book, registry):
    """Transient lookup. Never persist provider identifiers or per-user values in the book."""
    index = defaultdict(set)
    for seq, home in book["by_seq"].items():
        dong, token = home.get("trade_dong"), home.get("parcel_key")
        if not dong or not token or home.get("apt_seq") != seq:
            continue
        name = complex_identity.comparison_name(home["단지명"])
        index[dong, name].add(seq)
        record = registry.get(token)
        if record:
            index[dong, complex_identity.comparison_name(record[1])].add(seq)
    return index


def _signature_match(areas, observed):
    """One-to-one matches at ±0.01 m², preserving segments and distinct types."""
    near = set()
    for size in observed:
        options = [s for s in (size-1, size, size+1) if s in areas and price_adjustment._close_area(size, s)]
        if len(options) == 1:
            near.add(options[0])
    return near | areas.intersection(observed)


def _distinctive_suffix(name, dong, index):
    # A project prefix can change. Never drop a phase number or a block
    # letter. Count every suffix collision before considering the sizes.
    if len(name) < 8 or not all("가" <= ch <= "힣" for ch in name):
        return set()
    return {seq for (locality, label), seqs in index.items()
            if locality == dong and len(label) >= 8 and all("가" <= ch <= "힣" for ch in label)
            and label[-7:] == name[-7:] for seq in seqs}


def _additional_evidence(row, previous, book, primary, indexes):
    """Only reviewed public history can resolve a former site. Otherwise keep the address warning."""
    if (not _provider_id(row) or not row.get("동") or row.get("동출처") == "직접 입력"
            or row.get("지역식별상태") != "matched" or quote_check.ambiguous_identity(previous)
            or any(row.get(k) for k in ("source_conflict", "_parcel_conflict", "location_conflict",
                                        "refresh_due", "refresh_failed", "degraded", "preserved", "stale"))
            or not current_summary(book) or book.get("code") != row.get("지역코드")
            or book.get("book_version") != complex_identity.BOOK_VERSION
            or primary.get("identity_reason") in {"name_id_conflict", "provider_conflict", "parcel_unresolved"}
            or row.get("_parcel_key") in (book.get("road_parcels") or {})):
        return None
    token, dong = row.get("_parcel_key"), row["동"]
    name = complex_identity.comparison_name(row["단지명"])
    if len(name) < 4 or _canon(row["단지명"]) in book.get("ambiguous_names", {}):
        return None
    stamp, registry = parcel_registry.index()
    if not stamp or not 0 <= (parcel_registry.today_kst() - stamp).days <= 90:
        return None
    if "names" not in indexes:
        indexes["names"] = _range_index(book, registry)
    choices = indexes["names"].get((dong, name), ())
    try:
        checked = project_history.match(row, book, previous, registry, indexes.setdefault("towers", {}))
        if checked:
            home, year, proof, tower = checked
            seq = home["apt_seq"]
            samples = [(r["area100"], r["준공연도"]) for block in home["평형별"]
                       for r in block["비교거래"]["층별표본"]]
            samples.extend((t[4], t[3]) for t in home.get("older_sales", ()))
            areas = {s for s, _ in samples}
            overlap = _signature_match(areas, row["_observed_sizes"])
            size = area_hundredths(row["ref"]["전용면적"])
            target = any(abs(s-size) <= 1 and price_adjustment._close_area(size, s) for s in overlap)
            repeated = tower and size in areas and sum(s == size for s, _ in samples) >= 3
            if (not set(choices) - {seq} and {y for _, y in samples} == {year}
                    and target and (len(overlap) >= 2 or repeated)):
                return {**home, "schema_version": book["schema_version"], "through_month": book["through_month"],
                        "district_code": book["code"], "available_months": book["available_months"],
                        "history_months": book["history_months"], "price_only": True,
                        "identity_status": "single_observed", "match_method": "project_history",
                        "verified_seq": True, "exact_name": False, "registry": proof,
                        "_target_tower": row.get("_building_key") if token == home["parcel_key"] else None}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError):
        pass  # Missing optional snapshot must preserve the existing range path.
    seq = book["parcels"].get(token)
    # An exact public parcel plus matching phase, registry and area signature
    # can resolve e.g. phase numbers repeated inside the transaction name.
    alias = False
    if not choices and seq and registry.get(token):
        alias = complex_identity.parcel_alias(row["단지명"], registry[token][1], dong)
        if alias:
            choices = {seq}
    suffix = False
    if not choices and not token and len(row["_observed_sizes"]) >= 4:
        choices = _distinctive_suffix(name, dong, indexes["names"])
        suffix = True
    if len(choices) != 1:
        return None
    seq = next(iter(choices))
    home = book["by_seq"][seq]
    lot, parcels = home["parcel_key"], book["parcels"]
    if (home.get("trade_dong") != dong or (alias and not complex_identity.parcel_alias(
            row["단지명"], home["단지명"], dong))):
        return None
    if (parcels.get(lot) != seq or (token in parcels and parcels[token] != seq)
            or (previous or {}).get("apt_seq") not in (None, seq)
            or book["homes"].get(_canon(row["단지명"])) not in (None, seq)
            or (not alias and not complex_identity.compatible_phases(row["단지명"], home["단지명"]))):
        return None
    official = registry.get(lot)
    listed = registry.get(token)
    if listed and official and listed[0] != official[0]:
        return None
    record = listed or official
    sales = [(r["area100"], r["준공연도"]) for block in home["평형별"]
             for r in block["비교거래"]["층별표본"]]
    sales.extend((t[4], t[3]) for t in home.get("older_sales", ()))
    years = {year for _, year in sales}
    areas = {area for area, _ in sales}
    size = area_hundredths(row["ref"]["전용면적"])
    overlap = areas.intersection(row.get("_observed_sizes", ()))
    exact = name == complex_identity.comparison_name(home["단지명"])
    # With just one observed size require both public sources to agree
    # on the full name, vintage, and an exact size with repeated sales.
    precise = _signature_match(areas, row["_observed_sizes"])
    rounded = (exact and len(name) >= 6 and len(precise) >= 2 and (official or not token)
               and any(abs(a-size) <= 1 and price_adjustment._close_area(size, a) for a in precise))
    if suffix and (len(overlap) < 4 or size not in overlap or record
                   or len({a//100 for a in overlap}) < 2):
        return None
    registry_only = len(overlap) < 2 and not rounded
    if registry_only and not (exact and len(name) >= 6 and official and size in overlap
                              and sum(a == size for a, _ in sales) >= 3):
        return None
    if len(years) != 1 or None in years:
        return None
    if size not in areas and not rounded and not (exact and (len(overlap) >= 3 or official) and
                                  any(price_adjustment._close_area(size, a) for a in areas)):
        return None
    if record and (years != {int(record[2][:4])} or (not alias and complex_identity.comparison_name(record[1]) != name)):
        return None
    if token and token != lot and not record and not (
            exact and len(name) >= 7 and len(overlap) >= 4 and size in overlap
            and len({a//100 for a in overlap}) >= 2):
        return None
    if not exact and not suffix and (not official or (token != lot and not complex_identity.compatible_names(
            row["단지명"], home["단지명"]))):
        return None
    return {**home, "schema_version": book["schema_version"], "through_month": book["through_month"],
            "district_code": book["code"], "available_months": book["available_months"],
            "history_months": book["history_months"], "price_only": True, "range_only": True,
            "identity_status": "single_observed", "match_method": "area_signature",
            "registry_only": registry_only, "prefix_differs": suffix,
            "rounded_signature": rounded and (size not in overlap or len(overlap) < 2),
            "alternative_address": "missing" if not token else "different" if token != lot else "alias",
            "verified_seq": False, "exact_name": False}


def _resolve(row, previous, book, indexes=None):
    primary = _resolve_primary(row, previous, book)
    if (primary and row.get("_observed_sizes") and not primary.get("verified_seq")
            and (primary.get("range_only") or primary.get("status") == "no_exact_trade"
                 or quote_check.ambiguous_identity(primary))):
        try:
            alternate = _additional_evidence(row, previous, book, primary, indexes if indexes is not None else {})
            if alternate and alternate.get("verified_seq"):
                return alternate
            if alternate:
                return {**primary, "_range_candidate": alternate}
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError):
            pass
    return primary


def _cached_details(rows):
    """Load each district once and release unrelated complexes before reading the next."""
    ttl = quote_check.MAX_SOURCE_AGE_DAYS * 86400
    keys = {_cache_key(row) for row in rows if row.get("유형") in SALE_KINDS}
    keys.discard(None)
    details = db.kv_get_many(sorted(keys), max_age=ttl, keep_identity_holds=True)
    pending, result = {}, {}
    for row in rows:
        key = _cache_key(row)
        if not key or key not in keys:
            continue
        previous = details.get(key)
        if _provider_id(row) or not current_summary(previous):
            pending.setdefault(row["지역코드"], []).append(row)
        else:
            result[id(row)] = previous
    for code, group in pending.items():
        key = listing_prices_key(code)
        try:
            book = db.kv_get_many([key], max_age=ttl).get(key)
        except Exception:
            book = None
        indexes = {}
        for row in group:
            try:
                result[id(row)] = _resolve(row, details.get(_cache_key(row)), book, indexes)
            except (AttributeError, KeyError, TypeError, ValueError):
                # A malformed index entry cannot invalidate unrelated districts.
                result[id(row)] = None
    return result


def cached_price_detail(row):
    """Price evidence only. Never use this snapshot to infer rents or long-term trends."""
    try:
        return _cached_details([row]).get(id(row))
    except Exception:
        return None


def attach(rows: list[dict], *, cohort_rows: list[dict] | None = None) -> list[dict]:
    """Read each complex once in bounded batches, then use the report's exact assessor."""
    try:
        details = _cached_details(rows)
    except Exception:  # Cache failure must not hide collected listings.
        details = {}
    out = []
    for row in rows:
        if row.get("유형") not in SALE_KINDS:
            out.append(row)
            continue
        detail = details.get(id(row))
        if not current_summary(detail) and not quote_check.ambiguous_identity(detail):
            detail = {"status": "unavailable"}
        comparison = quote_check.assess_listing(detail, property_analysis.snapshot(row))
        enriched = {**row, "price_comparison": comparison}
        enriched.pop("price_screen", None)
        out.append(enriched)
    out = listing_price_history.attach(out)
    result = _attach_asking_comparison(out, cohort_rows if cohort_rows is not None else rows)
    for row in result:
        price = row.get("price_comparison") or {}
        if price.get("가격대"):
            row["price_screen"] = quote_check.price_screen(price, property_analysis.snapshot(row))
    return result
