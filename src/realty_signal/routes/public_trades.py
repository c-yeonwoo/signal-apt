"""An exact GET allowlist for unauthenticated aggregate reads."""
from collections import Counter
import sqlite3
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from realty_signal.services import public_trades as trades

router = APIRouter(tags=["public-trades"])
ROOT = "/api/public/v1/"
_FIELDS = {
    "regions": set(),
    "trend": {"code", "area"},
    "complexes": {"code", "area", "query", "page", "max_price", "order"},
    "compare": {"first", "second", "area"},
}
PATHS = frozenset(ROOT + action for action in _FIELDS)


class ReadBudget:
    """Single process deployment. Bound unique peers, reads and concurrent work."""
    def __init__(self):
        self.lock = threading.Lock()
        self.window = -1
        self.peers = Counter()
        self.total = 0

    def check(self, peer):
        now = int(time.monotonic())
        with self.lock:
            if self.window != now // 60:
                self.window, self.total = now // 60, 0
                self.peers.clear()
            if self.total >= 1200 or self.peers[peer] >= 120:
                raise HTTPException(429, "read_limit", headers={"Retry-After": str(60 - now % 60)})
            self.total += 1
            self.peers[peer] += 1


budget = ReadBudget()
_slots = threading.BoundedSemaphore(6)


def _read(request, action):
    budget.check(request.client.host if request.client else "unknown")
    params = request.query_params
    if (len(request.scope["query_string"]) > 768 or set(params) - _FIELDS[action]
            or len(params.multi_items()) != len(params)):
        raise HTTPException(422, "invalid_query")
    if not _slots.acquire(timeout=0.5):
        raise HTTPException(503, "busy", headers={"Retry-After": "2"})
    try:
        if action == "regions":
            return trades.catalog()
        if params.get("area") not in ("59", "84"):
            raise trades.InvalidQuery()
        area = int(params["area"])
        if action == "compare":
            return trades.compare_complexes(params.get("first"), params.get("second"), area)
        code = params.get("code")
        if action == "trend":
            return trades.region_trend(code, area)
        page = params.get("page", "1")
        if not page.isascii() or not page.isdigit() or len(page) > 3:
            raise trades.InvalidQuery()
        cap = params.get("max_price")
        if cap is not None and (not cap.isascii() or not cap.isdigit() or len(cap) > 9):
            raise trades.InvalidQuery()
        return trades.find_complexes(code, area, params.get("query", ""), int(page),
                                     max_price=int(cap) if cap is not None else None,
                                     order=params.get("order", "volume"))
    except trades.InvalidQuery:
        raise HTTPException(422, "invalid_query") from None
    except trades.Unavailable:
        raise HTTPException(503, "incomplete_period") from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "temporarily_unavailable", headers={"Retry-After": "5"}) from None
    finally:
        _slots.release()


@router.get(ROOT + "regions")
def regions(request: Request):
    return _read(request, "regions")


@router.get(ROOT + "trend")
def trend(request: Request):
    return _read(request, "trend")


@router.get(ROOT + "complexes")
def complexes(request: Request):
    return _read(request, "complexes")


@router.get(ROOT + "compare")
def compare(request: Request):
    return _read(request, "compare")
