"""Friday publication checks against isolated weekly snapshots and a disposable DB."""
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from realty_signal import api, db, store
from realty_signal.ingest import kb_datahub as hub
from realty_signal.ingest.kb_weekly import KBWeekly
from realty_signal.services import market_data as md
from realty_signal.time_kst import KST

FRIDAY = datetime(2026, 12, 18, tzinfo=KST)
PREVIOUS = date(2026, 12, 7)
NEW = date(2026, 12, 14)


def release(day):
    codes = {"전국": "0000000000", "서울": "1100000000", "인천": "2800000000",
             "경기": "4100000000", "중랑구": "1126000000", "강북14개구": "1A0000"}
    prices = ("sale_change", "jeonse_change")
    survey = ("buyer_superiority", "buyer_demand", "jeonse_supply")
    rows = [(pd.Timestamp(day), region, metric, .1) for region in codes
            for metric in (prices if region == "중랑구" else prices + survey)]
    return KBWeekly(pd.DataFrame(rows, columns=["date", "region", "metric", "value"]), codes, True)


@pytest.fixture
def published(monkeypatch, tmp_path):
    for name in ("CACHE_FILE", "IDENTITY_FILE", "MACRO_FILE", "CODES_FILE", "SUPPLY_FILE"):
        monkeypatch.setattr(store, name, tmp_path / getattr(store, name).name)
    monkeypatch.setattr(hub, "today_kst", lambda: FRIDAY.date())
    monkeypatch.setattr(hub, "fetch_macro", lambda: {})
    monkeypatch.setattr(hub, "fetch", lambda: release(PREVIOUS))
    previous = store.fetch(with_supply=False)
    monkeypatch.setattr(md, "kb", lambda: previous)
    monkeypatch.setattr(md, "clear_caches", lambda: None)
    monkeypatch.setattr(store.kb_supply, "fetch_supply", lambda codes: pd.DataFrame())
    monkeypatch.setattr(api, "_snapshot_signals", lambda asof: [])
    monkeypatch.setattr(api.time, "time", lambda: FRIDAY.timestamp())
    db.kv_set("last_kb_fetch", FRIDAY.timestamp()-3600)
    api._record_kb_check(str(PREVIOUS), str(PREVIOUS), FRIDAY.timestamp()-3600, "full")
    monkeypatch.setattr(api, "_data_age_days", lambda: 11)
    return previous


def test_friday_poll_is_kst_bounded_and_stops_after_new_observation():
    now = FRIDAY.timestamp()
    assert api._kb_refresh_due(now-60, 11, now)
    assert not api._kb_refresh_due(now, 11, now+1799)
    assert api._kb_refresh_due(now, 11, now+1800)
    assert not api._kb_refresh_due(now, 4, now+1800)
    assert not api._kb_refresh_due(now+86400-60, 12, now+86400)
    assert api._kb_refresh_due(now+86400, 12, now+86400+21600)


def test_probe_compares_last_real_values_not_the_calendar(monkeypatch):
    response = {"날짜리스트": ["20261207", "20261214"],
                "데이터리스트": [{"지역명": r, "dataList": [.1, None]} for r in ("전국", "서울", "인천", "경기")]}
    monkeypatch.setattr(hub, "today_kst", lambda: FRIDAY.date())
    monkeypatch.setattr(hub, "_get", lambda *_: response)
    assert hub.latest_sale_date() == PREVIOUS
    response["데이터리스트"][0]["dataList"][1] = 0
    with pytest.raises(hub.IncompleteRelease):
        hub.latest_sale_date()
    for rec in response["데이터리스트"]:
        rec["dataList"][1] = 0
    assert hub.latest_sale_date() == NEW


def test_same_date_check_never_rewrites_or_reissues(published, monkeypatch):
    monkeypatch.setattr(hub, "latest_sale_date", lambda: PREVIOUS)
    monkeypatch.setattr(store, "fetch", lambda *a, **k: pytest.fail("unexpected full fetch"))
    monkeypatch.setattr(api, "_snapshot_signals", lambda *_: pytest.fail("unexpected snapshot"))
    assert api.kb_publication(str(PREVIOUS), FRIDAY.date())["state"] == "scheduled"
    assert api._refresh_kb_if_due()["signal_changes"] == 0
    assert not api._kb_due_now()
    health = api.kb_fetch_health()
    assert health["last_success_ts"] == FRIDAY.timestamp()-3600
    assert health["observation_check"]["kind"] == "sale_probe"
    assert api.kb_publication(str(PREVIOUS), FRIDAY.date()) == {
        "state": "waiting", "next_release": "2026-12-18", "checked_kst": "12.18 00:00"}
    assert api.kb_publication(str(PREVIOUS), FRIDAY.date()+timedelta(days=1))["state"] == "delayed"
    assert api.kb_publication(str(NEW), FRIDAY.date()) is None


def test_new_release_publishes_and_invalidates_once(published, monkeypatch):
    events = []
    monkeypatch.setattr(hub, "latest_sale_date", lambda: NEW)
    monkeypatch.setattr(hub, "fetch", lambda: release(NEW))
    monkeypatch.setattr(md, "clear_caches", lambda: events.append("clear"))
    monkeypatch.setattr(api, "_snapshot_signals", lambda asof: events.append(asof) or [])
    assert api._refresh_kb_if_due()["last_date"] == str(NEW)
    assert events == ["clear", str(NEW)]
    assert store.load(store.CACHE_FILE).last_date.date() == NEW
    assert store.load(store.CACHE_FILE).identity_verified
    assert api.kb_fetch_health()["observation_check"]["changed"]
    assert api._refresh_kb_if_due() is None


@pytest.mark.parametrize("problem", ["region", "survey", "metric", "older", "future", "probe_advanced", "transport"])
def test_invalid_release_cannot_replace_the_last_verified_week(published, monkeypatch, problem):
    day = NEW if problem not in ("older", "future", "probe_advanced") else {
        "older": PREVIOUS-timedelta(days=7), "future": NEW+timedelta(days=7), "probe_advanced": PREVIOUS}[problem]
    new = release(day)
    if problem == "region":
        new.long = new.long[new.long.region != "중랑구"]
    if problem == "survey":
        new.long.loc[(new.long.region == "강북14개구") & (new.long.metric == "jeonse_supply"), "value"] = float("nan")
    if problem == "metric":
        new.long.loc[new.long.metric == "buyer_demand", "date"] = pd.Timestamp(PREVIOUS)
    monkeypatch.setattr(hub, "latest_sale_date", lambda: NEW)
    monkeypatch.setattr(hub, "fetch", lambda: new)
    if problem == "transport":
        monkeypatch.setattr(store.kb_supply, "fetch_supply", lambda *_: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(TimeoutError if problem == "transport" else hub.IncompleteRelease):
        api._refresh_kb_if_due()
    saved = store.load(store.CACHE_FILE)
    assert saved.identity_verified and saved.last_date.date() == PREVIOUS
    assert api.kb_fetch_health()["observation_check"]["checked_at"] == FRIDAY.timestamp()-3600
    assert api.kb_publication(str(PREVIOUS), FRIDAY.date())["state"] == (
        "failed" if problem == "transport" else "partial")
