#!/usr/bin/env python3
"""Read-only warm-cache benchmark for the authenticated Signal APT buyer paths.

Credentials and listing identity are read only from environment variables and
are never printed. The script does not clear caches or call refresh endpoints. The service may
schedule background refreshes on reads, so reject changing samples.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import platform
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


COOKIE_ENV = "SIGNAL_APT_SESSION_COOKIE"
LISTING_KEY_ENV = "SIGNAL_APT_BENCH_LISTING_KEY"
BASE_URL_ENV = "SIGNAL_APT_BASE_URL"
SPEC_FILE_ENV = "SIGNAL_APT_BENCH_SPEC_FILE"
RELEASE_RUNS = 100
DISCOVERY_P95_TARGET_MS = 500
REPORT_P95_TARGET_MS = 800
LISTINGS_P95_TARGET_MS = 800
MAX_RESPONSE_BYTES = 50 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    """Never forward an authenticated request or cookie through a redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPEN = build_opener(_NoRedirect).open


class BenchmarkError(RuntimeError):
    pass


def _base_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise BenchmarkError("base_url_invalid")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise BenchmarkError("https_required")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise BenchmarkError("base_url_must_not_contain_credentials_or_query")
    return value.rstrip("/")


def percentile(values: list[float], percentile_value: float) -> float:
    if not values or not 0 < percentile_value <= 100:
        raise ValueError("invalid_percentile_input")
    ordered = sorted(values)
    index = max(0, math.ceil(percentile_value / 100 * len(ordered)) - 1)
    return round(ordered[index], 1)


def _request_json(url: str, cookie: str, payload: dict | None) -> tuple[dict, float]:
    headers = {"Accept": "application/json", "Cookie": cookie}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    started = time.perf_counter()
    req = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with _OPEN(req, timeout=30) as response:
            status = response.status
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        raise BenchmarkError(f"http_status_{exc.code}") from None
    except (URLError, TimeoutError, OSError) as exc:
        # Do not include an exception string that could contain request details.
        raise BenchmarkError(f"transport_{type(exc).__name__}") from None
    elapsed_ms = (time.perf_counter() - started) * 1000
    if len(raw) > MAX_RESPONSE_BYTES:
        raise BenchmarkError("response_too_large")
    if status < 200 or status >= 300:
        raise BenchmarkError(f"http_status_{status}")
    try:
        result = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BenchmarkError("invalid_json_response") from None
    if not isinstance(result, dict):
        raise BenchmarkError("unexpected_response_shape")
    return result, elapsed_ms


def _identity(row):
    if not isinstance(row, dict):
        raise BenchmarkError("invalid_candidate")
    item = row.get("listing", row)
    if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not item["key"]:
        raise BenchmarkError("missing_candidate_key")
    return item["key"]


def _workload(label, response, listing_key=None):
    """Compare inputs in memory only. No keys or raw payloads in logs or reports."""
    meta = response.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    if label in {"discovery", "listings"}:
        if response.get("private_access", meta.get("private_access")) is not True:
            raise BenchmarkError("personal_listing_access_not_confirmed")
    if label == "discovery":
        groups = response.get("groups")
        if not isinstance(groups, dict) or not all(isinstance(rows, list) for rows in groups.values()):
            raise BenchmarkError("invalid_discovery")
        keys = [(group, _identity(row)) for group, rows in groups.items() for row in rows]
        if not keys or response.get("source_state") not in ("ready", "partial"):
            raise BenchmarkError("empty_or_unavailable_discovery")
        summary = _source_summary(response)
        if not summary["sources"] or not sum(row["count"] for row in summary["sources"]):
            raise BenchmarkError("discovery_source_counts_missing")
        return keys, response["source_state"], summary, response.get("next_cursor")
    if label == "listings":
        rows = response.get("listings")
        if not isinstance(rows, list) or not rows or not meta.get("sale_version"):
            raise BenchmarkError("empty_or_unversioned_inventory")
        return [_identity(row) for row in rows], meta["sale_version"], meta.get("general_refresh_failed")
    subject = response.get("subject")
    if (not isinstance(subject, dict) or subject.get("key") != listing_key
            or response.get("type") != "listing" or response.get("status") not in ("ready", "partial", "stale")):
        raise BenchmarkError("report_subject_or_status_invalid")
    return subject["key"], response["status"], response.get("asof"), subject.get("asking_manwon")


def _sample(label: str, url: str, cookie: str, payload: dict | None,
            warmups: int, runs: int, *, listing_key=None) -> dict:
    initial, initial_ms = _request_json(url, cookie, payload)
    baseline = _workload(label, initial, listing_key)
    times = []
    for index in range(warmups + runs):
        value, elapsed = _request_json(url, cookie, payload)
        if _workload(label, value, listing_key) != baseline:
            raise BenchmarkError(f"{label}_changed_during_measurement")
        if index >= warmups:
            times.append(elapsed)
    target = {"discovery": DISCOVERY_P95_TARGET_MS, "listings": LISTINGS_P95_TARGET_MS,
              "listing_report": REPORT_P95_TARGET_MS}[label]
    p95 = percentile(times, 95)
    degraded = ((label == "discovery" and (baseline[1] != "ready" or any(
                    row["state"] not in ("ready", "empty") for row in baseline[2]["sources"])))
                or (label == "listing_report" and baseline[1] != "ready")
                or (label == "listings" and bool(baseline[2])))
    status = ("insufficient_samples" if runs < RELEASE_RUNS else "degraded_data" if degraded
              else "p95_exceeded" if sorted(times)[math.ceil(.95 * runs) - 1] > target else "ok")
    return {"label": label, "initial_ms": round(initial_ms, 1),
            "steady_runs": runs, "warmups": warmups, "target_ms": target,
            "p50_ms": percentile(times, 50), "p95_ms": p95,
            "max_ms": round(max(times), 1), "status": status,
            "initial_source_summary": _source_summary(initial) if label == "discovery" else None}


def _source_summary(result: dict) -> dict:
    groups = result.get("groups")
    if not isinstance(groups, dict):
        groups = {}
    sources = []
    for source in result.get("sources") or []:
        if (not isinstance(source, dict) or source.get("kind") not in ("일반매물", "급매", "찐매물")
                or type(source.get("count")) is not int or source["count"] < 0):
            raise BenchmarkError("discovery_source_counts_invalid")
        state = source.get("state")
        known = ("ready", "empty", "partial", "stale", "unverified", "never_scanned", "failed")
        sources.append({"kind": source["kind"], "state": state if state in known else "other",
                        "count": source["count"],
                        "region_count": len(source.get("regions") or [])
                        if isinstance(source.get("regions"), list) else None})
    return {"private_access": result.get("private_access"),
            "candidate_count": sum(len(group) for group in groups.values() if isinstance(group, list)),
            "sources": sources}


def _load_spec(path: str | None) -> dict:
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as spec_file:
            value = json.load(spec_file)
    except (OSError, json.JSONDecodeError):
        raise BenchmarkError("discovery_spec_unreadable") from None
    if not isinstance(value, dict):
        raise BenchmarkError("discovery_spec_must_be_object")
    return value


def run(base_url: str, cookie: str, listing_key: str, spec: dict,
        runs: int = RELEASE_RUNS, warmups: int = 3) -> dict:
    if runs < 30 or warmups < 0:
        raise BenchmarkError("runs_must_be_at_least_30_and_warmups_nonnegative")
    if not cookie or "\n" in cookie or "\r" in cookie:
        raise BenchmarkError("session_cookie_missing_or_invalid")
    if not listing_key or ":" not in listing_key or any(ch in listing_key for ch in "\r\n"):
        raise BenchmarkError("listing_key_missing_or_invalid")
    base_url = _base_url(base_url)
    discovery = _sample("discovery", f"{base_url}/api/v2/discovery", cookie, spec,
                        warmups, runs)
    listings = _sample("listings", f"{base_url}/api/listings/all?{urlencode({'view': 'card', 'types': '일반매물,급매,찐매물'})}",
                       cookie, None, warmups, runs)
    report_url = f"{base_url}/api/v2/listings/report?{urlencode({'key': listing_key})}"
    report = _sample("listing_report", report_url, cookie, None, warmups, runs, listing_key=listing_key)
    results = [discovery, listings, report]
    return {"schema_version": 2, "warm_api_targets_met": all(r["status"] == "ok" for r in results),
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "host": urlsplit(base_url).netloc, "python": platform.python_version(),
            "method": "sequential_client_elapsed_ms; one initial request, then warmups and steady samples",
            "cache_policy": "first request is not proven cold; no explicit refresh or eviction",
            "results": results,
            "targets": {"discovery_p95_ms": DISCOVERY_P95_TARGET_MS,
                        "listings_p95_ms": LISTINGS_P95_TARGET_MS,
                        "listing_report_p95_ms": REPORT_P95_TARGET_MS}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=RELEASE_RUNS)
    parser.add_argument("--warmups", type=int, default=3)
    args = parser.parse_args(argv)
    try:
        result = run(os.environ.get(BASE_URL_ENV, "https://signal-apt.up.railway.app"),
                     os.environ.get(COOKIE_ENV, ""), os.environ.get(LISTING_KEY_ENV, ""),
                     _load_spec(os.environ.get(SPEC_FILE_ENV)), args.runs, args.warmups)
    except BenchmarkError as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["warm_api_targets_met"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
