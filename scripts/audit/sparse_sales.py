"""Aggregate-only replay of price bands and shared-lot identity on public sale archives."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import json
from pathlib import Path
from statistics import median

from scripts.audit.adjusted_sales import errors, load
from realty_signal import store
from realty_signal.area import area_group
from realty_signal.ingest.complex import _canon
from realty_signal.services import complex_identity as ci, price_adjustment as model
from realty_signal.services.quote_check import select_window

# Fixed from the previous report. These codes are not inputs to the estimator.
REVIEW = ("28245", "41220", "41285", "41287", "41480", "41550", "41670", "41830")


def identity_check(data, day, lag):
    """Hide later aptSeq and tower information. Evaluate official name + size agreement only."""
    names, lots, size_rows = defaultdict(set), defaultdict(set), defaultdict(list)
    known, addresses = defaultdict(set), defaultdict(set)
    targets = []
    for (code, seq, _, _, dong, lot), sales in data.items():
        key = ci.parcel_key(code, dong, lot)
        if not key:
            continue
        for d, row in sales:
            name = _canon(row["name"] or "")
            if not name:
                continue
            if d.replace(day=1) == day:
                targets.append((key, code, dong, name, row["area100"], seq))
            if (day-d).days >= lag and (day.year-d.year)*12 + day.month-d.month < 12:
                names[code, name].add(seq)
                addresses[code, seq].add(key)
                known[code, seq, dong, row["area100"]].add(row["거래월"])
                lots[key].add(seq)
                size_rows[key].append((seq, row["area100"]))
    shared = {key: ci.unique_sizes(size_rows[key]) for key in lots if len(lots[key]) > 1}
    counts = Counter()
    for key, code, dong, name, size, truth in targets:
        if len(names[code, name]) == 1:
            candidate = next(iter(names[code, name]))
            tokens = addresses[code, candidate]
            if (len(tokens) == 1 and len(lots[next(iter(tokens))]) == 1
                    and len(known[code, candidate, dong, size]) >= 2):
                counts["masked_lot_matched"] += 1
                counts["masked_lot_wrong"] += int(candidate != truth)
        if key not in shared:
            continue
        counts["shared"] += 1
        guess = shared[key].get(str(size))
        if guess and names[code, name] == {guess}:
            counts["matched"] += 1
            counts["wrong"] += int(guess != truth)
    return counts


def rounded_area_check(data, day, lag, factors):
    """Replay a two-decimal ad surface, keeping 0.1 m² observations undisturbed."""
    buckets = defaultdict(list)
    targets = []
    for (code, seq, coarse, year, dong, lot), sales in data.items():
        group = (code, seq, year, dong, lot)
        for d, row in sales:
            if d.replace(day=1) == day and row["area100"] % 10 == 5:
                targets.append((group, row))
            if (day-d).days >= lag and (day.year-d.year)*12+day.month-d.month < 12:
                buckets[group, coarse].append(row)
    result, deviations = Counter(), []
    for group, t in targets:
        size, floor = t["area100"], t["층"]
        ad_area = size/100
        standard = buckets[group, area_group(ad_area)]
        near, _ = select_window([r for r in standard if abs(r["층"]-floor) <= 2], day, months=12)
        args = ad_area, floor, day, 12, factors.get(group[0])
        if (len(near) >= 3 or model.reference(standard, *args)
                or model.reference(standard, *args, sparse=True)):
            continue
        other = [r for r in buckets[group, area_group((size-1)/100)] if r["area100"] == size]
        if not other:
            continue
        ref = model.reference(standard+other, *args)
        if ref:
            result["adjusted"] += 1
            deviations.append(abs(ref["price"]/t["가격"]-1)*100)
        else:
            band = model.reference(standard+other, *args, sparse=True)
            if band:
                result["ranges"] += 1
                result["inside"] += int(band["low"] <= t["가격"] <= band["high"])
    return result, deviations


def evaluate(data, kb, months, lag=45):
    if lag < 1:
        raise ValueError("positive lag required")
    counts, scores, ids = defaultdict(Counter), defaultdict(lambda: defaultdict(list)), Counter()
    rounded, deviations = Counter(), []
    for ym in months:
        day = datetime.strptime(ym, "%Y%m").date()
        factors = model.make_factors(kb, day)
        ids.update(identity_check(data, day, lag))
        recovered, delta = rounded_area_check(data, day, lag, factors)
        rounded.update(recovered)
        deviations.extend(delta)
        for (code, *_), sales in data.items():
            targets = [r for d, r in sales if d.replace(day=1) == day]
            if not targets:
                continue
            history = [r for d, r in sales if (day-d).days >= lag and (day.year-d.year)*12+day.month-d.month < 12]
            for t in targets:
                floor, actual = t["층"], t["가격"]
                near, _ = select_window([r for r in history if abs(floor-r["층"]) <= 2], day, months=12)
                raw = median(r["가격"] for r in near) if len(near) >= 3 else None
                args = history, t["area100"]/100, floor, day, 12, factors.get(code)
                ref = model.reference(*args)
                band = None if raw or ref else model.reference(*args, sparse=True)
                for key in ("all", "eight" if code in REVIEW else "others", code):
                    n, group = counts[key], scores[key]
                    n["targets"] += 1
                    if raw or ref:
                        n["previous"] += 1
                    if raw and ref:
                        n["blended"] += int("index_price" in ref)
                        for name, value in (("raw", raw), ("fine", ref["raw_median"]),
                                            ("floor", ref["floor_median"]),
                                            ("v8", ref.get("index_price", ref["price"])), ("v9", ref["price"])):
                            group[name].append(abs(value/actual-1)*100)
                    if band:
                        n["ranges"] += 1
                        n["inside"] += int(band["low"] <= actual <= band["high"])
                        midpoint = (band["low"] + band["high"])/2
                        group["midpoint"].append(abs(midpoint/actual-1)*100)
                        prices = [r["가격"] for r in history if r["area100"] == t["area100"]
                                  and model.floor_factor(r["층"])]
                        group["sparse_raw"].append(abs(median(prices)/actual-1)*100)
    return {"identity": ids, "rounded": {**rounded, "error": errors(deviations)},
            **{k: {**n, **{m: errors(v) for m, v in scores[k].items()}}
               for k, n in counts.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    parser.add_argument("--asof", type=date.fromisoformat, required=True)
    parser.add_argument("--provisional-nov", action="store_true", help="Also require Nov 2026, still subject to late reports")
    args = parser.parse_args()
    kb = store.load()
    data, n = load(set(args.archives), kb, args.asof, identity=True,
                   provisional="202611" if args.provisional_nov else None)
    if not n:
        raise SystemExit("No complete district histories")
    print(json.dumps({"districts": n, "eligible": sum(map(len, data.values())),
                      "earlier": evaluate(data, kb, ["202605", "202606", "202607"]),
                      "diagnostic": evaluate(data, kb, ["202608", "202609", "202610"]),
                      "lag60": evaluate(data, kb, ["202608", "202609", "202610"], 60),
                      "provisional": evaluate(data, kb, ["202611"]) if args.provisional_nov else None}, indent=2))
