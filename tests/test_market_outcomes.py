from datetime import date, timedelta
import xml.etree.ElementTree as ET

from realty_signal import market_outcomes as audit


def test_read_strict_matching_keys_and_omit_invalid_transactions():
    node = ET.fromstring("""<item><dealYear>2026</dealYear><dealMonth>2</dealMonth><dealDay>1</dealDay>
    <sggCd>11110</sggCd><aptSeq>id</aptSeq><excluUseAr>59.91</excluUseAr><floor>4</floor>
    <dealAmount>60,000</dealAmount><buildYear>2015</buildYear><dealingGbn>중개거래</dealingGbn></item>""")
    assert audit.as_trade(node, "202602") == (("11110", "id", 59.9, 2015), (date(2026, 2, 1), 4, 60000))
    assert audit.as_trade(node, "202603") is None
    for tag, value in [("dealingGbn", "직거래"), ("floor", "0"), ("aptSeq", ""), ("cdealDay", "20260301")]:
        altered = ET.fromstring(ET.tostring(node))
        if altered.find(tag) is None:
            ET.SubElement(altered, tag)
        altered.find(tag).text = value
        assert audit.as_trade(altered, "202602") is None


def test_validation_blocks_same_day_future_and_distant_floors_and_reports_coverage():
    day = date(2026, 6, 25)
    history = [(day - timedelta(days=lag), 7, 100) for lag in (-1, 0, 44, 45, 189)]
    history.append((day - timedelta(days=50), 10, 200))
    assert audit.peers_for(history, day, 7) == [(day - timedelta(days=45), 100)]
    trades = {(str(i), "id", 84.9, 2000): [(date(2026, 2, 10), 7, 50)] * 4
              + [(date(2026, 4, 10), 7, 95)] * 3 + [(day, 7, 100)] for i in range(30)}
    trades[("0", "id", 59.9, 2000)] = [(day, 7, 100)]
    output = audit.evaluate(trades)
    bucket = output["holdout/all/84"]
    assert bucket["six"] == [50, 50] and bucket["recent"] == [5, 5]
    assert bucket["within5"] == [0, 100]
    assert output["holdout/all/all"]["coverage"] == 96.77
    assert "six" not in output["holdout/0/84"]
    assert output["holdout/all/59"]["n"] == 0
