"""Unified read model; source keys and stored user records are never rewritten."""

from collections import Counter
from datetime import date
import hashlib
import json
from math import isfinite
import re

DIRECTIONS = ("동", "서", "남", "북", "남동", "남서", "북동", "북서")
SALE_KINDS = {"일반매물", "급매", "찐매물"}


def source_id(value: object) -> str | None:
    """One unambiguous supplier ID. Never turn missing values into shared keys."""
    if type(value) not in (int, str):
        return None
    value = str(value)
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value)
            or not value.strip("0.") or value.lower() in {
                "none", "null", "undefined", "nan", "unknown", "false", "true", "na", "n.a.", "missing"}):
        return None
    return value


def ad_identity(row):
    source = row.get("source")
    kind = row.get("유형")
    if source == "baroezip" and kind in ("급매", "찐매물"):
        field = "naver_id"
    elif source == "hanbang" and kind == "일반매물":
        field = "hanbang_id"
    else:
        return None
    value = source_id((row.get("ref") or {}).get(field))
    return (source, value) if value else None


def _ad_details(rows):
    """Equal display facts are a reason for a label, never a merge key."""
    similar = {}
    for row in rows:
        identity = ad_identity(row)
        if not identity or row.get("source_conflict"):
            continue
        # A provider-scoped token lets a tab compare across entry points without
        # putting the original ad number in the district or complex quotes API.
        encoded = json.dumps(identity, separators=(",", ":")).encode()
        row["ad_token"] = hashlib.sha256(encoded).hexdigest()[:32]
        ref = row["ref"]
        complex_id = source_id(ref.get("hanbang_complex_id" if identity[0] == "hanbang" else "complex_no"))
        try:
            area, price = float(ref.get("전용면적")), float(row.get("총액"))
        except (TypeError, ValueError, OverflowError):
            continue
        floor = str(ref.get("층") or "")
        if (not complex_id or not row.get("지역코드") or not row.get("단지명")
                or not floor or not 0 < area < 2000 or not 0 < price < 1_000_000_000):
            continue
        key = (identity[0], row["지역코드"], row["단지명"], complex_id, area, floor, price)
        similar.setdefault(key, []).append(row)
    for group in similar.values():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda r: (str(r["ref"].get("등록일") or ""), r["ad_token"]), reverse=True)
        for i, row in enumerate(ordered, 1):
            label = f"광고 {i}"
            try:
                published = date.fromisoformat(str(row["ref"].get("등록일")))
            except ValueError:
                pass
            else:
                label += published.strftime(" · %y.%m.%d 등록")
            row["ad_label"] = label


def _timestamp(row):
    value = row.get("fetched_at")
    return value if type(value) in (int, float) and isfinite(value) else 0


def _aliases(row):
    identity = ad_identity(row)
    key = row.get("key")
    if identity and identity[0] == "baroezip" and key in {
            f"급매:{identity[1]}", f"찐매물:{identity[1]}"}:
        # Supplier category changes do not create a new source listing.
        return {f"급매:{identity[1]}", f"찐매물:{identity[1]}"}
    if row.get("유형") == "청약" and row.get("legacy_key") and str(key).startswith(row["legacy_key"] + ":"):
        return {key, row["legacy_key"]}
    return {key} if key else set()


def collapse(rows: list[dict]) -> list[dict]:
    """Collapse only proven same-source IDs, keeping the freshest usable observation.

    Conflicting identity/area/floor facts stay separate. A name or equal asking price
    never proves that two advertisements are the same home. Source counts may overlap.
    """
    groups = {}
    for i, row in enumerate(rows):
        groups.setdefault(ad_identity(row) or ("unmatched", i), []).append(row)
    out = []
    for group in groups.values():
        signatures = [{str(r.get(field)) for r in group if r.get(field) not in (None, "")}
                      for field in ("지역코드", "시도", "지역", "동", "단지명")]
        signatures += [{str((r.get("ref") or {}).get(field)) for r in group
                        if (r.get("ref") or {}).get(field) not in (None, "")}
                       for field in ("complex_no", "hanbang_complex_id", "전용면적", "공급면적", "층", "방수", "방향")]
        conflict = any(len(values) > 1 for values in signatures) or any(r.get("source_conflict") for r in group)
        if len(group) > 1:
            # Two simultaneous observations cannot settle a disputed asking price.
            latest = max(_timestamp(r) for r in group)
            prices = {str(r["총액"]) for r in group if r.get("총액") is not None and _timestamp(r) == latest}
            conflict = conflict or len(prices) > 1
        if conflict:
            out.extend({**row, "source_conflict": True, "listing_aliases": [row["key"]] if row.get("key") else [],
                        "source_labels": [row.get("유형")]} for row in group)
            continue
        # Prefer non-stale, non-degraded data, then actual collection time. Never lowest price.
        selected = min(group, key=lambda row: (bool(row.get("stale") or row.get("degraded")),
                       -_timestamp(row), str(row.get("key") or "")))
        usable = [r for r in group if not r.get("stale") and not r.get("degraded")] or [selected]
        out.append({**selected,
                    "listing_aliases": sorted({key for r in group for key in _aliases(r)}),
                    "source_labels": sorted({r["유형"] for r in group if r.get("유형")}),
                    "supplier_flags": sorted({flag for r in usable for flag in r.get("supplier_flags", [])}),
                    "source_record_count": len(group) if len(group) > 1 else selected.get("source_record_count", 1)})
    _guard_ambiguous_keys(out)
    _ad_details(out)
    return out


def _guard_ambiguous_keys(rows: list[dict]) -> None:
    # A repeated unresolved key cannot support an unambiguous report or watch.
    keys = Counter(r.get("key") for r in rows if r.get("유형") in SALE_KINDS and r.get("key"))
    for row in rows:
        if row.get("유형") not in SALE_KINDS:
            continue
        row.pop("ad_token", None)
        row.pop("ad_label", None)
        if keys[row.get("key")] > 1:
            row.update(source_conflict=True, key="", listing_aliases=[])


def index_by_key(rows: list[dict]) -> dict[str, dict]:
    """Read-only lookup for old saved keys after a supplier category change."""
    return {key: row for row in collapse(rows) for key in row["listing_aliases"] if key}
