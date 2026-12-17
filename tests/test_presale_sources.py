"""Sanitized public response subset, no credentials or user profiles."""
from datetime import date
import json
from pathlib import Path

from realty_signal import api
from realty_signal.ingest import applyhome
from realty_signal.services.presale_schedule import identify


def snapshot():
    return json.loads((Path(__file__).parent / "fixtures/applyhome_20261217.json").read_text())


def test_current_schedule_and_housing_split():
    rows = identify(applyhome.parse_notices(snapshot()["APT"]["notices"]))
    assert len(rows) == 8 and all(r["순위별기간"] for r in rows)
    assert sum(r["주택상세"] == "민영" for r in rows) == 5
    assert sum(r["주택상세"] == "국민" for r in rows) == 3
    assert sum(len(r["순위별기간"]) for r in rows) == 34
    assert sum(w["시작"] != w["종료"] for r in rows for w in r["순위별기간"].values()) == 11
    assert rows[0]["순위별기간"]["1순위 기타지역"] == {"시작":"2026-12-21","종료":"2027-01-04"}
    assert api._presale_status(rows[0],"2026-12-27")[0] != "접수중"
    assert not any(m["date"] == "2026-12-17" and "1순위" in m["label"] for m in rows[-1]["일정"])
    assert rows[2]["순위별접수"]["1순위 기타지역"] == "2026-12-23"
    assert rows[2]["순위별접수"]["1순위 해당지역"] == "2026-12-22"


def test_other_feeds_no_inferred_rank_and_revisions():
    data = snapshot()
    opt = applyhome.parse_notices(data["OPT"]["notices"], "OPT")[0]
    assert opt["청약접수시작"] == "2026-12-14" and opt["순위별접수"] == {}
    rem = applyhome.parse_notices(data["Remndr"]["notices"], "Remndr")
    assert {r["공급유형"] for r in rem} == {"무순위","불법행위 재공급"}
    first = data["APT"]["notices"][0]
    fixed = {**first, "PBLANC_NO":"123", "previous_notice":first["PBLANC_NO"]}
    assert len(applyhome.parse_notices([first,fixed,fixed])) == 1
    assert not applyhome.rank_windows({"GNRL_RNK1_ETC_AREA_RCPTDE":"2026-02-30"})
    assert not applyhome.rank_windows({"GNRL_RNK1_ETC_AREA_ENDDE":"2026-02-10",
                                       "GNRL_RNK1_ETC_AREA_RCPTDE":"2026-02-11"})


def test_only_same_round_revision_and_no_invented_window():
    first = snapshot()["APT"]["notices"][0]
    fixed = {**first, "HOUSE_NM":"[정정공고] "+first["HOUSE_NM"],
             "PBLANC_NO":"88", "RCRIT_PBLANC_DE":"2026-12-16"}
    other = {**first, "HOUSE_NM":first["HOUSE_NM"]+"(2차)", "PBLANC_NO":"89"}
    assert {r["공고번호"] for r in applyhome.parse_notices([fixed,first,other])} == {"88","89"}


def test_rank_2_day_never_materializes_a_rank_1_alert():
    from realty_signal import db
    from realty_signal.services import presale_alerts_v2, watch_alerts_v2
    row, = identify(applyhome.parse_notices([snapshot()["rank_day"]["notice"]]))
    key = row["key"]
    db.listing_watch_add(1, {"유형": "청약", "key": key, "단지명": row["단지명"], "지역": "경기"})
    saved = [{"name": row["단지명"], "key": key}]
    live = [{"유형": "청약", "key": key, "ref": row}]
    assert presale_alerts_v2.materialize(1, saved, live, today=date(2026, 12, 17)) == 1
    events = watch_alerts_v2.list_events(1, private_allowed=False)["items"]
    assert [e["payload"]["milestone"].split()[0] for e in events] == ["2순위"]


def test_partial_rank_and_legacy_bounds_are_not_filled_from_overall_dates():
    partial = {"GNRL_RNK2_ETC_GG_ENDDE": "20270105", "GNRL_RNK1_ETC_AREA_RCPTDE": "2026-12-12",
               "GNRL_RNK1_ETC_AREA_RCPTDE_PD": "2026-12-12 ~ 2026-12-19",
               "GNRL_RNK1_CRSPAREA_RCEPT_PD": "2026-12-11 ~ 2026-12-13"}
    assert applyhome.rank_windows(partial) == {
        "2순위 경기지역": {"시작": None, "종료": "2027-01-05"},
        "1순위 기타지역": {"시작": "2026-12-12", "종료": None},
        "1순위 해당지역": {"시작": "2026-12-11", "종료": "2026-12-13"},
    }


def test_other_sources_use_separate_endpoint_and_date_formats(monkeypatch):
    calls = []
    def pages(endpoint, params):
        calls.append((endpoint, params["cond[RCRIT_PBLANC_DE::GTE]"]))
        return []
    monkeypatch.setattr(applyhome, "_pages", pages)
    for source in ("Remndr", "OPT"):
        applyhome.fetch_pblanc("2026-09-01", source)
    assert calls == [("getRemndrLttotPblancDetail", "2026-09-01"), ("getOPTLttotPblancDetail", "20260901")]


def test_a_corrected_one_day_rank_is_compared_to_both_boundaries():
    from realty_signal.services.presale_alerts_v2 import _changes
    assert _changes({"1순위 · 기타지역": "2026-12-21"},
                    {"1순위 · 기타지역 시작": "2026-12-21", "1순위 · 기타지역 마감": "2026-12-23"}) == [
        {"label": "1순위 기타지역 마감", "before": "2026-12-21", "after": "2026-12-23"}]
