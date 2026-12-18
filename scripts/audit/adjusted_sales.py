"""Read-only replay. Output only aggregate errors, never ad identifiers or transaction rows."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from statistics import mean, median
import xml.etree.ElementTree as ET

from realty_signal import store
from realty_signal.area import area_hundredths
from realty_signal.ingest import transaction_source as source
from realty_signal.ingest.complex import _TRADE
from realty_signal.market_outcomes import as_trade, cohort
from realty_signal.real_trade_validation import shift_month
from realty_signal.services import price_adjustment as model
from realty_signal.services.cycle_volume import FIRST_CONTRACT_MONTH
from realty_signal.services.quote_check import select_window
from realty_signal.services.tier_rotation import districts
from realty_signal.time_kst import KST

MONTHS = [shift_month("202509", i) for i in range(14)]


def load(paths, kb, asof, *, identity=False, provisional=None, start=None, towers=False):
    """Deduplicate overlapping archives by source identity, not sale attributes."""
    months = list(MONTHS)
    if start:
        if not "200601" <= start <= months[0] or datetime.strptime(start, "%Y%m").strftime("%Y%m") != start:
            raise ValueError("invalid first contract month")
        while months[0] > start:
            months.insert(0, shift_month(months[0], -1))
    if provisional:
        months.append(provisional)
    keys = {sha256(f"{source.SCHEMA_VERSION}:{_TRADE}:{code}:{ym}".encode()).hexdigest(): (code, ym)
            for code in districts(kb).values() if FIRST_CONTRACT_MONTH.get(code, "") <= months[0]
            for ym in months}
    revisions = {}
    for path in paths:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as conn:
            for key, digest, ts in conn.execute("SELECT identity,hash,fetched_at FROM source_revisions"):
                if key not in keys or datetime.fromtimestamp(ts, KST).date() > asof:
                    continue
                _, ym = keys[key]
                next_month = datetime.strptime(shift_month(ym, 1), "%Y%m").date()
                if ym != provisional and (datetime.fromtimestamp(ts, KST).date() - next_month).days < 44:
                    continue
                if key not in revisions or revisions[key][0] < ts:
                    revisions[key] = ts, path, digest
    present = set(keys[k] for k in revisions)
    complete = {code for code in districts(kb).values() if all((code, ym) in present for ym in months)}
    data = defaultdict(list)
    for path in paths:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as conn:
            for key, (_, db, digest) in revisions.items():
                code, ym = keys[key]
                if db != path or code not in complete:
                    continue
                raw, = conn.execute("SELECT payload FROM source_revisions WHERE identity=? AND hash=?",
                                    (key, digest)).fetchone()
                month = source._unpack(json.loads(raw))
                if (month["status"] != "ok" or month["observed_month"] != ym
                        or month["schema_version"] != source.SCHEMA_VERSION
                        or source._content_hash(month["items"]) != digest
                        or len(month["items"]) + month["cancelled"] != month["api_total"]):
                    raise ValueError("invalid source revision")
                for xml in month["items"]:
                    node = ET.fromstring(xml)
                    if node.findtext("sggCd") != code:
                        raise ValueError("wrong district")
                    trade = as_trade(node, ym)
                    if trade:
                        group, (day, floor, price) = trade
                        loc = (node.findtext("umdNm"), node.findtext("jibun"))
                        names = {"name": node.findtext("aptNm")} if identity else {}
                        if towers:
                            from realty_signal.services.complex_identity import building_key, parcel_key
                            tower = building_key(parcel_key(code, *loc), node.findtext("aptDong"))
                            if tower:
                                names.update(tower=tower, registered=(node.findtext("rgstDate") or "").strip())
                        data[group + loc].append((day, {**names, "층": floor, "가격": price, "준공연도": group[3],
                            "거래월": day.strftime("%Y-%m"), "area100": area_hundredths(node.findtext("excluUseAr"))}))
    return data, len(complete)


def coefficients(data):
    buckets = defaultdict(list)
    for trades in data.values():
        groups = defaultdict(list)
        for day, row in trades:
            if day < date(2026, 5, 1):
                groups[row["거래월"], row["area100"]].append(row)
        for rows in groups.values():
            mid = [r["가격"] for r in rows if 6 <= r["층"] <= 15]
            if mid:
                anchor = median(mid)
                for r in rows:
                    f = r["층"]
                    if f <= 30 and not 6 <= f <= 15:
                        buckets[f if f <= 5 else 16 if f <= 20 else 21].append(r["가격"] / anchor)
    return {b: [len(v), round(median(v), 4)] for b, v in sorted(buckets.items())}


def errors(values):
    if not values:
        return None
    values.sort()
    return {"n": len(values), "mean": round(mean(values), 3), "median": round(median(values), 3),
            "p90": round(values[(9*len(values)-1)//10], 3),
            "within5": round(100*sum(x <= 5+1e-10 for x in values)/len(values), 2)}


def replay(data, kb, lag, months=MONTHS[-3:]):
    """Hold out entire months. Use only sales at least lag days old at the start of each month."""
    if lag < 1:
        raise ValueError("positive reporting lag required")
    days = {ym: datetime.strptime(ym, "%Y%m").date() for ym in months}
    factors = {ym: model.make_factors(kb, d) for ym, d in days.items()}
    scores = defaultdict(lambda: defaultdict(list))
    counts = defaultdict(int)
    for (code, _, size, *_), trades in data.items():
        for ym, day in days.items():
            targets = [r for d, r in trades if (d.year, d.month) == (day.year, day.month)]
            if not targets:
                continue
            history = [r for d, r in trades if (day - d).days >= lag
                       and (day.year - d.year)*12 + day.month - d.month < 12]
            for t in targets:
                floor = t["층"]
                near, _ = select_window([r for r in history if abs(floor-r["층"]) <= 2], day, months=12)
                old = median(r["가격"] for r in near) if len(near) >= 3 else None
                factors_for_code = factors[ym].get(code)
                ref = model.reference(history, t["area100"]/100, floor, day, 12, factors_for_code, blend=False)
                for bucket in ("all", ym, code[:2], code, cohort(size), "floor1-5" if floor<=5 else "floor6+"):
                    counts[bucket] += 1
                    group = scores[bucket]
                    def add(label, value):
                        group[label].append(abs(value/t["가격"]-1)*100)
                    if old:
                        add("previous", old)
                    if old or ref:
                        add("combined", ref["price"] if ref else old)
                    if not ref:
                        continue
                    if old:
                        add("paired_old", old)
                        add("paired_new", ref["price"])
                    else:
                        add("additional", ref["price"])
                    add("fine", ref["raw_median"])
                    add("floor", ref["floor_median"])
                    add("adjusted", ref["price"])
                if ref:
                    pool = [r for r in history if ref["first"] <= r["거래월"] <= ref["last"]
                            and model.floor_factor(r["층"]) and r["거래월"] in factors_for_code[1]]
                    if any(r["area100"] != t["area100"] for r in pool):
                        mixed = median(r["가격"] * model.floor_factor(floor) / model.floor_factor(r["층"])
                                       * factors_for_code[1][r["거래월"]] for r in pool)
                        scores["all"]["mixed_area"].append(abs(mixed/t["가격"]-1)*100)
                        scores["all"]["fine_area"].append(abs(ref["price"]/t["가격"]-1)*100)
    return {k: {"targets": counts[k], **{m: errors(v) for m,v in g.items()}} for k,g in scores.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    parser.add_argument("--asof", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    kb = store.load()
    data, n = load(set(args.archives), kb, args.asof)
    if not n:
        raise SystemExit("No complete district histories")
    print(json.dumps({"districts": n, "eligible": sum(map(len, data.values())),
                      "training": coefficients(data),
                      "holdout": replay(data, kb, 45),
                      "sensitivity60": replay(data, kb, 60)["all"]}, indent=2))
