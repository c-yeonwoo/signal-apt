"""News publication and source success are independent of article ingestion time."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from io import BytesIO
import json
import time

import pytest

from realty_signal import api, db
from realty_signal.ingest import news
from realty_signal.routes import home


def _article(name, hours=1):
    stamp = datetime.now(timezone.utc) - timedelta(hours=hours)
    return {"link": f"https://example.com/{name}", "title": "서울 아파트 매매 " + name, "pubDate": format_datetime(stamp)}


def _stored(name, hours):
    row = _article(name, hours)
    return {"link": row["link"], "title": row["title"], "pubdate": row["pubDate"], "topic": "시장"}


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api.config, "naver_search", lambda: ("test", "test"))
    calls = []
    responses = []

    def get(req, **kw):
        calls.append(1)
        data = responses.pop(0)
        if isinstance(data, Exception):
            raise data
        return BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(news.urllib.request, "urlopen", get)
    return calls, responses


@pytest.mark.parametrize("fault", [
    TimeoutError(), {}, {"errorCode": "error"}, {"items": [], "total": 1},
    {"items": [None], "total": 1}, {"items": [_article("one")], "total": 2, "display": 2},
    {"items": [{**_article("one"), "pubDate": "?"}], "total": 1},
])
def test_partial_topics_never_publish_success_and_retry_only_when_due(source, fault, monkeypatch):
    calls, responses = source
    old = int(time.time()) - 3700
    db.kv_set("news_refresh_v2", {"last_success": old, "attempted_at": old, "ok": True})
    db.news_upsert([_stored("cached", 3)])
    responses.extend([{"items": [_article("partial")], "total": 1}, fault])
    monkeypatch.setattr(api, "news_summary", lambda *_: pytest.fail("failed refresh must not summarize"))
    result = home.weekly_issues()
    assert result["refresh_failed"] and "이전에" in result["blocked_reason"]
    assert [item["title"] for item in result["items"]] == ["서울 아파트 매매 cached"]
    assert api.news()["last_success"] == old and len(calls) == 2
    db.kv_set("news_refresh_v2", {"last_success": old, "attempted_at": old, "ok": False})
    article = _article("recovered")
    responses.extend([{"items": [article], "total": 1}] * 5)
    result = api.news()
    assert result["last_refresh_ok"] and result["last_success"] > old
    assert db.news_since(None, 7)[0]["pubdate"] == article["pubDate"]
    assert len(api.news()["items"]) == 2 and len(calls) == 7


def test_legacy_attempt_and_missing_configuration_are_not_a_success(monkeypatch):
    db.kv_set("news_fetched", time.time())
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api.config, "naver_search", lambda: (None, None))
    result = home.weekly_issues()
    assert result["refresh_failed"] and "연결되지 않았습니다" in result["blocked_reason"]
    assert api.news()["last_success"] is None


def test_five_valid_empty_topics_are_a_success(source):
    calls, responses = source
    responses.extend([{"items": [], "total": 0, "display": 0}] * 5)
    result = home.weekly_issues()
    assert not result["refresh_failed"] and "7일 안에 발행" in result["blocked_reason"]
    assert api.news()["last_success"] and len(calls) == 5


def test_weekly_window_orders_by_publication_and_ignores_future_and_old_articles():
    db.news_upsert([_stored("before", 8*24), _stored("next", -24), _stored("two", 48),
                    _stored("one", 2), _stored("three", 6*24)])
    assert [r["title"] for r in db.news_since("시장", 7, 2)] == ["서울 아파트 매매 one", "서울 아파트 매매 two"]
    assert [r["title"] for r in db.news_since(None, 7)] == ["서울 아파트 매매 one", "서울 아파트 매매 two", "서울 아파트 매매 three"]
    assert db.news_since("청약", 7) == []
    assert [r["title"] for r in db.news_list(None, 2)] == ["서울 아파트 매매 one", "서울 아파트 매매 two"]


def test_updated_issues_hide_previous_summary_without_repeat_charge(monkeypatch):
    calls = []
    monkeypatch.setattr(api.config, "is_prod", lambda: True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(news, "summarize", lambda *args, **kw: calls.append(1) or "기존 요약")
    db.news_upsert([_stored(str(i), i + 3) for i in range(5)])
    assert api.news_summary(days=7)["summary"] == "기존 요약"
    assert api.news_summary(days=7)["cached"]
    db.news_upsert([_stored("changed", 1)])
    assert api.news_summary(days=7)["summary"] is None and len(calls) == 1


@pytest.mark.parametrize(("title", "topic"), [
    ("지지율 하락으로 신뢰 회복 과제", None),
    ("교통사고 유족 합의금 논란", None),
    ("한국부동산원 데이터 혁신 표창", None),
    ("부동산원, 아파트 매매가격 동향 발표", "시장"),
    ("주식시장 하락 원인과 전 세계 주가", None),
    ("반도체 기업 공모주 청약 경쟁률", None),
    ("광명시 버스 노선 개편", None),
    ("울산시 전세버스 추가 투입", None),
    ("공항 전세기 이륙 예정", None),
    ("5세대 이동통신 시장 하락", None),
    ("아파트 주차장 화재", None),
    ("내 집 마련, 주택담보대출 금리 상승", "금리"),
    ("무순위 청약 자격 변경", "청약"),
    ("전세 계약 전 알아야 할 사항", "시장"),
    ("아파트 토지거래허가제 확대", "정책"),
    ("울산 남구 재개발 사업 갈등", "재건축"),
])
def test_headline_must_support_the_topic(title, topic):
    assert news.housing_topic(title) == topic


def test_old_search_tags_and_unrelated_headlines_never_reach_home_or_reports():
    db.news_upsert([{**_stored("unrelated", 1), "title": "지지율 논란", "topic": "정책"},
                    {**_stored("loan", 2), "title": "서울 주담대 금리 상승", "topic": "정책"}])
    assert db.news_since("정책", 7) == []
    assert db.news_list("금리", 1)[0]["title"] == "서울 주담대 금리 상승"
    assert [r["topic"] for r in db.news_recent_for_ai()] == ["금리"]
    assert [r["topic"] for r in db.news_since(None, 7, 1)] == ["금리"]


def test_same_story_matched_by_multiple_queries_has_one_headline_based_label(source):
    calls, responses = source
    page = [{**_article("x"), "title": "지자체 버스 노선 개편"},
            {**_article("y"), "title": "서울 아파트 청약 경쟁률"}]
    responses.extend([{"items": page, "total": 2}] * 5)
    assert [r["topic"] for r in api.news()["items"]] == ["청약"]
    assert len(calls) == 5
