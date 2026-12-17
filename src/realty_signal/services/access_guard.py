"""Browser write boundary and shared, short-lived budgets for public auth routes."""
from __future__ import annotations

from contextlib import closing
import hmac
import json
import math
import secrets
import time

from fastapi import Body, Request
from fastapi.responses import JSONResponse

from realty_signal import config, db

# Window seconds, per identity, per connection peer. The proxy may represent
# many people. Do not accept an arbitrary forwarded IP from the request.
_BUDGETS = {
    "login": (300, 10, 120),
    "signup": (900, 6, 60),
    "forgot-password": (900, 3, 40),
    "reset-password": (300, 10, 80),
}


def same_origin(request: Request) -> bool:
    site = request.headers.get("sec-fetch-site", "").lower()
    if site in {"cross-site", "same-site"}:
        return False
    origins = request.headers.getlist("origin")
    if not origins:
        # Existing non-browser clients do not send Fetch Metadata or Origin.
        return True
    host = request.headers.get("host", "").lower()
    scheme = "https" if config.is_prod() else request.url.scheme
    return bool(host and len(origins) == 1 and origins[0].lower() == f"{scheme}://{host}")


def reserve(action: str, peer: str, identity: str, *, now=None) -> int:
    """Atomically reserve both counters. A rejection doesn't extend the lockout."""
    period, personal, shared = _BUDGETS[action]
    now = int(time.time() if now is None else now)
    with closing(db.conn()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM auth_budget WHERE expires<=?", (now,))
        row = c.execute("SELECT v FROM kv WHERE k='auth_budget_salt'").fetchone()
        if not row:
            salt = secrets.token_hex(32)
            c.execute("INSERT INTO kv(k,v,ts) VALUES('auth_budget_salt',json_quote(?),?)", (salt, now))
        else:
            salt = json.loads(row[0])
        buckets = []
        for scope, value, maximum in (("peer", peer, shared), ("identity", identity, personal)):
            if not value:
                continue
            key = hmac.digest(salt.encode(), f"{action}:{scope}:{value}".encode(), "sha256")
            row = c.execute("SELECT attempts,expires FROM auth_budget WHERE k=?", (key,)).fetchone()
            if row and row[0] >= maximum:
                return row[1] - now
            buckets.append((key, now + period))
        c.executemany("""INSERT INTO auth_budget(k,attempts,expires) VALUES(?,1,?)
                         ON CONFLICT(k) DO UPDATE SET attempts=attempts+1""", buckets)
    return 0


def check(request: Request, data: dict = Body(...)):
    action = request.scope["route"].path.rsplit("/", 1)[-1]
    for key, maximum in (("email", 320), ("pw", 4096), ("invite_code", 512), ("invite", 512), ("token", 512)):
        field = data.get(key, "")
        if not isinstance(field, str) or len(field) > maximum:
            return JSONResponse({"ok": False, "error": "입력 형식과 길이를 확인해 주세요."}, status_code=400)
    if action == "reset-password":
        # Neither the reset secret nor a hash of it goes into the limiter.
        uid = data.get("token", "").strip().partition(".")[0]
        identity = uid if uid.isascii() and uid.isdigit() and len(uid) <= 18 else ""
    else:
        identity = data.get("email", "").strip().lower()
    retry = reserve(action, request.client.host if request.client else "unknown", identity)
    if retry:
        return JSONResponse({"ok": False, "error": f"요청이 많습니다. {math.ceil(retry / 60)}분 후 다시 시도해 주세요."},
                            status_code=429, headers={"Retry-After": str(retry)})
    return None
