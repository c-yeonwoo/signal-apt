"""Offline audit of supplied public ApplyHome responses. No database or network."""

import argparse
import json
from datetime import datetime
from realty_signal.time_kst import now_kst
from pathlib import Path

from realty_signal.ingest.applyhome import parse_notices
from realty_signal.services.presale_schedule import identify


def compare(payload):
    return [
        row
        for kind in ("APT", "Remndr", "OPT")
        for row in identify(parse_notices(payload.get(kind, {}).get("notices", []), kind))
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--strategy", type=Path)
    parser.add_argument("--today")
    parser.add_argument(
        "--at", type=datetime.fromisoformat, help="Check a specific instant (ISO with UTC offset)"
    )
    parser.add_argument(
        "--with-evidence", action="store_true", help="Apply reviewed notice versions, as in the app"
    )
    args = parser.parse_args()
    data = json.loads(args.input.read_text())
    if args.strategy:
        if not args.today:
            parser.error("--strategy requires --today YYYY-MM-DD")
        from realty_signal.services.presale_strategy import compare_strategy

        if args.at and (args.at.tzinfo is None or now_kst(args.at).date().isoformat() != args.today):
            parser.error("--at needs an offset and must fall on --today in Korea")
        result = compare_strategy(
            data,
            json.loads(args.strategy.read_text()),
            args.today,
            with_evidence=args.with_evidence,
            instant=args.at,
        )
    else:
        result = compare(data)
    print(json.dumps(result, ensure_ascii=False, indent=2))
