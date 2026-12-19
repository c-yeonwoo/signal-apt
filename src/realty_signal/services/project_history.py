"""Reviewed project names and sites. Listings never enter this public index."""
from functools import lru_cache
import json
from pathlib import Path

from realty_signal.ingest import building, complex as cx
from realty_signal.services import complex_identity as ci, parcel_registry


@lru_cache(maxsize=1)
def _snapshot():
    data = json.loads(Path(building.__file__).with_name("project_index.json").read_text(encoding="utf-8"))
    index, owners = {}, {}
    for rec in data["records"]:
        code, dong = rec["seq"].split("-")[0], rec["dong"]
        for key in (rec["project"], rec["former"], rec["lot"]):
            if key and owners.setdefault(key, rec["seq"]) != rec["seq"]:
                owners[key] = None
        for name in rec["names"]:
            key = code, dong, name
            index[key] = rec if key not in index else None
    return {"asof": data["asof"], "checked": data["checked"]}, index, owners


def match(row, book, previous, registry, cache):
    """A reviewed site is a second identity key, never a general-purpose parcel alias."""
    code, dong = book["code"], row["동"]
    proof, index, owners = _snapshot()
    rec = index.get((code, dong, ci.comparison_name(row["단지명"])))
    if not rec or not parcel_registry.current(proof):
        return None
    lot, seq = rec["lot"], rec["seq"]
    token, project = row.get("_parcel_key"), row.get("_project_key")
    if (bool(token) == bool(project) or (token and token not in (lot, rec["former"]))
            or (project and project != rec["project"]) or owners.get(token or project) != seq):
        return None
    home, parcels = book["by_seq"].get(seq), book["parcels"]
    if (not home or home.get("apt_seq") != seq or home.get("trade_dong") != dong
            or ci.comparison_name(home["단지명"]) != rec["trade"]
            or home.get("parcel_key") != lot or parcels.get(lot) != seq
            or (previous or {}).get("apt_seq") not in (None, seq)
            or book["homes"].get(cx._canon(row["단지명"])) not in (None, seq)):
        return None
    for key in (lot, rec["former"]):
        if not key:
            continue
        if (owners.get(key) != seq or parcels.get(key, seq) != seq
                or book.get("road_parcels", {}).get(key, seq) != seq):
            return None
        record = registry.get(key)
        if record and (record[0] != rec["kid"] or record[2:] != [rec["approval"], rec["units"]]):
            return None
    # Don't move a tower-level price adjustment across parcels. Confirm the
    # advertised tower independently against the public residential titles.
    tower = row.get("_building_key")
    if tower:
        source = token or project
        if source not in cache:
            cache[source] = {ci.building_key(source, t) for t in rec["towers"]}
        if tower not in cache[source]:
            return None
    return home, int(rec["approval"][:4]), proof, bool(tower)
