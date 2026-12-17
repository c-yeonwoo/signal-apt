"""Reviewed public price tables. No profile, eligibility rule or budget belongs here."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PriceTable:
    published: str
    reviewed: str
    url: str
    page: int
    floor_prices: tuple[int, ...]  # 만원, in the order shown in the notice


# Source, house, announcement, model, type, publication date, general and first-home units.
# A changed public record falls back to API-only review. Never match by complex name.
_TABLES = {
    ("APT", "2026000610", "2026000610", "02", "059.9900", "2026-12-11", 11, 1): PriceTable(
        published="2026-12-16",
        reviewed="2026-12-17",
        url="https://www.arc-thehue.com/pdf/notice_short.pdf?v=1",
        page=1,
        floor_prices=(109040, 111110, 112150, 114230, 116310),
    )
}


def reviewed_price(row, model, today):
    key = (
        row["원천유형"],
        row["관리번호"],
        row["공고번호"],
        model["모델번호"],
        str(model.get("주택형") or "").strip(),
        row["모집공고일"],
        model["일반공급"],
        model["생애최초"],
    )
    table = _TABLES.get(key)
    if (
        not table
        or today < table.reviewed
        or row.get("정정대상")
        or model.get("분양가") != max(table.floor_prices)
        or not row.get("청약접수마감")
        or today > row["청약접수마감"]
    ):
        return None
    return {
        "최저가": min(table.floor_prices),
        "정정일": table.published,
        "확인일": table.reviewed,
        "url": table.url,
        "쪽": table.page,
    }
