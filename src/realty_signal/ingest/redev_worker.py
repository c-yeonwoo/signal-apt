"""Domestic public-data collector. Only the two fixed SSH commands touch Railway."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import time
from uuid import UUID

from realty_signal import jsonx
from realty_signal.ingest import redev_evidence as evidence, redev_sync as sync

_SOURCE_KEYS = {"VWORLD_KEY", "VWORLD_DOMAIN", "PUBLIC_DATA_KEY"}


def load_keys(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in _SOURCE_KEYS:
            os.environ[key.strip()] = value.strip()
    if not os.getenv("VWORLD_KEY") or not os.getenv("PUBLIC_DATA_KEY"):
        raise ValueError("missing public data configuration")


def exchange(ssh, batch=None):
    mode = "pull" if batch is None else "apply"
    body = b"" if batch is None else encode(batch)
    if len(body) > sync.MAX_BYTES:
        raise ValueError("batch too large")
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "USER") if k in os.environ}
    proc = subprocess.run([*ssh, "python -m realty_signal.ingest.redev_sync " + mode],
                          env=env, input=body, capture_output=True, check=True, timeout=90)
    return jsonx.loads(proc.stdout)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def valid_job(job):
    if not isinstance(job, list) or len(job) != 6:
        return False
    key, name, year, pnu, town, road = job
    return (all(isinstance(s, str) and 0 < len(s) <= 160 for s in (key, name, pnu, town))
            and re.fullmatch(r"[0-9a-f]{32}", key) and type(year) is int
            and re.fullmatch(r"(?:11|28|41)[0-9]{8}1[0-9]{8}", pnu)
            and (road is None or isinstance(road, str) and re.fullmatch(r"[0-9a-f]{32}", road)))


def run(ssh, env_file):
    work = exchange(ssh)
    if work == {"status": "storage"}:
        return work
    if not isinstance(work, list) or len(work) > sync.LIMIT or not all(map(valid_job, work)):
        raise ValueError("invalid work list")
    if not work:
        return {"status": "idle"}
    load_keys(env_file)
    batch = {}
    until = time.monotonic() + 135
    for job in work:
        if time.monotonic() > until:
            break
        key = sync.token(job)
        if key in batch:
            continue
        try:
            proof = evidence.collect(job)
            if len(encode({**batch, key: proof})) > sync.MAX_BYTES:
                if batch:
                    break
                proof = None
        except Exception:
            # A timeout, partial response, quota or key error must never revoke an existing pin.
            proof = None
        batch[key] = proof
        time.sleep(.25)
    result = exchange(ssh, batch)
    if result.get("status") not in {"ok", "retry", "storage"}:
        raise ValueError("invalid publish response")
    return {k: result[k] for k in ("status", "verified", "held", "retry", "obsolete") if k in result}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--railway", type=Path, required=True)
    for field in ("project", "environment", "service"):
        parser.add_argument("--" + field, type=UUID, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--status-file", type=Path, required=True)
    args = parser.parse_args()
    ssh = [str(args.railway), "ssh", "-p", str(args.project), "-e", str(args.environment),
           "-s", str(args.service), "--"]
    try:
        result = run(ssh, args.env_file)
    except Exception as exc:
        result = {"status": "failed", "reason": type(exc).__name__}
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    temp = args.status_file.with_suffix(".tmp")
    temp.write_bytes(encode(result))
    temp.replace(args.status_file)
    return int(result["status"] not in {"ok", "idle"})


if __name__ == "__main__":
    raise SystemExit(main())
