import json
import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "benchmark_release", Path(__file__).resolve().parents[1] / "scripts" / "benchmark_release.py")
benchmark = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(benchmark)


def test_percentile_uses_nearest_rank_and_rejects_empty_samples():
    assert benchmark.percentile([1, 2, 3, 4], 50) == 2
    assert benchmark.percentile([1, 2, 3, 4], 95) == 4
    with pytest.raises(ValueError):
        benchmark.percentile([], 95)


def test_benchmark_reports_only_aggregate_source_counts_and_never_credentials_or_listing_key(monkeypatch):
    calls = []
    def request(url, cookie, payload):
        calls.append((url, cookie, payload))
        if payload is not None:
            result = {"private_access": True, "source_state": "ready",
                      "groups": {"matched": [{"key": "private:item"}, {"key": "private:item2"}]},
                      "sources": [{"kind": "일반매물", "state": "ready", "count": 2,
                                   "regions": ["노원구", "도봉구"]}]}
        elif "/api/listings/all" in url:
            result = {"meta": {"private_access": True, "sale_version": "v1"}, "listings": [{"key": "private:item"}]}
        else:
            result = {"type": "listing", "status": "ready", "subject": {"key": "급매:private-listing-id", "region": "노원구"}}
        return result, 25.0
    monkeypatch.setattr(benchmark, "_request_json", request)
    result = benchmark.run("https://example.test", "rsm_session=secret-cookie",
                           "급매:private-listing-id", {}, runs=30, warmups=1)
    serialized = json.dumps(result, ensure_ascii=False)
    assert not result["warm_api_targets_met"]
    assert {r["status"] for r in result["results"]} == {"insufficient_samples"}
    assert len(calls) == 96  # discovery, listings, report: initial + warmup + 30 samples each
    assert [entry["label"] for entry in result["results"]] == ["discovery", "listings", "listing_report"]
    assert result["results"][0]["p50_ms"] == 25
    assert result["results"][0]["initial_source_summary"] == {
        "private_access": True, "candidate_count": 2,
        "sources": [{"kind": "일반매물", "state": "ready", "count": 2, "region_count": 2}]}
    assert "secret-cookie" not in serialized
    assert "private-listing-id" not in serialized
    assert "노원구" not in serialized


@pytest.mark.parametrize("base_url,reason", [
    ("http://example.test", "https_required"),
    ("https://user:password@example.test", "base_url_must_not_contain_credentials_or_query"),
])
def test_external_benchmark_refuses_insecure_or_credential_bearing_base_url(base_url, reason):
    with pytest.raises(benchmark.BenchmarkError, match=reason):
        benchmark.run(base_url, "cookie", "급매:id", {})


def test_authenticated_requests_are_never_redirected_to_another_host():
    assert benchmark._NoRedirect().redirect_request(
        None, None, 302, "Found", {"Location": "https://other.example/"},
        "https://other.example/") is None


def test_benchmark_requires_personal_listing_access_before_running_samples(monkeypatch):
    calls = []
    monkeypatch.setattr(benchmark, "_request_json",
                        lambda *args: calls.append(args) or ({"private_access": False}, 10.0))
    with pytest.raises(benchmark.BenchmarkError, match="personal_listing_access_not_confirmed"):
        benchmark.run("https://example.test", "cookie", "급매:id", {}, runs=30, warmups=0)
    assert len(calls) == 1


def test_mid_sample_access_loss_empty_or_changed_inventory_never_passes(monkeypatch):
    normal = {"listings": [{"key": "private:id"}], "meta": {"private_access": True, "sale_version": "v1"}}
    for bad, code in [
        ({"meta": {"private_access": False}}, "personal_listing_access_not_confirmed"),
        ({**normal, "listings": []}, "empty_or_unversioned_inventory"),
        ({**normal, "meta": {"private_access": True, "sale_version": "v2"}}, "listings_changed"),
        ({**normal, "listings": [{"key": "private:other"}]}, "listings_changed"),
    ]:
        stream = iter([normal, normal, bad])
        monkeypatch.setattr(benchmark, "_request_json", lambda *args: (next(stream), 10))
        with pytest.raises(benchmark.BenchmarkError, match=code):
            benchmark._sample("listings", "url", "cookie", None, 1, 100)


def test_report_identity_and_unrounded_threshold(monkeypatch):
    report = {"type": "listing", "status": "ready", "subject": {"key": "private:item"}}
    def sample(ms, status="ready", key="private:item"):
        monkeypatch.setattr(benchmark, "_request_json", lambda *args: ({**report, "status": status}, ms))
        return benchmark._sample("listing_report", "url", "cookie", None, 0, 100, listing_key=key)
    assert sample(800)["status"] == "ok"
    assert sample(800.01)["status"] == "p95_exceeded"
    assert sample(10, "stale")["status"] == "degraded_data"
    assert sample(10, "partial")["status"] == "degraded_data"
    with pytest.raises(benchmark.BenchmarkError, match="report_subject"):
        sample(10, key="private:other")


def test_empty_and_partial_discovery_are_not_release_evidence(monkeypatch):
    response = {"private_access": True, "source_state": "partial", "groups": {"matched": []}}
    monkeypatch.setattr(benchmark, "_request_json", lambda *args: (response, 10))
    with pytest.raises(benchmark.BenchmarkError, match="empty_or_unavailable"):
        benchmark._sample("discovery", "url", "cookie", {}, 0, 100)
    response["groups"]["matched"].append({"listing": {"key": "private:item"}})
    with pytest.raises(benchmark.BenchmarkError, match="discovery_source_counts_missing"):
        benchmark._sample("discovery", "url", "cookie", {}, 0, 100)
    response["sources"] = [{"kind": "급매", "state": "partial", "count": 1}]
    output = benchmark._sample("discovery", "url", "cookie", {}, 0, 100)
    assert output["status"] == "degraded_data" and "private:item" not in json.dumps(output)


def test_default_separates_first_load_and_100_warm_samples(monkeypatch):
    calls = []
    def respond(url, cookie, payload):
        calls.append(1)
        if payload is not None:
            return {"private_access": True, "source_state": "ready",
                    "groups": {"verify": [{"listing": {"key": "급매:private"}}]},
                    "sources": [{"kind": "급매", "state": "ready", "count": 1}]}, 500
        if "/api/listings/all" in url:
            return {"meta": {"private_access": True, "sale_version": "v"},
                    "listings": [{"key": "급매:private"}]}, 700
        return {"subject": {"key": "급매:private"}, "type": "listing", "status": "ready"}, 800
    monkeypatch.setattr(benchmark, "_request_json", respond)
    report = benchmark.run("https://example.test", "cookie", "급매:private", {})
    assert report["warm_api_targets_met"] and len(calls) == 3 * (1 + 3 + 100)
    assert [sample["steady_runs"] for sample in report["results"]] == [100, 100, 100]
    assert "급매:private" not in json.dumps(report, ensure_ascii=False)
