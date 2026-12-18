from xml.etree import ElementTree as ET
from datetime import date

from realty_signal.ingest import complex as cx


def item(**kw):
    data = dict(aptNm="테스트", umdNm="가동", jibun="1", excluUseAr="84.9",
                dealAmount="50000", deposit="30000", monthlyRent="0", dealYear="2026", dealMonth="8") | kw
    node = ET.Element("item")
    for k, v in data.items():
        ET.SubElement(node, k).text = v
    return node


def test_same_name_different_addresses_never_merge(monkeypatch):
    monkeypatch.setattr(cx, "_items_parallel", lambda *_: [item(), item(jibun="2")])
    result = cx.fetch_complex("11110", "테스트", "synthetic")
    assert result["status"] == "ambiguous"
    assert not result["평형별"]
    assert "거래없음" not in result


def test_same_rounded_pyeong_different_area_never_forms_gap(monkeypatch):
    monkeypatch.setattr(cx, "_items_parallel", lambda base, *_:
                        [item(excluUseAr="83.0" if base == cx._TRADE else "84.0")])
    result = cx.fetch_complex("11110", "테스트", "synthetic")
    assert result["평형별"][0]["갭"] is None
    assert not result["평형별"][0]["비교가능"]


def test_distant_months_never_form_gap(monkeypatch):
    monkeypatch.setattr(cx, "_items_parallel", lambda base, *_:
                        [item(dealMonth="8" if base == cx._TRADE else "1")])
    result = cx.fetch_complex("11110", "테스트", "synthetic")
    assert result["평형별"][0]["갭"] is None


def test_same_area_nearby_months_have_explicit_comparison_basis(monkeypatch):
    monkeypatch.setattr(cx, "_items_parallel", lambda *_: [item()])
    row = cx.fetch_complex("11110", "테스트", "synthetic")["평형별"][0]
    assert row["갭"] == 20000 and row["비교가능"]
    assert "미통제" in row["비교기준"]


def test_recent_same_area_distribution_excludes_direct_and_marks_floor_uncontrolled():
    rows = [
        {"ym": "2026-08", "amt": 50000, "floor": 3, "dealing": "중개거래"},
        {"ym": "2026-08", "amt": 60000, "floor": 18, "dealing": "중개거래"},
        {"ym": "2026-07", "amt": 55000, "floor": None, "dealing": ""},
        {"ym": "2026-08", "amt": 10000, "floor": 1, "dealing": "직거래"},
        {"ym": "2026-02", "amt": 90000, "floor": 5, "dealing": "중개거래"},
    ]
    c = cx.comparison_evidence(rows, asof=date(2026, 9, 27))
    assert c["상태"] == "표본적음" and c["건수"] == 2
    assert (c["중앙값"], c["최저"], c["최고"]) == (55000, 50000, 60000)
    assert c["층범위"] == [3, 18] and c["층미상건수"] == 0 and c["층미통제"]
    assert sorted(row["층"] for row in c["층별표본"]) == [3, 18]
    assert c["직거래제외"] == 1 and c["거래유형미상건수"] == 1


def test_comparison_with_old_or_direct_only_trades_has_no_median():
    asof = date(2026, 9, 27)
    unknown = cx.comparison_evidence([{"ym": "2026-09", "amt": 50000, "dealing": t}
                                       for t in [None, "", "기타"]], asof=asof)
    assert unknown["상태"] == "거래유형미상" and unknown["중앙값"] is None
    assert unknown["거래유형미상건수"] == 3 and unknown["층별표본"] == []
    old = cx.comparison_evidence([{"ym": "2026-02", "amt": 90000}], asof=asof)
    assert old["상태"] == "최근거래없음" and old["중앙값"] is None
    direct = cx.comparison_evidence([{"ym": "2026-09", "amt": 50000, "dealing": "직거래"}], asof=asof)
    assert direct["상태"] == "직거래만" and direct["중앙값"] is None


def test_unidentified_complex_does_not_publish_comparable_price(monkeypatch):
    monkeypatch.setattr(cx, "_items_parallel", lambda *_: [item(umdNm="", jibun="", aptSeq="")])
    d = cx.fetch_complex("11110", "테스트", "synthetic")
    assert d["identity_status"] == "unverified"
    assert d["평형별"][0]["비교거래"]["상태"] == "단지미확인"
    assert d["평형별"][0]["비교거래"]["중앙값"] is None


def test_last_trade_uses_contract_day_not_upstream_order(monkeypatch):
    monkeypatch.setattr(cx, "_items_parallel", lambda base, *_: [
        item(dealDay="25", dealAmount="60000"),
        item(dealDay="03", dealAmount="30000"),
    ] if base == cx._TRADE else [])
    row = cx.fetch_complex("11110", "테스트", "synthetic")["평형별"][0]
    assert row["최근매매"] == 60000


def test_build_year_is_from_the_record_and_never_later_than_the_contract(monkeypatch):
    monkeypatch.setattr(cx, "today_kst", lambda: date(2026, 9, 27))
    rows = [item(dealingGbn="중개거래",floor="7",buildYear=y) for y in ["2006", "", "2027"]]
    detail = cx._aggregate("테스트", rows, [])
    samples = detail["평형별"][0]["비교거래"]["층별표본"]
    assert detail["exact_name"] and [s["준공연도"] for s in samples] == [2006, None, None]
    assert not cx._aggregate("테스트1", rows, [])["exact_name"]


def test_invalid_transactions_and_uncertain_rent_are_not_prices():
    sales = [item(dealAmount=amount, excluUseAr="73.55") for amount in ["-1", "0", "NaN", "inf", "75000"]]
    sales.append(item(excluUseAr="NaN"))
    rents = [item(monthlyRent=rent, excluUseAr="73.55") for rent in ["-1", "invalid", "10", ""]]
    rents.append(item(excluUseAr="73.55", deposit="-1"))
    unknown = item(excluUseAr="73.55")
    unknown.remove(unknown.find("monthlyRent"))
    result = cx._aggregate("테스트", sales, rents + [unknown])
    assert result["총거래"] == 1
    assert result["평형별"][0]["전용㎡"] == 73.6
    assert result["평형별"][0]["최근전세"] is None


def test_lettered_blocks_and_other_neighborhoods_do_not_supply_rental_or_sale_evidence():
    homes = cx.aggregate_many([item(aptNm="단지A"), item(aptNm="단지B", jibun="2")],
                              [item(aptNm="단지B", jibun="2")], ["단지A", "단지B"])
    assert homes["단지A"]["총거래"] == 1 and homes["단지A"]["평형별"][0]["최근전세"] is None
    assert homes["단지B"]["평형별"][0]["최근전세"] == 30000
    assert cx._aggregate("테스트", [item(), item(umdNm="다동", jibun="")], [])["status"] == "ambiguous"
