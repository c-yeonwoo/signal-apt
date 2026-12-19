"""Private Railway SSH commands. Send public address identities, never user or price data."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import sys
import time

from realty_signal import db, jsonx
from realty_signal.ingest import redev_addresses as addresses, redev_parcels as pc
from realty_signal.ingest.transaction_source import room_for_prefetch

PREFIX = "redev:geometry:v1:"
HEALTH = "health:redev_geometry"
DAY = 86400
LIMIT = 8
MAX_BYTES = 4_000_000
SOURCES = {"parcel", "parcel_boundary", "footprint_lot", "footprint_register",
           "footprint_boundary", "footprint_attached"}


def task(row, parcel):
    """The identity includes the exact lot, building, district, road digest and year."""
    pnu, town = parcel
    key, road = row.get("_site"), row.get("_road")
    if (not key or type(row.get("연식")) is not int or not row["단지명"].strip()
            or len(row["단지명"]) > 160 or len(town) > 160):
        return None
    if road is not None and not addresses.identity(parcel, road):
        return None
    return key, row["단지명"], row["연식"], pnu, town, road


def token(job):
    return PREFIX + sha256(json.dumps(job, separators=(",", ":")).encode()).hexdigest()[:32]


def lookup(jobs, district_at, days=90):
    keys = {token(j): j for j in jobs}
    points = {}
    for key, value in db.kv_get_many(list(keys), max_age=days * DAY).items():
        if not isinstance(value, list) or len(value) != 3:
            continue
        lat, lng, method = value
        if (not isinstance(method, str) or method not in SOURCES
                or not all(type(n) in (float, int) for n in (lat, lng))
                or not (36 < lat < 39 and 124 < lng < 129)):
            continue
        job = keys[key]
        if method.endswith("_boundary") or district_at(lat, lng) == job[3][:5]:
            points[job] = ((lat, lng), method)
    return points


def pending(codes, district_at):
    """Derive work from live snapshots, including old misses during a VWorld outage."""
    sources, _ = pc.unlocated(codes)
    lots = pc.lookup({item for item, _, _ in sources})
    public = addresses.lookup({addr for _, addr, _ in sources if addr}, district_at)
    jobs = {job for item, addr, job in sources if job and addr not in public
            and (item not in lots or district_at(*lots[item]) != item[0][:5])}
    fresh = lookup(jobs, district_at, days=30)
    due = {token(job): job for job in jobs if job not in fresh}
    held = db.kv_get_many([k + ":hold" for k in due], max_age=7 * DAY)
    retry = db.kv_get_many([k + ":retry" for k in due], max_age=6 * 3600)
    ready = [k for k in due if k + ":hold" not in held and k + ":retry" not in retry]
    # Try new addresses first, then rotate past recurring failures in oldest-attempt order.
    failures = db.kv_get_many([k + ":retry" for k in ready], max_age=90 * DAY)
    return {k: due[k] for k in sorted(ready, key=lambda k: (failures.get(k + ":retry", 0), k))}


def export(codes, district_at):
    available = room_for_prefetch()
    work = pending(codes, district_at) if available else {}
    jobs = list(work.values())[:LIMIT]
    db.kv_set(HEALTH, {"status": ("waiting" if jobs else "idle") if available else "storage",
                      "due": len(work), "sent": len(jobs)})
    return jobs


def publish(batch, codes, district_at):
    """Only accept proofs for still-pending identities. Compute positions on this server."""
    from realty_signal.ingest.redev_evidence import verify
    if not isinstance(batch, dict) or not 0 < len(batch) <= LIMIT:
        raise ValueError("invalid batch")
    if not room_for_prefetch():
        return {"status": "storage"}
    work = pending(codes, district_at)
    result = Counter()
    writes = {}
    for key, proof in batch.items():
        job = work.get(key)
        if not job:
            result["obsolete"] += 1
            continue
        try:
            if proof is None:
                raise ValueError("upstream unavailable")
            match = verify(job, proof)
        except (TypeError, ValueError, AttributeError, IndexError, KeyError, OverflowError):
            writes[key + ":retry"] = int(time.time())
            result["retry"] += 1
            continue
        if match:
            point, method = match
            writes[key] = [*point, method]
            result["verified"] += 1
        else:
            # A complete response no longer confirms the old point. Retire it.
            writes[key] = None
            writes[key + ":hold"] = True
            result["held"] += 1
    state = {"status": "retry" if result["retry"] else "ok", **result}
    writes[HEALTH] = state
    writes[HEALTH + ":last_batch"] = state
    now = int(time.time())
    with closing(db.conn()) as conn, conn:
        conn.executemany("INSERT OR REPLACE INTO kv(k,v,ts) VALUES(?,?,?)",
                         [(k, json.dumps(v), now) for k, v in writes.items()])
    return state


def main():
    from realty_signal.ingest.redev_geometry import district
    from realty_signal.district_geometry import _sigungu_polys
    # No market data load or API request in the SSH process. Every PNU must also
    # match the current district code of the cached region and its site key.
    polygons = _sigungu_polys()
    counts = Counter(name for name, *_ in polygons)
    codes = {name: code for name, _, code, _, _ in polygons if counts[name] == 1}
    if not codes:
        raise ValueError("unverified districts")
    db.use_existing_cache()
    if sys.argv[1:] == ["pull"]:
        if not room_for_prefetch():
            data = {"status": "storage"}
        else:
            data = export(codes, district)
    elif sys.argv[1:] == ["apply"]:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("batch too large")
        data = publish(jsonx.loads(raw), codes, district)
    else:
        raise ValueError("expected pull or apply")
    print(json.dumps(data, separators=(",", ":")))


if __name__ == "__main__":
    main()
