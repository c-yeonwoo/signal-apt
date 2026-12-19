"""Join district-scoped public aptSeq records to verified provider complexes.

A provider number is not an aptSeq. No address, ad ID or provider crosswalk
belongs in a public district book. Keep one set of samples per public complex.
"""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import re

from realty_signal.area import area_hundredths
from realty_signal.ingest import complex as cx, transaction_source
from realty_signal.services.listing_inventory import source_id
from realty_signal.time_kst import today_kst

BOOK_VERSION = 7
HISTORY_MONTHS = 24
PRIMARY_MONTHS = 12
_LOT = re.compile(r"[1-9][0-9]{0,4}(?:-[1-9][0-9]{0,4})?")


def parcel_key(code, dong, lot):
    """Internal equality key only. Never infer a village or strip a development block."""
    if not isinstance(dong, str) or not isinstance(lot, str) or not re.fullmatch(r"[0-9]{5}", code or ""):
        return None
    locality, _, number = " ".join((dong + " " + lot).split()).rpartition(" ")
    if not (_LOT.fullmatch(number) and re.fullmatch(
            r"[가-힣][가-힣0-9]{0,11}(?:동|[0-9]{1,2}가|[읍면] [가-힣0-9]+리)", locality)):
        return None
    return sha256(f"{code}|{locality}|{number}".encode()).hexdigest()[:32]


def road_key(code, locality, street, number):
    """Identical district, legal locality and above-ground road building number only."""
    if not (re.fullmatch(r"[0-9]{5}", code or "") and locality and
            re.fullmatch(r"[가-힣A-Za-z0-9·.]+(?:로|길)", street or "") and _LOT.fullmatch(number or "")):
        return None
    return sha256(f"{code}|{locality}|{street}|{number}".encode()).hexdigest()[:32]


def project_key(code, dong, value):
    """Keep only a scoped equality key. Never turn an approximate site into a lot."""
    if not code or not dong or not value:
        return None
    text = "".join(value.split())
    m = re.fullmatch(r"([1-9][0-9]{0,4}(?:-[1-9][0-9]{0,4})?)(?:번지)?(?:일대|일원)", text)
    if m:
        text = m[1]
    elif not re.fullmatch(r"[가-힣]{2,30}[A-Z][0-9]+-[0-9]+블록", text):
        return None
    return sha256(f"site|{code}|{dong}|{text}".encode()).hexdigest()[:32]


def building_key(token, value):
    """Only a published, literal building number scoped to this exact parcel."""
    building = re.fullmatch(r"([1-9][0-9]{0,3})(?:동)?", (value or "").strip())
    if token and building:
        return sha256(f"{token}|{building[1]}".encode()).hexdigest()[:32]
    return None


def registered_on(value):
    """MOLIT exposes the literal tower after registration. Missing date means no weight."""
    value = (value or "").strip()
    if re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{2}", value):
        try:
            return date.fromisoformat("20" + value.replace(".", "-"))
        except ValueError:
            pass
    return None


def _label(name):
    # Same provider ID may show an individual tower suffix on just some ads.
    return cx._canon(re.sub(r"\s+(?:[0-9]{0,4}[A-Z]|[가나다라마바사아자차카타파하])동$", "", name))


def comparison_name(name):
    """Spelling only. Retain block letters, phase numbers and development names."""
    label = cx._canon(re.sub(r"\(주상복합\)$", "", name.strip()))
    return label.replace("e편한세상", "이편한세상").replace("skview", "sk뷰").replace("s클래스", "에스클래스")


def parcel_alias(listed, official, locality):
    """Preserve phase numbers. Allow repeated phase and a local prefix on a proven parcel."""
    def parts(label):
        clean = comparison_name(re.sub(r"\([^()]*[0-9]+[~,-][0-9]+동\)$", "", label))
        clean = clean.removeprefix(locality.removesuffix("동"))
        digits = set(re.findall("[0-9]+", clean))
        words = re.sub(r"[0-9]+(?:차|단지)?", "", clean)
        return digits, words

    left, right = parts(listed), parts(official)
    if left[0] != right[0] or len(left[0]) != 1:
        return False
    a, b = left[1], right[1]
    return len(a) >= 2 and a == b


def area_signatures(rows):
    """Collect independent area observations without relying on asks or ad count."""
    signatures = defaultdict(set)
    for row in rows:
        row.pop("_observed_sizes", None)
        ref = row.get("ref") or {}
        cid = source_id(ref.get("hanbang_complex_id"))
        if (row.get("source") != "hanbang" or not cid or not row.get("동")
                or row.get("지역식별상태") != "matched" or row.get("동출처") == "직접 입력"
                or any(row.get(k) for k in ("_parcel_conflict", "source_conflict", "location_conflict",
                                             "stale", "degraded", "preserved", "refresh_failed", "refresh_due"))):
            continue
        try:
            area = area_hundredths(ref.get("전용면적"))
        except ValueError:
            continue
        key = (row.get("지역코드"), cid, row["동"], row.get("단지명"), row.get("_parcel_key"), row.get("_project_key"))
        signatures[key].add(area)
    signatures = {key: tuple(sorted(values)) for key, values in signatures.items()}
    for row in rows:
        cid = source_id((row.get("ref") or {}).get("hanbang_complex_id"))
        key = (row.get("지역코드"), cid, row.get("동"), row.get("단지명"), row.get("_parcel_key"), row.get("_project_key"))
        if row.get("source") == "hanbang" and signatures.get(key):
            row["_observed_sizes"] = signatures[key]


def mark_parcels(rows, code, parcels):
    """Reject inconsistent observations within a supplier ID, including across pages."""
    observed, labels = defaultdict(set), defaultdict(set)
    for row in rows:
        cid = source_id(row.get("hanbang_complex_id"))
        if not cid or row.get("source_conflict"):
            continue
        if row.get("동"):
            labels[cid].add((row["동"], _label(row.get("단지명") or "")))
        site = (row["hanbang_id"], "site")
        if site in parcels:
            hint = project_key(code, row.get("동"), parcels[site])
            if hint:
                row["_project_key"] = hint
                observed[cid].add(hint)
            elif parcels[site] is None:
                observed[cid].add(None)
        key = parcel_key(code, row.get("동"), parcels.get(row["hanbang_id"]))
        if key:
            observed[cid].add(key)
            row["_parcel_key"] = key
        elif row["hanbang_id"] in parcels and parcels[row["hanbang_id"]] is None:
            observed[cid].add(None)
    site_ids = {source_id(row.get("hanbang_complex_id")) for row in rows if row.get("_project_key")}
    for row in rows:
        cid = source_id(row.get("hanbang_complex_id"))
        values = observed.get(cid, set())
        if None in values or len(values) > 1 or len(labels[cid]) > 1:
            row.pop("_parcel_key", None)
            row.pop("_project_key", None)
            row.pop("_building_key", None)
            row["_parcel_conflict"] = True
        elif (values and cid not in site_ids and row.get("동") and not row.get("source_conflict")
              and row["hanbang_id"] not in parcels and (row["hanbang_id"], "site") not in parcels):
            # Missing lot, same verified district, supplier ID, name and locality.
            row["_parcel_key"] = next(iter(values))
        building = building_key(row.get("_parcel_key") or row.get("_project_key"), row.pop("_building_no", None))
        if building:
            row["_building_key"] = building


def build_book(code, sales, months):
    """One-to-many parcel or name indexes are explicit conflicts, never last-write-wins."""
    from realty_signal.market_outcomes import as_trade

    primary = min(len(months), PRIMARY_MONTHS)
    older = {m[:4] + "-" + m[4:] for m in months[primary:]}
    by_seq, names, parcels = defaultdict(list), defaultdict(set), defaultdict(set)
    towers = defaultdict(set)
    tower_keys, asof = {}, today_kst()
    for item in sales:
        if transaction_source.cancelled(item):
            continue
        if (item.findtext("sggCd") or code).strip() != code:
            raise cx.SourceUnavailable("inconsistent_district")
        name = cx._canon(item.findtext("aptNm") or "")
        # aptSeq can retain an old district prefix after an administrative split.
        seq = source_id((item.findtext("aptSeq") or "").strip())
        dong = (item.findtext("umdNm") or "").strip()
        lot = (item.findtext("jibun") or "").strip()
        token = parcel_key(code, dong, lot) if (item.findtext("landCd") or "1").strip() == "1" else None
        if not name:
            if token:
                parcels[token].add(None)
            continue
        group = seq or ("name:" + name)
        by_seq[group].append(item)
        names[name].add(group)
        if token:
            parcels[token].add(seq)
            building = building_key(token, item.findtext("aptDong"))
            if building:
                towers[token, building].add(seq)
                registered = registered_on(item.findtext("rgstDate"))
                if registered and registered <= asof:
                    try:
                        contract = date.fromisoformat(f"{cx._ym_of(item)}-{cx._day_of(item):02d}")
                    except ValueError:
                        continue
                    if contract <= registered:
                        tower_keys[item] = building
    records = {}
    for group, items in by_seq.items():
        data = cx._aggregate(items[0].findtext("aptNm"), items, [], comparison_months=primary,
                             tower_keys=tower_keys)
        if data.get("identity_status") != "single_observed":
            continue
        records[group] = {"단지명": data["단지명"], "trade_dong": data["trade_dong"],
                          "apt_seq": data["apt_seq"],
                          "평형별": [{k: p[k] for k in ("전용㎡", "비교거래")} for p in data["평형별"]]}
        # Only brokered rows in the additional months can inform a range.
        # The observed medians, price screens and recent counts stay on the primary window.
        if len(months) > PRIMARY_MONTHS and data["apt_seq"]:
            history = []
            for item in items:
                ym = cx._ym_of(item)
                if ym not in older:
                    continue
                sale = as_trade(item, ym.replace("-", ""))
                if sale:
                    (_, _, _, year), (_, floor, price) = sale
                    history.append((ym, floor, price, year, area_hundredths(item.findtext("excluUseAr")),
                                    tower_keys.get(item)))
            if history:
                records[group]["older_sales"] = history
    unique = {name: next(iter(ids)) for name, ids in names.items() if len(ids) == 1}
    homes = {n: seq for n, seq in unique.items() if seq in records}
    index = {}
    for token, ids in parcels.items():
        seq = next(iter(ids)) if len(ids) == 1 else None
        index[token] = seq if seq in records else None
        for group in ids:
            if group in records:
                records[group]["parcel_key"] = token
    # Use even direct sales to detect competing sizes. Only brokered transactions
    # may later supply prices. Absent IDs or unusable areas veto the fallback.
    shared = {}
    for token, ids in parcels.items():
        if len(ids) <= 1 or None in ids or not ids <= records.keys():
            continue
        try:
            owners = unique_sizes((seq, area_hundredths(item.findtext("excluUseAr")))
                                  for seq in ids for item in by_seq[seq])
        except ValueError:
            continue
        if owners:
            shared[token] = owners
    buildings = {}
    for (token, key), ids in towers.items():
        if len(parcels[token]) <= 1 or None in parcels[token] or len(ids) != 1:
            continue
        seq = next(iter(ids))
        if seq in records:
            buildings[key] = seq
    return {"schema_version": cx.SCHEMA_VERSION, "book_version": BOOK_VERSION,
            "buildings": buildings, "shared_sizes": shared,
            "through_month": months[0][:4] + "-" + months[0][4:], "history_months": primary,
            "available_months": len(months),
            "code": code, "homes": homes, "by_seq": records, "parcels": index,
            "ambiguous_names": {n: True for n in names if n not in homes}}


def unique_sizes(observations):
    """An area can corroborate a unique official name but never identify a home alone."""
    owners = defaultdict(set)
    for seq, size in observations:
        owners[str(size)].add(seq)
    return {size: next(iter(ids)) for size, ids in owners.items() if len(ids) == 1}


def _phase_label(name):
    return cx._canon(re.sub(r"\([0-9]+(?:-[0-9]+)?\)$", "", name.strip()))


def compatible_phases(listed, official):
    """A parcel cannot excuse conflicting phases or lettered blocks."""
    if listed == official:
        return True
    a, b = _phase_label(listed), _phase_label(official)
    if not a or not b:
        return False
    for pattern in (r"[0-9]+", r"([a-z])(?:블럭|블록|단지|동|$)"):
        left, right = re.findall(pattern, a), re.findall(pattern, b)
        if left and right and left != right:
            return False
    return True


def paired_phase(row, book, token, tower_seq):
    """Only split an explicit '…1,2차' listing when tower and exclusive size agree."""
    pair = re.fullmatch(r"([가-힣]{4,})([1-9]),([1-9])차", row["단지명"])
    if not pair or pair[2] == pair[3]:
        return False
    sizes = book.get("shared_sizes", {}).get(token, {})
    try:
        size = area_hundredths(row["ref"]["전용면적"])
    except (KeyError, TypeError, ValueError):
        return False
    owners = set(sizes.values())
    if len(owners) != 2 or sizes.get(str(size)) != tower_seq:
        return False
    names = set()
    for seq in owners:
        home = book["by_seq"].get(seq) or {}
        if (home.get("apt_seq") != seq or home.get("parcel_key") != token
                or home.get("trade_dong") != row["동"]):
            return False
        names.add((home.get("단지명") or "").removesuffix("차"))
    return names == {pair[1] + pair[2], pair[1] + pair[3]}


def compatible_names(listed, official):
    if not compatible_phases(listed, official):
        return False
    a, b = _phase_label(listed), _phase_label(official)
    # Do not use an unrelated name even on a currently unique trading parcel.
    if a == b:
        return True
    a, b = (re.sub(r"단지|블럭|블록|[0-9]+차|[0-9]+", "", n) for n in (a, b))
    return any(a[i:i+2] in b for i in range(len(a)-1))
