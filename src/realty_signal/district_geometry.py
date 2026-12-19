"""Bundled capital-area district polygons for the map and offline evidence checks."""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def _sigungu_polys():
    """2026-07 수도권 시군구 경계 → [(name, sido, code, outer_rings, bbox)]."""
    try:
        g = json.loads((Path(__file__).with_name("web") / "sudo_gu.geojson").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for f in g.get("features", []):
        props = f.get("properties") or {}
        nm = props.get("name")
        sido = {"11": "서울", "28": "인천", "41": "경기"}.get(str(props.get("sido") or ""))
        code = str(props.get("code") or "")
        geom = f.get("geometry") or {}
        polys = geom.get("coordinates") or []
        if geom.get("type") == "Polygon":
            polys = [polys]
        rings = [poly[0] for poly in polys if poly]          # 외곽 링만(홀 무시 — 시군구엔 사실상 없음)
        pts = [pt for r in rings for pt in r]
        if not pts:
            continue
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        out.append((nm, sido, code, rings, (min(xs), min(ys), max(xs), max(ys))))
    return out


def _pip(lng: float, lat: float, ring: list) -> bool:
    """ray-casting point-in-polygon. ring=[[lng,lat],...]."""
    inside, n, j = False, len(ring), len(ring) - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _sigungu_identity_at(lat, lng, *, polygons=None) -> tuple[str, str, str] | None:
    """좌표 → 현재 시군구명·시도·코드. 동명이 구는 이름만으로 매칭하지 않는다."""
    if not lat or not lng:
        return None
    for nm, sido, code, rings, (x0, y0, x1, y1) in (_sigungu_polys() if polygons is None else polygons):
        if nm and sido and len(code) == 5 and x0 <= lng <= x1 and y0 <= lat <= y1 and any(_pip(lng, lat, r) for r in rings):
            return nm, sido, code
    return None
