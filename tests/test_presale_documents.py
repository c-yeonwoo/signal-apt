"""Offline public notice, revision, schedule and map contracts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event

import pytest
from fastapi.testclient import TestClient

from realty_signal import api, auth, config, db
from realty_signal.ingest import applyhome, kakao_places
from realty_signal.services import presale_documents as docs
from realty_signal.services import presale_lh as lh
from realty_signal.services import presale_location as geo
from realty_signal.services import presale_tables as tables
from realty_signal.services.presale_evidence import reviewed_price

ROW = {
    "원천유형": "APT",
    "관리번호": "2026000618",
    "공고번호": "2026000618",
    "총세대": 1,
    "단지명": "의왕역 한신더휴",
    "주소": "경기도 의왕시 삼동 244-1번지 일원",
    "모집공고일": "2026-12-02",
    "계약시작": "2027-01-04",
    "계약종료": "2027-01-06",
}
MODEL = {
    "모델번호": "02",
    "주택형": "059.9942A",
    "일반공급": 1,
    "특별공급": 0,
    "분양가": 73500,
}
HEAD = """의왕역 한신더휴 (정정)
2026.12.03.(목)일자로 공고한 내용 일부 정정사항을 2026.12.04.(금)자로 아래와 같이 정정공고합니다.
주택관리번호 2026000618 계약체결 2027.01.04 ~ 2027.01.06
"""
# Public 59A 22층 amounts and six payment dates, extracted from the revised PDF.
TABLE = """■ 공급금액 및 납부일정 (단위: 세대, 원)
계약금(10%) 중도금(60%) 잔금(30%)
세대수 1차 2차 1회(10%) 2회(10%) 3회(10%) 4회(10%) 5회(10%) 6회(10%)
계약 시 계약 후 30일 이내 2027.03.21 2027.06.21 2027.11.22 2028.04.21 2028.08.21 2029.01.22 입주 지정일
59A 22층 1 735,000,000 10,000,000 63,500,000 73,500,000 73,500,000 73,500,000 73,500,000 73,500,000 73,500,000 220,500,000
"""
URL = "https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?houseManageNo=2026000618&pblancNo=2026000618&atchmnflSeqNo=123&atchmnflSn=5"


def test_changed_table_wins_only_when_consistent():
    old = TABLE.replace("03.21", "03.19")
    result = tables.parse(
        HEAD + "기존" + old[1:] + "\f변경후" + TABLE[1:] + "\f" + TABLE, ROW, [MODEL]
    )
    assert result["revision"] == "2026-12-04"
    (option,) = result["models"]["02"]
    assert option["page"] == 3 and option["label"] == "22층"
    assert [p["won"] for p in option["payments"]] == [10000000, 63500000] + 6 * [
        73500000
    ] + [220500000]
    assert option["payments"][2]["due"] == "2027-03-21"
    for text in (
        HEAD + "변경전" + old[1:],
        HEAD + old + "\f" + TABLE,
        HEAD + TABLE.replace("2027.03.21", ""),
        HEAD + TABLE.replace("59A", "59B"),
        HEAD + TABLE.replace("63,500", "63,501"),
        HEAD + TABLE.replace("단위: 세대, 원", "단위: 천원"),
        HEAD.replace("2026000618", "2026000619") + TABLE,
        HEAD.replace("2027.01.06", "2027.01.07") + TABLE,
    ):
        with pytest.raises(tables.Unverified):
            tables.parse(text, ROW, [MODEL])
    for model in ({**MODEL, "분양가": 74000}, {**MODEL, "일반공급": 2}):
        with pytest.raises(tables.Unverified):
            tables.parse(HEAD + TABLE, ROW, [model])


def test_inconsistent_rate_does_not_hide_siblings_or_classify_budget():
    text = (
        HEAD
        + TABLE
        + TABLE.splitlines()[-1]
        .replace("22층", "23층")
        .replace("73,500,000", "70,000,000", 1)
        .replace("220,500,000", "224,000,000")
    )
    doc = tables.parse(text, {**ROW, "총세대": 2}, [{**MODEL, "일반공급": 2}])
    assert doc["excluded"]["02"] == ["23층"] and len(doc["models"]["02"]) == 1
    assert reviewed_price({"status": "auto", "excluded": ["23층"]}) is None


def test_shared_due_is_not_silently_assumed():
    h = [
        "원 계약시 계약금 30일 계약후 중도금 잔금 입주지정일",
        "1회(10%)       2회(10%)       3회(10%)       4회(10%)       5회(10%)       6회(10%)",
        "     2027.02.13           2027.05.13    2027.10.13    2028.03.13    2028.08.13",
    ]
    terms = tables._schedule(h, [0] * 9)
    assert terms[2][1] == terms[3][1] == "2027-02-13"
    with pytest.raises(tables.Unverified):
        tables._schedule([*h[:-1], h[-1].lstrip()], [0] * 9)


def test_lh_basic_winner_only_thousand_won_and_fund():
    row = {**ROW, "관리번호": "2026000644", "총세대": 301}
    m = {**MODEL, "주택형": "051.0000A", "분양가": 40534}
    text = """공공분양주택 301세대 주택관리번호는 2026000644
■ 사전청약당첨자 대상 분양가격 납부조건 등 안내
기본형 500,000
\f■ 사전청약당첨자 외 당첨자 대상 분양가격 납부조건 등 안내
[단위 : 천원] 계약금 1차 중도금 2차 중도금 3차 중도금 4차 중도금 잔금 융자금
(10%) (15%) (15%) (15%) (15%) (주택도시기금)
계약시 (’28.05.15) (’28.11.15) (’29.05.15) (‘29.11.15) 입주시
051.0000A 51A 10층~ 기본형 405,340 40,534 60,801 60,801 60,801 60,801 66,602 55,000
최상층 마이너스옵션 377,991 37,799 56,698 56,698 56,698 56,698 58,400 55,000
"""
    doc = lh.parse(text, row, [m], "2026-12-14")
    opt = doc["models"]["02"][0]
    assert opt["price"] == 405340000 and opt["label"] == "51A · 10층 이상"
    assert opt["payments"][-1]["won"] == 121602000 and doc["fund"]
    assert opt["payments"][1]["due"] == "2028-05-15"
    with pytest.raises(tables.Unverified):
        lh.parse(text.replace("2026000644", "20260006445"), row, [m], None)
    for bad in (
        "2026000644",
        "사전청약당첨자 외 당첨자",
        "천원",
        "51A ",
        "(’28.11.15)",
        "66,602",
    ):
        with pytest.raises(tables.Unverified):
            lh.parse(text.replace(bad, ""), row, [m], None)


@pytest.mark.parametrize("source", ["APT", "Remndr", "OPT"])
def test_only_one_public_attachment_matching_both_ids(monkeypatch, source):
    row = {**ROW, "원천유형": source, "url": "https://example.org/untrusted"}
    calls = []

    def get(url, limit):
        calls.append(url)
        return (
            html.encode()
            if url.startswith("https://www.applyhome.co.kr/")
            else b"%PDF-test"
        )

    monkeypatch.setattr(docs, "_read", get)
    html = '<a href="' + URL.replace("&", "&amp;") + '">모집공고문 보기</a>'
    assert docs._attachment(row) == (URL, b"%PDF-test", {})
    assert ("Remndr" in calls[0]) == (source != "APT")
    assert docs._NoRedirect().redirect_request(None) is None
    for link in (
        URL.replace("static.", "static.fake."),
        URL.replace("No=2026000618", "No=99"),
        URL + "&next=test",
        URL + "#extra",
        "file:///a.pdf",
    ):
        calls.clear()
        html = '<a href="' + link + '">모집공고문 보기</a>'
        with pytest.raises(tables.Unverified):
            docs._attachment(row)
        assert len(calls) == 1
    html = '<a href="' + URL + '">모집공고문</a><a href="' + URL + '1">모집공고문</a>'
    with pytest.raises(tables.Unverified):
        docs._attachment(row)


def stub(monkeypatch):
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setattr(config, "public_data_key", lambda: "test")
    monkeypatch.setattr(applyhome, "set_key", lambda key: None)
    monkeypatch.setattr(applyhome, "fetch_types", lambda *args: [MODEL])
    monkeypatch.setattr(
        docs,
        "_extract",
        lambda pdf: (
            HEAD + TABLE.replace("03.21", "03.22" if pdf == b"change" else "03.21")
        ),
    )
    db.kv_set("presale_snapshot_v2", {"items": [ROW]})
    db.kv_set("presale_fetch_status", {"ok": True})


def test_background_and_authorized_read_share_cache_same_url_new_bytes(monkeypatch):
    stub(monkeypatch)
    calls = []

    def fetch(row):
        calls.append(row["관리번호"])
        return URL, pdf, {}

    pdf = b"old"
    monkeypatch.setattr(docs, "_attachment", fetch)
    monkeypatch.setattr(docs, "today_kst", lambda: date(2026, 12, 17))
    monkeypatch.setattr(api, "_presale", lambda: [ROW])
    monkeypatch.setattr(applyhome, "fetch_pblanc", lambda *a: [])
    client = TestClient(api.app)
    path = (
        "/api/presale/document?source=APT&house=2026000618&notice=2026000618&model=02"
    )
    assert client.get(path).status_code == 401
    token, error = auth.signup("pdf@example.com", "secret1", accept_tos=True)
    assert not error
    client.cookies.set(auth.COOKIE, token)
    assert client.get(path.replace("source=APT", "source=www")).status_code == 422
    assert (
        client.get(path.replace("notice=2026000618", "notice=76")).json()["status"]
        == "stale"
    )
    assert not calls
    assert docs.refresh()["counts"] == {"auto": 1}
    res = client.get(path)
    assert "no-store" in res.headers["cache-control"] and res.json()["status"] == "auto"
    assert (
        len(calls) == 1
        and client.get(path.replace("model=02", "model=99")).json()["status"]
        == "conflict"
    )
    assert (
        docs.enrich(ROW, [MODEL])[0]["원문분석"]["status"] == "auto"
        and "원문분석" not in MODEL
    )
    assert (
        docs.enrich(ROW, [{**MODEL, "분양가": 80000}])[0]["원문분석"]["status"]
        == "pending"
    )
    assert docs._cached({**ROW, "계약종료": "2027-01-07"}) is None
    assert "의왕역" not in str(db.kv_get(docs._key(ROW)))
    pdf = b"change"
    monkeypatch.setattr(docs, "_TTL", 0)
    assert (
        docs._ensure(ROW)["table"]["models"]["02"][0]["payments"][2]["due"]
        == "2027-03-22"
    )
    assert len(calls) == 2
    monkeypatch.setattr(
        docs, "_attachment", lambda r: (_ for _ in ()).throw(OSError("credential"))
    )
    failed = docs._ensure(ROW)
    assert (
        failed["status"] == "unavailable"
        and "table" not in failed
        and "credential" not in str(failed)
    )
    db.kv_set("presale_fetch_status", {"ok": False})
    assert client.get(path).json()["status"] == "stale"


def test_parallel_clicks_and_replaced_notice(monkeypatch):
    stub(monkeypatch)
    entered, release = Event(), Event()

    def slow(row):
        entered.set()
        assert release.wait(4)
        return URL, b"old", {}

    monkeypatch.setattr(docs, "_attachment", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(docs.lookup, "APT", ROW["관리번호"], ROW["공고번호"], "02")
        assert entered.wait(3)
        assert docs._ensure(ROW, wait=0.01) == {"status": "pending"}
        assert len(docs._PENDING) == 1
        db.kv_set("presale_snapshot_v2", {"items": [{**ROW, "공고취소": True}]})
        release.set()
        assert future.result() == {"status": "stale"}


def test_address_scoped_geocode_and_no_fake_district_pin(monkeypatch):
    stub(monkeypatch)
    monkeypatch.setattr(config, "kakao_key", lambda: "test")
    geo._CACHE.clear()
    calls = []

    def search(path, params, key):
        calls.append(params["query"])
        return {
            "documents": [
                {
                    "address_type": "REGION_ADDR",
                    "address_name": "경기 의왕시 삼동 244-1",
                    "x": "126.95",
                    "y": "37.32",
                }
            ]
        }

    monkeypatch.setattr(kakao_places, "_get", search)
    assert geo.locate("99", "88") == {"status": "unavailable"} and not calls
    assert geo.locate("2026000618", "2026000618")["precision"] == "address"
    assert calls == ["경기도 의왕시 삼동 244-1"]
    assert geo._resolve("경기도 파주시 삼동 244-1", "test") == {"status": "unavailable"}
    assert not list(geo._queries("경기도 시흥시 거모동, 군자동 일원"))
    monkeypatch.setattr(
        kakao_places,
        "_get",
        lambda *a: {
            "documents": [
                {
                    "address_type": "REGION",
                    "address_name": "경기 의왕시 삼동",
                    "x": "126.95",
                    "y": "37.32",
                }
            ]
        },
    )
    assert geo._resolve(ROW["주소"], "test")["precision"] == "area"


def test_model_only_edit_invalidates_both_cache_and_client_edition(monkeypatch):
    stub(monkeypatch)
    monkeypatch.setattr(docs, "_attachment", lambda r: (URL, b"old", {}))
    args = ("APT", ROW["관리번호"], ROW["공고번호"], "02")
    old = docs.lookup(*args)
    assert old["status"] == "auto"
    changed = {**MODEL, "일반공급": 0, "특별공급": 1}
    monkeypatch.setattr(applyhome, "fetch_types", lambda *args: [changed])
    current = api.presale_types(*args[1:3])["types"][0]["원문분석"]
    assert current["status"] == "pending" and current["edition"] != old["edition"]
    assert docs._cached(ROW) is None
    assert docs.lookup(*args)["edition"] == current["edition"]


def test_price_does_not_round_down_at_user_limit():
    result = reviewed_price(
        dict(
            status="auto",
            options=[{"price": 823830975}],
            revision=None,
            checked="2026-12-17",
            url=URL,
            page=2,
        )
    )
    assert result["최저가"] == 82383.0975


def test_lh_only_latest_matching_revision_and_unique_attachment():
    title = "시흥거모 A10블록 공공분양"
    row = {**ROW, "단지명": title, "청약접수마감": "2026-12-19"}

    def tr(pid, name, posted):
        return (
            f'<tr><a data-id1="{pid}" data-id2="02" data-id3="05" data-id4="05" class="wrtancInfoBtn">'
            f"<span>{name}</span></a><td>2026.12.{posted}</td><td>2026.12.19</td></tr>"
        )

    listing = tr(11, title, "02") + tr(12, "[정정공고]" + title, "03")
    detail = (
        f'<h3>[정정공고]{title}</h3><td id="sta_ctrtStDt">2027.01.04 ~ 2027.01.06</td>'
        """<a onclick="fileDownLoad('999');">모집공고문.pdf</a>"""
    )

    def read(url, limit):
        if "selectWrtancList" in url:
            return listing.encode()
        if "selectWrtancInfo" in url:
            assert "panId=12&" in url
            return detail.encode()
        assert url.endswith("lhFile.do?fileid=999")
        return b"%PDF-test"

    assert lh.attachment(row, read)[2]["revision"] == "2026-12-03"
    with pytest.raises(tables.Unverified):
        lh.attachment({**row, "청약접수마감": "2026-12-18"}, read)
    listing += tr(13, "[정정공고]" + title, "03")
    with pytest.raises(tables.Unverified):
        lh.attachment(row, read)


def test_lh_pending_address_is_retryable_without_wrong_pin(monkeypatch):
    stub(monkeypatch)
    row = {
        **ROW,
        "단지명": "A10블록 공공분양",
        "주소": "경기도 시흥시 거모동, 군자동 일원",
    }
    db.kv_set("presale_snapshot_v2", {"items": [row]})
    results = iter(
        [
            {"status": "pending"},
            {"status": "unverified", "meta": {"point": [37.3, 126.8]}},
        ]
    )
    monkeypatch.setattr(geo, "_ensure", lambda *a, **kw: next(results))
    assert geo.locate(row["관리번호"], row["공고번호"]) == {"status": "pending"}
    assert geo.locate(row["관리번호"], row["공고번호"])["precision"] == "site"


def test_mountain_parcel_spacing_and_cancelled_during_search(monkeypatch):
    stub(monkeypatch)
    address = "경기도 용인시 처인구 양지읍 양지리 산105-8번지 일원"
    row = {**ROW, "주소": address}
    db.kv_set("presale_snapshot_v2", {"items": [row]})
    monkeypatch.setattr(config, "kakao_key", lambda: "test")
    geo._CACHE.clear()

    def search(*args):
        db.kv_set("presale_snapshot_v2", {"items": []})
        return {
            "documents": [
                {
                    "address_type": "REGION_ADDR",
                    "x": "127.23",
                    "y": "37.21",
                    "address_name": "경기 용인시 처인구 양지읍 양지리 산 105-8",
                }
            ]
        }

    monkeypatch.setattr(kakao_places, "_get", search)
    assert geo.locate(row["관리번호"], row["공고번호"]) == {"status": "unavailable"}
    assert geo._resolve(address, "test")["precision"] == "address"
    assert geo._resolve(address.replace("산", ""), "test")["status"] == "unavailable"
