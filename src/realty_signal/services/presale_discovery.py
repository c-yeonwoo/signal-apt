"""Read-through public data cache. Never cache a user's matches or send notifications."""

from concurrent.futures import ThreadPoolExecutor, wait
from threading import Lock

from realty_signal import config, db
from realty_signal.ingest import applyhome
from realty_signal.services.presale_schedule import identify
from realty_signal.services.presale_strategy import evaluate, relevant
from realty_signal.time_kst import now_kst, today_kst

# One process-wide limit for all accounts. A slow provider may keep filling the
# public cache after the page returns, but duplicate requests share the same job.
_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="presale")
_pending = {}
_guard = Lock()
_WAIT_SECONDS = 8


def _load(key, fetch, args):
    try:
        # A prior worker can finish between the caller's cache read and job
        # registration. Recheck outside the lock before starting another fetch.
        cached = db.kv_get(key, max_age=3600)
        if cached:
            return cached
        if db.kv_get("failure:" + key, max_age=300):
            return None
        data = fetch(*args)
        if not data:
            raise ValueError("unconfirmed data")
        db.kv_set(key, data)
        return data
    except Exception:
        # Never log provider errors with a service key in the URL.
        db.kv_set("failure:" + key, True)
        return None
    finally:
        with _guard:
            _pending.pop(key, None)


def _batch(requests, *, pending_result=None):
    values, jobs = {}, {}
    for identity, (key, fetch, args) in requests.items():
        cached = db.kv_get(key, max_age=3600)
        if cached:
            values[identity] = cached
            continue
        if db.kv_get("failure:" + key, max_age=300):
            continue
        with _guard:
            if key not in _pending:
                if len(_pending) >= 32 or len(jobs) >= 30:
                    continue
                _pending[key] = _workers.submit(_load, key, fetch, args)
            jobs[identity] = _pending[key]
    if jobs:
        done, _ = wait(jobs.values(), timeout=_WAIT_SECONDS)
        for identity, job in jobs.items():
            if job not in done and pending_result is not None:
                values[identity] = pending_result
            elif job in done and not job.exception() and job.result():
                values[identity] = job.result()
    return values


def _feed(since, source):
    return identify(applyhome.fetch_pblanc(since, source))


def discover(plan):
    from realty_signal import api

    config.load_env()
    today = today_kst().isoformat()
    sources = ("APT", "Remndr", "OPT") if plan.other_sources else ("APT",)
    key = config.public_data_key()
    feeds = {}
    if key:
        applyhome.set_key(key)
        since = api._presale_since()
        try:
            notices = api._presale()
            status = db.kv_get("presale_fetch_status") or {}
            if status.get("ok") is True and not any(row.get("stale") for row in notices):
                feeds["APT"] = notices
        except Exception:
            # Other public lists can still be checked when APT is unavailable.
            pass
        feeds.update(
            _batch(
                {
                    source: (f"presale_feed:{source}:{since}", _feed, (since, source))
                    for source in sources
                    if source != "APT"
                }
            )
        )

    rows = []
    for notices in feeds.values():
        for row in notices:
            if not relevant(row, plan, today):
                continue
            last = max(
                [row.get(k) or "" for k in ("청약접수마감", "특공접수마감")]
                + [w["종료"] or "" for w in row["순위별기간"].values()]
            )
            if last and last < today:
                continue
            rows.append(row)
    rows.sort(key=lambda r: r.get("모집공고일") or "", reverse=True)
    from realty_signal.services.presale_documents import enrich, model_key

    requests = {}
    for row in rows:
        code, h, n = row["원천유형"], row["관리번호"], row["공고번호"]
        requests[code, h, n] = (model_key(row), applyhome.fetch_types, (h, n, code))

    models = _batch(requests)
    for row in rows:
        identity = (row["원천유형"], row["관리번호"], row["공고번호"])
        if models.get(identity):
            models[identity] = enrich(row, models[identity])
    result = evaluate(rows, models, plan, today_kst().isoformat(), with_evidence=True, instant=now_kst())
    return {
        **result,
        "unavailable": [s for s in sources if s not in feeds],
        "over_budget": [r for r in result["matches"] if r["구분"] == "예산 초과"],
        "matches": [r for r in result["matches"] if r["구분"] in ("검토 후보", "확인 필요")],
    }
