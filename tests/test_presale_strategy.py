"""Sanitized public response subset, no credentials or user profiles."""

import json
from pathlib import Path
from types import SimpleNamespace

from realty_signal import api
from realty_signal.routes import strategy, deps
from realty_signal.ingest import applyhome
from realty_signal.services.presale_strategy import Strategy, compare_strategy
from realty_signal.services.presale_schedule import identify


def snapshot():
    return json.loads((Path(__file__).parent / "fixtures/applyhome_20261217.json").read_text())


def test_independent_routes_and_amounts():
    params = dict(
        regions=["경기"],
        year=2028,
        housing="민영",
        area=59,
        ceiling=52000,
        first_lottery=True,
        rank="1순위 기타지역",
    )
    payload = snapshot()
    payload["APT"]["notices"].append(payload["rank_day"]["notice"])
    payload["APT"]["types"]["2026000618"] = payload["rank_day"]["types"]
    result = compare_strategy(payload, params, "2026-12-17")
    rows = result["matches"]
    direct = [r for r in rows if r["구분"] == "검토 후보"]
    assert len(direct) == 1 and direct[0]["최고가"] == 44600 and direct[0]["시작"] == "2026-12-21"
    assert direct[0]["주택형"] == "059.0050B"
    assert len([r for r in rows if r["공고번호"] == "2026000635"]) == 1
    assert {r["경로"] for r in rows if r["구분"] == "확인 필요"} == {
        "생애최초 1인 추첨",
        "일반 1순위 기타지역",
    }
    assert {r["구분"] for r in rows if r["공고번호"] == "2026000618"} == {"종료"}
    assert not compare_strategy(snapshot(), {**params, "area": 83}, "2026-12-17")["matches"]


def test_owner_scope_and_unstarred_discovery(monkeypatch):
    from realty_signal import db, config
    from realty_signal.services import presale_discovery as discovery

    monkeypatch.setattr(deps, "uid", lambda request: request.uid)
    a, b = SimpleNamespace(uid=51), SimpleNamespace(uid=52)
    plan = Strategy(
        regions=["경기 시흥시"], year=2029, housing="민영", area=59, ceiling=60000, rank="1순위 기타지역"
    )
    strategy.save_plan(a, plan)
    assert strategy.read_plan(b)["plan"] is None
    monkeypatch.setattr(config, "public_data_key", lambda: "mock")
    monkeypatch.setattr(discovery, "today_kst", lambda: __import__("datetime").date(2026, 12, 17))
    source = snapshot()["APT"]
    db.kv_set("presale_fetch_status", {"ok": True})
    monkeypatch.setattr(api, "_presale", lambda: identify(applyhome.parse_notices(source["notices"])))
    monkeypatch.setattr(
        applyhome, "fetch_types", lambda h, n, k: applyhome.parse_types(source["types"][n], h, n)
    )
    assert strategy.plan_matches(a)["matches"][0]["공고번호"] == "2026000635"
    strategy.clear_plan(a)
    assert strategy.read_plan(a)["plan"] is None


def test_auth_and_real_routes_in_comparison_mode(monkeypatch):
    from datetime import date
    from fastapi.testclient import TestClient
    from realty_signal import auth, config, db
    from realty_signal.services import presale_discovery as discovery

    path = "/api/presale/strategy"
    me, other = TestClient(api.app), TestClient(api.app)
    assert me.get(path).status_code == 401
    for who, client in enumerate((me, other)):
        token, error = auth.signup(f"screen{who}@example.com", "secret1", accept_tos=True)
        assert not error
        client.cookies.set(auth.COOKIE, token)
    sample = snapshot()["APT"]
    monkeypatch.setattr(discovery, "today_kst", lambda: date(2026, 12, 17))
    monkeypatch.setattr(config, "public_data_key", lambda: "mock")
    monkeypatch.setattr(applyhome, "set_key", lambda _: None)
    monkeypatch.setattr(api, "_presale", lambda: identify(applyhome.parse_notices(sample["notices"])))
    monkeypatch.setattr(
        applyhome, "fetch_types", lambda h, n, k: applyhome.parse_types(sample["types"][n], h, n)
    )
    db.kv_set("presale_fetch_status", {"ok": True})
    settings = dict(
        regions=["경기 시흥시"],
        housing="민영",
        year=2029,
        area=59,
        ceiling=46000,
        rank="1순위 기타지역",
        residence="테스트시",
        years=5,
        private_rank_one=True,
    )
    assert me.put(path, json={**settings, "uid": 42}).status_code == 422
    assert me.put(path, json=settings, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert me.post(path + "/preview", json=settings).json()["matches"][0]["공고번호"] == "2026000635"
    assert me.get(path).json()["plan"] is None
    assert me.put(path, json=settings).status_code == 200
    assert me.post(path + "/preview", json={**settings, "area": 84}).json()["matches"] == []
    assert me.get(path).json()["plan"]["area"] == 59
    assert me.get(path).json()["plan"]["residence"] == "테스트시"
    assert other.get(path).json()["plan"] is None
    assert other.get(path + "/matches").status_code == 404
    result = me.get(path + "/matches")
    assert result.headers["cache-control"] == "private, no-store"
    rows = result.json()["matches"]
    assert len(rows) == 1 and rows[0]["공고번호"] == "2026000635"
    assert any("테스트시" in text for text in rows[0]["확인"])
    assert me.delete(path).status_code == 200
    assert me.get(path + "/matches").status_code == 404


def test_only_announced_dates():
    from realty_signal.services.presale_strategy import window

    assert window("2026-12-15", None, "2026-12-15") == "일정 확인"
    assert window("2026-12-15", "2026-12-18", "2026-12-16") == "일정 확인"


def test_reviewed_minimum_is_bound_to_the_exact_model_price_version_and_day():
    params = dict(
        regions=["경기도 성남시"],
        year=2028,
        housing="민영",
        area=59,
        ceiling=79000,
        first_lottery=True,
        rank="1순위 기타지역",
    )

    def run(data, day="2026-12-17", **overrides):
        return compare_strategy(data, {**params, **overrides}, day, with_evidence=True)["matches"]

    data = snapshot()
    rows = run(data)
    assert len(rows) == 2 and all(r["구분"] == "예산 초과" for r in rows)
    assert rows[0]["가격근거"]["최저가"] == 109040
    assert {r["구분"] for r in run(data, ceiling=109040)} == {"확인 필요"}
    assert {r["구분"] for r in run(data, ceiling=116310)} == {"검토 후보"}
    assert {r["구분"] for r in run(data, "2026-12-15")} == {"확인 필요"}
    for k, value in [("MODEL_NO", "99"), ("LTTOT_TOP_AMOUNT", "116315"), ("SUPLY_HSHLDCO", 10)]:
        data = snapshot()
        data["APT"]["types"]["2026000610"][1][k] = value
        assert {r["구분"] for r in run(data)} == {"확인 필요"}


def test_district_aliases_price_priority_and_current_announcements():
    params = dict(
        regions=["경기도 남부", "경기 남부"],
        year=2028,
        housing="민영",
        area=59,
        ceiling=120000,
        preferred_min=110000,
        preferred_max=119000,
        rank="1순위 기타지역",
    )
    plan = Strategy(**params)
    assert plan.regions == ["경기 남부"]
    data = snapshot()
    data["APT"]["notices"][1]["HSSPLY_ADRES"] = "경기도 화성특례시 동탄구 예시동"
    rows = compare_strategy(data, params, "2026-12-17")["matches"]
    assert rows[0]["가격판정"] == "우선 가격"
    assert rows[1]["시군구"] == "화성시 동탄구" and rows[1]["가격판정"] == "상한 이내"
    assert not compare_strategy(data, {**params, "regions": ["경기 북부"]}, "2026-12-17")["matches"]
    assert not compare_strategy(data, {**params, "regions": ["서울특별시 중원구"]}, "2026-12-17")["matches"]
    assert not compare_strategy(data, {**params, "year": 2025}, "2026-12-01")["matches"]


def test_other_feeds_do_not_use_apt_rank_or_zero_special_units():
    data = snapshot()
    raw = data["Remndr"]["notices"][-1]
    raw["SPSPLY_RCEPT_BGNDE"] = raw["SPSPLY_RCEPT_ENDDE"] = "2026-12-01"
    model = data["Remndr"]["types"][raw["PBLANC_NO"]][0]
    model["SPSPLY_HSHLDCO"] = 0
    params = dict(regions=["서울"], year=2028, housing="전체", area=59, ceiling=180000, rank="1순위 해당지역")
    assert all(r["원천유형"] == "APT" for r in compare_strategy(data, params, "2026-12-01")["matches"])

    def rem():
        return [
            r
            for r in compare_strategy(data, {**params, "other_sources": True}, "2026-12-01")["matches"]
            if r["원천유형"] == "Remndr"
        ]

    assert [r["경로"] for r in rem()] == ["불법행위 재공급"]
    model["SUPLY_HSHLDCO"], model["SPSPLY_HSHLDCO"] = 0, 1
    assert [(r["경로"], r["공급수"]) for r in rem()] == [("불법행위 재공급 특별공급", 1)]


def test_fresh_partial_cooldown_and_missing_credentials(monkeypatch):
    from datetime import date
    from realty_signal import config, db
    from realty_signal.services import presale_discovery as d

    plan = Strategy(
        regions=["경기 시흥시"],
        housing="민영",
        area=59,
        year=2030,
        ceiling=60000,
        rank="1순위 기타지역",
        other_sources=True,
    )
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setattr(config, "public_data_key", lambda: "")
    monkeypatch.setattr(d, "today_kst", lambda: date(2026, 12, 17))
    assert d.discover(plan)["unavailable"] == ["APT", "Remndr", "OPT"]
    monkeypatch.setattr(config, "public_data_key", lambda: "test")
    monkeypatch.setattr(applyhome, "set_key", lambda _: None)
    data = snapshot()
    calls = []

    def missing(h, n, k):
        calls.append(n)
        raise TimeoutError()

    monkeypatch.setattr(applyhome, "fetch_types", missing)
    monkeypatch.setattr(
        applyhome, "fetch_pblanc", lambda since, kind: applyhome.parse_notices(data[kind]["notices"], kind)
    )
    monkeypatch.setattr(api, "_presale", lambda: identify(applyhome.parse_notices(data["APT"]["notices"])))
    db.kv_set("presale_fetch_status", {"ok": True})
    for _ in range(2):
        result = d.discover(plan)
        assert result["unavailable"] == [] and result["missing_models"] == ["2026000635"]
    assert calls == ["2026000635"]
    db.kv_set("presale_fetch_status", {"ok": False})
    assert d.discover(plan)["unavailable"] == ["APT"]
