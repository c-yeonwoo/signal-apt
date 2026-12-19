"""Public schedule boundaries, provider pagination and owner-scoped event delivery."""

from datetime import timedelta
from types import SimpleNamespace
import time

import pytest

from realty_signal import api, db
from realty_signal.ingest import applyhome
from realty_signal.services import listing_inventory, presale_alerts_v2, presale_schedule, telegram_updates
from realty_signal.services.watch_alerts_v2 import list_events
from realty_signal.time_kst import today_kst


def test_full_notice_pagination_identity_filters_and_failure(monkeypatch):
    pages = []
    def get(ep, params):
        page = params["page"]
        pages.append(page)
        return {"page": page, "matchCount": 2, "currentCount": 1, "totalCount": 3000,
                "data": [{"HOUSE_MANAGE_NO": 77, "PBLANC_NO": 10 + page, "HOUSE_NM": "새 단지"}]}
    monkeypatch.setattr(applyhome, "_get", get)
    notices = presale_schedule.identify(applyhome.fetch_pblanc("2026-01-01"))
    assert pages == [1, 2]
    assert [r["key"] for r in notices] == ["청약:77:11", "청약:77:12"]
    assert all(not r["legacy_key"] for r in notices)
    single = presale_schedule.identify(notices[:1])[0]
    assert single["legacy_key"] == "청약:77"
    assert listing_inventory.index_by_key([{**single, "유형": "청약"}])["청약:77"]["key"] == "청약:77:11"
    assert "청약:77" not in listing_inventory.index_by_key([{**r, "유형": "청약"} for r in notices])
    monkeypatch.setattr(applyhome, "_get", lambda *a: {"data": [{"HOUSE_MANAGE_NO": 7, "PBLANC_NO": 8}], "matchCount": 2})
    with pytest.raises(ValueError, match="duplicate"):
        applyhome.fetch_pblanc("2026-01-01")


def test_types_never_mix_notices(monkeypatch):
    seen = []
    def get(ep, params):
        seen.append(params)
        return {"data": [{"HOUSE_MANAGE_NO": "77", "PBLANC_NO": "12", "SUPLY_AR": 110, "HOUSE_TY": "084A"}]}
    monkeypatch.setattr(applyhome, "_get", get)
    assert applyhome.fetch_types("77", "12")[0]["공급면적"] == 110
    assert seen[0]["cond[PBLANC_NO::EQ]"] == "12" and seen[0]["cond[HOUSE_MANAGE_NO::EQ]"] == "77"
    with pytest.raises(ValueError, match="mismatch"):
        applyhome.fetch_types("77", "11")


def test_window_edges_and_only_verified_notice_links():
    row = {"특공접수시작": "2026-12-31", "특공접수마감": "2026-12-31", "입주예정": "202903",
           "청약접수시작": "2027-01-04", "청약접수마감": "2027-01-05",
           "당첨발표": "2027-01-10", "계약시작": "2027-01-13", "계약종료": "2027-01-15"}
    events = presale_schedule.milestones(row)
    assert len(events) == 6 and events[0] == {"date": "2026-12-31", "label": "특별공급 당일"}
    assert [e["date"] for e in events[1:]] == ["2027-01-04", "2027-01-05", "2027-01-10", "2027-01-13", "2027-01-15"]
    assert not presale_schedule.milestones({"계약시작": "2026-10-11", "계약종료": "2026-10-02", "당첨발표": "2026-02-30"})
    for url in ("javascript:0", "https://www.applyhome.co.kr.bad.test", "https://name@applyhome.co.kr", "//applyhome.co.kr"):
        assert not presale_schedule.notice_url(url)
    assert presale_schedule.notice_url("https://www.applyhome.co.kr/a") == "https://www.applyhome.co.kr/a"


def test_source_failure_retains_last_good_and_valid_empty_replaces_it(monkeypatch):
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api.config, "public_data_key", lambda: "fixture")
    monkeypatch.setattr(api, "_signal_map", lambda: {})
    monkeypatch.setattr(api, "_regime", lambda: {})
    monkeypatch.setattr(api, "_kb", lambda: SimpleNamespace(codes={}))
    row = {"관리번호": "77", "공고번호": "11", "단지명": "단지", "시군구": "노원구", "시도": "서울",
           "청약접수시작": "2026-12-30", "청약접수마감": "2026-12-31"}
    monkeypatch.setattr(applyhome, "_KEY", "")
    fetch = applyhome.fetch_pblanc
    monkeypatch.setattr(applyhome, "fetch_pblanc", lambda *_: [row])
    api._presale.cache_clear()
    try:
        assert api._presale()[0]["key"] == "청약:77:11"
        monkeypatch.setattr(applyhome, "fetch_pblanc", lambda *_: (_ for _ in ()).throw(ValueError("missing page")))
        api._presale.cache_clear()
        assert api._presale()[0]["stale"] is True and not db.kv_get("presale_fetch_status")["ok"]
        monkeypatch.setattr(applyhome, "fetch_pblanc", fetch)
        response = {"data": [], "totalCount": 0, "matchCount": 0, "currentCount": 0}
        monkeypatch.setattr(applyhome, "_get", lambda *_: response)
        api._presale.cache_clear()
        assert api._presale()[0]["stale"] is True
        assert not db.kv_get("presale_fetch_status")["ok"]
        assert db.kv_get("presale_snapshot_v2")["items"][0]["key"] == "청약:77:11"
        assert applyhome.fetch_pblanc("2026-01-01", "Remndr") == []
        assert applyhome.fetch_pblanc("2026-01-01", "OPT") == []
        response["totalCount"] = 3000  # No match for this date range, source intact.
        api._presale.cache_clear()
        assert api._presale() == [] and db.kv_get("presale_fetch_status")["ok"]
        assert db.kv_get("presale_snapshot_v2")["items"] == []
    finally:
        api._presale.cache_clear()


def test_optional_offsets_changes_and_superseded_reminder():
    uid, key = 7, "청약:77:11"
    saved = [{"name": "우리집", "region": "서울", "key": key}]
    db.listing_watch_add(uid, {"key": key, "유형": "청약", "단지명": "우리집", "지역": "서울"})
    today = today_kst()
    def materialize(days, prefs, *, stale=False):
        row = {"key": key, "유형": "청약", "source_checked_at": time.time(), "stale": stale,
               "ref": {"공고번호": "11", "일정": [{"label": "계약 시작", "date": (today + timedelta(days=days)).isoformat()}]}}
        return presale_alerts_v2.materialize(uid, saved, [row], today=today, prefs=prefs)
    enabled = db.alert_prefs_set(uid, {"presale_day_before": True, "presale_week_before": True, "presale_changes": True})
    assert materialize(7, {}) == 0
    assert materialize(7, enabled) == 1
    assert materialize(7, enabled) == 0
    assert materialize(1, enabled, stale=True) == 0
    assert presale_alerts_v2.materialize(uid, saved, [], prefs=enabled) == 0
    assert materialize(1, enabled) == 2
    assert materialize(1, enabled) == 0
    assert list_events(8, private_allowed=False)["unread"] == 0
    assert list_events(uid, private_allowed=False)["unread"] == 2
    pending = telegram_updates._events(uid, "nobody@example.com", 0)
    assert sorted(e["kind"] for e in pending) == ["presale_change", "presale_deadline"]
    assert next(e for e in pending if e["kind"] == "presale_deadline")["payload"]["offset"] == 1
    db.listing_watch_remove(uid, key)
    assert not telegram_updates._events(uid, "nobody@example.com", 0)
    c = db.conn()
    try:
        assert c.execute("SELECT COUNT(*) FROM presale_watch_schedule WHERE uid=?", (uid,)).fetchone()[0] == 0
    finally:
        c.close()


def test_window_extension_multiple_milestones_and_legacy_reissue():
    uid, key = 9, "청약:75"
    saved = [{"name": "단지", "key": key}]
    db.listing_watch_add(uid, {"key": key, "유형": "청약", "단지명": "단지", "지역": "서울"})
    today = today_kst()
    day, tomorrow = today.isoformat(), (today + timedelta(days=1)).isoformat()
    enabled = db.alert_prefs_set(uid, {"presale_changes": True, "presale_day_before": True})

    def refresh(notice, end):
        dates = presale_schedule.milestones({"특공접수시작": day, "특공접수마감": end, "당첨발표": day})
        row = {"key": f"{key}:{notice}", "legacy_key": key, "유형": "청약", "source_checked_at": time.time(),
               "ref": {"공고번호": notice, "일정": dates}}
        return presale_alerts_v2.materialize(uid, saved, [row], today=today, prefs=enabled)

    assert refresh("11", day) == 2
    assert refresh("11", tomorrow) == 3
    assert refresh("11", tomorrow) == 0
    assert refresh("12", day) == 0
    feed = list_events(uid, private_allowed=False)
    assert feed["unread"] == 4
    payloads = [event["payload"] for event in feed["items"]]
    assert all(p["notice"] == "11" for p in payloads)
    assert {p.get("milestone") for p in payloads} == {"특별공급 시작", "특별공급 마감", "당첨 발표", None}
    assert next(p for p in payloads if "changes" in p)["changes"] == [
        {"label": "특별공급 마감", "before": day, "after": tomorrow}]
    db.kv_set("presale_fetch_status", {"ok": False})
    assert not telegram_updates._events(uid, "nobody@example.com", 0)
    db.kv_set("presale_fetch_status", {"ok": True})
    db.kv_set("presale_snapshot_v2", {"items": [{"key": "청약:75:12", "legacy_key": key, "공고번호": "12"}]})
    assert not telegram_updates._events(uid, "nobody@example.com", 0)


def test_rank_days_supersede_generic_period_without_assuming_eligibility(monkeypatch):
    raw = {"HOUSE_MANAGE_NO": 77, "PBLANC_NO": 11, "HOUSE_NM": "단지",
           "RCEPT_BGNDE": "2026-12-11", "RCEPT_ENDDE": "2026-12-15",
           "SPSPLY_RCEPT_BGNDE": "2026-12-11", "SPSPLY_RCEPT_ENDDE": "2026-12-11",
           "GNRL_RNK1_CRSPAREA_RCEPT_PD": "2026-12-14", "GNRL_RNK1_ETC_AREA_RCPTDE_PD": "2026-12-14",
           "GNRL_RNK2_CRSPAREA_RCEPT_PD": "2026-12-15", "GNRL_RNK2_ETC_AREA_RCPTDE_PD": "-"}
    monkeypatch.setattr(applyhome, "_get", lambda *_: {"data": [raw]})
    row = presale_schedule.identify(applyhome.fetch_pblanc("2026-12-01"))[0]
    assert [e["label"] for e in row["일정"]] == ["특별공급 당일", "1순위 · 해당지역·기타지역", "2순위 · 해당지역"]
    assert api._presale_status(row, "2026-12-12") == ("접수예정", "2026-12-14")
    assert api._presale_status(row, "2026-12-14") == ("접수중", "2026-12-14")
    assert presale_alerts_v2._changes({"1순위 · 해당지역·기타지역": "2026-12-14"},
                                      {"1순위 · 기타지역": "2026-12-15", "1순위 · 해당지역": "2026-12-14"}) == [
        {"label": "1순위 기타지역", "before": "2026-12-14", "after": "2026-12-15"}]
