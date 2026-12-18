import json
import os
from types import SimpleNamespace

import pytest

from realty_signal import api, db
from realty_signal.ingest import transaction_source
from realty_signal.services import source_health


@pytest.mark.parametrize("second_page,error", [
    ("<totalCount>3</totalCount><pageNo>2</pageNo>", "inconsistent_pages"),
    ("<totalCount>2</totalCount><pageNo>1</pageNo>", "inconsistent_pages"),
    ("<totalCount>2</totalCount><pageNo>2</pageNo>", "repeated_page"),
])
def test_unstable_molit_page_does_not_publish_a_fake_complete_month(monkeypatch, second_page, error):
    batches = iter(["<totalCount>2</totalCount><pageNo>1</pageNo>", second_page])
    def fetch(*args, **kwargs):
        return SimpleNamespace(read=lambda: f"<response><resultCode>00</resultCode>{next(batches)}<item><aptNm>A</aptNm></item></response>".encode())
    monkeypatch.setattr(transaction_source.urllib.request, "urlopen", fetch)
    result = transaction_source.fetch_items("https://example.test", "11350", "key", "202611")
    assert result["status"] == "failed" and result["error"] == error and not result["items"]


def test_partial_scan_retries_with_backoff_and_normal_page_cap_resets_it(tmp_path, monkeypatch):
    path = tmp_path / "sale.json"
    path.write_text(json.dumps({"_scan_ver": 3}))
    monkeypatch.setattr(api, "HANBANG_FILE", path)
    now = 1_800_000_000
    monkeypatch.setattr(api.time, "time", lambda: now)
    for delay in [1, 2, 4, 6, 6]:
        os.utime(path, (now, now))
        api._record_radar_refresh(path, {"attempted_at":now, "ok":True, "interrupted_regions":["A"],
            "scope_version":api._HANBANG_SCOPE_VER})
        assert not api._hanbang_stale()
        assert api.hanbang()["state"] == "partial_empty"
        now += delay * 3600 - 1
        assert not api._hanbang_stale()
        now += 1
        assert api._hanbang_stale()
    api._record_radar_refresh(path, {"attempted_at":now, "ok":True, "limited_regions":["A"],
        "scope_version":api._HANBANG_SCOPE_VER})
    state = source_health.summary(api._radar_refresh_status(path), now)
    assert state["attempts_7d"] == 6 and state["incomplete_7d"] == 5
    assert state["retry_at"] is None and state["page_limited_region_count"] == 1
    assert not api._hanbang_stale()
    assert source_health.summary(api._radar_refresh_status(path), now+8*86400)["attempts_7d"] == 0


def test_regional_transaction_update_invalidates_open_sale_tab():
    before = api.sale_source_version()
    db.kv_set("complex:11350:한빛", {"through_month": "2026-12"})
    assert api.sale_source_version() != before
    assert api.sale_source_version() == api.sale_source_version()


@pytest.mark.parametrize("legacy", [4, 5, 6])
def test_recovery_only_for_partial_legacy_pages_after_cooldown(monkeypatch, tmp_path, legacy):
    path = tmp_path / "hanbang.json"
    monkeypatch.setattr(api, "HANBANG_FILE", path)
    stamp = 1_800_000_000
    monkeypatch.setattr(api.time, "time", lambda: stamp)
    status = {"ok":True, "attempted_at":stamp, "scope_version":legacy, "interrupted_regions":["A"]}
    api._record_radar_refresh(path, status)
    assert not api._hanbang_stale()
    stamp += 601
    assert api._hanbang_stale()
    api._record_radar_refresh(path, {**status, "failed_requests":1})
    assert not api._hanbang_stale()
    api._record_radar_refresh(path, {**status, "scope_version":api._HANBANG_SCOPE_VER})
    assert not api._hanbang_stale()


def test_comparison_revision_invalidates_open_sale_tab(monkeypatch):
    from realty_signal.services import quote_check
    before = api.sale_source_version()
    monkeypatch.setattr(quote_check, "VERSION", "next")
    assert before and api.sale_source_version() != before
