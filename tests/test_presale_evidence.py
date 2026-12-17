from datetime import datetime
import json
from pathlib import Path

from realty_signal import api, db
from realty_signal.ingest import applyhome
from realty_signal.services.presale_evidence import EDITIONS, notice_analysis, price_options
from realty_signal.services.presale_schedule import milestones
from realty_signal.services.presale_strategy import compare_strategy


def snapshot():
    return json.loads((Path(__file__).parent / "fixtures/applyhome_20261217.json").read_text())


def screen(data, instant="2026-12-21T08:29:00+00:00", **params):
    plan = dict(
        regions=["경기 시흥시"], year=2028, housing="민영", area=59, ceiling=52000, rank="1순위 기타지역"
    )
    return compare_strategy(
        data, {**plan, **params}, "2026-12-21", with_evidence=True, instant=datetime.fromisoformat(instant)
    )["matches"]


def test_report_time_uses_korea_and_exact_route():
    data = snapshot()
    (match,) = screen(data)
    assert match["일정"] == "오늘 · 온라인 접수 시간"
    assert screen(data, "2026-12-21T08:30:00+00:00")[0]["구분"] == "종료"
    assert screen(data, "2026-12-20T23:59:59+00:00")[0]["일정"] == "오늘 · 시작 전"
    evidence = match["원문분석"]
    assert evidence["page"] == 7 and evidence["contract"] == ["2027-01-09", "2027-01-11"]
    assert [p["won"] for p in evidence["options"][0]["payments"]] == [44600000, 401400000]
    assert "시흥시 1년" in evidence["priority"]
    assert "12개월" in evidence["rank_one"]
    special = screen(data, "2026-12-21T08:30:00+00:00", regions=["경기 성남시"], first_lottery=True)
    assert {m["경로"]: m["일정"] for m in special} == {
        "생애최초 1인 추첨": "종료",
        "일반 1순위 기타지역": "예정",
    }


def test_edition_conflict_cancellation_and_early_closure():
    for field, value in [
        ("CNTRCT_CNCLS_ENDDE", "2027-01-12"),
        ("GNRL_RNK1_ETC_AREA_ENDDE", None),
        ("TOT_SUPLY_HSHLDCO", 4),
        ("HSSPLY_ADRES", "경기도 시흥시 신천동"),
        ("PRZWNER_PRESNATN_DE", None),
        ("HOUSE_NM", "[정정] 시흥 은계"),
    ]:
        data = snapshot()
        data["APT"]["notices"][1][field] = value
        (row,) = screen(data)
        assert row["구분"] == "확인 필요"
        assert row["원문분석"] == {"status": "conflict", "contract": None} and not row["가격근거"]
    data = snapshot()
    notice = data["APT"]["notices"][1]
    notice["HOUSE_NM"] = "[1순위 해당지역 조기 마감] " + notice["HOUSE_NM"]
    assert screen(data, rank="1순위 해당지역")[0]["구분"] == "종료"
    assert screen(data)[0]["구분"] == "확인 필요"
    (row,) = applyhome.parse_notices([notice])
    assert [e["label"] for e in milestones(row) if e["date"] == "2026-12-21"] == ["1순위 · 기타지역"]
    row["마감경로"].append("일반 1순위 기타지역")
    assert api._presale_status(row, "2026-12-21") == ("접수예정", "2026-12-22")
    assert not [e for e in milestones(row) if e["date"] == "2026-12-21"]
    notice["HOUSE_NM"] = "[공고 취소] 시흥 은계"
    assert screen(data) == []


def test_all_37_price_rows_and_self_funded_rounds():
    data = snapshot()["APT"]
    options = []
    for raw in data["notices"][1:3]:
        (row,) = applyhome.parse_notices([raw])
        key = raw["PBLANC_NO"]
        for model in applyhome.parse_types(data["types"][key], key, key):
            spec = notice_analysis(row, model, "2026-12-17")
            assert spec["status"] == "reviewed"
            for variant in spec["options"]:
                dues = variant["payments"]
                assert sum(d["won"] for d in dues) == variant["price"]
                if spec["revision"]:
                    assert [d["label"] for d in dues if d["self_pay"]] == ["중도금 1회", "중도금 6회"]
                    assert dues[-1]["due"] == "입주 지정일"
                options.append(variant)
            assert notice_analysis({**row, "stale": True}, model, "2026-12-17")["status"] == "stale"
    assert len(options) == 37
    assert options[0]["payments"][0]["won"] == 30977000
    doc = EDITIONS["APT", "2026000610", "2026000610"]
    assert len({o["label"] for o in price_options(doc, doc.models["04"])}) == 10


def test_detail_never_reuses_old_snapshot_when_provider_fails(monkeypatch):
    raw = snapshot()["APT"]
    (row,) = applyhome.parse_notices(raw["notices"][1:2])
    key = row["공고번호"]
    monkeypatch.setattr(api, "today_kst", lambda: datetime(2026, 12, 17).date())
    monkeypatch.setattr(applyhome, "set_key", lambda _: None)
    monkeypatch.setattr(
        applyhome, "fetch_types", lambda *a: applyhome.parse_types(raw["types"][key], key, key)
    )
    db.kv_set("presale_snapshot_v2", {"items": [row]})
    for ok in (True, False):
        db.kv_set("presale_fetch_status", {"ok": ok})
        model = api.presale_types(key, key)["types"][2]
        # No validated attachment yet. Even a known edition must wait for its current hash.
        assert model["원문분석"]["status"] == ("pending" if ok else "stale")


def test_molit_filter_requires_same_dong_exclusive_type_and_three_brokered_deals():
    from xml.etree.ElementTree import Element, SubElement
    from datetime import date
    from realty_signal.services.presale_peers import summarize

    def trade(**values):
        node = Element("item")
        fields = dict(
            aptNm="테스트",
            aptSeq="123",
            umdNm="은행동",
            dealAmount="40,100",
            excluUseAr="59.99",
            dealYear="2026",
            dealMonth="12",
            dealDay="15",
            dealingGbn="중개거래",
        )
        for k, v in {**fields, **values}.items():
            SubElement(node, k).text = v
        return node

    deals = [
        trade(),
        trade(dealAmount="40,000"),
        trade(dealAmount="40,200", excluUseAr="59"),
        trade(cdealType="O"),
        trade(dealDay="31"),
        trade(dealMonth="08"),
        trade(dealingGbn="직거래"),
        trade(excluUseAr="NaN"),
        trade(excluUseAr="58.99"),
        trade(excluUseAr="60"),
        trade(umdNm="대야동"),
        trade(aptSeq="another"),
        trade(excluUseAr="84"),
    ]
    data = summarize(deals, "은행동", 59, ["202612"], date(2026, 12, 17))
    assert data["items"] == [{"name": "테스트", "median": 40100, "count": 3, "through": "2026-12-15"}]
    assert summarize(deals[1:], "은행동", 59, ["202612"], date(2026, 12, 17))["status"] == "insufficient"


def test_peers_validate_public_location_and_cache(monkeypatch):
    from fastapi.testclient import TestClient
    from realty_signal.services import presale_peers as peers

    path = "/api/presale/peers?house=01&notice=02&area=59"
    assert TestClient(api.app).get(path).status_code == 401
    calls = []
    monkeypatch.setattr(peers, "_collect", lambda *a: calls.append(a) or {"status": "insufficient"})
    monkeypatch.setattr(
        api, "_address_region_identity", lambda _: {"sido": "경기", "code": "4139000000", "name": "시흥시"}
    )
    db.kv_set("presale_fetch_status", {"ok": True})
    row = dict(관리번호="01", 공고번호="02", 시도="경기", 지역="시흥시", 주소="경기도 시흥시 은행동 99")
    db.kv_set("presale_snapshot_v2", {"items": [row]})
    assert peers.compare("01", "03", 59)["status"] == "unavailable"
    for _ in range(2):
        assert peers.compare("01", "02", 59)["status"] == "insufficient"
    assert len(calls) == 1 and calls[0][:3] == ("41390", "은행동", 59)
    for change in (
        {"시도": "서울"},
        {"주소": "경기도 시흥시 은행동, 신천동 일원"},
        {"주소": "경기도 시흥시 은행로 99"},
    ):
        db.kv_set("presale_snapshot_v2", {"items": [{**row, **change}]})
        assert peers.compare("01", "02", 59)["status"] == "location"


def test_slow_peers_reuse_inflight_job_and_keep_provider_failure_distinct(monkeypatch):
    from threading import Event
    from realty_signal.services import presale_discovery as discovery, presale_peers as peers

    entered, release = Event(), Event()
    calls = []

    def collect(code, dong, area, months):
        calls.append(area)
        if area == 84:
            raise ValueError("provider unavailable")
        entered.set()
        assert release.wait(5)
        return {"status": "ready", "items": [{"name": "비교단지"}]}

    monkeypatch.setattr(peers, "_collect", collect)
    monkeypatch.setattr(
        api, "_address_region_identity", lambda _: {"sido": "경기", "code": "4139000000", "name": "시흥시"}
    )
    db.kv_set("presale_fetch_status", {"ok": True})
    row = dict(관리번호="11", 공고번호="22", 시도="경기", 지역="시흥시", 주소="경기도 시흥시 은행동 11")
    db.kv_set("presale_snapshot_v2", {"items": [row]})
    monkeypatch.setattr(discovery, "_WAIT_SECONDS", 0.02)
    try:
        assert peers.compare("11", "22", 59) == {"status": "pending"}
        assert entered.wait(2)
        assert peers.compare("11", "22", 59) == {"status": "pending"}
        assert calls == [59]
    finally:
        release.set()
    monkeypatch.setattr(discovery, "_WAIT_SECONDS", 3)
    assert peers.compare("11", "22", 59)["status"] == "ready"
    assert peers.compare("11", "22", 59)["status"] == "ready"
    assert peers.compare("11", "22", 84)["status"] == "unavailable"
    assert peers.compare("11", "22", 84)["status"] == "unavailable"
    assert calls == [59, 84]
