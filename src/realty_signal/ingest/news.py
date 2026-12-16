"""부동산 뉴스 KB — 네이버 뉴스 검색 API로 토픽별 최신 뉴스 수집(크롤링 아님, 공식 API).

토픽 태깅 + link 기준 누적(db.news) → 최신 피드 + 추후 AI 리포트의 정책·시장 맥락 소스.
저작권: 제목·요약 스니펫 + 원문 링크만(원문 복제 X).
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import logging
import re
import urllib.parse
import urllib.request

from realty_signal import jsonx

log = logging.getLogger("realty_signal")
MODEL = "claude-opus-4-8"

# 토픽 → 검색어
_TOPICS = {
    "정책": "부동산 정책",
    "금리": "부동산 대출 금리",
    "청약": "아파트 청약",
    "재건축": "재건축 재개발",
    "시장": "부동산 시장 시세",
}


# A query can match the article body, a sidebar, or a passing reference.
# Require housing evidence in the headline before assigning a topic.
_HOUSING = re.compile(
    r"집값|집주인|주거비|주거안정|내집마련|전셋값|전세(?!계(?!약)|기|버스|역전|를뒤집|를바꿔)|월세|임대차|세입자|매매가|실거래가|"
    r"주담대|주택담보|주택대출|신생아특례대출|보금자리론|디딤돌대출|버팀목대출|"
    r"재개발|재건축|정비구역|정비사업|도시정비|분양가|미분양|무순위청약|청약통장|"
    r"청약홈|특별공급|공공분양|공시가격|다주택|무주택|종부세|토지거래허가|토허제|"
    r"규제지역|부동산대책|부동산정책|부동산세제|부동산시장"
)
_PROPERTY = re.compile(r"아파트|주택|오피스텔|주거|빌라|신도시|부동산(?!원)|[0-9][0-9,]*가구")
_ACTIVITY = re.compile(
    r"매매|매수|매도|거래|입주|착공|공급|준공|분양|청약|임대|경매|낙찰|대출|금리|세금|"
    r"가격|시세|상승|하락|급등|급락|신고가|최고가|저가|집들이|대책|규제|보유세|취득세|양도세|"
    r"전망|동향|전매|정책|분담금|리모델링|[0-9]+억|아파트값"
)
_FINANCE = re.compile(r"주담대|대출|금리|은행|상환|이자|DSR|LTV|보금자리론")
_POLICY = re.compile(r"규제|대책|정책|허가제|토허제|세제|세금|전매제한|양도세|취득세|보유세|종부세|법개정")


def housing_topic(title: str | None) -> str | None:
    """Precision first. The search term alone is never a classification."""
    text = re.sub(r"\s+", "", title or "").upper()
    if not text or re.search(r"공모주|유상증자|청약증거금|청약철회|보험청약|주식청약", text):
        return None
    if not (_HOUSING.search(text) or (_PROPERTY.search(text) and _ACTIVITY.search(text))):
        return None
    if re.search(r"재개발|재건축|정비구역|정비사업|도시정비", text):
        return "재건축"
    if re.search(r"청약|분양|특별공급", text):
        return "청약"
    if _FINANCE.search(text):
        return "금리"
    return "정책" if _POLICY.search(text) else "시장"


def _strip(s: str) -> str:
    s = re.sub(r"</?b>", "", s or "")
    return (s.replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<")
            .replace("&gt;", ">").replace("&#39;", "'").strip())


def _source(originallink: str, link: str) -> str:
    host = urllib.parse.urlparse(originallink or link or "").netloc.replace("www.", "")
    return host.split(".")[0] if host else "news"


class NewsFetchError(RuntimeError):
    """A failed topic cannot be used as an empty search."""


def published(value: str | None) -> datetime | None:
    """Naver RFC timestamps, including older records saved with date precision only."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        try:
            from realty_signal.time_kst import KST
            return datetime.strptime(value, "%a, %d %b %Y").replace(tzinfo=KST)
        except ValueError:
            return None


def _naver_news(query: str, cid: str, csec: str, n: int = 10) -> list[dict]:
    url = "https://openapi.naver.com/v1/search/news.json?" + urllib.parse.urlencode(
        {"query": query, "display": n, "sort": "date"})
    req = urllib.request.Request(url, headers={"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": csec})
    try:
        data = jsonx.loads(urllib.request.urlopen(req, timeout=10).read())  # noqa: S310
    except (OSError, HTTPException, ValueError) as exc:
        raise NewsFetchError("transport") from exc
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or data.get("errorCode"):
        raise NewsFetchError("invalid_response")
    total = data.get("total")
    display = data.get("display", min(n, total) if type(total) is int else None)
    if (type(total) is not int or total < 0 or type(display) is not int or display < 0
            or len(items) != min(n, display, total) or (total and not items)):
        raise NewsFetchError("incomplete_topic")
    return items


_SUM_SYS = (
    "당신은 부동산 뉴스 큐레이터입니다. 최근 뉴스 제목·요약 묶음을 받아, 부동산 매수·투자자가 "
    "꼭 알아야 할 핵심을 정리합니다.\n"
    "- 마크다운으로 딱 두 섹션: ## 최근 주요 이슈 (3~5개 불릿) / ## 꼭 알아야 할 변경점 (2~4개 불릿, 정책·금리·제도 변화 중심).\n"
    "- 각 불릿 한 줄, 구체적으로. 개별 기사 광고·홍보성 내용은 제외. 확정 아닌 건 '~전망/논의'로.\n"
    "- 뉴스에 근거해서만. 없으면 억지로 만들지 말 것. 전체 400~600자. 마지막에 '※ 뉴스 헤드라인 기반 요약' 한 줄."
)

_SUM_SYS_DETAIL = (
    "당신은 부동산 뉴스 애널리스트입니다. 특정 테마의 최근 뉴스 묶음을 받아, 그 테마를 깊이 있게 정리합니다.\n"
    "- 마크다운 세 섹션: ## 핵심 이슈 (4~6개 불릿, 수치·지역·단지 등 구체적으로) / "
    "## 제도·정책 변경점 (있는 경우 2~4개 불릿) / ## 매수자 관점 시사점 (2~3개 불릿).\n"
    "- 각 불릿 한 줄. 광고·홍보성 제외. 확정 아닌 건 '~전망/논의'. 뉴스 근거 내에서만.\n"
    "- 전체 600~900자. 마지막에 '※ 뉴스 헤드라인 기반 분석' 한 줄."
)


def summarize(topic: str | None, items: list[dict], detail: bool = False) -> str | None:
    """최근 뉴스 묶음 → Claude 요약. detail=True(특정 테마)면 심층 3섹션. 키/항목 부족 시 None."""
    try:
        import anthropic
    except ImportError:
        return None
    corpus = "\n".join(f"- [{i.get('topic')}] {i.get('title')} — {(i.get('descr') or '')[:80]}" for i in items)
    if not corpus.strip():
        return None
    scope = f"'{topic}' 테마" if (topic and topic != "전체") else "부동산 전반"
    try:
        from realty_signal import llm
        client = llm.client("news")
        resp = client.messages.create(
            model=MODEL, max_tokens=1600 if detail else 1200,
            system=_SUM_SYS_DETAIL if detail else _SUM_SYS,
            messages=[{"role": "user", "content": f"{scope} 최근 뉴스 {len(items)}건입니다. 요약하세요.\n\n{corpus[:12000]}"}])
        return "".join(b.text for b in resp.content if b.type == "text").strip() or None
    except Exception as e:
        log.warning("뉴스 요약 실패: %s", e)
        return None


_CHANGE_KW = ("정책", "규제", "대출", "금리", "세제", "세금", "완화", "지정", "해제", "공급", "제도")


def mock_summary(topic: str | None, items: list[dict], detail: bool = False) -> str:
    """로컬 dev 용 목업 요약 — LLM 호출 없이 실제 헤드라인으로 그럴듯한 형태만 구성.

    실제 AI 분석이 아니라 개발 중 UI 확인용. prod 에서는 summarize() 사용.
    """
    titles = [i.get("title", "").strip() for i in items if i.get("title")]
    top = titles[:6 if detail else 5]
    changes = [t for t in titles if any(k in t for k in _CHANGE_KW)][:4]
    scope = f"'{topic}'" if (topic and topic != "전체") else "부동산 전반"
    if detail:
        parts = [f"## 핵심 이슈", *[f"- {t}" for t in top[:6]]]
        if changes:
            parts += ["", "## 제도·정책 변경점", *[f"- {t}" for t in changes]]
        parts += ["", "## 매수자 관점 시사점",
                  f"- {scope} 관련 헤드라인이 최근 {len(items)}건 수집됨 — 흐름 모니터링 권장.",
                  "- 규제·금리 변화는 실거래에 시차를 두고 반영되는 경향."]
        parts.append("\n※ 로컬 목업 요약 (실제 AI 분석은 배포 환경에서 생성)")
        return "\n".join(parts)
    parts = [f"## 최근 주요 이슈", *[f"- {t}" for t in top]]
    if changes:
        parts += ["", "## 꼭 알아야 할 변경점", *[f"- {t}" for t in changes]]
    parts.append("\n※ 로컬 목업 요약 (실제 AI 분석은 배포 환경에서 생성)")
    return "\n".join(parts)


def fetch_news(cid: str, csec: str, per_topic: int = 12) -> list[dict]:
    """토픽별 최신 뉴스 수집 → 정규화·태깅. link 기준 dedupe."""
    seen: dict[str, dict] = {}
    for q in _TOPICS.values():
        for it in _naver_news(q, cid, csec, per_topic):
            if not isinstance(it, dict) or any(
                not isinstance(it.get(k, ""), str)
                for k in ("title", "description", "link", "originallink", "pubDate")
            ):
                raise NewsFetchError("invalid_article")
            link = (it.get("link") or it.get("originallink") or "").strip()
            try:
                url = urllib.parse.urlsplit(link)
                source = _source(it.get("originallink", ""), link)
            except ValueError as exc:
                raise NewsFetchError("invalid_url") from exc
            if (url.scheme not in ("http", "https") or not url.hostname or
                    not _strip(it.get("title")) or published(it.get("pubDate")) is None):
                raise NewsFetchError("invalid_article")
            title = _strip(it["title"])
            topic = housing_topic(title)
            if not topic or link in seen:
                continue
            seen[link] = {
                "link": link, "title": title,
                "descr": _strip(it.get("description", "")),
                "source": source, "topic": topic, "pubdate": it["pubDate"],
            }
    return list(seen.values())
