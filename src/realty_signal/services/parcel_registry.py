"""Cross-check public parcel identities without storing listings or calling APIs on reads."""
from datetime import date
from functools import lru_cache
from hashlib import sha256
import gzip
import json
from pathlib import Path
import re

from realty_signal import db
from realty_signal.ingest import building, complex as cx, transaction_source
from realty_signal.services import complex_identity as ci
from realty_signal.time_kst import today_kst


@lru_cache(maxsize=1)
def _snapshot():
    path = Path(building.__file__).with_name("kapt_index.json.gz")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        return date.fromisoformat(data["asof"]), data["parcels"], data.get("roads", {})
    except (OSError, ValueError, KeyError, TypeError, EOFError):
        return None, {}, {}


def index():
    return _snapshot()[:2]


def _road(item, code):
    def text(key):
        return (item.findtext(key) or "").strip()

    main, sub = text("roadNmBonbun"), text("roadNmBubun")
    if (text("roadNmSggCd") != code or text("roadNmbCd") not in ("", "0")
            or not all(re.fullmatch(r"[0-9]{5}", n) for n in (main, sub))):
        return None
    number = str(int(main)) + (f"-{int(sub)}" if int(sub) else "")
    return ci.road_key(code, text("umdNm"), text("roadNm"), number)


def verify(rows, address, record, trade_name):
    """Do not infer a match from the first tower, or from a truncated response."""
    if not rows or len(rows) >= 100 or not trade_name:
        return False
    total, keys, labels = 0, set(), set()
    for row in rows:
        if (tuple(row.get(k) for k in ("sigunguCd", "bjdongCd", "bun", "ji")) != address
                or row.get("platGbCd") != "0"):
            return False
        if row.get("mainPurpsCdNm") != "공동주택":
            continue
        count = int(row.get("hhldCnt") or 0)
        if count <= 0:
            continue
        pk = row.get("mgmBldrgstPk")
        if not pk or pk in keys or row.get("useAprDay") != record[2]:
            return False
        labels.add(cx._canon(row.get("bldNm") or ""))
        keys.add(pk)
        total += count
    if total != record[3] or total <= 0:
        return False
    # An alias needs a literal bridge between the trade and the title, never just
    # a common substring on the same site. Identical K-apt and MOLIT names need no alias.
    return record[1] == trade_name or (labels == {trade_name} and ci.compatible_phases(record[1], trade_name))


def _title(address, record, trade_name, key):
    rows = building._items("getBrTitleInfo", *address, key, complete=True)
    if not rows:
        return None
    fields = ("sigunguCd", "bjdongCd", "bun", "ji", "platGbCd", "mainPurpsCdNm",
              "mgmBldrgstPk", "useAprDay", "hhldCnt", "bldNm")
    return verify([{k: (r.findtext(k) or "").strip() for k in fields} for r in rows], address, record, trade_name)


def _address(item, code):
    parts = tuple((item.findtext(k) or "").strip() for k in ("sggCd", "umdCd", "bonbun", "bubun"))
    if (parts[0] != code or item.findtext("landCd") != "1"
            or not all(re.fullmatch(r"[0-9]{%d}" % n, p) for n, p in zip((5,5,4,4), parts))):
        return None
    lot = str(int(parts[2])) + (f"-{int(parts[3])}" if int(parts[3]) else "")
    return parts if lot == (item.findtext("jibun") or "").strip() else None


def enrich(book, sales, names, key, *, limit=3):
    stamp, parcels = index()
    if not stamp or not 0 <= (today_kst() - stamp).days <= 90:
        return
    code, addresses = book["code"], {}
    wanted = {cx._canon(n) for n in names}
    ranked, bridge, owners = {}, {}, {}
    roads = _snapshot()[2]
    for item in sales:
        if cx._ym_of(item) == "" or transaction_source.cancelled(item):
            continue
        seq = (item.findtext("aptSeq") or "").strip()
        road = _road(item, code)
        alternate = roads.get(road)
        if alternate:
            owners.setdefault(alternate, set()).add(seq)
        home = book["by_seq"].get(seq)
        if not home or not home.get("parcel_key"):
            continue
        token = home["parcel_key"]
        record = parcels.get(token)
        if book["parcels"].get(token) != seq:
            continue
        if not record:
            # Old K-apt parcel and current MOLIT parcel must share exactly one road
            # address throughout the book. An occupied alternate parcel is a veto.
            if (not alternate or alternate in book["parcels"]
                    or bridge.setdefault(seq, alternate) != alternate):
                addresses[seq] = None
                continue
            record = parcels.get(alternate)
            if not record or not ci.compatible_phases(record[1], home["단지명"]):
                continue
        name = cx._canon(home["단지명"])
        if name not in wanted and record[1] not in wanted:
            continue
        if (item.findtext("buildYear") != record[2][:4]
                or ci.parcel_key(code, item.findtext("umdNm"), item.findtext("jibun")) != token):
            addresses[seq] = None
            continue
        address = _address(item, code)
        if addresses.setdefault(seq, address) != address:
            addresses[seq] = None
        ranked[seq] = record
    # The single renewable lease serializes cold calls across inventory refreshes.
    # Reuse complete checks. Limit cold calls across the district, never per ad.
    calls = 0
    # Prioritize a K-apt name alias that cannot be resolved by the trade name alone.
    priority = sorted(ranked, key=lambda s: (s not in bridge, ranked[s][1] not in wanted or
                      cx._canon(book["by_seq"][s]["단지명"]) in wanted))
    for seq in priority:
        record = ranked[seq]
        address = addresses[seq]
        if not address or (seq in bridge and owners.get(bridge[seq]) != {seq}):
            continue
        home = book["by_seq"][seq]
        token = home["parcel_key"]
        cache = "registry:titles:v1:" + sha256((token + "|".join(address)).encode()).hexdigest()
        trade_name = cx._canon(home["단지명"])
        result = db.kv_get(cache, max_age=30 * 86400)
        if not isinstance(result, dict) or result.get("record") != record or result.get("name") != trade_name:
            if calls >= limit or db.kv_get(cache + ":retry", max_age=86400):
                continue
            calls += 1
            valid = _title(address, record, trade_name, key)
            if valid is None:
                # A transient failure cannot establish a negative identity.
                db.kv_set(cache + ":retry", True)
                continue
            result = {"record": record, "name": trade_name, "valid": valid, "checked": today_kst().isoformat()}
            db.kv_set(cache, result)
        if result.get("valid") is True:
            home["registry"] = {"asof": stamp.isoformat(), "checked": result["checked"], "name": record[1]}
            if seq in bridge:
                home["registry"]["road"] = True
                book.setdefault("road_parcels", {})[bridge[seq]] = seq


def current(value):
    if not isinstance(value, dict):
        return False
    try:
        today = today_kst()
        return (0 <= (today - date.fromisoformat(value["asof"])).days <= 90 and
                0 <= (today - date.fromisoformat(value["checked"])).days <= 30)
    except (KeyError, TypeError, ValueError):
        return False
