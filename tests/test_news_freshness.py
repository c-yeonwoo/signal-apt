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
    return {"link": f"https://example.com/{name}", "title": name, "pubDate": format_datetime(stamp)}


def _stored(name, hours):
    row = _article(name, hours)
    return {"link": row["link"], "title": name, "pubdate": row["pubDate"], "topic": "시장"}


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
    assert [item["title"] for item in result["items"]] == ["cached"]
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
    assert [r["title"] for r in db.news_since("시장", 7, 2)] == ["one", "two"]
    assert [r["title"] for r in db.news_since(None, 7)] == ["one", "two", "three"]
    assert db.news_since("청약", 7) == []
    assert [r["title"] for r in db.news_list(None, 2)] == ["one", "two"]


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
