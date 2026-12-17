"""국토부 월별 집계와 KB 이력의 교차 검증. 기본 계산식으로 로컬 파일만 읽는다."""

import argparse
from datetime import date
import json
from pathlib import Path

from realty_signal import store
from realty_signal.real_trade_validation import summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, default=store.V2_REAL_TRADE_DIR)
    parser.add_argument("--asof", type=date.fromisoformat)
    parser.add_argument("--first-month", default="200801")
    parser.add_argument("--last-month")
    parser.add_argument("--min-peers", type=int, default=3)
    args = parser.parse_args()
    result = summary(store.load(), args.archive, asof=args.asof, first_month=args.first_month,
                     last_month=args.last_month, min_peers=args.min_peers)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
