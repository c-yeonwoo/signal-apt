"""A guest read must remain independent of the signed-in catalog and paid sources."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import asyncio
import json
from datetime import datetime
import time
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from realty_signal import api, db
from realty_signal.ingest import transaction_source as source
from realty_signal.routes import public_trades as routes
from realty_signal.services import public_trades as trades
from realty_signal.time_kst import KST

BASE = routes.ROOT
MONTHS = ("202608", "202609", "202610")


def deal(month, seq="11680-1", amount=90000, area="84.99", *, code="11680",
         name="우리집", kind="중개거래", extra=""):
    return (f"<item><aptSeq>{seq}</aptSeq><sggCd>{code}</sggCd><aptNm>{name}</aptNm><umdNm>대치동</umdNm>"
            f"<excluUseAr>{area}</excluUseAr><dealAmount>{amount:,}</dealAmount><dealingGbn>{kind}</dealingGbn>"
            f"<dealYear>2026</dealYear><dealMonth>{month[-2:]}</dealMonth><dealDay>15</dealDay>"
            f"<jibun>DO-NOT-SHARE</jibun><floor>22</floor>{extra}</item>")


def seed(code, month, items, *, old=False, stamp=None, expires=None, bad_revision=False):
    key = trades._keys(code, month)[int(old)]
    now = time.time()
    data = dict(observed_month=month, items=items, schema_version=source.SCHEMA_VERSION, status="ok",
                fetched_at=stamp or now - 3600, valid_until=expires or now + 3600, api_total=len(items), cancelled=0)
    if not old:
        with closing(db.conn()) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS source_revisions(identity TEXT, hash TEXT, fetched_at REAL, "
                      "payload TEXT, PRIMARY KEY(identity,hash))")
            revision = "wrong" if bad_revision else source._content_hash(items)
            c.execute("INSERT INTO source_revisions VALUES(?,?,?,?)", (key.split(":")[-1], revision, now,
                      json.dumps(source._pack(data))))
            data = {k: v for k, v in data.items() if k != "items"}
            data["revision"] = revision
    db.kv_set(key, data)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    now = datetime(2026, 12, 19, 12, tzinfo=KST)
    monkeypatch.setattr(time, "time", lambda: now.timestamp())
    monkeypatch.setattr(trades, "today_kst", lambda: now.date())
    monkeypatch.setattr(routes, "budget", routes.ReadBudget())
    monkeypatch.setattr(trades, "_CACHE", {})
    monkeypatch.setattr(trades, "_CATALOG", None)
    with closing(db.conn()):
        pass
    return TestClient(api.app)


def test_exact_guest_surface_ignores_cookies_and_never_reads_member_or_external_sources(client, monkeypatch):
    for m in MONTHS:
        seed("11680", m, [deal(m, amount=80000+i*1000) for i in range(10)] +
             [deal(m, "11680-2", 50000, "59.9999"), deal(m, "11680-3", 30000, "85"),
              deal(m, amount=100, kind="직거래"), deal(m, extra="<cdealType>O</cdealType>"),
              deal(m, extra="<cdealDay>20261020</cdealDay>")], old=m == MONTHS[1])
    assert client.get("/api/public/v1/other").status_code == 401
    assert client.get("/api/listings/all").status_code == 401
    assert client.post(BASE+"complexes").status_code == 401
    def forbidden(*a, **kw):
        pytest.fail("private service or network touched")
    for obj, method in [(api, "_uid"), (api.md, "kb"), (source, "fetch_items"), (db, "conn"),
                        (db, "profile_get"), (api.auth, "current_user")]:
        monkeypatch.setattr(obj, method, forbidden)
    client.cookies.set("rsm_session", "test-scope")
    catalog = client.get(BASE+"regions")
    assert [r["code"] for r in catalog.json()["regions"] if r["available"]] == ["11680"]
    assert catalog.json()["months"] == list(MONTHS)
    r = client.get(BASE+"complexes?code=11680&area=84")
    assert r.status_code == 200 and "DO-NOT-SHARE" not in r.text
    assert "floor" not in r.text and "session" not in r.text and "KB" not in r.text
    data = r.json()
    assert data["total"] == {"count": 30, "median": 84500, "low": 80000, "high": 89000}
    assert data["items"][0]["count"] == 30 and data["items"][0]["last_date"] == "2026-10-15"
    assert [m["count"] for m in data["monthly"]] == [10, 10, 10]
    assert trades.region_trend("11680", 84) == client.get(BASE+"trend?code=11680&area=84").json()
    other = trades.find_complexes("11680", 59)
    assert other["total"]["median"] is None and other["items"][0]["median"] == 50000
    assert client.get(BASE+"compare?area=84&first=11680:11680-1&second=11680:11680-2").status_code == 422


def test_matching_period_disambiguation_small_sample_and_page_boundary(client):
    for month in MONTHS:
        seed("11680", month, [deal(month, f"11680-{i}", 80000+i) for i in range(1, 12)]
             + [deal(month, "11680-22", name=month)] + ([deal(month, "11680-90")] if month == MONTHS[0] else []))
        seed("41465", month, [deal(month, "41465-11", amount=90000, code="41465")])
    first = trades.find_complexes("11680", 84, "우 리집")
    second = trades.find_complexes("11680", 84, page=2)
    items = first["items"] + second["items"]
    assert first["matches"] == len({r["id"] for r in items}) == 12
    assert first["has_more"] and not second["has_more"]
    assert len(first["items"]) == 10 and all("11680-22" not in r["id"] for r in items)
    row = items[-1]
    assert row["count"] == 1 and row["low"] is row["median"] is row["high"] is None
    args = dict(first="11680:11680-1", second="41465:41465-11", area=84)
    res = client.get(BASE+"compare", params=args)
    assert res.json() == trades.compare_complexes(**args) and res.json()["difference"] == 9999
    assert trades.compare_complexes(row["id"], args["second"], 84)["difference"] is None
    assert client.get(BASE+"compare", params={**args,"first":args["second"]}).status_code == 422


def test_cap_uses_published_median_before_paging_and_does_not_filter_region(client):
    for month in MONTHS:
        seed("11680", month, [deal(month, f"11680-{i}", 90000-i, name=f"후보{i}") for i in range(1, 16)]
             + [deal(month, "11680-30", 1000, name="거래부족")] * int(month != MONTHS[-1])
             + [deal(month, "11680-40", 30000, name="신고해제", extra="<cdealType>O</cdealType>")])
    def search(**params):
        return client.get(BASE+"complexes", params={"code": "11680", "area": 84, **params})
    result = search(max_price=89996, order="price").json()
    assert result["matches"] == 12 and result["has_more"]
    assert result["items"][0]["name"] == "후보15" and result["items"][0]["median"] == 89985
    assert result["total"] == search().json()["total"]
    assert [r["median"] for r in search(max_price=89996, order="price", page=2).json()["items"]] == [89995, 89996]
    assert search(max_price=89996, query="후 보4").json()["matches"] == 1
    assert search(max_price=999999, query="거래부족").json()["matches"] == 0
    assert search(max_price=89984).json()["items"] == []
    for invalid in ["", "0", "-1", "1.2", "８", "1000000000", "nan"]:
        assert search(max_price=invalid).status_code == 422
    assert search(order="unknown").status_code == 422
    assert client.get(BASE+"complexes?area=84&code=11680&max_price=1&max_price=2").status_code == 422
    with pytest.raises(trades.InvalidQuery):
        trades.find_complexes("11680", 84, max_price=True)


def test_complex_monthly_thin_and_missing_samples_and_sort_do_not_mutate_cache(client):
    for index, month in enumerate(MONTHS):
        seed("11680", month, [deal(month, "11680-2", 150000)] * (6 if not index else 0)
             + [deal(month, amount=price) for price in [[70000], [], [80000, 90000, 100000]][index]]
             + [deal(month, amount=1, kind="직거래"), deal(month, extra="<cdealType>O</cdealType>")])
    latest = trades.find_complexes("11680", 84, order="recent")["items"][0]
    assert latest["id"] == "11680:11680-1" and latest["median"] == 85000
    assert latest["monthly"] == [
        {"month": "202608", "count": 1, "median": None},
        {"month": "202609", "count": 0, "median": None},
        {"month": "202610", "count": 3, "median": 90000},
    ]
    by_volume = trades.find_complexes("11680", 84)["items"]
    assert by_volume[0]["count"] == 6
    compare = trades.compare_complexes(latest["id"], by_volume[0]["id"], 84)
    assert compare["items"][0]["monthly"] == latest["monthly"]


@pytest.mark.parametrize("problem", ["missing","mismatch","wrong_month","corrupt","expired","future","early"])
def test_bad_month_is_not_zero_or_partial(client, problem):
    for month in MONTHS:
        options = {}
        if month == MONTHS[2]:
            if problem == "missing":
                continue
            if problem == "corrupt":
                options["bad_revision"] = True
            if problem in ("expired","early","future"):
                options["stamp"] = time.time() + {"expired":-32*86400,"early":-17*86400,"future":10}[problem]
            if problem == "mismatch":
                seed("11680", month, [deal(month, code="41465")])
                continue
            if problem == "wrong_month":
                seed("11680", month, [deal(MONTHS[1])])
                continue
        seed("11680", month, [deal(month)], **options)
    r = client.get(BASE+"complexes?code=11680&area=84")
    assert r.status_code == 503 and r.json() == {"detail":"incomplete_period"}


def test_empty_valid_history_and_refresh_boundary(client, monkeypatch):
    start = time.time()
    for month in MONTHS:
        seed("11680", month, [], expires=start + 5)
    first = trades.region_trend("11680", 84)
    assert first["total"]["count"] == 0 and not first["dated"]
    monkeypatch.setattr(time, "time", lambda: start + 6)
    assert trades.region_trend("11680", 84)["dated"] is True
    monkeypatch.setattr(time, "time", lambda: start + 8*86400)
    with pytest.raises(trades.Unavailable):
        trades.region_trend("11680", 84)


def test_query_limits_and_parallel_cache(client, monkeypatch):
    for query in ("area=59&code=00000", "code=11680&area=60", "area=84&area=59&code=11680",
                  "code=11680&area=59&uid=42", "code=11680&area=59&page=0", "code=11680&area=59&query="+"가"*41):
        assert client.get(BASE+"complexes?"+query).status_code == 422
    for month in MONTHS:
        seed("11680", month, [deal(month)])
    calls = []
    read = trades._read
    def count(*args):
        calls.append(1)
        return read(*args)
    monkeypatch.setattr(trades,"_read", count)
    with ThreadPoolExecutor(max_workers=10) as pool:
        assert all(x["total"]["count"] == 3 for x in pool.map(lambda _: trades.region_trend("11680", 84), range(30)))
    assert len(calls) == 3
    monkeypatch.setattr(routes, "_slots", threading.BoundedSemaphore(0))
    assert client.get(BASE+"regions").status_code == 503
    from types import SimpleNamespace
    monkeypatch.setattr(routes, "time", SimpleNamespace(monotonic=lambda: 120))
    routes.budget.window = 2
    routes.budget.peers["testclient"] = 120
    r = client.get(BASE+"regions",headers={"X-Forwarded-For":"1.2.3.4"})
    assert r.status_code == 429 and "retry-after" in r.headers


def _refresh_fixture(monkeypatch, codes, response):
    from types import SimpleNamespace
    from urllib.parse import parse_qs, urlsplit
    from realty_signal.services import public_trade_refresh as job
    regions = {c: trades.regions()[c] for c in codes}
    monkeypatch.setattr(trades, "regions", lambda: regions)
    monkeypatch.setenv("PUBLIC_DATA_KEY", "synthetic")
    calls = []

    def fetch(request, **kwargs):
        q = parse_qs(urlsplit(request.full_url).query)
        code, m = q["LAWD_CD"][0], q["DEAL_YMD"][0]
        calls.append((code, m))
        items = response(code, m)
        xml = (f"<response><resultCode>000</resultCode><totalCount>{len(items)}</totalCount>"
               + "".join(items) + "</response>").encode()
        return SimpleNamespace(read=lambda: xml)

    monkeypatch.setattr(source.urllib.request, "urlopen", fetch)
    return job, calls


@pytest.mark.parametrize("users", [10, 30, 50])
def test_guest_reads_during_collection(client, monkeypatch, users):
    """Local ASGI only. Real refresh, SQLite commits and invalidation, synthetic MOLIT."""
    from math import ceil

    codes = ["11680", "11740", "41465"]
    entered = threading.Event()
    release = threading.Event()

    def sample(code, month, new=False):
        return [deal(month, f"{code}-{i % 50 + 1}", 80000 + (100 if new else 0),
                     code=code, name=f"단지{i % 50 + 1}") for i in range(250)]

    def respond(code, month):
        entered.set()
        assert release.wait(10)
        return sample(code, month, True)

    job, calls = _refresh_fixture(monkeypatch, codes, respond)
    for code in codes:
        for month in MONTHS:
            seed(code, month, sample(code, month), expires=time.time()+600)
        assert trades.region_trend(code, 84)["total"]["count"] == 750
    assert all(r["available"] for r in trades.catalog()["regions"])
    timings = {}

    async def wave():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app),
                                     base_url="http://guest.test") as browser:
            async def read(i):
                code = codes[i % len(codes)]
                path = ["regions", "trend", "complexes", "compare"][i % 4]
                params = {"code": code, "area": 84}
                if path == "regions":
                    params = {}
                elif path == "complexes":
                    params.update(max_price=90000, order="price")
                elif path == "compare":
                    params = {"first": f"{code}:{code}-1", "second": f"{code}:{code}-2", "area": 84}
                start = time.perf_counter()
                response = await browser.get(BASE + path, params=params)
                timings.setdefault(path, []).append((time.perf_counter() - start) * 1000)
                assert response.status_code == 200
                data = response.json()
                assert data["months"] == list(MONTHS)
                if path == "regions":
                    assert len(data["regions"]) == 3
                elif path == "compare":
                    assert data["difference"] == 0
                else:
                    assert data["total"]["count"] == 750
                for row in data.get("items", []):
                    assert row["count"] == sum(m["count"] for m in row["monthly"]) == 15
                    assert row["median"] in (80000, 80100)

            batch = [asyncio.create_task(read(i)) for i in range(users)]
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(*batch)

    with ThreadPoolExecutor(max_workers=1) as pool:
        collecting = pool.submit(job.refresh)
        try:
            assert entered.wait(5)
            asyncio.run(wave())
            asyncio.run(wave())
        finally:
            release.set()
        assert collecting.result(timeout=10)["refreshed"] == len(calls) == 9
    for code in codes:
        assert trades.region_trend(code, 84)["total"]["median"] == 80100
    print(f"guest ASGI, {users} concurrent, two waves, p95 ms",
          {k: round(sorted(v)[ceil(len(v)*.95)-1], 1) for k, v in timings.items()})


def test_public_refresh_fills_non_kb_district_before_expiring_and_clears_negative_cache(client, monkeypatch):
    now = time.time()
    job, calls = _refresh_fixture(monkeypatch, ["11680", "28720"],
                                 lambda c, m: [] if c == "28720" else [deal(m, code=c)])
    for month in MONTHS:
        seed("11680", month, [], expires=now + (120 if month == MONTHS[-1] else 86400))
    assert not trades.catalog()["regions"][-1]["available"]
    with pytest.raises(trades.Unavailable):
        trades.region_trend("28720", 84)
    assert trades.region_trend("11680", 84)["total"]["count"] == 0
    state = job.refresh()
    assert calls == [("28720", m) for m in MONTHS] + [("11680", "202610")]
    assert state["ok"] and state["pending"] == 0 and state["refreshed"] == 4
    assert all(r["available"] for r in trades.catalog()["regions"])
    assert trades.region_trend("28720", 84)["total"]["count"] == 0
    assert trades.region_trend("11680", 84)["total"]["count"] == 1
    assert db.kv_get(trades._keys("11680", "202610")[0])["valid_until"] == now + 86400
    assert job.refresh()["due"] == 0 and len(calls) == 4
    assert "synthetic" not in str(db.kv_get(job.HEALTH))


@pytest.mark.parametrize("bad", [deal("202610", code="41465"), deal("202609"), deal("202610", amount=0)])
def test_invalid_renewal_preserves_expired_month_and_date(client, monkeypatch, bad):
    job, calls = _refresh_fixture(monkeypatch, ["11680"], lambda c, m: [bad])
    for m in MONTHS:
        seed("11680", m, [deal(m)], expires=time.time()+(-1 if m == MONTHS[-1] else 86400))
    before = db.kv_get_stamped(trades._keys("11680", MONTHS[-1])[0])
    assert not job.refresh()["ok"] and calls == [("11680", MONTHS[-1])]
    assert db.kv_get_stamped(trades._keys("11680", MONTHS[-1])[0]) == before
    data = trades.region_trend("11680", 84)
    assert data["dated"] and data["total"]["count"] == 3


def test_early_snapshot_quota_disk_and_weekly_recheck(client, monkeypatch):
    job, calls = _refresh_fixture(monkeypatch, ["28720"], lambda c, m: [])
    now = time.time()
    for month, days in zip(MONTHS, (8, 1, 17)):
        seed("28720", month, [], stamp=now-days*86400, expires=now+86400)
    assert [m for _,_,m in job._pending(MONTHS)] == ["202610", "202608"]
    with monkeypatch.context() as mp:
        mp.setattr(source, "room_for_prefetch", lambda: False)
        assert job.refresh()["pause"] == "storage" and not calls
    with monkeypatch.context() as mp:
        mp.setenv("MOLIT_DAILY_REQUEST_LIMIT", "2")
        state = job.refresh()
        assert state["pause"] == "daily_limit" and state["pending"] == 1
        assert calls == [("28720", "202610")]
    assert trades.region_trend("28720", 84)["dated"]
    assert job.refresh()["ok"] and calls[-1] == ("28720", "202608")
    assert not trades.region_trend("28720", 84)["dated"]


def test_shared_recent_months_still_use_short_cache(client, monkeypatch):
    from realty_signal.ingest import complex as cx
    _refresh_fixture(monkeypatch, ["11680"], lambda c,m: [])
    for base,month in [(cx._TRADE,"202611"),(cx._TRADE,"202612"),(cx._RENT,"202610")]:
        r = source.fetch_items(base, "11680", "synthetic", month)
        assert r["valid_until"] == r["fetched_at"] + 6*3600


def test_failed_districts_do_not_starve_other_missing_months(client, monkeypatch):
    job, calls = _refresh_fixture(monkeypatch, ["11680", "11740", "28720"], lambda c,m: [deal(m, code="41465")])
    assert job.refresh()["pause"] == "source_errors"
    assert len(calls) == 5
    assert job._pending(MONTHS)[0][1:] == ("11740","202610")
    assert job.refresh()["failed"] == 5 and ("28720", "202610") in calls
