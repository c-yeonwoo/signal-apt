from copy import deepcopy
import json

import pytest

from realty_signal.services.listing_inventory import collapse
from realty_signal.services.property_analysis import snapshot, resolve
from realty_signal import api
from realty_signal.services.discovery_v2 import classify
from realty_signal.services import listing_watch


def row(kind="급매", **kw):
    return {"key": f"{kind}:123", "유형": kind, "source": "baroezip", "단지명": "비교단지",
            "지역": "노원구", "지역코드": "11350", "시도": "서울", "총액": 50000,
            "ref": {"naver_id": "123", "complex_no": "1", "전용면적": 59, "층": 8},
            "supplier_flags": ["urgent"] if kind == "급매" else ["certified"],
            "fetched_at": 100, **kw}


def test_duplicate_source_id_uses_freshest_not_cheapest_and_preserves_keys():
    rows = [row(), row("찐매물", fetched_at=200, 총액=51000)]
    before = deepcopy(rows)
    merged = collapse(rows)
    assert rows == before
    assert len(merged) == 1
    assert merged[0]["key"] == "찐매물:123"
    assert merged[0]["총액"] == 51000
    assert set(merged[0]["listing_aliases"]) == {"급매:123", "찐매물:123"}
    assert merged[0]["supplier_flags"] == ["certified", "urgent"]
    assert snapshot(merged[0])["listing_aliases"] == merged[0]["listing_aliases"]
    assert collapse(rows[::-1]) == merged


def test_stale_flags_and_lower_price_do_not_override_fresh_record():
    merged = collapse([row(stale=True, fetched_at=300, 총액=30000), row("찐매물", fetched_at=200)])
    assert merged[0]["key"] == "찐매물:123"
    assert merged[0]["supplier_flags"] == ["certified"]


@pytest.mark.parametrize("field,value", [("전용면적", 84), ("층", 1), ("complex_no", "2")])
def test_conflicting_source_identity_is_not_silently_merged(field, value):
    other = row("찐매물")
    other["ref"][field] = value
    result = collapse([row(), other])
    assert len(result) == 2 and all(r["source_conflict"] for r in result)
    assert all(r["listing_aliases"] == [r["key"]] for r in result)
    decision = classify(result[0], {"max_price_manwon": 60000})
    assert decision["eligibility"] == "verify"
    assert decision["constraints"][0]["status"] == "unknown"
    assert "서로 달라" in decision["recommendation_reason"]


def test_equal_name_price_floor_or_different_source_ids_do_not_prove_identity():
    a = row()
    b = row("일반매물", source="hanbang", ref={"hanbang_id": "123", "전용면적": 59, "층": 8})
    c = row("찐매물", ref={"전용면적": 59, "층": 8})
    d = row("찐매물", key="찐매물:456", ref={"naver_id": "456", "전용면적": 59, "층": 8})
    assert len(collapse([a, b, c, d])) == 4


def test_old_report_keys_resolve_independently_and_private_guard_stays(monkeypatch):
    rows = [row(), row("찐매물")]
    monkeypatch.setattr(api, "_build_listings", lambda kinds, **_: [r for r in rows if r["유형"] in kinds])
    assert "급매:123" in resolve("급매:123", private_allowed=True)["listing_aliases"]
    assert "찐매물:123" in resolve("찐매물:123", private_allowed=True)["listing_aliases"]
    with pytest.raises(PermissionError):
        resolve("찐매물:123", private_allowed=False)


def test_discovery_deduplicates_before_counts_and_pagination(monkeypatch):
    from realty_signal.routes import reports_v2
    monkeypatch.setattr(reports_v2.deps, "personal_listings_allowed", lambda _: True)
    monkeypatch.setattr(api, "hanbang", lambda: {"state": "empty", "listings": []})
    for name in ("quicksale", "certified"):
        monkeypatch.setattr(api, name, lambda: {"state": "ready", "listings": [{}]})
    rows = [row(), row("찐매물", fetched_at=200)]
    monkeypatch.setattr(api, "_build_listings", lambda kinds, **_: [r for r in rows if r["유형"] in kinds])
    response = reports_v2.discovery(None, {"max_price_manwon": 60000, "limit": 1})
    result = json.loads(response.body)
    assert result["counts"]["matched"] == 1
    assert result["groups"]["matched"][0]["listing"]["key"] == "찐매물:123"
    assert len(result["groups"]["matched"][0]["listing"]["listing_aliases"]) == 2


def test_supplier_category_change_preserves_report_and_watch_lookup(monkeypatch):
    current = row("찐매물", price_kind="asking", 총액=49000)
    monkeypatch.setattr(api, "_build_listings", lambda kinds, **_: [current] if "찐매물" in kinds else [])
    assert resolve("급매:123", private_allowed=True)["key"] == "찐매물:123"
    saved = [{"key": "급매:123", "kind": "급매", "saved_price": 50000}]
    view = listing_watch.build(saved, [current])[0]
    assert view["key"] == "급매:123" and view["current"]["key"] == "찐매물:123"
    assert view["price_change"] == -1000 and view["alternatives"] == []


def test_price_alert_keeps_original_saved_key_after_supplier_category_changes():
    from realty_signal import db
    from realty_signal.services import watch_alerts_v2 as alerts
    original = row(price_kind="asking")
    db.listing_watch_add(7, original)
    saved = db.listing_watch_list(7)
    assert alerts.materialize(7, saved, [original], private_allowed=True) == 0
    current = row("찐매물", price_kind="asking", 총액=49000)
    assert alerts.materialize(7, saved, [current], private_allowed=True) == 1
    assert alerts.materialize(7, saved, [current], private_allowed=True) == 0
    assert db.listing_watch_list(7)[0]["key"] == "급매:123"
    assert alerts.list_events(7, private_allowed=True)["unread"] == 1


def test_equal_offers_keep_separate_ad_labels_and_comparison_tokens():
    import time
    from realty_signal.services.property_analysis import district_asks, complex_asks

    def ad(number, published):
        return row("일반매물", key=f"일반매물:{number}", source="hanbang",
                   지역식별상태="matched", price_kind="asking", fetched_at=time.time(),
                   ref={"hanbang_id": number, "hanbang_complex_id": "abc",
                        "전용면적": 59.4, "층": 4, "등록일": published})

    rows = [ad("private-older", "2026-11-13"), ad("private-newer", "2026-12-17")]
    cards = collapse(rows)
    assert cards == list(reversed(collapse(rows[::-1])))
    assert [r["ad_label"] for r in cards] == ["광고 2 · 26.11.13 등록", "광고 1 · 26.12.17 등록"]
    assert len({r["ad_token"] for r in cards}) == 2
    assert all("ad_token" not in r for r in rows)
    identity = {"name": "노원구", "code": "1135000000"}
    district = district_asks(cards, identity, 59, 86400)
    complex_items = complex_asks(cards, "11350", "비교단지", 86400)
    for items in (district, complex_items, [snapshot(r) for r in cards]):
        assert {(x["ad_token"], x["ad_label"]) for x in items} == {
            (r["ad_token"], r["ad_label"]) for r in cards}
    assert "private-" not in json.dumps([district, complex_items])
    assert not collapse([rows[0]])[0].get("ad_label")
    assert collapse([rows[0]])[0]["ad_token"] == cards[0]["ad_token"]


def test_same_ad_tokens_survive_price_or_category_changes_but_not_provider_changes():
    a, = collapse([row()])
    b, = collapse([row("찐매물", 총액=60000)])
    same, = collapse([row(), row("찐매물", fetched_at=200, 총액=60000)])
    c, = collapse([row("일반매물", source="hanbang", ref={"hanbang_id": "123"})])
    assert a["ad_token"] == b["ad_token"] == same["ad_token"] != c["ad_token"]
    assert same["source_record_count"] == snapshot(same)["source_record_count"] == 2
    assert a["source_record_count"] == 1 and len(a["listing_aliases"]) == 2
    assert collapse([same])[0]["source_record_count"] == 2


@pytest.mark.parametrize("bad", [None, 0, "0", False, -1, " ", "null", "N/A", "-", [], 2.5, "undefined"])
def test_invalid_ids_cannot_merge_or_open_someone_elses_listing(bad):
    ref = {"naver_id": bad, "층": 8, "전용면적": 59}
    assert not api._listing_key("급매", {}, ref, "단지", "노원구")
    separate = collapse([row(key="", ref=ref), row(key="", ref=ref)])
    assert len(separate) == 2
    assert all(not r.get("ad_token") and not r["listing_aliases"] for r in separate)


@pytest.mark.parametrize("change", [{"동": "다른동"}, {"지역": "다른구"}, {"총액": 51000},
                                     {"source_conflict": True}])
def test_ambiguous_repeated_ad_never_opens_the_first_result(change, monkeypatch):
    from realty_signal.services.listing_inventory import index_by_key
    rows = [row(동="상계동"), {**row(동="상계동"), **change}]
    cards = collapse(rows)
    assert len(cards) == 2
    assert all(r["source_conflict"] and not r["key"] and not r.get("ad_token") for r in cards)
    assert not index_by_key(cards)
    monkeypatch.setattr(api, "_build_listings", lambda *a, **kw: rows)
    with pytest.raises(LookupError):
        resolve("급매:123", private_allowed=True)


def test_conflicting_observations_dont_trigger_price_alerts():
    from realty_signal import db
    from realty_signal.services import watch_alerts_v2 as alerts

    original = row(price_kind="asking")
    db.listing_watch_add(7, original)
    saved = db.listing_watch_list(7)
    assert alerts.materialize(7, saved, [original], private_allowed=True) == 0
    lower = row(총액=45000, price_kind="asking")
    changed = row("찐매물", price_kind="asking")
    changed["ref"]["층"] = 10
    assert alerts.materialize(7, saved, [lower, changed], private_allowed=True) == 0
    assert alerts.materialize(7, saved, [lower], private_allowed=True) == 1
