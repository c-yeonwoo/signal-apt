import json
import xml.etree.ElementTree as ET

import pandas as pd
from fastapi.testclient import TestClient

from realty_signal import api
from realty_signal.ingest.kb_weekly import KBWeekly
from realty_signal.ingest.complex_grade import region_trade_prices
from realty_signal.services.issued_performance import evaluate


def sample():
    dates = pd.date_range("2026-01-05", periods=28, freq="W-MON")
    codes = {f"구{i}": f"11{i+100}00000" for i in range(4)}
    data = [(day, r, "sale_change", 0.1 if r=="구0" else -0.15)
            for r in codes for day in dates]
    kb = KBWeekly(pd.DataFrame(data, columns=["date","region","metric","value"]),codes,True)
    def issue(i, delay=3, status="ready"):
        day = dates[i]
        ts = (day.tz_localize("Asia/Seoul") + pd.Timedelta(days=delay)).value
        item = {"asof": str(day.date()), "region_id":"kb:"+codes["구0"], "region":"구0",
                "config_hash":"fixture", "version":"one", "guard_version":"two",
                "assessment_status":status, "raw_grade":"BUY","display_grade":"매수","risk_flags":[]}
        return (item["region_id"],"구0",item["asof"],ts,json.dumps(item))
    return kb,issue


def test_issued_excludes_revisions_backfills_incomplete_weeks_and_held_signals():
    kb, issue = sample()
    rows = [issue(i) for i in range(10)] + [issue(9),issue(11,12),issue(12,status="held"),issue(27)]
    result = evaluate(kb,rows)
    assert result["excluded"] == {"revision":1,"invalid":1,"non_directional":1}
    buy = result["groups"][1]
    assert buy["evaluated"] == 10 and buy["waiting"] == 1
    assert buy["hit_pct"] == 100 and buy["peer_pct"] == 0
    assert buy["mean_change_pct"] == 1.21
    kb.long = kb.long.drop(5)
    result = evaluate(kb, rows)
    assert result["groups"][1]["evaluated"] < 10
    assert result["groups"][1]["hit_pct"] is None
    assert result["excluded"]["incomplete"] > 0
    kb.identity_verified = False
    assert evaluate(kb, rows)["groups"][1]["evaluated"] == 0
    assert TestClient(api.app).get("/api/issued-performance").status_code == 401


def test_anchor_after_issuance_and_tied_prices_do_not_count_as_a_hit():
    kb, issue = sample()
    kb.long.loc[kb.long.region=="구0","value"] = 0
    kb.long.loc[kb.long.index==1,"value"] = 9
    result = evaluate(kb,[issue(i) for i in range(10)])
    assert result["groups"][1]["hit_pct"] == 0


def test_matching_cells_exclude_different_size_age_floor_and_direct_deal(monkeypatch):
    monkeypatch.setattr("realty_signal.time_kst.transaction_months",lambda n:["202612","202611","202610","202609"])
    def deal(amount, area=84.1, year=2011, floor=4, kind="중개거래"):
        return ET.fromstring(f"<item><dealYear>2026</dealYear><dealMonth>11</dealMonth>"
                             f"<buildYear>{year}</buildYear><floor>{floor}</floor><dealAmount>{amount}</dealAmount>"
                             f"<excluUseAr>{area}</excluUseAr><dealingGbn>{kind}</dealingGbn></item>")
    items = [deal(50000),deal(60000),deal(70000),deal(100,area=83.9),deal(100,floor=2),
             deal(100,year=1997),deal(100,kind="직거래"),deal(100,area=59)]
    assert region_trade_prices("11200","test",84,items=items)["peer_cells"] == {"0:201:1":[3,60000]}


def test_early_observation_is_separate_and_later_corrections_cannot_rescue_bad_first_issue(monkeypatch):
    from realty_signal.services import issued_performance
    kb, issue = sample()
    first = issue(0)
    rows = [(*first[:-1], "{"), first, issue(2, 12), issue(20), issue(24)]
    monkeypatch.setattr(issued_performance, "_issued", lambda: iter(rows))
    result = issued_performance.report(kb)
    assert result["invalid_detail"] == {"malformed": 1, "issue_date": 1}
    assert result["excluded"]["revision"] == 1
    assert result["groups"][1]["waiting"] == 2
    assert result["groups"][1]["first_due"] == "2026-08-24"
    assert result["early"]["groups"][1]["evaluated"] == 1
    assert result["early"]["groups"][1]["waiting"] == 1
    assert result["early"]["groups"][1]["hit_pct"] is None


def test_never_pool_hit_rates_across_different_signal_methods():
    kb, issue = sample()
    rows = [issue(i) for i in range(10)]
    rows[0] = (*rows[0][:-1], json.dumps({**json.loads(rows[0][-1]), "config_hash": "older"}))
    buy = evaluate(kb, rows)["groups"][1]
    assert buy["evaluated"] == 10 and buy["method_count"] == 2
    assert buy["hit_pct"] is buy["peer_pct"] is buy["mean_change_pct"] is None


def test_eligible_method_keeps_its_own_baseline_without_disclosing_settings():
    kb, issue = sample()
    rows = [issue(i) for i in range(11)]
    rows[-1] = (*rows[-1][:-1], json.dumps({**json.loads(rows[-1][-1]), "config_hash": "private-variant"}))
    result = evaluate(kb, rows, horizon=4)
    buy = result["groups"][1]
    assert buy["hit_pct"] is None and buy["evaluated"] == 11
    recent, earlier = buy["cohorts"]
    assert recent["evaluated"] == 1 and recent["peer_pct"] is recent["hit_pct"] is None
    assert earlier["weeks"] == 10 and earlier["hit_pct"] == 100 and earlier["peer_pct"] == 0
    assert earlier["from"] == "2026-01-12" and earlier["through"] == "2026-03-16"
    assert "private-variant" not in json.dumps(result)


def test_missing_method_cannot_be_treated_as_one_identified_method():
    kb, issue = sample()
    records = [issue(i) for i in range(10)]
    rows = [(*r[:-1], json.dumps({**json.loads(r[-1]), "guard_version": None})) for r in records]
    buy = evaluate(kb, rows)["groups"][1]
    assert buy["cohorts"][0]["identified"] is False and buy["hit_pct"] is None
