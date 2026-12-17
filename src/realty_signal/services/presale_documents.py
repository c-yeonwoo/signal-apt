"""Public ApplyHome attachments. No user URL, cookies, account or private plan."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from threading import Lock
from urllib.request import HTTPRedirectHandler, Request, build_opener

from realty_signal import config, db
from realty_signal.ingest import applyhome
from realty_signal.services import presale_lh
from realty_signal.services import presale_tables as tables
from realty_signal.services.presale_evidence import notice_analysis
from realty_signal.services.presale_schedule import valid_day
from realty_signal.time_kst import now_kst, today_kst

_TTL = 3600
_FIELDS = ("모델번호", "주택형", "일반공급", "특별공급", "분양가", "생애최초")
_SOURCES = ("APT", "Remndr", "OPT")
_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="public-pdf")
_LOCK = Lock()
_PENDING = {}
# Human-reviewed eligibility and line labels belong only to these exact bytes.
_REVIEWED = {
    "2026000610": "7ebed3461b60100fbc1eb97f36275ef14418c8a758fdd15855e946c23d666ceb",
    "2026000635": "f9b635811a2e4aa6dca6a318400d6b4ec63b3f5f1555b09a3419aca30a0960f9",
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _read(url, limit):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"})
    with build_opener(_NoRedirect()).open(request, timeout=10) as response:
        tables.require(response.status == 200 and response.geturl() == url, "response")
        body = response.read(limit + 1)
        tables.require(0 < len(body) <= limit, "size")
        return body


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = set()
        self.href = None
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a":
            if self.href and "모집공고문" in tables.compact("".join(self.label)):
                self.files.add(self.href)
            self.href = None


def _attachment(row):
    source, house, notice = _identity(row)
    endpoint = (
        "selectAPTLttotPblancDetail"
        if source == "APT"
        else "selectAPTRemndrLttotPblancDetailView"
    )
    query = f"houseManageNo={house}&pblancNo={notice}"
    # Rebuild both URLs. Never follow a third-party landing page, arbitrary
    # redirect, or a file belonging to another announcement.
    url = f"https://www.applyhome.co.kr/ai/aia/{endpoint}.do?{query}"
    parser = _Links()
    html = _read(url, 1024 * 1024).decode("utf-8")
    parser.feed(html)
    parser.close()
    if (
        not parser.files
        and source == "APT"
        and 'href="https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancList.do?'
        in html
    ):
        return presale_lh.attachment(row, _read)
    tables.require(len(parser.files) == 1, "attachment")
    link = parser.files.pop()
    base = "https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?" + query
    tables.require(
        re.fullmatch(
            re.escape(base) + r"&atchmnflSeqNo=[0-9]{1,20}&atchmnflSn=[0-9]{1,10}", link
        ),
        "attachment",
    )
    data = _read(link, 16 * 1024 * 1024)
    tables.require(data.startswith(b"%PDF-"), "pdf")
    return link, data, {}


# Apply limits in a separate process, never via preexec_fn in a threaded server.
_LIMITS = """
import os, resource, sys
for key,value in [(resource.RLIMIT_CPU,8),(resource.RLIMIT_FSIZE,5*1024**2),(resource.RLIMIT_CORE,0)]:
    resource.setrlimit(key,(value,value))
if sys.platform.startswith('linux'):
    resource.setrlimit(resource.RLIMIT_AS,(384*1024**2,)*2)
os.execv(sys.argv[1],sys.argv[1:])
"""


def _extract(pdf):
    binary = shutil.which("pdftotext")
    tables.require(binary, "converter")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                _LIMITS,
                binary,
                "-layout",
                "-l",
                "25",
                "-enc",
                "UTF-8",
                "-",
                "notice.txt",
            ],
            input=pdf,
            check=True,
            cwd=tmp,
            timeout=12,
            env={"HOME": tmp, "LANG": "C.UTF-8"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return (Path(tmp) / "notice.txt").read_text(encoding="utf-8")


def _identity(row):
    parts = tuple(row.get(k) for k in ("원천유형", "관리번호", "공고번호"))
    tables.require(
        parts[0] in _SOURCES
        and all(re.fullmatch("[0-9]{1,20}", p or "") for p in parts[1:]),
        "identity",
    )
    return parts


def _key(row):
    return "presale_pdf:v1:" + ":".join(_identity(row))


def _signature(row):
    keys = (
        "단지명",
        "주소",
        "정정대상",
        "모집공고일",
        "총세대",
        "공고취소",
        "계약시작",
        "계약종료",
        "순위별기간",
        "주택상세",
        "청약접수시작",
        "청약접수마감",
        "특공접수시작",
        "특공접수마감",
        "당첨발표",
        "마감경로",
        "url",
    )
    return sha256(
        json.dumps([row.get(k) for k in keys], sort_keys=True).encode()
    ).hexdigest()


def _models(models):
    return sorted(
        [[m.get(k) for k in _FIELDS] for m in models], key=lambda m: str(m[0])
    )


def model_key(row):
    return (
        "presale_models:"
        + ":".join(_identity(row))
        + ":"
        + (row.get("모집공고일") or "")
    )


def _edition(row, types):
    # Keep the list and the dialog on the same version even when a correction
    # changes only the schedule, allocation, or another type under the same ID.
    return sha256((_signature(row) + json.dumps(types)).encode()).hexdigest()


def _cached(row, models=None):
    doc, ts = db.kv_get_stamped(_key(row))
    if not doc or doc.get("signature") != _signature(row):
        return None
    if not 0 <= time.time() - ts < (300 if doc["status"] == "unavailable" else _TTL):
        return None
    if models is None:
        models = db.kv_get(model_key(row), max_age=_TTL)
    if models is not None and doc.get("types") and doc["types"] != _models(models):
        return None
    return doc


def _collect(row, previous):
    key = _key(row)
    signature = _signature(row)
    data = {"signature": signature, "status": "unavailable"}
    try:
        source, h, n = _identity(row)
        link, pdf, meta = _attachment(row)
        digest = sha256(pdf).hexdigest()
        data.update(url=link, sha=digest, meta=meta)
        models = applyhome.fetch_types(h, n, source)
        tables.require(models, "model")
        data["types"] = _models(models)
        db.kv_set(model_key(row), models)
        # Reuse CPU work only after revalidating the current attachment bytes,
        # the full model set AND the public schedule, even for same-ID edits.
        if (
            previous
            and previous.get("status") == "auto"
            and all(
                previous.get(k) == data[k]
                for k in ("signature", "sha", "types", "meta")
            )
        ):
            data["table"] = previous["table"]
        else:
            text = _extract(pdf)
            data["table"] = (
                presale_lh.parse(text, row, models, meta["revision"])
                if meta.get("lh")
                else tables.parse(text, row, models)
            )
        data["status"] = "auto"
    except tables.Unverified as err:
        data.update(
            status="unavailable"
            if str(err) in ("response", "converter", "pdf")
            else "unverified",
            reason=str(err),
        )
    except Exception:
        # An upstream error can contain the API key. Do not persist or log it.
        data["reason"] = "source"
    data["checked"] = now_kst().isoformat(timespec="seconds")
    db.kv_set(key, data)
    return data


def _done(key, job):
    with _LOCK:
        if _PENDING.get(key) is job:
            _PENDING.pop(key, None)


def _ensure(row, wait=5):
    key = _key(row)
    with _LOCK:
        cached = _cached(row)
        if cached:
            return cached
        job = _PENDING.get(key)
        if not job:
            if len(_PENDING) >= 6:
                return {"status": "pending"}
            job = _WORKERS.submit(_collect, row, db.kv_get(key))
            _PENDING[key] = job
    # A completed future can call its callback inline.
    job.add_done_callback(lambda done: _done(key, done))
    try:
        result = job.result(timeout=wait)
    except TimeoutError:
        return {"status": "pending"}
    return result if result["signature"] == _signature(row) else {"status": "pending"}


def _analysis(row, model, doc):
    if not doc or doc["status"] != "auto":
        status = doc["status"] if doc else "pending"
        if doc and doc.get("reason") == "attachment":
            status = "no_attachment"
        elif doc and doc.get("reason") == "percentage":
            status = "percentage"
        return {"status": status, "contract": None, "url": (doc or {}).get("url")}
    table = doc["table"]
    options = table["models"].get(model["모델번호"])
    if not options:
        return {
            "status": "percentage" if options == [] else "conflict",
            "contract": None,
            "url": doc["url"],
        }
    if doc["sha"] == _REVIEWED.get(row["공고번호"]):
        reviewed = notice_analysis(row, model, today_kst().isoformat())
        if reviewed["status"] == "reviewed":
            return {
                **reviewed,
                "pdf": doc["url"],
                "pdf_page": table["page"],
                "verified_at": doc["checked"],
            }
    return {
        "status": "auto",
        "contract": table["contract"],
        "published": row["모집공고일"],
        "revision": table["revision"],
        "lh": doc["meta"].get("lh"),
        "page": table["page"],
        "excluded": table["excluded"][model["모델번호"]],
        "options": options,
        "url": doc["url"],
        "checked": doc["checked"],
        "fund": table["fund"],
    }


def enrich(row, models):
    """Cache-only path for public lists and strategy. Do not mutate shared models."""
    if row.get("stale") or row.get("공고취소"):
        return [
            {**m, "원문분석": {"status": "stale", "contract": None}} for m in models
        ]
    try:
        doc = _cached(row, models)
    except tables.Unverified:
        doc = None
    version = _edition(row, _models(models))
    return [
        {**m, "원문분석": {**_analysis(row, m, doc), "edition": version}}
        for m in models
    ]


def _snapshot(source):
    from realty_signal import api

    if source == "APT":
        if (db.kv_get("presale_fetch_status") or {}).get("ok") is not True:
            return []
        return (db.kv_get("presale_snapshot_v2", max_age=_TTL) or {}).get("items", [])
    return (
        db.kv_get(f"presale_feed:{source}:{api._presale_since()}", max_age=_TTL) or []
    )


def _find(source, house, notice):
    rows = [
        r
        for r in _snapshot(source)
        if r.get("관리번호") == house
        and r.get("공고번호") == notice
        and r.get("원천유형") == source
        and not r.get("stale")
        and not r.get("공고취소")
    ]
    return rows[0] if len(rows) == 1 else None


def lookup(source, house, notice, model):
    row = _find(source, house, notice)
    if not row:
        return {"status": "stale"}
    config.load_env()
    applyhome.set_key(config.public_data_key())
    doc = _ensure(row)
    current = _find(source, house, notice)
    if not current or _signature(row) != _signature(current):
        return {"status": "stale"}
    if doc["status"] != "auto":
        return _analysis(row, {}, doc)
    hit = next((m for m in doc["types"] if m[0] == model), None)
    if not hit:
        return {"status": "conflict"}
    m = dict(zip(_FIELDS, hit, strict=True))
    return {
        **_analysis(row, m, doc),
        "edition": _edition(row, doc["types"]),
        "model_type": hit[1],
        "high": hit[4],
        "name": row["단지명"],
    }


def refresh():
    """Run independently from alerts. Rotate bounded work oldest-first."""
    from realty_signal import api
    from realty_signal.services.presale_discovery import _batch, _feed

    config.load_env()
    key = config.public_data_key()
    if not key:
        return {"ok": False}
    applyhome.set_key(key)
    since = api._presale_since()
    try:
        api._presale()
    except Exception:
        pass
    _batch({s: (f"presale_feed:{s}:{since}", _feed, (since, s)) for s in _SOURCES[1:]})
    today = today_kst().isoformat()
    queue = []
    feeds = {s: _snapshot(s) for s in _SOURCES}
    for rows in feeds.values():
        for row in rows:
            if row.get("stale") or row.get("공고취소"):
                continue
            if (
                max(
                    valid_day(row.get(k)) or ""
                    for k in (
                        "계약종료",
                        "청약접수마감",
                        "특공접수마감",
                        "당첨발표",
                        "모집공고일",
                    )
                )
                < today
            ):
                continue
            try:
                old, stamp = db.kv_get_stamped(_key(row))
            except tables.Unverified:
                continue
            if not _cached(row):
                queue.append(
                    (
                        stamp if old and old.get("signature") == _signature(row) else 0,
                        row,
                    )
                )
    queue.sort(key=lambda pair: pair[1].get("모집공고일") or "", reverse=True)
    queue.sort(key=lambda pair: pair[0])
    counts = {}
    for _, row in queue[:48]:
        status = _ensure(row, wait=60)["status"]
        counts[status] = counts.get(status, 0) + 1
    db.kv_set(
        "presale_pdf:coverage",
        {"checked": now_kst().isoformat(), "queue": len(queue), "counts": counts},
    )
    ok = any(feeds.values()) and (
        not counts or counts.get("unavailable", 0) < sum(counts.values())
    )
    return {"ok": ok, "counts": counts}
