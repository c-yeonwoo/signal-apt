"""Collect only public geometry needed to verify one pending MOLIT address.

This module runs on the domestic worker. No secret or full register response is
sent to Railway. Verification is repeated on the server from the same evidence.
"""
import math
import re
from urllib.parse import urlencode
from urllib.request import urlopen

from realty_signal import config, jsonx
from realty_signal.ingest import building, redev_geometry as geo, redev_parcels as pc
from realty_signal.ingest.redev_location import road_key

_TITLE = "sigunguCd bjdongCd bun ji platGbCd mgmBldrgstPk newPlatPlc bldNm"
_FIELDS = {
    "getBrTitleInfo": _TITLE + " dongNm mainPurpsCdNm grndFlrCnt useAprDay",
    "getBrAtchJibunInfo": _TITLE + " regstrKindCd atchSigunguCd atchBjdongCd atchPlatGbCd atchBun atchJi",
}
_PROPERTIES = {
    "LP_PA_CBND_BUBUN": "pnu jibun addr",
    "LT_C_ADSIGG_INFO": "sig_cd",
    "LT_C_SPBD": "rd_nm buld_no buld_nm buld_nm_dc bd_mgt_sn gro_flo_co gu sigungu sido",
}


def _features(layer, **filters):
    params = dict(service="data", request="GetFeature", version="2.0", data=layer,
                  key=config.vworld_key(), domain=config.vworld_domain(), crs="EPSG:4326",
                  size=200 if layer == "LT_C_SPBD" else 3, format="json", **filters)
    with urlopen("https://api.vworld.kr/req/data?" + urlencode(params), timeout=8) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("oversized geometry")
    data = jsonx.loads(raw)["response"]
    if data["status"] == "NOT_FOUND":
        return []
    if data["status"] != "OK":
        raise ValueError("source unavailable")
    features = data["result"]["featureCollection"]["features"]
    if (not features or int(data["record"]["total"]) != len(features)
            or int(data["record"]["current"]) != len(features) or len(features) > params["size"]):
        raise ValueError("partial feature collection")
    return [{"properties": {key: feature["properties"][key] for key in _PROPERTIES[layer].split()},
             "geometry": feature["geometry"]} for feature in features]


def _lot(pnu):
    features = _features("LP_PA_CBND_BUBUN", attrFilter="pnu:=:" + pnu)
    if not features:
        return None
    if len(features) != 1 or features[0]["properties"]["pnu"] != pnu:
        raise ValueError("ambiguous parcel")
    return features[0]


def _registry(pnu, endpoint):
    rows = building._items(endpoint, pnu[:5], pnu[5:10], pnu[11:15], pnu[15:],
                           config.public_data_key(), complete=True, strict=True)
    return [{k: (row.findtext(k) or "").strip() for k in _FIELDS[endpoint].split()} for row in rows]


def _street(job, feature):
    _, name, _, pnu, town, road = job
    props = feature["properties"]
    street, number = props["rd_nm"], props["buld_no"]
    if not road or not re.fullmatch(r"[1-9][0-9]{0,4}(?:-[1-9][0-9]{0,4})?", number):
        return None
    main, _, sub = number.partition("-")
    if road_key(pnu[:5], town, street, main, sub or "0", name) == road:
        return street, number


def verify(job, proof):
    """Never infer a project notice, block, lot or point from a title alone."""
    _, name, year, pnu, town, road = job
    code = pnu[:5]
    lot = proof["lot"]
    if lot is None:
        return None
    props = lot["properties"]
    if props["pnu"] != pnu or not props["addr"].endswith(" " + town + " " + pc._number(pnu)):
        raise ValueError("wrong lot identity")
    center = pc.interior_point(lot["geometry"], code, lambda *_: code)
    if not center:
        raise ValueError("invalid parcel geometry")
    point = pc.parcel_point(lot, pnu, town, geo.district)
    if point:
        return point, "parcel"
    if not road:
        return None
    features = proof["buildings"]
    streets = {s for f in features if (s := _street(job, f))}
    if len(streets) != 1 or any(_street(job, f) not in streets for f in features):
        return None
    # A lot can have several buildings with the same name. Respect an explicit block.
    block = re.search(r"\(([0-9A-Z]+동)\)$", name)
    titles = proof["titles"]
    units = geo.housing_units(titles, pnu, year, town, streets)
    if block:
        selected = [f for f in features if f["properties"]["buld_nm_dc"].strip().removeprefix("제") == block[1]]
        # A single unnumbered building can establish the complex location when
        # its only residential title, exact PNU, address and storey count agree.
        if not selected and len(features) == len(titles) == len(units) == 1:
            props = features[0]["properties"]
            if (not props["buld_nm_dc"].strip() and not titles[0]["dongNm"]
                    and props["buld_nm"] == titles[0]["bldNm"] and props["buld_nm"]
                    and props["bd_mgt_sn"][:19] == pnu and props["gro_flo_co"] == titles[0]["grndFlrCnt"]):
                selected = features
        if not selected:
            return None
        features = selected
    boundary = proof.get("boundary")
    # Prefer a block accepted by both district layers. A detailed border may
    # rescue a rejected address but should never displace a confirmed block.
    match = geo.footprint(features, code, town, name, pnu, streets, set(), units=units)
    if not match and boundary:
        match = geo.footprint(features, code, town, name, pnu, streets, set(), units=units, boundary=boundary)
    if not match and units and boundary and geo.detailed_district(boundary, code, center):
        point = pc.parcel_point(lot, pnu, town, lambda *_: code)
        if point:
            return point, "parcel_boundary"
    if not match and units and proof.get("attachments"):
        (street, number), = streets
        main, _, sub = number.partition("-")
        row = [name, year, "", code, town, "", street, main, sub or "0"]
        match = geo.attached_point(row, pnu, titles, proof["attachments"], features, proof["lots"].get)
    if match:
        point, method = match
        if math.hypot((point[0]-center[0])*111200, (point[1]-center[1])*88400) <= 500:
            return tuple(point), method


def collect(job):
    """One exact lot first. Fetch costlier evidence only for the unresolved tail."""
    _, _, _, pnu, _, road = job
    proof = {"lot": _lot(pnu)}
    lot = proof["lot"]
    if not lot or not road or pc.parcel_point(lot, pnu, job[4], geo.district):
        return proof
    center = pc.interior_point(lot["geometry"], pnu[:5], lambda *_: pnu[:5])
    if not center:
        raise ValueError("invalid parcel geometry")
    lat, lng = center
    selector = f"POINT({lng} {lat})"
    if geo.district(*center) != pnu[:5]:
        borders = _features("LT_C_ADSIGG_INFO", geomFilter=selector)
        if len(borders) == 1 and geo.detailed_district(borders[0], pnu[:5], center):
            proof["boundary"] = borders[0]
    rings = lot["geometry"]["coordinates"]
    outer = rings[0][0] if lot["geometry"]["type"] == "MultiPolygon" else rings[0]
    extent = max(math.hypot((x-lng)*88400, (y-lat)*111200) for x, y in outer)
    features = _features("LT_C_SPBD", geomFilter=selector, buffer=min(425, max(70, int(extent)+15)))
    proof["buildings"] = [f for f in features if _street(job, f)]
    if not proof["buildings"]:
        return proof
    proof["titles"] = _registry(pnu, "getBrTitleInfo")
    if verify(job, proof) or not any(t["bldNm"] and not t["dongNm"] for t in proof["titles"]):
        return proof
    proof["attachments"] = _registry(pnu, "getBrAtchJibunInfo")
    candidates = {f["properties"]["bd_mgt_sn"][:19] for f in proof["buildings"]}
    lots = {pnu[:11] + a["atchBun"] + a["atchJi"] for a in proof["attachments"]
            if a["atchBjdongCd"] == pnu[5:10] and a["atchPlatGbCd"] == "0"}
    needed = (lots & candidates) - {pnu}
    if len(needed) > 3:
        raise ValueError("too many attached lots")
    proof["lots"] = {p: _lot(p) for p in needed if re.fullmatch(r"[0-9]{19}", p)}
    return proof
