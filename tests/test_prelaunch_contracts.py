"""공개 전 재현한 날짜·면적·금리 경계 사례."""
import pytest

from realty_signal import api, personal_layer
from realty_signal.ingest import applyhome


@pytest.mark.parametrize("day,status,event", [
    (10, "접수예정", 11), (11, "접수중", 11), (12, "접수예정", 14),
    (14, "접수중", 14), (15, "접수중", 15), (16, "발표대기", 22),
    (22, "당첨발표", 22), (23, "계약예정", 28), (28, "계약중", 28),
    (29, "계약중", 30), (30, "계약중", 30), (31, "완료", None),
])
def test_independent_subscription_windows(day, status, event):
    row = {"특공접수시작": "2026-12-11", "특공접수마감": "2026-12-11",
           "청약접수시작": "2026-12-14", "청약접수마감": "2026-12-15",
           "당첨발표": "2026-12-22", "계약시작": "2026-12-28", "계약종료": "2026-12-30"}
    assert api._presale_status(row, f"2026-12-{day}") == (status, f"2026-12-{event}" if event else None)


def test_unknown_contract_start_does_not_imply_open():
    assert api._presale_status({"당첨발표": "2026-12-22", "계약종료": "2026-12-30"},
                               "2026-12-23") == ("공고", None)


def test_presale_cannot_compare_supply_and_exclusive(monkeypatch):
    monkeypatch.setattr(api.config, "load_env", lambda: None)
    monkeypatch.setattr(api, "_presale", lambda: [{"관리번호": "1", "지역평단가": 2755}])
    monkeypatch.setattr(applyhome, "_get", lambda *_: {"data": [
        {"SUPLY_AR": "112", "HOUSE_TY": "084A", "LTTOT_TOP_AMOUNT": "70,000"}]})
    res = api.presale_types("1")
    assert res["types"][0]["분양가"] == 70000
    assert res["types"][0].get("메리트") is None
    assert res.get("지역평단가") is None


@pytest.mark.parametrize("rate,expected", [(0.04, 0.04), (0.0401, 0.0401), (None, 0.048)])
def test_user_loan_rate_takes_priority(monkeypatch, rate, expected):
    monkeypatch.setattr(api, "_uid", lambda _: 1)
    monkeypatch.setattr(personal_layer, "macro_latest", lambda: {"대출금리": 4.8})
    result = api.loan_scenarios(None, capital=30000, income=5000, rate=rate)
    assert result["rate"] == pytest.approx(expected)
