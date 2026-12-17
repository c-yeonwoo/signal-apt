"""Check extracted PDF price rows against the reviewed schedule. No web calls or writes.

Use pdftotext -layout notice.pdf notice.txt; supply the text and public notice id.
Print only numeric reconciliation, never the contents of the document.
"""

import argparse
import re
from pathlib import Path

from realty_signal.services.presale_evidence import EDITIONS, price_options


def payment_rows(text):
    """Read table rows, ignoring land/construction/tax columns before the total.

    Keep only a unique total equal to the sum of the following 2+ installments.
    Ambiguous and wrapped rows cannot validate a reviewed edition.
    """
    money = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?![\d,])")
    for line in text.splitlines():
        amounts = [int(x.replace(",", "")) for x in money.findall(line)]
        hits = []
        for i, total in enumerate(amounts):
            paid = 0
            for j in range(i + 1, len(amounts)):
                paid += amounts[j]
                if j >= i + 2 and paid == total:
                    hits.append(amounts[i : j + 1])
                if paid >= total:
                    break
        if len(hits) == 1:
            yield hits[0]


def verify(text, doc):
    expected = [
        [row["price"], *(p["won"] for p in row["payments"])]
        for spec in doc.models.values()
        for row in price_options(doc, spec)
    ]
    rows = list(payment_rows(text))
    if rows != expected or not rows:
        raise ValueError("공급금액표 불일치 · 원문 재검토 필요")
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("notice")
    parser.add_argument("text", type=Path)
    args = parser.parse_args()
    doc = EDITIONS["APT", args.notice, args.notice]
    print(verify(args.text.read_text(encoding="utf-8"), doc), "개 행의 분양가와 회차별 금액 일치")
