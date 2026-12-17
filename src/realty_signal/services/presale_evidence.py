"""Reviewed notice versions. Amounts are integer KRW except for ApplyHome prices (만원).

Only attach a payment table when the *current* source, dates, route, model and
counts still agree with the reviewed publication. Never supply a missing rank.
"""

from dataclasses import dataclass
from datetime import datetime
import re

from realty_signal.services.presale_schedule import valid_day
from realty_signal.time_kst import now_kst


@dataclass(frozen=True)
class Model:
    kind: str
    general: int
    first: int
    special: int
    # Each group is a separate line in the notice, even for the same type/floor.
    groups: tuple[tuple[str, tuple[int, ...]], ...]


@dataclass(frozen=True)
class Edition:
    name: str
    address: str
    published: str
    revised: str | None
    checked: str
    source: str
    page: int
    priority: str
    rank_one: str
    contract: tuple[str, str]
    winner: str
    days: tuple[str, str, str, str | None]  # local, other, second, special
    models: dict[str, Model]
    layout: str
    opens: str = "09:00"
    closes: str = "17:30"


# 2026000635 original p.4–5 (priority, dates), p.6–7 (prices), p.8 (rank).
# 2026000610 developer's corrected summary, p.1. A new edition requires a
# fresh review even when the developer reuses a URL.
EDITIONS = {
    ("APT", "2026000635", "2026000635"): Edition(
        "시흥 은계 에피트(조합원 취소분)(2회차)",
        "경기도 시흥시 은행동 289-31번지 일원",
        "2026-12-11",
        None,
        "2026-12-17T11:54:00+09:00",
        "https://www.applyhome.co.kr/ai/aia/selectAPTLttotPblancDetail.do?houseManageNo=2026000635&pblancNo=2026000635",
        7,
        "경쟁 시 시흥시 1년 이상 계속 거주자 우선 · 그 외 수도권은 후순위",
        "1순위는 통장 가입 12개월 경과와 거주지·면적별 예치 기준 확인",
        ("2027-01-09", "2027-01-11"),
        "2026-12-29",
        ("2026-12-21", "2026-12-21", "2026-12-22", None),
        {
            "01": Model("039.1570", 1, 0, 0, (("102동 6호 라인 · 7층", (30977,)),)),
            "02": Model("048.8190", 1, 0, 0, (("102동 9호 라인 · 1층", (36500,)),)),
            "03": Model("059.0050B", 1, 0, 0, (("101동 4호 라인 · 7층", (44600,)),)),
        },
        "completed",
    ),
    ("APT", "2026000610", "2026000610"): Edition(
        "남한산성입구역 한신더휴 아르크엘",
        "경기도 성남시 중원구 금광동 4071번지 일원",
        "2026-12-11",
        "2026-12-16",
        "2026-12-17T11:54:00+09:00",
        "https://www.arc-thehue.com/pdf/notice_short.pdf?v=1",
        1,
        "해당지역은 성남시 2년 이상 계속 거주자 · 그 외 수도권은 기타지역",
        "1순위는 세대주·통장 24개월·예치금과 세대의 2주택 이상 보유 및 5년 내 당첨 이력 확인",
        ("2027-01-12", "2027-01-14"),
        "2026-12-31",
        ("2026-12-22", "2026-12-23", "2026-12-24", "2026-12-21"),
        {
            "01": Model("015.9900", 1, 0, 0, (("101동 2호", (19540,)),)),
            "02": Model("059.9900", 11, 1, 10, (("", (109040, 111110, 112150, 114230, 116310)),)),
            "03": Model("075.9900A", 8, 1, 9, (("", (120220, 122810, 124100, 126690, 129270)),)),
            "04": Model(
                "075.9900B",
                18,
                3,
                22,
                (
                    ("102동 2호", (117700, 120270, 121560, 124130, 126700)),
                    ("102동 3호", (115120, 117700, 118980, 121560, 124130)),
                ),
            ),
            "05": Model("084.9900A", 2, 1, 5, (("", (134040, 136920, 138360)),)),
            "06": Model("084.9900B", 18, 2, 20, (("", (130350, 133220, 134650, 137520, 140380)),)),
            "07": Model("104.9900", 14, 0, 2, (("", (143140, 144020, 144910, 148440, 149330)),)),
        },
        "split_deposit",
    ),
}

FLOORS = ("1층", "2층", "3~4층", "5~10층", "11~20층")
INTERIM_DAYS = ("2027-07-20", "2027-10-20", "2028-04-20", "2028-12-20", "2029-04-20", "2029-08-20")


def price_options(doc, spec):
    """Exact source installments. Never apply these rates to an unreviewed project."""
    options = []
    for line, amounts in spec.groups:
        for i, amount in enumerate(amounts):
            price = amount * 10000
            if doc.layout == "completed":
                label = line
                dues = [
                    ("계약금", "계약일", price // 10, False),
                    ("잔금", "계약 후 30일 이내", price * 9 // 10, False),
                ]
            elif doc.layout == "split_deposit":
                label = " · ".join(filter(None, (line, FLOORS[i])))
                first = 5000000 if spec.kind == "015.9900" else 10000000
                dues = [
                    ("계약금 1차", "계약일", first, False),
                    ("계약금 2차", "계약 후 30일 이내", price // 20 - first, False),
                    *(
                        (f"중도금 {n}회", day, price * share // 100, n in (1, 6))
                        for n, (day, share) in enumerate(
                            zip(INTERIM_DAYS, (5, 10, 10, 10, 10, 15), strict=True), 1
                        )
                    ),
                    ("잔금", "입주 지정일", price * 35 // 100, False),
                ]
            else:
                raise ValueError("unknown payment layout")
            if sum(d[2] for d in dues) != price or min(d[2] for d in dues) <= 0:
                raise ValueError("invalid installment total")
            options.append(
                {
                    "label": label,
                    "price": price,
                    "payments": [
                        {"label": name, "due": due, "won": won, "self_pay": own}
                        for name, due, won, own in dues
                    ],
                }
            )
    return options


def _verified(row, doc, model, spec):
    local, other, second, special = doc.days
    days = {
        "1순위 해당지역": local,
        "1순위 기타지역": other,
        "2순위 해당지역": second,
        "2순위 기타지역": second,
    }
    expected = {k: {"시작": d, "종료": d} for k, d in days.items()}
    return (
        not row.get("정정대상")
        and not row.get("stale")
        and (row.get("단지명"), row.get("주소"), row.get("주택상세")) == (doc.name, doc.address, "민영")
        and row.get("모집공고일") == doc.published
        and (row.get("특공접수시작"), row.get("특공접수마감")) == (special, special)
        and (row.get("청약접수시작"), row.get("청약접수마감")) == (special or local, second)
        and row.get("순위별기간") == expected
        and (row.get("계약시작"), row.get("계약종료")) == doc.contract
        and row.get("당첨발표") == doc.winner
        and row.get("총세대") == sum(s.general + s.special for s in doc.models.values())
        and str(model.get("주택형") or "").strip() == spec.kind
        and (model.get("일반공급"), model.get("생애최초"), model.get("특별공급"))
        == (spec.general, spec.first, spec.special)
        and model.get("분양가") == max(max(prices) for _, prices in spec.groups)
    )


def notice_analysis(row, model, today):
    """Return per-model facts, never an offer of credit or eligibility verdict."""
    start, end = (valid_day(row.get(k)) for k in ("계약시작", "계약종료"))
    base = {"status": "unreviewed", "contract": [start, end] if start and end and start <= end else None}
    if row.get("stale") or row.get("공고취소"):
        return {"status": "cancelled" if row.get("공고취소") else "stale", "contract": None}
    doc = EDITIONS.get(tuple(row.get(k) for k in ("원천유형", "관리번호", "공고번호")))
    if not doc or today < doc.checked[:10]:
        return base
    spec = doc.models.get(model.get("모델번호"))
    if not spec or not _verified(row, doc, model, spec):
        return {"status": "conflict", "contract": None}
    return {
        **base,
        "status": "reviewed",
        "url": doc.source,
        "published": doc.published,
        "revision": doc.revised,
        "checked": doc.checked,
        "page": doc.page,
        "info_pages": "1" if doc.revised else "4~5, 8",
        "priority": doc.priority,
        "rank_one": doc.rank_one,
        "opens": doc.opens,
        "closes": doc.closes,
        "options": price_options(doc, spec),
    }


def reviewed_price(analysis):
    if analysis["status"] not in ("reviewed", "auto") or analysis.get("excluded"):
        return None
    return {
        "최저가": min(o["price"] for o in analysis["options"]) / 10000,
        "정정일": analysis["revision"],
        "확인일": analysis["checked"][:10],
        "url": analysis["url"],
        "쪽": analysis["page"],
    }


def route_state(row, route, day, today, state, analysis, instant: datetime | None):
    """A published slot is not proof that an earlier round left seats open."""
    if row.get("공고취소"):
        return "취소"
    if route in row.get("마감경로", ()):
        return "종료"
    if analysis["status"] == "conflict" and state != "종료":
        return "일정 확인"
    if day == today and state.startswith("오늘") and instant and analysis["status"] == "reviewed":
        local = now_kst(instant)
        if local.date().isoformat() == today:
            clock = local.strftime("%H:%M")
            if clock >= analysis["closes"]:
                return "종료"
            return "오늘 · 시작 전" if clock < analysis["opens"] else "오늘 · 온라인 접수 시간"
    return state


def explicit_cancellation(title):
    # '조합원 취소분' and '계약취소주택' are opportunities, not cancelled announcements.
    return bool(
        re.search(r"(?:^|[\[(])(?:공고\s*취소|모집공고\s*취소|취소\s*공고)(?:[\])]|\s|$)", title or "")
    )


def closed_routes(title):
    """Only explicit route-specific closure notices. No inference from elapsed days."""
    return [
        "일반 " + rank + "순위 " + region
        for rank, region in re.findall(
            r"[\[(]\s*(?:일반(?:공급)?\s*)?([12])순위\s*(해당지역|기타지역|경기지역)\s*(?:조기\s*)?마감\s*[\])]",
            title or "",
        )
    ]
