"""Replay only the additional price bands. No ad prices, registry look-ahead or personal data."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import json
from pathlib import Path
from statistics import median

from scripts.audit.adjusted_sales import errors, load
from realty_signal import store
from realty_signal.market_outcomes import month_index
from realty_signal.services import complex_identity as ci, price_adjustment as model


def _known(row, contract, cutoff):
    registered = ci.registered_on(row.get("registered"))
    if registered and contract <= registered < cutoff:
        return row
    return {**row, "tower": None} if "tower" in row else row


def evaluate(data, kb, months, lag=45):
    if lag <= 0:
        raise ValueError("positive lag required")
    groups = defaultdict(list)
    for (code, seq, coarse, _, dong, lot), sales in data.items():
        token = ci.parcel_key(code, dong, lot)
        if token:
            groups[code, seq, token].extend((day, coarse, row) for day, row in sales)
    stats, scores = defaultdict(Counter), defaultdict(lambda: defaultdict(list))
    for ym in months:
        day = datetime.strptime(ym, "%Y%m").date()
        factors = model.make_factors(kb, day)
        for (code, seq, token), sales in groups.items():
            targets = [(g, r) for d, g, r in sales if d.replace(day=1) == day]
            if not targets:
                continue
            available = [(month_index(day)-month_index(d), g, _known(r, d, day)) for d, g, r in sales
                         if (day-d).days >= lag and month_index(day)-month_index(d) < 24]
            history = [r for _, _, r in available]
            for coarse, t in targets:
                stats["total"]["targets"] += 1
                size, floor, actual = t["area100"], t["층"], t["가격"]
                recent = [r for age, g, r in available if g == coarse and age < 12]
                near, _ = model.select_window([r for r in recent if abs(r["층"]-floor) <= 2], day, months=12)
                fine = [r for age, _, r in available if age < 12 and r["area100"] == size]
                args = fine, size/100, floor, day, 12, factors.get(code)
                if len(near) >= 3 or model.reference(*args) or model.reference(*args, sparse=True):
                    stats["total"]["existing"] += 1
                    continue
                inputs = history, size/100, floor, day, 24, factors.get(code)
                previous = model.local_band(*inputs, tower=t.get("tower"), stabilize=False)
                # The target's tower is conditional on the ad disclosing it. Report the
                # identical replay without it, since past ads cannot be reconstructed.
                band = model.local_band(*inputs, tower=t.get("tower")) or model.supported_band(*inputs)
                if not band:
                    band = model.checked_floor_band(*inputs, tower=t.get("tower"))
                if not band:
                    if previous:
                        raise AssertionError("lost a previously eligible comparison")
                    continue
                anonymous = (model.local_band(*inputs) or model.supported_band(*inputs)
                             or model.checked_floor_band(*inputs))
                midpoint = (band["low"] + band["high"])/2
                prices = [r["가격"] for age, _, r in available if age < band["months"]
                          and (model.floor_factor(r["층"]) or band.get("support") in {"upper", "floor_check", "tower_check"})
                          and band["min_m2"] <= r["area100"]/100 <= band["max_m2"]]
                keys = ["total", "similar" if band["similar"] else "exact",
                        "older" if band["months"] > 12 else "recent", code,
                        "paired" if previous else "new", ("paired:" if previous else "new:") + code]
                if band.get("support"):
                    keys.append(band["support"])
                    if band["support"] in {"floor_check", "tower_check"}:
                        keys.append("crosscheck")
                if band.get("same_tower_count"):
                    keys.append("same_tower")
                if band.get("trend_pairs"):
                    keys.append("trend")
                for key in keys:
                    stats[key]["additional"] += 1
                    stats[key]["inside"] += int(band["low"] <= actual <= band["high"])
                    scores[key]["mid"].append(abs(midpoint/actual - 1)*100)
                    scores[key]["raw"].append(abs(median(prices)/actual - 1)*100)
                    for label, other in (("previous", previous), ("without_tower", anonymous)):
                        if other:
                            value = (other["low"] + other["high"]) / 2
                            scores[key][label].append(abs(value/actual - 1)*100)
    return {k: {**s, **{metric: errors(values) for metric, values in scores[k].items()}}
            for k, s in stats.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--asof", required=True, type=date.fromisoformat)
    parser.add_argument("--codes", nargs="+", help="Only replay complete districts in this cohort")
    args = parser.parse_args()
    kb = store.load()
    data, n = load(args.archives, kb, args.asof, start="202409", provisional="202611", towers=True)
    if args.codes:
        data = {k: v for k, v in data.items() if k[0] in args.codes}
        n = len({k[0] for k in data})
        if n != len(set(args.codes)):
            raise SystemExit("Incomplete requested cohort")
    if not n:
        raise SystemExit("No complete district history")
    months = ["202608", "202609", "202610"]
    print(json.dumps({"districts": n, "sales": sum(map(len, data.values())),
                      "review": evaluate(data, kb, months), "lag60": evaluate(data, kb, months, 60),
                      "provisional": evaluate(data, kb, ["202611"])}, ensure_ascii=False))
