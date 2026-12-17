"""Pure, reproducible screening of announcement facts. No eligibility decisions or alerts."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from realty_signal.ingest.applyhome import parse_notices, parse_types
from realty_signal.services.presale_evidence import notice_analysis, reviewed_price, route_state
from realty_signal.services.presale_schedule import identify, valid_day


# Short names used by SUBSCRPT_AREA_CODE_NM. Accept full province names in a saved search.
PROVINCES = {
    "서울": "서울특별시",
    "부산": "부산광역시",
    "대구": "대구광역시",
    "인천": "인천광역시",
    "광주": "광주광역시",
    "대전": "대전광역시",
    "울산": "울산광역시",
    "세종": "세종특별자치시",
    "경기": "경기도",
    "강원": "강원특별자치도",
    "충북": "충청북도",
    "충남": "충청남도",
    "전북": "전북특별자치도",
    "전남": "전라남도",
    "경북": "경상북도",
    "경남": "경상남도",
    "제주": "제주특별자치도",
}
_ALIASES = {full: short for short, full in PROVINCES.items()}
_ALIASES.update({s + "시": s for s, full in PROVINCES.items() if full.endswith("시")})
_ALIASES.update({"강원도": "강원", "전라북도": "전북", "제주도": "제주"})
# 경기도청 행정구역 현황 https://www.gg.go.kr/contents/contents.do?ciIdx=468&menuId=1831
DISTRICTS = {
    "경기 남부": "수원시 용인시 화성시 성남시 부천시 안산시 평택시 안양시 시흥시 김포시 광주시 하남시 광명시 군포시 오산시 이천시 안성시 의왕시 양평군 여주시 과천시".split(),
    "경기 북부": "고양시 남양주시 파주시 의정부시 양주시 구리시 포천시 동두천시 가평군 연천군".split(),
}


def normalize_region(value: str) -> str:
    parts = value.replace("특례시", "시").split()
    if not parts:
        return ""
    parts[0] = _ALIASES.get(parts[0], parts[0])
    return " ".join(parts)


class Strategy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    regions: list[str] = Field(min_length=1, max_length=50)
    housing: Literal["민영", "국민", "전체"]
    area: int = Field(ge=1, le=500)
    ceiling: int = Field(ge=1, le=10000000)
    preferred_min: int | None = Field(default=None, ge=1)
    preferred_max: int | None = Field(default=None, ge=1)
    year: int = Field(ge=2000, le=2100)
    rank: Literal[
        "1순위 기타지역",
        "1순위 해당지역",
        "1순위 경기지역",
        "2순위 해당지역",
        "2순위 경기지역",
        "2순위 기타지역",
    ]
    first_lottery: bool = False
    other_sources: bool = False
    residence: str = Field(default="", max_length=40)
    years: int | None = Field(default=None, ge=0, le=120)
    no_home: bool = False
    unmarried: bool = False
    single_head: bool = False
    private_rank_one: bool = False

    @model_validator(mode="after")
    def validate_plan(self):
        self.regions = list(dict.fromkeys(normalize_region(r) for r in self.regions))
        if any(
            r not in DISTRICTS
            and (
                r.partition(" ")[0] not in PROVINCES
                or not re.fullmatch(r"[가-힣]{2}(?: [가-힣]{1,9}[시군구]){0,2}", r)
            )
            for r in self.regions
        ):
            raise ValueError("지역명을 확인해 주세요")
        if (self.preferred_min is None) != (self.preferred_max is None) or (
            self.preferred_min and not self.preferred_min <= self.preferred_max <= self.ceiling
        ):
            raise ValueError("우선 가격과 상한을 확인해 주세요")
        return self


def relevant(row, plan, today):
    region = normalize_region((row.get("시도") or "") + " " + (row.get("시군구") or ""))
    province, _, district = region.partition(" ")
    if not any(
        (region + " ").startswith(r + " ")
        or (province == "경기" and district.partition(" ")[0] in DISTRICTS.get(r, ()))
        for r in plan.regions
    ):
        return False
    if row["원천유형"] == "APT":
        if plan.housing != "전체" and row.get("주택상세") != plan.housing:
            return False
        if "임대" in (row.get("분양구분") or ""):
            return False
    elif not plan.other_sources:
        return False
    # The target year is a planning horizon, not a lower bound for live opportunities.
    starts = [row.get("모집공고일"), row.get("청약접수시작"), row.get("특공접수시작")]
    starts.extend(w.get("시작") for w in row["순위별기간"].values())
    announced = [d for d in starts[1:] if valid_day(d)]
    if not announced:
        return not starts[0] or int(starts[0][:4]) <= plan.year
    return any(int(d[:4]) <= plan.year or d <= today for d in announced)


def window(start, end, today):
    a, b = valid_day(start), valid_day(end)
    if a and b and a > b:
        return "일정 확인"
    if b and b < today:
        return "종료"
    if a and a > today:
        return "예정"
    if a and b and today in (a, b):
        return "오늘 · 마감 시각 확인"
    return "일정 확인"


def personal_checks(plan, row, route):
    """Explain self-reports without deciding residence priority or eligibility."""
    checks = []
    if plan.residence:
        duration = f" · {plan.years}년 이상" if plan.years is not None else ""
        checks.append(f"{plan.residence}{duration} 거주 기준으로 공고일의 지역 우선 조건 확인")
    if plan.no_home:
        checks.append("무주택 입력 · 세대원과 과거 주택 소유 이력 확인")
    if route.startswith("일반 1순위") and row["주택상세"] == "민영":
        checks.append(
            "민영 1순위 입력 · 해당 공고 예치금·가입 기간 재확인"
            if plan.private_rank_one
            else "민영 1순위 충족 여부 확인"
        )
    if route == "생애최초 1인 추첨":
        if plan.unmarried or plan.single_head:
            household = "·".join(
                label
                for label, value in (("미혼", plan.unmarried), ("단독세대주", plan.single_head))
                if value
            )
            checks.append(f"{household} 입력 · 1인 가구의 신청 면적과 추첨 조건 확인")
        checks.append("생애최초 전체 공급 수이며 1인 추첨 물량은 별도 확인")
    return checks


def screen(row, model, plan, today, *, with_evidence=False, instant=None):
    name = str(model.get("주택형") or "").strip()
    m = re.fullmatch(r"([0-9]{1,3})(?:[.][0-9]+)?(?:[A-Za-z -][A-Za-z0-9 -]*)?", name)
    if not m or int(m[1]) != plan.area:
        return []
    price = model.get("분양가")
    analysis = {"status": "unreviewed"}
    if with_evidence:
        analysis = model.get("원문분석") or notice_analysis(row, model, today)
    evidence = reviewed_price(analysis)
    # API prices are truncated to whole 만원. Use exact won for a boundary comparison.
    if evidence and price:
        price = max(price, max(o["price"] for o in analysis["options"]) / 10000)
    if not price or price <= 0:
        band = "가격 확인"
    elif evidence and evidence["최저가"] > plan.ceiling:
        band = "최저가도 예산 초과"
    elif price > plan.ceiling:
        band = "층에 따라 예산 초과" if evidence else "최고가 초과 · 층별 최저가 확인"
    elif plan.preferred_min and plan.preferred_min <= price <= plan.preferred_max:
        band = "우선 가격"
    else:
        band = "상한 이내"
    checks = ["정정공고·접수 시각", "층별 가격·계약금·잔금 기한"]
    if evidence:
        checks = ["접수 전 최신 정정·잔여 물량 확인", "선택품목·세금·등기비 별도 확인"]
        if analysis["status"] == "auto":
            checks.append("신청 자격·접수 시각은 공고문에서 별도 확인")
    elif analysis["status"] == "conflict":
        checks.insert(0, "공고 정보가 검토본과 달라 기존 납부표를 제외했습니다")
    paths = []
    if row["원천유형"] == "APT":
        w = row["순위별기간"].get(plan.rank, {})
        paths.append(
            (
                "일반 " + plan.rank,
                model["일반공급"],
                w.get("시작"),
                w.get("종료"),
                ["거주기간·청약통장·순위", "해당지역 마감 여부"],
            )
        )
        if plan.first_lottery and row["주택상세"] == "민영":
            paths.append(
                (
                    "생애최초 1인 추첨",
                    model["생애최초"],
                    row["특공접수시작"],
                    row["특공접수마감"],
                    ["1인 추첨 대상·별도 배정 여부", "세대 구성·무주택 이력·소득·자산"],
                )
            )
    else:
        paths.append(
            (
                row["공급유형"] or "별도 공급",
                model["일반공급"],
                row["청약접수시작"],
                row["청약접수마감"],
                ["공고별 지역·거주·무주택 요건"],
            )
        )
        if row["특공접수시작"] or row["특공접수마감"]:
            paths.append(
                (
                    (row["공급유형"] or "별도 공급") + " 특별공급",
                    model["특별공급"],
                    row["특공접수시작"],
                    row["특공접수마감"],
                    ["특별공급 유형·신청 요건"],
                )
            )
    result = []
    for route, count, start, end, extra in paths:
        if count == 0:
            continue
        state = window(start, end, today)
        if not end and not start and row["청약접수마감"] and row["청약접수마감"] < today:
            state = "종료"
        if start and start > today and int(start[:4]) > plan.year:
            continue
        state = route_state(row, route, start, today, state, analysis, instant)
        if state == "취소":
            continue
        if analysis["status"] == "reviewed" and route.startswith("일반 1순위"):
            extra = [analysis["rank_one"], "해당지역 조기 마감 여부 확인"]
        if analysis["status"] == "reviewed" and route.startswith("일반 2순위"):
            extra = ["1순위 마감 여부·청약통장 가입 확인"]
        review = (
            state == "일정 확인"
            or not start
            or not end
            or count is None
            or band not in ("우선 가격", "상한 이내")
        )
        group = "종료" if state == "종료" else "확인 필요" if review else "검토 후보"
        if group != "종료" and band == "최저가도 예산 초과":
            group = "예산 초과"
        result.append(
            {
                **{
                    k: row[k]
                    for k in (
                        "단지명",
                        "관리번호",
                        "공고번호",
                        "원천유형",
                        "주택상세",
                        "시도",
                        "시군구",
                        "url",
                        "legacy_key",
                    )
                },
                "가격근거": evidence,
                "원문분석": analysis,
                "모델번호": model["모델번호"],
                "주택형": name,
                "경로": route,
                "공급수": count,
                "최고가": price,
                "가격판정": band,
                "구분": group,
                "시작": start,
                "종료": end,
                "일정": state,
                "확인": checks
                + extra
                + personal_checks(plan, row, route)
                + (["공급 수"] if count is None else []),
            }
        )
    return result


def evaluate(rows, models, plan, today, *, with_evidence=False, instant=None):
    if not valid_day(today):
        raise ValueError("invalid comparison date")
    matches, missing, seen = [], [], set()
    for row in rows:
        if not relevant(row, plan, today):
            continue
        key = (row["원천유형"], row["관리번호"], row["공고번호"])
        if key in seen:
            continue
        seen.add(key)
        items = models.get(key)
        if not items:
            missing.append(row["공고번호"])
            continue
        for item in items:
            matches.extend(screen(row, item, plan, today, with_evidence=with_evidence, instant=instant))
    matches.sort(
        key=lambda r: (
            ("검토 후보", "확인 필요", "예산 초과", "종료").index(r["구분"]),
            r["가격판정"] != "우선 가격",
            r["시작"] or "9999",
            r["공고번호"],
        )
    )
    return {"today": today, "matches": matches, "missing_models": missing}


def compare_strategy(payload, strategy, today, *, with_evidence=False, instant=None):
    """Offline public snapshot + private settings -> review queue, without DB/network."""
    plan = Strategy.model_validate(strategy)
    models, rows = {}, []
    for kind in ("APT", "Remndr", "OPT"):
        source = payload.get(kind, {})
        for row in identify(parse_notices(source.get("notices", []), kind)):
            rows.append(row)
            h, n = row["관리번호"], row["공고번호"]
            raw = source.get("types", {}).get(n, [])
            unique = {}
            for m in raw:
                key = m.get("MODEL_NO") or m.get("HOUSE_TY")
                if key in unique and unique[key] != m:
                    raise ValueError("conflicting model revisions")
                unique[key] = m
            models[(kind, h, n)] = parse_types(unique.values(), h, n)
    return evaluate(rows, models, plan, today, with_evidence=with_evidence, instant=instant)
