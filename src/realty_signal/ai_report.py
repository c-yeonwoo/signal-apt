"""AI 심층 리포트 — Claude로 프로필+종합데이터 기반 개인화 매수전략을 생성.

ANTHROPIC_API_KEY 미설정/SDK 미설치/호출 실패 시 None 반환 → 프론트가 규칙기반 폴백.
"""

from __future__ import annotations

import json
import logging
import os

from realty_signal import llm

log = logging.getLogger("realty_signal")

# 모델 티어 — 화이트리스트=프리미엄(Opus), 기본=저가. 리포트는 복잡→Sonnet, 해설은 단순→Haiku.
OPUS = "claude-opus-4-8"
SONNET = "claude-sonnet-4-6"
HAIKU = "claude-haiku-4-5"
MODEL = OPUS   # 하위호환 기본값

_SYSTEM = (
    "당신은 한국 부동산 매수 전략 애널리스트입니다. 사용자의 프로필·매수력(자금 분해)과 "
    "통합 매물 추천(유형: 급매·경매·찐매물·청약·재건축, 시그널·호가·기회도)을 바탕으로 "
    "그 사람에게 맞는 매수 전략을 제시합니다.\n"
    "- 한국어로 구체적으로. 엔진의 판단·가격출처·확인필요·자금 조건을 그대로 설명하며 결론을 뒤집지 않는다. 추정 가격은 호가가 아니고 대출 계산은 승인 확정이 아니다.\n"
    "- 구조: ①한줄 요약 ②자금(매수가=대출+자기자본, 실효LTV·제약) ③추천 매물 유형별 해석"
    "(전체의 약 70%) ④관심목록·미확인 조건 비교(약 20%) ⑤리스크 ⑥다음 행동.\n"
    "- '추천매물'이 있으면 지역 평균가가 아니라 그 매물(유형·단지·호가·시그널)을 중심에 둔다. "
    "시장 시그널보다 자금·생활 조건을 먼저 본다. 확인되지 않은 가격·자격은 확인 필요로 남긴다.\n"
    "- '관심목록'이 있으면 그 지역·단지를 깊게 다루고, 목록 밖 후보는 서버 제공 후보에서만 고른다. decision의 feasibility·unknowns·next_action을 보존하고 숫자의 evidence 출처를 확인한다.\n"
    "- '최근 뉴스'가 있으면 정책·규제·금리를 전략에 반영.\n"
    "- 마크다운 헤더(##)와 굵게(**)를 적절히 사용. 900자 내외.\n"
    "- 투자 권유가 아닌 데이터 해석임을 마지막에 한 줄로 고지."
)


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def profile_inputs(profile: dict) -> dict:
    """Only buyer assumptions needed for this optional report, never connection metadata."""
    numeric = ("가용자본", "연소득", "비상자금", "월상환한도", "기대출연원리금", "주택수", "자녀수")
    result = {k: profile[k] for k in numeric if type(profile.get(k)) in (float, int)}
    for key in ("생애최초", "청약관심"):
        if isinstance(profile.get(key), bool):
            result[key] = profile[key]
    return result


def generate(profile: dict, summary: dict, news: list | None = None,
             favorites: dict | None = None, model: str = MODEL, uid: int | None = None) -> str | None:
    """프로필 + 결론 요약 (+최근 뉴스, +관심목록) → Claude 심층 리포트(markdown). 불가 시 None.

    favorites: {"관심지역": [...], "관심단지": [...]} — 있으면 리포트 80% 를 이 목록 중심으로.
    """
    if not available():
        return None
    try:
        import anthropic
    except ImportError:
        log.warning("anthropic SDK 미설치 — AI 리포트 폴백")
        return None
    # Keep the engine's top candidates intact; bound context instead of serializing
    # forty copies of identical policy metadata and exhausting the gateway limit.
    compact = dict(summary)
    compact["listings"] = []
    for row in (summary.get("listings") or [])[:6]:
        candidate = dict(row)
        if candidate.get("자금"):
            candidate["자금"] = {k: v for k, v in candidate["자금"].items() if k != "정책검증"}
        compact["listings"].append(candidate)
    compact["cards"] = (summary.get("cards") or [])[:6]
    compact["제공범위"] = "서버 정렬 상위 후보 최대 6개. 전체 매물 비교가 아님. 규제·세율 최신성은 별도 확인."
    payload = {"프로필": profile_inputs(profile), "분석결과": compact}
    if favorites and (favorites.get("관심지역") or favorites.get("관심단지")):
        payload["관심목록"] = favorites
    if news:
        payload["최근뉴스"] = news
    user = ("아래 JSON은 한 사용자의 프로필과 부동산 데이터 분석 결과입니다. "
            "이 사람을 위한 개인화 매수 전략 리포트를 작성하세요.\n\n"
            + json.dumps(payload, ensure_ascii=False, indent=2))
    try:
        client = llm.client("report", uid)
        resp = client.messages.create(
            model=model,
            max_tokens=2000,
            system=_SYSTEM,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if b.type == "text").strip() or None
    except Exception as e:  # 키 오류·레이트리밋·네트워크 → 폴백
        log.warning("AI 리포트 생성 실패: %s", e)
        return None


_CMP_SYSTEM = (
    "당신은 한국 부동산 데이터 해설자입니다. 선택한 관측 수치를 비교하되 매수 추천으로 단정하지 마세요. "
    "매매-전세 차액은 필요현금이 아니고, 과거 가격 변화는 상승 여력이 아니며, 거래 건수는 매도 속도가 아닙니다. "
    "2~3문장으로 (1)그 수치가 어느 단지에서 높거나 낮은지와 근거, (2)자료·비교 조건의 한계를 말합니다. "
    "한국어·구체적·과장 금지. 마크다운·불릿 없이 자연스러운 문장으로만."
)


def compare_insight(criterion: str, complexes: list, model: str = HAIKU, uid: int | None = None) -> str | None:
    """비교 단지 목록 + 가치기준 → 2~3문장 해설(markdown 없음). 불가 시 None(규칙기반 폴백)."""
    if not available() or not complexes:
        return None
    try:
        import anthropic
    except ImportError:
        return None
    payload = {"중시가치": criterion, "비교단지": complexes}
    user = ("아래 JSON은 비교 중인 아파트 단지들의 실거래 지표와 사용자가 중시하는 가치입니다. "
            "이 가치 기준에서 어느 단지가 유리한지 근거와 함께 짧게 해설하세요.\n\n"
            + json.dumps(payload, ensure_ascii=False, indent=2))
    try:
        client = llm.client("compare_insight", uid)
        resp = client.messages.create(
            model=model, max_tokens=400, system=_CMP_SYSTEM,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if b.type == "text").strip() or None
    except Exception as e:  # noqa: BLE001
        log.warning("AI 비교 해설 실패: %s", e)
        return None


_CMP_RECO_SYSTEM = (
    "당신은 한국 부동산 데이터 해설자입니다. 제공된 순위는 선택한 관측 지표의 순서일 뿐 매수 추천이 아닙니다. "
    "매매-전세 차액은 필요현금이 아니고, 과거 가격 변화는 상승 여력이 아니며, 거래 건수는 매도 속도가 아닙니다. "
    "(1)선택 수치에서 앞선 단지와 근거, (2)다른 단지의 수치상 장점, (3)비교 면적·시점과 누락 비용 등 한계를 "
    "3~4문장으로 말합니다. 제공된 지표에 없는 사실(학군·교통 등)은 지어내지 마세요. "
    "한국어·구체적·과장 금지. 마크다운·불릿 없이 자연스러운 문장으로만."
)


def compare_recommend(criteria: list, complexes: list, ranked: list, model: str = SONNET, uid: int | None = None) -> str | None:
    """중시가치(복수) + 비교단지 + 계산된 순위 → 추천 단지·근거 3~4문장. 불가 시 None(규칙기반 폴백)."""
    if not available() or not complexes or not criteria:
        return None
    try:
        import anthropic
    except ImportError:
        return None
    payload = {"중시가치": criteria, "비교단지": complexes, "종합점수순위": ranked}
    user = ("아래 JSON은 비교 중인 아파트 단지들의 실거래 지표, 사용자가 중시하는 수치들, "
            "그리고 그 수치들로 계산된 순서입니다. 구매를 권하지 말고 관측 차이와 누락된 판단 요소를 설명하세요.\n\n"
            + json.dumps(payload, ensure_ascii=False, indent=2))
    try:
        client = llm.client("compare_recommend", uid)
        resp = client.messages.create(
            model=model, max_tokens=600, system=_CMP_RECO_SYSTEM,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if b.type == "text").strip() or None
    except Exception as e:  # noqa: BLE001
        log.warning("AI 비교 추천 실패: %s", e)
        return None


_AUCTION_PARSE_SYSTEM = (
    "당신은 법원경매 물건 정보 파서입니다. 붙여넣은 텍스트에서 아래 필드를 추출해 JSON만 출력합니다.\n"
    "- 단지명: 아파트/건물 단지명(동·호는 제외)\n"
    "- region: 소재지의 시군구(예: '강남구', '성남시 분당구'). 광역시/특별시는 구까지.\n"
    "- 사건번호: 예 '2024타경12345'\n"
    "- 입찰기일: YYYY-MM-DD (여러 개면 다음 기일, 없으면 null)\n"
    "- 감정가, 최저매각가: 만원 단위 정수. 억/만원 표기를 만원으로 환산(예 '6억 4,800만'→64800, '10억'→100000)\n"
    "- 전용면적: ㎡ 실수(전용/전용면적 기준. 공급면적만 있으면 null)\n"
    "- 유찰횟수: 정수(없으면 0)\n"
    "- 메모: 동·호·층·특이사항을 한 줄로\n"
    "불명확한 값은 null. 오직 JSON 객체 하나만 출력(설명·코드펜스 금지)."
)


def parse_auction(text: str, model: str = SONNET, uid: int | None = None) -> dict | None:
    """붙여넣은 법원경매 물건 텍스트 → 구조화 필드(JSON). 불가 시 None."""
    if not available() or not (text or "").strip():
        return None
    try:
        import anthropic
    except ImportError:
        return None
    try:
        client = llm.client("auction_parse", uid)
        resp = client.messages.create(
            model=model, max_tokens=600, system=_AUCTION_PARSE_SYSTEM,
            messages=[{"role": "user", "content": text[:6000]}],
        )
        raw = "".join(b.text for b in resp.content if b.type == "text").strip()
        if raw.startswith("```"):                       # 코드펜스 방어
            raw = raw.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0]
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end < 0:
            return None
        return json.loads(raw[start:end + 1])
    except Exception as e:  # noqa: BLE001
        log.warning("경매 파싱 실패: %s", e)
        return None
