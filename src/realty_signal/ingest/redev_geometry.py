"""Shared offline builder and automatic evidence checks for residential footprints."""
from collections import defaultdict
from functools import lru_cache
import re

from realty_signal.district_geometry import _pip, _sigungu_identity_at
from realty_signal.ingest.redev_parcels import interior_point
from realty_signal.ingest.redev_roads import PROVINCE


@lru_cache(maxsize=4096)
def district(lat, lng):
    return (_sigungu_identity_at(lat, lng) or ("", "", ""))[2]


def _title(name):
    return re.sub(r"\s+", "", name).removesuffix("아파트")


def housing_units(rows, pnu, year, town, streets):
    """Registry lot + approval year + full road address + residential block, never by phase guess."""
    units = set()
    for row in rows:
        lot = row["sigunguCd"] + row["bjdongCd"] + {"0": "1", "1": "2"}.get(row["platGbCd"], "?")
        if (lot + row["bun"] + row["ji"] != pnu or row["mainPurpsCdNm"] != "공동주택"
                or row["useAprDay"][:4] != str(year) or int(row["grndFlrCnt"] or 0) < 3):
            continue
        for street in streets:
            if not row["newPlatPlc"].endswith(f" {street[0]} {street[1]} ({town})"):
                continue
            label, block = row["bldNm"], row["dongNm"].removeprefix("제")
            units.add((street, label, block))
    return units


def detailed_district(feature, code, point):
    """Use the official district, including its holes, for a disputed boundary pin."""
    if feature.get("properties", {}).get("sig_cd") != code:
        return False
    return contains(feature["geometry"], point)


def contains(geo, point):
    polygons = geo["coordinates"]
    if geo["type"] == "Polygon":
        polygons = [polygons]
    elif geo["type"] != "MultiPolygon":
        return False
    lat, lng = point
    return any(_pip(lng, lat, outer) and not any(_pip(lng, lat, hole) for hole in holes)
               for outer, *holes in polygons)


def footprint(features, code, town, name, pnu, streets, unique, district_at=district, units=(), boundary=None):
    """Match LT_C_SPBD by building address AND either original PNU or unique name."""
    primary = set()
    choices = defaultdict(set)
    blocks = defaultdict(dict)
    for feature in features:
        props = feature["properties"]
        street = props["rd_nm"], props["buld_no"]
        label, block = props["buld_nm"].strip(), props["buld_nm_dc"].strip()
        if (street not in streets or props["gu"] != town.split()[0] or not props["sigungu"]
                or PROVINCE.get(props["sido"]) != code[:2]
                or re.search("상가|관리|경비|노인|경로|판매|유치원|주차|부속|공급실|어린이집|기계실", label + block)):
            continue
        building = props["bd_mgt_sn"]
        if not re.fullmatch(r"[0-9]{25}", building):
            continue
        exact = building[:19] == pnu
        registered = bool(label or block) and (street, label, block.removeprefix("제")) in units
        if not (exact or registered) and (street not in unique or not _title(label) or _title(label) != _title(name)):
            continue
        floors = int(props["gro_flo_co"] or 0)
        # A zero in the public layer can mean 'unknown'. Require a residential block in that case.
        point = interior_point(feature["geometry"], code, lambda *_: code)
        if not point:
            continue
        disputed = district_at(*point) != code
        if disputed and not (boundary and detailed_district(boundary, code, point)):
            continue
        # A blank registry block can also match a one-storey outbuilding by name alone.
        if registered and not block and floors < 3:
            continue
        if floors < 3 and not registered and not (floors == 0 and exact and block.endswith("동")):
            # Some layers report 1 for an entire complex. Only allow a shared road
            # reference if two labelled blocks independently match the same base lot.
            if (street in unique and label.endswith("아파트") and _title(label) == _title(name)
                    and building[:15] == pnu[:15] and re.fullmatch(r"[가-힣0-9A-Z]+동", block)):
                blocks[street, building[:19]][block] = point
            continue
        source = "footprint_register" if registered else ("footprint_lot" if exact else "footprint_road")
        choices[source].add(point)
        if exact and registered:
            primary.add(point)
    for group in blocks.values():
        if len(set(group.values())) > 1:
            choices["footprint_road"].update(group.values())
    if not choices:
        return None
    source = next(method for method in ("footprint_register", "footprint_lot", "footprint_road") if choices[method])
    points = primary or choices[source]
    # Medoid is an observed point inside a building, even for a large complex.

    def distance(a, b):
        return ((a[0] - b[0]) * 111200) ** 2 + ((a[1] - b[1]) * 88400) ** 2
    center = min(points, key=lambda p: (sum(distance(p, q) for q in sorted(points)), p))
    if any(distance(center, p) > 500 ** 2 for p in choices[source]):
        return None
    if district_at(*center) != code:
        source = "footprint_boundary" if source != "footprint_road" else "road_boundary"
    return list(center), source


def attached_point(row, pnu, titles, attachments, features, get_lot):
    """Require an explicit block, its residential title PK, and the actual attached polygon."""
    name, year, _, code, town, _, street, main, sub = row[:9]
    number = str(int(main)) + ("-" + str(int(sub)) if int(sub) else "")
    found = set()
    for title in titles:
        pk = title.get("mgmBldrgstPk")
        label = title["bldNm"]
        if not pk or not label or title["dongNm"] or not housing_units(
                [title], pnu, year, town, {(street, number)}):
            continue
        for item in attachments:
            if (item.get("mgmBldrgstPk") != pk or item.get("regstrKindCd") != "3"
                    or any(item.get(k) != title[k] for k in (
                        "sigunguCd", "bjdongCd", "platGbCd", "bun", "ji", "newPlatPlc", "bldNm"))
                    or item.get("atchBjdongCd") != pnu[5:10] or item.get("atchPlatGbCd") != "0"):
                continue
            # One registry row retains 41490 on the attached lot only. Require the exact
            # primary PK, current building ID AND a current Suji cadastral polygon below.
            if item.get("atchSigunguCd") != code and (pk, pnu, item.get("atchSigunguCd"),
                                                       item["atchBun"], item["atchJi"]) != (
                    "11161187266", "4146510700100330000", "41490", "0034", "0001"):
                continue
            attached = pnu[:11] + item["atchBun"] + item["atchJi"]
            if not re.fullmatch(r"[0-9]{19}", attached) or attached == pnu:
                continue
            lot = get_lot(attached)
            digits = str(int(item["atchBun"])) + ("-" + str(int(item["atchJi"])) if int(item["atchJi"]) else "")
            if not lot or lot["properties"]["pnu"] != attached:
                continue
            for feature in features:
                props = feature["properties"]
                block = props["buld_nm_dc"].strip()
                prefix = props["sido"] + " " + props["sigungu"]
                if (lot["properties"]["addr"] != f"{prefix} {town} {digits}"
                        or title["newPlatPlc"] != f"{prefix} {street} {number} ({town})"
                        or not re.fullmatch(r"[0-9A-Z]+동", block) or props["buld_nm"].strip() != label
                        or name not in {label + "(" + block + ")", label.removesuffix("주택") + block[:-1]}
                        or props["gro_flo_co"] != title["grndFlrCnt"]):
                    continue
                match = footprint([feature], code, town, name, attached, {(street, number)}, set())
                if match and match[1] == "footprint_lot" and contains(lot["geometry"], match[0]):
                    found.add(tuple(match[0]))
    if len(found) == 1:
        return next(iter(found)), "footprint_attached"
