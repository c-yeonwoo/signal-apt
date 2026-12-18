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


def evaluate(data, kb, months, lag=45):
    if lag <= 0:
        raise ValueError("positive lag required")
    groups = defaultdict(list)
    for (code, seq, coarse, _, dong, lot), sales in data.items():
        token = ci.parcel_key(code, dong, lot)
        if token:
            groups[code, seq, token].extend((day, coarse, row) for day, row in sales)
    stats, errors_by, raw = defaultdict(Counter), defaultdict(list), defaultdict(list)
    for ym in months:
        day = datetime.strptime(ym, "%Y%m").date()
        factors = model.make_factors(kb, day)
        for (code, seq, token), sales in groups.items():
            targets = [(g, r) for d, g, r in sales if d.replace(day=1) == day]
            if not targets:
                continue
            available = [(month_index(day)-month_index(d), g, r) for d, g, r in sales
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
                band = model.history_band(history, size/100, floor, day, 24, factors.get(code))
                if not band:
                    continue
                midpoint = (band["low"] + band["high"])/2
                prices = [r["가격"] for age, _, r in available if age < band["months"]
                          and model.floor_factor(r["층"]) and band["min_m2"] <= r["area100"]/100 <= band["max_m2"]]
                for key in ("total", "similar" if band["similar"] else "exact",
                            "older" if band["months"] > 12 else "recent", code):
                    stats[key]["additional"] += 1
                    stats[key]["inside"] += int(band["low"] <= actual <= band["high"])
                    errors_by[key].append(abs(midpoint/actual - 1)*100)
                    raw[key].append(abs(median(prices)/actual - 1)*100)
    return {k: {**s, "mid": errors(errors_by[k]), "raw": errors(raw[k])} for k,s in stats.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--asof", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    kb = store.load()
    data, n = load(args.archives, kb, args.asof, start="202409", provisional="202611")
    if not n:
        raise SystemExit("No complete district history")
    months = ["202608", "202609", "202610"]
    print(json.dumps({"districts": n, "sales": sum(map(len, data.values())),
                      "review": evaluate(data, kb, months), "lag60": evaluate(data, kb, months, 60),
                      "provisional": evaluate(data, kb, ["202611"])}, ensure_ascii=False))
