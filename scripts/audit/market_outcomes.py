"""Measure price errors from an isolated MOLIT archive. Collection requires explicit opt-in."""
import argparse
from datetime import date
import json
from pathlib import Path

from realty_signal import store
from realty_signal.ingest import transaction_source as source
from realty_signal.ingest.complex import _TRADE
from realty_signal.market_outcomes import evaluate, read_archive, score
from realty_signal.real_trade import month_range


def collect(path):
    """Explicit opt-in. Use only a dedicated empty directory and the configured background budget."""
    from realty_signal import config, db
    from time import sleep
    if path.exists() or any(path.parent.iterdir()):
        raise ValueError("use an empty isolated directory")
    db.DB = path
    config.load_env()
    key = config.public_data_key()
    if not key:
        raise ValueError("missing source key")
    kb = store.load()
    if not kb.identity_verified:
        raise ValueError("missing verified KB district codes")
    codes = {v[:5] for v in kb.codes.values() if v.startswith("11") and v[2:5] != "000"
             and v[5:] == "00000" and v.isdigit()}
    if len(codes) != 25:
        raise ValueError("check Seoul coverage before collecting")
    codes.update({"41465", "41135", "41360", "41117", "41173", "41281", "41597"})
    for ym in month_range("202509", "202610"):
        for district in sorted(codes):
            result = source.fetch_items(_TRADE, district, key, ym, background=True)
            if result["status"] != "ok":
                raise RuntimeError(f"failed month {district} {ym}")
            sleep(.4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--asof", type=date.fromisoformat, required=True)
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    if args.collect:
        collect(args.archive)
    data, counts = read_archive(args.archive, args.asof)
    if not data:
        raise SystemExit("no mature records")
    print(json.dumps({"counts": counts, "groups": evaluate(data),
                      "sensitivity": {n: evaluate(data, lag=n).get("holdout/all/all", score([])) for n in (1, 30, 60)}},
                     ensure_ascii=False, indent=2))
