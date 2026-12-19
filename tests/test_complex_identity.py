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
    ym = transaction_months(25)[age]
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
    price = assess(row)["price"]
    assert price["evidence_status"] == "ambiguous" and "한방" in price["이유"]


def test_held_identity_distinguishes_different_parcel_from_unresolved_parcel_and_id():
    records = [trade(i) for i in range(3)]
    row = ad("상계센트럴1단지", lot="52")
    for extra, message in [
        ([], "지번이 달라요"),
        ([trade(1, seq="11350-88", lot="52", name="상계센트럴2단지")], "단지번호가 달라요"),
        ([trade(1, seq="11350-88", lot="52", name="상계센트럴2단지"),
          trade(2, seq="11350-89", lot="52", name="상계센트럴3단지")], "구분하기 어려워요"),
    ]:
        publish(records + extra)
        price = assess(row)["price"]
        assert price["evidence_status"] == "ambiguous" and message in price["이유"]
        assert price["중앙값"] is None and price["호가차이율"] is None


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


def test_combined_phase_requires_consistent_tower_size_and_both_names():
    sales = []
    for phase, area, amount in ((1, "59.97", 80000), (2, "59.98", 99000)):
        for age in (0, 1, 2):
            t = trade(age, seq=f"11350-{phase}", name=f"한빛센트럴{phase}", amount=amount, area=area)
            ET.SubElement(t, "aptDong").text = f"{phase}01동"
            sales.append(t)
    publish(sales)
    row = ad("한빛센트럴1,2차")
    tower = ci.building_key(row["_parcel_key"], "101")
    other = ci.building_key(row["_parcel_key"], "201")
    left = {**row, "_building_key": tower}
    right = {**row, "_building_key": other, "ref": {**row["ref"], "전용면적": 59.98}}
    for matched, expected in ((left, 80000), (right, 99000)):
        price = assess(matched)["price"]
        assert price["match_method"] == "building_apt_seq"
        assert price["중앙값"] == expected and price["표본수"] == 3
        assert "같은 차수" in price["비교기준"]
        assert not price.get("adjusted") and not price.get("sparse")
    for floor in (None, 18):
        held = assess({**left, "ref": {**left["ref"], "층": floor}})["price"]
        assert not held["중앙값"] and not held.get("adjusted") and not held.get("sparse")
    for invalid in (row, {**left, "_building_key": other}, {**left, "단지명": "한빛센트럴1,3차"},
                    {**left, "단지명": "한빛센트럴2차"}, {**left, "단지명": "은빛센트럴1,2차"},
                    {**left, "동출처": "직접 입력"}, {**left, "location_conflict": True}):
        assert assess(invalid)["price"]["중앙값"] is None
    sales[-1].find("excluUseAr").text = "59.97"
    publish(sales)
    assert assess(left)["price"]["중앙값"] is None


def test_shared_lot_uses_only_explicit_unique_building_without_pooling():
    sales = []
    for phase, amount in ((1, 80000), (2, 99000)):
        for age in (0, 1, 2):
            t = trade(age, seq=f"11350-{phase}", name=f"센트럴{phase}단지", amount=amount)
            ET.SubElement(t, "aptDong").text = f"{phase}01동" if age == 1 else " "
            sales.append(t)
    book = publish(sales)
    row = ad("센트럴")
    assert assess(row)["price"]["evidence_status"] == "ambiguous"
    assert book["parcels"][row["_parcel_key"]] is None
    for number, expected in (("101", 80000), ("201", 99000), ("102", None)):
        building = ci.building_key(row["_parcel_key"], number)
        result = assess({**row, "_building_key": building})
        assert result["price"]["중앙값"] == expected
        if expected:
            assert result["price"]["match_method"] == "building_apt_seq"
            assert result["price"]["표본수"] == 3
            assert all(t["price_manwon"] == expected for t in result["trades"])
    first = ci.building_key(row["_parcel_key"], "101")
    assert assess({**ad("센트럴2단지"), "_building_key": first})["price"]["중앙값"] is None
    sales[-1].find("aptDong").text = "101"
    publish(sales)
    assert assess({**row, "_building_key": first})["price"]["중앙값"] is None


def test_tower_suffix_same_id_does_not_relabel_another_complex_or_expose_building():
    rows = [{"hanbang_id": str(i), "hanbang_complex_id": "234", "동": "상계동", "단지명": name}
            for i, name in enumerate(("센트럴 A동", "센트럴 B동"))]
    ci.mark_parcels(rows, CODE, {"0": "51-2", "1": "51-2"})
    assert all(r["_parcel_key"] == ad()["_parcel_key"] and "_building_key" not in r for r in rows)
    rows[1]["단지명"] = "다른단지 B동"
    ci.mark_parcels(rows, CODE, {"0": "51-2", "1": "51-2"})
    assert all(r["_parcel_conflict"] for r in rows)


def test_book_upgrade_keeps_existing_proven_parcels_available():
    book = publish([trade(i) for i in range(3)])
    db.kv_set(cx.listing_prices_key(CODE), {**book, "book_version": 2})
    assert assess(ad())["price"]["중앙값"] == 80000


def test_shared_supplier_asking_group_cannot_confirm_one_public_complex_as_a_bargain():
    price = {"상태": "관측비교", "중앙값": 80000, "가격대": {"하단": 75000},
             "비교개월": 3, "입력층": 8, "match_method": "building_apt_seq"}
    listing = {**property_analysis.snapshot(ad()), "collected_at": "today",
               "asking_comparison": {"상태": "관측비교", "표본수": 5, "공급사": "hanbang", "중앙값": 78000}}
    assert quote_check.price_screen(price, listing) is None
    assert quote_check.price_screen({**price, "match_method": "parcel_apt_seq"}, listing)
    assert not listing_prices.attach([{**ad(), "price_screen": {"candidate": True}}])[0].get("price_screen")


def test_one_damaged_record_does_not_drop_other_complexes():
    book = publish([trade(i) for i in range(3)])
    book["parcels"]["broken"] = ["invalid-id"]
    db.kv_set(cx.listing_prices_key(CODE), book)
    bad, good = listing_prices.attach([{**ad(), "_parcel_key": "broken"}, ad()])
    assert bad["price_comparison"]["상태"] == "보류"
    assert good["price_comparison"]["중앙값"] == 80000


def test_adjustment_is_additive_and_requires_verified_public_join(monkeypatch):
    from realty_signal.services import price_adjustment as model
    months = transaction_months(12)
    factors = {m[:4] + "-" + m[4:]: 1.02 for m in months}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    records = [trade(i, floor=i+12, area="59.974") for i in (1, 2, 3)]
    book = publish(records + [trade(1, floor=14, area="59.98", amount=99000)])
    price = assess(ad())["price"]
    assert price["상태"] == "보류" and price["중앙값"] is None and price["호가차이율"] is None
    assert price["mixed_area"] and price["adjusted"]["price"] == 81600
    assert price["adjusted"]["count"] == 3 and price["adjusted"]["gap_pct"] == -20.3
    assert price["전체층참고"]["건수"] == 4
    assert property_analysis.build(ad(), None)["price"] == price
    for row in (ad(lot=None), ad(lot="86"), ad(floor=None), {**ad(), "stale": True},
                {**ad(), "refresh_failed": True}, {**ad(), "source_conflict": True}):
        assert "adjusted" not in assess(row)["price"]
    altered = {**book, "book_version": 3}
    for sample in altered["by_seq"]["11350-45"]["평형별"][0]["비교거래"]["층별표본"]:
        sample.pop("area100")
    db.kv_set(cx.listing_prices_key(CODE), altered)
    assert "adjusted" not in assess(ad())["price"]


def test_unsafe_nearby_vintages_cannot_publish_an_estimate(monkeypatch):
    from realty_signal.services import price_adjustment as model
    factors = {m[:4] + "-" + m[4:]: 1.0 for m in transaction_months(12)}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    publish([trade(i, area="59.97") for i in range(3)] + [trade(1, area="59.98", year="2015")])
    price = assess(ad())["price"]
    assert "준공연도" in price["이유"] and "adjusted" not in price


def test_comparison_counts_only_unpriced_items_and_uses_the_same_district_cache(monkeypatch):
    from realty_signal.services import listing_compare, price_adjustment as model
    factors = {m[:4] + "-" + m[4:]: 1.0 for m in transaction_months(12)}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    publish([trade(i, floor=16, area="59.97") for i in range(3)])
    first = {**ad(), "지역": "노원구"}
    second = {**ad(floor=17), "지역": "노원구", "key": "일반매물:901"}
    calls = []
    def cold(region, name, *, cache_only):
        calls.append(cache_only)
        return {"status": "unavailable"}
    result = listing_compare.build([first, second], cold)
    assert calls == [True]
    assert result["items"][0]["price"] == assess(first)["price"]
    assert all(x["price"]["adjusted"] for x in result["items"])
    assert "추정값" in result["basis"]
    assert not any("호가 비교" in w or "호가 차이" in w for w in result["warnings"])
    unknown = {**ad(floor=31), "지역": "노원구", "key": "일반매물:902"}
    result = listing_compare.build([first, second, unknown], cold)
    assert any(w.startswith("1건은 가격 근거") for w in result["warnings"])


def test_no_mixed_area_screen_or_index_error_changing_raw_prices(monkeypatch):
    from realty_signal.services import price_adjustment as model
    monkeypatch.setattr(model, "district_factors", lambda _: {})
    publish([trade(i % 3, area="59.97" if i < 4 else "59.98") for i in range(6)])
    price = assess(ad())["price"]
    assert price["중앙값"] == 80000 and price["표본수"] == 6
    assert price["mixed_area"] and not price["가격대"] and "adjusted" not in price
    assert quote_check.price_screen({**price, "가격대":{"하단":75000}}, property_analysis.snapshot(ad())) is None


def test_shared_parcel_requires_both_unique_name_and_independent_area():
    first = [trade(i, area="59.97") for i in (1, 2, 3)]
    other = trade(2, seq="11350-88", name="상계센트럴2단지", area="84.98")
    row = ad("상계센트럴1단지")
    book = publish(first + [other])
    result = assess(row)["price"]
    assert result["match_method"] == "parcel_area_apt_seq" and result["중앙값"] == 80000
    assert assess(ad("센트럴"))["price"]["중앙값"] is None
    assert assess({**row, "_building_key": "unresolved"})["price"]["중앙값"] is None
    assert listing_prices._resolve(row, {"identity_status": "ambiguous"}, book)["identity_status"] == "ambiguous"
    for extra in [trade(1, seq="", area="74.77"), trade(1, seq="11350-88", area="59.97", kind="직거래",
                                                      name="상계센트럴2단지"),
                  trade(2, seq="11350-99", area="74.77", lot="89")]:
        publish(first + [other, extra])
        assert assess(row)["price"]["중앙값"] is None


def test_sparse_range_is_separate_from_raw_prices_and_screening(monkeypatch):
    from realty_signal.services import listing_compare, listing_watch, price_adjustment as model
    factors = {m[:4] + "-" + m[4:]: 1.0 for m in transaction_months(12)}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    publish([trade(i, area="59.97") for i in (1, 7)])
    first = ad()
    second = {**ad("상계센트럴1단지", lot=None), "key": "일반매물:901"}
    for row, missing in [(first, False), (second, True)]:
        report = assess(row)
        price = report["price"]
        band = price["sparse"]
        assert bool(band.get("missing_parcel")) == missing
        assert (band["low"], band["high"], band["count"]) == (70400, 89600, 2)
        assert price["상태"] == "보류" and price["중앙값"] is price["호가차이율"] is None
        assert "adjusted" not in price and "gap_pct" not in band and "price" not in band
        assert not report["listing"]["price_screen"] and not report["trades"] and not report["pros"]
        assert listing_watch.public_fields(report["listing"] | {"price_comparison": price})["price_comparison"]["sparse"] == band
    table = listing_compare.build([first, second], lambda *a, **kw: {})
    assert "참고 범위" in table["basis"]
    assert all(item["price"]["sparse"] for item in table["items"])
    assert not any("가격 근거가 부족" in w for w in table["warnings"])
    for row in [ad(lot="52"), ad(lot=None), ad(cid="unknown"), ad(floor=None),
                {**first, "refresh_due": True}, {**first, "stale": True}, {**first, "_parcel_conflict": True},
                {**second, "동출처": "직접 입력"}, {**second, "location_conflict": True}]:
        assert "sparse" not in assess(row)["price"]
    publish([trade(i, area="59.97") for i in (6, 7, 8)])
    assert assess(first)["price"]["sparse"]["count"] == 3
    publish([trade(i, area="59.97", floor=15) for i in (1, 2, 3)])
    assert "adjusted" not in assess(second)["price"]
    assert assess(second)["price"]["sparse"]["missing_parcel"]
    assert "sparse" not in assess(first)["price"]


def test_fine_match_across_rounding_boundary_does_not_rewrite_raw_prices(monkeypatch):
    from realty_signal.services import price_adjustment as model
    factors = {m[:4] + "-" + m[4:]: 1.0 for m in transaction_months(12)}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    row = ad()
    row["ref"]["전용면적"] = 84.95
    records = [trade(age, area="84.949") for age in (1, 2, 3)]
    publish(records + [trade(0, area="84.944", amount=50000)])
    p = assess(row)["price"]
    assert p["rounded_area"] and p["adjusted"]["count"] == 3 and p["adjusted"]["price"] == 80000
    assert p["중앙값"] is p["호가차이율"] is None and p["상태"] == "보류"
    for alt in [{**row, "_parcel_key": None}, {**row, "stale": True}, {**row, "refresh_due": True},
                {**row, "location_conflict": True}, {**row, "_parcel_conflict": True}]:
        assert "rounded_area" not in assess(alt)["price"]
    publish(records[:1] + [trade(2, area="84.95")])
    assert assess(row)["price"]["sparse"]["count"] == 2
    publish(records + [trade(i, area="84.95", amount=85000) for i in (0, 1, 2)])
    p = assess(row)["price"]
    assert p["중앙값"] == 85000 and "rounded_area" not in p
    publish([trade(i, area="84.944") for i in (1, 2, 3)])
    assert "rounded_area" not in assess(row)["price"]


def test_two_year_band_only_as_last_resort_and_never_a_discount(monkeypatch):
    from realty_signal.services import price_adjustment as model
    factors = {m[:4]+"-"+m[4:]: 1.0 for m in transaction_months(24)}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    sales = [trade(i, area="59.97") for i in (4, 23)]
    cancelled = trade(14, area="59.97", amount=1000)
    ET.SubElement(cancelled, "cdealType").text = "O"
    book = publish(sales + [trade(17, area="59.97", kind="직거래", amount=1000), cancelled], 24)
    assert book["history_months"] == 12 and book["available_months"] == 24
    assert book["by_seq"]["11350-45"]["평형별"][0]["비교거래"]["건수"] == 1
    price = assess(ad())["price"]
    assert price["sparse"]["months"] == 24 and price["sparse"]["count"] == 2
    assert price["sparse"]["extended"] and not price["sparse"]["similar"]
    assert not price.get("가격대") and price["중앙값"] is price["호가차이율"] is None
    assert not assess(ad())["listing"]["price_screen"]
    for override in [{"stale": True}, {"refresh_failed": True}, {"_parcel_key": None},
                     {"location_conflict": True}, {"_parcel_conflict": True}, {"refresh_due": True}]:
        assert "sparse" not in assess({**ad(), **override})["price"]
    publish(sales + [trade(i, area="59.97", amount=90000) for i in (0, 1, 2)], 24)
    price = assess(ad())["price"]
    assert price["표본수"] == 3 and price["중앙값"] == 90000 and "sparse" not in price
    publish(sales + [trade(12, area="59.97", lot="999")], 24)
    assert "sparse" not in assess(ad())["price"]


def test_registry_match_requires_identical_title_address_and_approval(monkeypatch):
    from realty_signal.services import parcel_registry as registry
    today = registry.today_kst()
    record = ["A123456", "행복", "20090102", 110]
    token = ad()["_parcel_key"]
    monkeypatch.setattr(registry, "index", lambda: (today, {token: record}))
    sales = [trade(i, area="59.97") for i in (1, 2, 3)]
    for t in sales:
        for tag, value in (("umdCd", "10500"), ("bonbun", "0051"), ("bubun", "0002")):
            ET.SubElement(t, tag).text = value
    address = (CODE, "10500", "0051", "0002")
    one = dict(sigunguCd=CODE, bjdongCd="10500", bun="0051", ji="0002", platGbCd="0",
               mainPurpsCdNm="공동주택", hhldCnt="55", mgmBldrgstPk="a", useAprDay="20090102", bldNm="상계센트럴1단지")
    two = dict(one, mgmBldrgstPk="b")
    def verify(rows):
        return registry.verify(rows, address, record, "상계센트럴1단지")
    assert verify([one, two])
    for change in ({"useAprDay":"20090103"}, {"bun":"0000"}, {"bldNm":"다른건물"},
                   {"hhldCnt":"44"}, {"mgmBldrgstPk":"a"}, {"platGbCd":"1"}):
        assert not verify([one, dict(two, **change)])
    assert not verify([one]) and not verify([one, two]*50)
    calls = []
    def title(addr, rec, name, key):
        calls.append(addr)
        return registry.verify([one, two], addr, rec, name)
    monkeypatch.setattr(registry, "_title", title)
    book = publish(sales)
    assert assess(ad("행복"))["price"]["상태"] == "보류"
    for _ in range(2):
        registry.enrich(book, sales, ["행복"], "key")
    assert calls == [address]
    db.kv_set(cx.listing_prices_key(CODE), book)
    price = assess(ad("행복"))["price"]
    assert price["match_method"] == "registry_alias" and price["표본수"] == 3
    assert price["registry"] == {"checked": today.isoformat(), "asof": today.isoformat()}
    assert "A123456" not in json.dumps(price)
    assert "registry" not in assess(ad("행복", lot="54"))["price"]
    book["by_seq"]["11350-45"]["registry"]["checked"] = "2000-01-01"
    db.kv_set(cx.listing_prices_key(CODE), book)
    assert assess(ad("행복"))["price"]["상태"] == "보류"


def test_index_unique_lots_and_shared_boundaries():
    from pathlib import Path
    from runpy import run_path
    build = run_path(str(Path(__file__).resolve().parents[1] / "scripts/data/kapt_index.py"))["build"]
    def item(kid, lot, name):
        return ("서울특별시", "노원구", None, "상계동", kid, name, "아파트",
                f"서울특별시 노원구 상계동 {lot} {name}", "", "", "분양", "20100801", "", "2", "120.0")
    rows = [item("A1","51-2","주공1"), item("A2","51-2","주공2"), item("A3","57-","주공3")]
    index = build(rows, {"노원구": CODE})
    assert index == {ci.parcel_key(CODE, "상계동", "57"): ("A3", "주공3", "20100801", 120)}
    assert not ci.compatible_phases("가람1단지","행복2단지")
    assert not ci.compatible_phases("가람A동","행복B동")


def test_packaged_registry_snapshot_is_nonempty_and_contains_no_raw_address():
    from realty_signal.services import parcel_registry
    stamp, data = parcel_registry.index()
    assert stamp and len(data) >= 7000
    assert all(len(k) == 32 and len(v) == 4 and v[0].startswith("A") for k, v in data.items())


def test_book_keeps_registered_tower_private_and_can_read_previous_cache(monkeypatch):
    from realty_signal.services import price_adjustment as model
    ratios = {m[:4]+"-"+m[4:]: 1. for m in transaction_months(24)}
    monkeypatch.setattr(model, "district_factors", lambda _: {CODE: ("2026-12-14", ratios)})
    sales = [trade(age, area="59.97", amount=price) for age, price in ((3, 85000), (15, 78000))]
    for r in sales:
        ET.SubElement(r, "aptDong").text = "102동"
        ET.SubElement(r, "rgstDate").text = ci.today_kst().strftime("%y.%m.%d")
    sales[0].find("rgstDate").text = "invalid"
    token = ci.building_key(ad()["_parcel_key"], "102")
    row = dict(ad(), _building_key=token)
    book = publish(sales, 24)
    report = assess(row)
    assert report["price"]["sparse"]["same_tower_count"] == 1
    assert token not in json.dumps(report)
    assert token not in json.dumps(cx._aggregate("상계센트럴1단지", sales, []))
    book["book_version"] = 6
    book["by_seq"]["11350-45"]["older_sales"][0] = book["by_seq"]["11350-45"]["older_sales"][0][:5]
    db.kv_set(cx.listing_prices_key(CODE), book)
    assert assess(row)["price"]["sparse"]["same_tower_count"] == 0
    no_lot = ad("상계센트럴1단지", lot=None)
    assert assess(no_lot)["price"]["sparse"]["missing_parcel"]
    no_lot["ref"]["전용면적"] = 59.99
    assert "sparse" not in assess(no_lot)["price"]


def test_only_unique_road_plus_title_can_bridge_an_old_kapt_lot(monkeypatch):
    from realty_signal.services import parcel_registry as registry
    from runpy import run_path
    from pathlib import Path
    build = run_path(str(Path(__file__).resolve().parents[1] / "scripts/data/kapt_index.py"))["build"]
    def index_row(kid, lot):
        return ("서울특별시", "노원구", None, "상계동", kid, "상계센트럴1단지", "아파트",
                f"서울특별시 노원구 상계동 {lot} 센트럴", "", "서울특별시 노원구 상계로 45-2",
                "분양", "20090101", "", "2", "120.0")
    roads = {}
    build([index_row("A1", "33"), index_row("A2", "34")], {"노원구": CODE}, roads=roads)
    assert not roads
    parcels = build([index_row("A1", "33")], {"노원구": CODE}, roads=roads)
    old = ad("상계센트럴1단지", lot="33")
    assert roads == {ci.road_key(CODE, "상계동", "상계로", "45-2"): old["_parcel_key"]}
    monkeypatch.setattr(registry, "_snapshot", lambda: (registry.today_kst(), parcels, roads))
    sales = [trade(i, area="59.97") for i in (1, 2, 3)]
    for r in sales:
        for tag, value in dict(umdCd="10500", bonbun="0051", bubun="0002", roadNm="상계로",
                               roadNmBonbun="00045", roadNmBubun="00002", roadNmSggCd=CODE).items():
            ET.SubElement(r, tag).text = value
    def compare(rows):
        book = publish(rows)
        registry.enrich(book, rows, ["상계센트럴1단지"], "key")
        db.kv_set(cx.listing_prices_key(CODE), book)
        return assess(old)["price"]
    monkeypatch.setattr(registry, "_title", lambda *a: True)
    price = compare(sales)
    assert price["registry"]["road"] and price["match_method"] == "registry_alias"
    assert "registry" not in assess(ad("별개단지", lot="33"))["price"]
    assert "registry" not in compare(sales + [trade(2, seq="11350-89", name="상계2단지", lot="33")])
    sales[0].find("roadNmBubun").text = "00004"
    assert "registry" not in compare(sales)


def test_signature_never_promotes_a_conflicting_address_to_a_price(monkeypatch):
    from realty_signal.services import parcel_registry, price_adjustment
    factors = {m[:4]+"-"+m[4:]: 1.0 for m in transaction_months(24)}
    monkeypatch.setattr(price_adjustment, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    name = "상계센트럴1단지"
    book = publish([trade(i, area="59.97") for i in (1, 7)] + [trade(4, area="84.91")], 24)
    row = ad(name, lot="55")
    second = {**row, "ref": {**row["ref"], "전용면적": 84.91}}
    registry = {ad()["_parcel_key"]: ["A1", name, "20090201", 1000]}
    monkeypatch.setattr(parcel_registry, "index", lambda: (parcel_registry.today_kst(), registry))
    ci.area_signatures([row, {**second, "stale": True}, {**second, "ref": {**second["ref"], "hanbang_complex_id": "other"}}])
    assert "sparse" not in assess(row)["price"]
    ci.area_signatures([row, second])
    report = assess(row)
    price = report["price"]
    assert price["sparse"]["address_check"] == "different"
    assert price["상태"] == "보류" and price["중앙값"] is price["호가차이율"] is None
    assert price["evidence_status"] == "address_check" and not report["listing"]["price_screen"]
    assert "_observed_sizes" not in json.dumps(report)
    assert "sparse" not in assess({**row, "_parcel_conflict": True})["price"]
    assert "sparse" not in assess({**row, "location_conflict": True})["price"]
    assert "sparse" not in assess({**row, "refresh_due": True})["price"]
    assert "_range_candidate" not in listing_prices._resolve(row, {"identity_status": "ambiguous"}, book)
    registry[row["_parcel_key"]] = ["A2", name, "20090201", 1000]
    assert "sparse" not in assess(row)["price"]
    registry.pop(row["_parcel_key"])
    registry[ad()["_parcel_key"]][2] = "20100201"
    assert "sparse" not in assess(row)["price"]
    registry.clear()
    assert "sparse" not in assess(row)["price"]
    ci.area_signatures([{**row, "_parcel_key": None}])
    assert not ci.parcel_alias("상계현대2단지", "상계현대1단지", "상계동")
    assert not ci.parcel_alias("현대1,2단지", "현대1단지", "상계동")


def test_single_observed_area_needs_repeated_transactions_and_two_public_names(monkeypatch):
    from realty_signal.services import parcel_registry, price_adjustment
    factors = {m[:4]+"-"+m[4:]: 1.0 for m in transaction_months(24)}
    monkeypatch.setattr(price_adjustment, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    name = "상계센트럴1단지"
    row = ad(name, lot="55")
    ci.area_signatures([row])
    registry = {ad()["_parcel_key"]: ["A1", name, "20090201", 1000]}
    monkeypatch.setattr(parcel_registry, "index", lambda: (parcel_registry.today_kst(), registry))
    publish([trade(i, area="59.97") for i in (1, 2, 4)], 24)
    assert assess(row)["price"]["sparse"]["registry_name"]
    registry[ad()["_parcel_key"]][1] = "상계센트럴2단지"
    assert "sparse" not in assess(row)["price"]


def test_signature_rounding_is_unique_and_never_crosses_a_size_boundary():
    match = listing_prices._signature_match
    assert match({5302, 5997, 8498}, (5301, 5998, 8498)) == {5302, 5997, 8498}
    assert match({5997, 5999}, (5998,)) == set()
    assert match({5997}, (5996, 5997, 5998)) == {5997}
    assert not match({6000, 8500}, (6001, 8501))


def test_prefix_candidate_requires_unique_suffix_and_four_sizes_across_types(monkeypatch):
    from realty_signal.services import parcel_registry, price_adjustment
    factors = {m[:4]+"-"+m[4:]: 1.0 for m in transaction_months(24)}
    monkeypatch.setattr(price_adjustment, "district_factors", lambda _: {CODE: ("2026-12-14", factors)})
    monkeypatch.setattr(parcel_registry, "index", lambda: (parcel_registry.today_kst(), {}))
    name = "중앙센트럴아름다운숲"
    row = {**ad(name), "_parcel_key": None}
    sales = [trade(age, area=area, name="공원센트럴아름다운숲") for area in ("59.97", "73.01", "84.81", "84.92")
             for age in (1, 3, 5)]
    publish(sales, 24)
    row["_observed_sizes"] = (5997, 7301, 8481)
    assert not assess(row)["price"].get("sparse")
    row["_observed_sizes"] += (8492,)
    band = assess(row)["price"]["sparse"]
    assert band["prefix_differs"] and band["address_check"] == "missing"
    assert not assess({**row, "단지명": name+"1단지"})["price"].get("sparse")
    publish(sales + [trade(1, name="강변센트럴아름다운숲", seq="11350-73", lot="13")], 24)
    assert not assess(row)["price"].get("sparse")


def test_reviewed_project_requires_source_site_and_consistent_current_evidence(monkeypatch):
    from realty_signal.services import parcel_registry as pr, project_history as history

    name, seq = "상계더센트럴", "11350-45"
    row = ad(name, lot="88")
    stamp = pr.today_kst()
    proof = {"asof": stamp.isoformat(), "checked": stamp.isoformat()}
    registry = {}
    monkeypatch.setattr(pr, "index", lambda: (stamp, registry))
    sales = [trade(i, area="59.97", name="센트럴") for i in (1, 2, 3, 4, 5)]
    sales.append(trade(3, area="84.92", name="센트럴"))
    book = publish(sales, 24)
    lot, former = ad()["_parcel_key"], row["_parcel_key"]
    site = ci.project_key(CODE, "상계동", "88번지 일대")
    rec = dict(seq=seq, lot=lot, former=former, project=site, kid="A123", approval="20090102",
               units=400, towers=["101", "102"], trade="센트럴")
    index = {(CODE, "상계동", name): rec}
    owners = {k: seq for k in (lot, former, site)}
    monkeypatch.setattr(history, "_snapshot", lambda: (proof, index, owners))
    row["_observed_sizes"] = (5997, 8492)
    for candidate in [row, {**row, "_parcel_key": None, "_project_key": site,
                            "_building_key": ci.building_key(site, "101")}]:
        report = assess(candidate)
        price = report["price"]
        assert price["match_method"] == "project_history" and price["registry"] == proof
        assert price["상태"] == "관측비교" and price["표본수"] == 5
        assert not report["listing"]["price_screen"]
        assert all(v not in json.dumps(report) for v in (lot, former, site, "A123"))
        assert quote_check.price_screen(price, dict(region_identity_status="matched", collected_at=123,
            complex_source_id="provider-908", asking_manwon=65000, source="hanbang",
            asking_comparison={"상태": "관측비교", "표본수": 5, "공급사": "hanbang", "중앙값": 80000})) is None

    def verified(changes=None, previous=None):
        detail = listing_prices._resolve({**row, **(changes or {})}, previous, book)
        return (detail or {}).get("match_method") == "project_history"

    for changes in ({"_parcel_key": None}, {"_project_key": site}, {"_observed_sizes": (5997,)},
                    {"_parcel_key": ad(lot="9")["_parcel_key"]}, {"_building_key": ci.building_key(former, "999")},
                    {"_parcel_conflict": True}, {"source_conflict": True}, {"location_conflict": True},
                    {"refresh_due": True}, {"동출처": "직접 입력"}, {"단지명": name+"2단지"},
                    {"동": "월계동"}, {"ref": {**row["ref"], "전용면적": 66}}):
        assert not verified(changes)
    assert not verified(previous={"identity_status": "ambiguous"})
    assert not verified(previous={"apt_seq": "11350-88"})
    for other in (None, "11350-67"):
        book["parcels"][former] = other
        assert not verified()
    del book["parcels"][former]
    registry[former] = ["A999", name, "20090102", 400]
    assert not verified()
    registry.clear()
    owners[former] = None
    assert not verified()
    owners[former] = seq
    rec["approval"] = "20100102"
    assert not verified()
    rec["approval"] = "20090102"
    proof["checked"] = "1999-01-01"
    assert not verified()


def test_project_index_only_combines_listed_attached_lots_and_validated_totals():
    from pathlib import Path
    from runpy import run_path

    validate = run_path(str(Path(__file__).resolve().parents[1] / "scripts/data/project_index.py"))["validate"]

    site = dict(seq="11350-45", lot="51", site="11-2", dong="상계동", name="상계센트럴",
                kid="A123", local="10500", trade="센트럴", approval="20090102", units=210,
                road="상계로 3", source="K-apt", aliases=[], attached=["52"])
    kapt = [["서울특별시", "노원구", None, "상계동", "A123", "상계센트럴", "아파트",
             "서울특별시 노원구 상계동 11-2 상계센트럴", None, "서울특별시 노원구 상계로 3",
             None, "20090102", None, 2, "210"]]
    title = dict(sigunguCd=CODE, bjdongCd="10500", bun="0051", ji="0000", platGbCd="0",
                 mainPurpsCdNm="공동주택", hhldCnt="100", mgmBldrgstPk="a", useAprDay="20090102",
                 newPlatPlc="서울특별시 노원구 상계로 3 (상계동)", bldNm="상계센트럴", dongNm="101동")
    attached = dict(title, atchSigunguCd=CODE, atchBjdongCd="10500", atchPlatGbCd="0",
                    atchBun="0052", atchJi="0000")
    second = dict(title, bun="0052", mgmBldrgstPk="b", hhldCnt="110", dongNm="102동")
    head = dict(title, hhldCnt="210", mgmBldrgstPk="c")
    def check(parts, links):
        return validate(site, kapt, [title], [head], attachments=links, extra={"52": parts})
    assert check([second], [attached])["towers"] == ["101", "102"]
    assert not check([second], []) and not check([second], [dict(attached, atchPlatGbCd="1")])
    for change in ({"hhldCnt": "50"}, {"useAprDay": "20090201"}, {"mgmBldrgstPk": "a"},
                   {"dongNm": "101동"}, {"bjdongCd": "00100"}, {"bun": "0053"}):
        assert not check([dict(second, **change)], [attached])
    assert not check([], [attached]) and not check([second, second], [attached])

    # A partial completion can precede final approval. Never infer this from
    # a date gap alone, or accept partial completion as the sale build year.
    kapt[0][11] = "20081119"
    assert not check([second], [attached])
    site["partial_approval"] = "20081119"
    assert not check([second], [attached])
    site["source"] = "https://www.example.go.kr/project/25"
    assert check([second], [attached])["approval"] == "20090102"
    head["useAprDay"] = ""
    assert not check([second], [attached])
    head["useAprDay"] = "20090102"
    kapt[0][13] = 3
    assert not check([second], [attached])
    kapt[0][13] = 2
    kapt[0][11] = site["partial_approval"] = "20090103"
    assert not check([second], [attached])
