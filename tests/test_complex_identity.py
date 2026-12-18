"""Two independent complex IDs and tiered observation windows, never inferred discounts."""
import json
import xml.etree.ElementTree as ET

import pytest

from realty_signal import db
from realty_signal.ingest import complex as cx
from realty_signal.services import complex_identity as ci, listing_prices, property_analysis, quote_check
from realty_signal.time_kst import transaction_months

CODE = "11350"


def trade(age, *, seq="11350-45", name="상계센트럴1단지", lot="51-2", floor=8,
          amount=80000, area="59.98", year="2009", dong="상계동", kind="중개거래"):
    ym = transaction_months(13)[age]
    return ET.fromstring(f"""<item><aptNm>{name}</aptNm><aptSeq>{seq}</aptSeq><sggCd>{CODE}</sggCd>
        <umdNm>{dong}</umdNm><jibun>{lot}</jibun><landCd>1</landCd>
        <excluUseAr>{area}</excluUseAr><dealAmount>{amount}</dealAmount><floor>{floor}</floor>
        <buildYear>{year}</buildYear><dealYear>{ym[:4]}</dealYear><dealMonth>{ym[4:]}</dealMonth>
        <dealDay>1</dealDay><dealingGbn>{kind}</dealingGbn></item>""")


def ad(name="센트럴1차", lot="51-2", cid="provider-908", floor=8):
    return {"key": "일반매물:900", "유형": "일반매물", "source": "hanbang", "단지명": name,
            "지역코드": CODE, "지역식별상태": "matched", "동": "상계동", "총액": 65000,
            "ref": {"hanbang_id": "900", "hanbang_complex_id": cid, "층": floor, "전용면적": 59.97},
            "_parcel_key": ci.parcel_key(CODE, "상계동", lot)}


def publish(sales, months=12):
    book = ci.build_book(CODE, sales, transaction_months(months))
    db.kv_set(cx.listing_prices_key(CODE), book)
    return book


def assess(row):
    card = listing_prices.attach([row])[0]
    report = property_analysis.build(row, {"status": "unavailable"})
    assert report["price"] == card["price_comparison"]
    return report


def test_one_supplier_id_with_conflicting_parcels_disables_identity_and_peer_prices():
    raw = [{"hanbang_id": str(i), "hanbang_complex_id": "234", "동": "상계동", "단지명": "센트럴"}
           for i in range(3)]
    ci.mark_parcels(raw, CODE, {"0": "51-2"})
    assert {r["_parcel_key"] for r in raw} == {ad()["_parcel_key"]}
    ci.mark_parcels(raw, CODE, {"0": "51-2", "1": "52"})
    assert all(r["_parcel_conflict"] and "_parcel_key" not in r for r in raw)
    publish([trade(i) for i in range(3)])
    row = {**ad(), "_parcel_conflict": True, "price_kind": "asking"}
    assert listing_prices._asking_group(row) is None
    assert assess(row)["price"]["evidence_status"] == "ambiguous"


def test_eup_requires_same_village_and_proper_lot():
    assert ci.parcel_key(CODE, "봉담읍", "와우리 123") == ci.parcel_key(CODE, "봉담읍 와우리", "123")
    assert ci.parcel_key(CODE, "봉담읍", "123") is None
    assert ci.parcel_key(CODE, "당산동6가", "24")
    for invalid in ("산 24", "24번지 일원", "24-0", "24블럭", "24 101동"):
        assert not ci.parcel_key(CODE, "상계동", invalid)


@pytest.mark.parametrize("ages,window", [([0,1,2,6,10],3), ([1,2,5,6,10],6),
                                           ([1,6,8,10],9), ([5,8,11],12)])
def test_shortest_window_first_and_no_discount_from_history(ages, window):
    cancelled = trade(0, amount=1)
    ET.SubElement(cancelled, "cdealType").text = "O"
    book = publish([trade(i) for i in ages] + [cancelled, trade(0, amount=2, kind="직거래"),
                                              trade(0, amount=3, area="84.00")])
    assert "provider-908" not in json.dumps(book)
    assert "51-2" not in json.dumps(book, ensure_ascii=False)
    report = assess(ad())
    price = report["price"]
    assert price["match_method"] == "parcel_apt_seq" and price["비교개월"] == window
    assert price["중앙값"] == 80000 and price["표본수"] == len(report["trades"]) == 3
    if window > 6:
        assert price["historical_reference"] and not price["가격대"] and not report["pros"]
        assert quote_check.price_screen({**price, "가격대": {"하단": 75000}}, report["listing"]) is None
    assert not report["complex"]


def test_ambiguous_name_resolves_by_verified_parcel_but_shared_parcel_cannot():
    records = [trade(i) for i in range(3)]
    publish(records + [trade(2, seq="11350-88", lot="99", amount=1000)])
    row = ad("상계센트럴1단지")
    assert assess(row)["price"]["중앙값"] == 80000
    assert assess(ad("상계센트럴1단지", lot="99"))["price"]["상태"] == "보류"
    publish(records + [trade(1, seq="11350-88", name="상계센트럴2단지")])
    assert assess(row)["price"]["evidence_status"] == "ambiguous"


@pytest.mark.parametrize("row", [ad("상계센트럴2차"), ad("다른집1단지"), ad("상계센트럴1단지", lot="52"),
                                 ad(cid="unknown"), ad(lot=None, cid="11350-45"), ad(floor=None)])
def test_conflicting_phase_lot_unproven_ids_and_missing_floor_are_not_extended(row):
    publish([trade(i) for i in (1, 7, 9)])
    assert assess(row)["price"]["중앙값"] is None


def test_wrong_address_or_stale_history_does_not_produce_a_gap():
    for sales in ([trade(i) for i in (6,7,8)], [trade(2), trade(7), trade(8, year="")],
                  [trade(1), trade(6), trade(7, year="2015")],
                  [trade(1), trade(2), trade(3, lot="12")]):
        publish(sales)
        assert assess(ad())["price"]["호가차이율"] is None


def test_all_floor_reference_is_separate_and_recent_and_cannot_trigger_price_screen():
    publish([trade(i, floor=i+12) for i in (1,2,3)] + [trade(6, floor=20, amount=90000)])
    result = assess(ad())
    price = result["price"]
    assert price["상태"] == "보류" and price["호가차이율"] is None and price["중앙값"] is None
    assert price["전체층참고"]["건수"] == 3 and price["전체층참고"]["최고"] == 80000
    assert not result["trades"] and not result["listing"]["price_screen"]


def test_verified_trade_number_under_old_boundary_is_not_a_district_code():
    book = publish([trade(i, seq="41590-116") for i in range(3)])
    assert assess(ad())["price"]["match_method"] == "parcel_apt_seq"
    assert book["code"] == CODE
    with pytest.raises(cx.SourceUnavailable):
        ci.build_book("41590", [trade(0)], transaction_months(12))
