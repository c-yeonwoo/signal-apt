"""Recheck reviewed public project sites against K-apt and Building Hub, offline from serving."""
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import argparse
import json
import re
import time

from openpyxl import load_workbook

from realty_signal import config
from realty_signal.ingest import building
from realty_signal.services import complex_identity as ci
from realty_signal.time_kst import today_kst

SITES = Path(__file__).with_name("project_sites.json")
OUTPUT = Path(building.__file__).with_name("project_index.json")


def address(site):
    main, _, sub = site["lot"].partition("-")
    return site["seq"].split("-")[0], site["local"], main.zfill(4), sub.zfill(4)


def validate(site, kapt, titles, recap, *, attachments=(), extra=None):
    """A management total may cover more than one lot. Never sum both title levels."""
    addr = address(site)
    code = addr[0]
    if len(kapt) != 1 or not titles or len(titles) >= 100 or len(recap) > 1:
        return None
    row = kapt[0]
    road, approved, count = site["road"], site["approval"], site["units"]
    # Only a reviewed local authority record can explain two distinct dates.
    # The public title, recap and sale year must still use the final approval.
    partial = site.get("partial_approval")
    if partial is not None:
        if (not re.fullmatch(r"https://[a-z0-9.-]+\.go\.kr/\S+", site["source"])
                or not recap or recap[0].get("useAprDay") != approved
                or datetime.strptime(partial, "%Y%m%d") >= datetime.strptime(approved, "%Y%m%d")):
            return None
    if (row[4] != site["kid"] or row[3] != site["dong"] or row[5] != site["name"]
            or row[6] not in ("아파트", "주상복합") or not (row[9] or "").endswith(" " + road)
            or row[11] != (partial or approved) or float(row[14]) != count or count <= 0
            or not site["source"] or (site["source"] == "K-apt" and not re.search(
                rf'{site["dong"]} {re.escape(site["site"])}(?= |,|$)', row[7] or ""))):
        return None
    extra = extra or {}
    if set(extra) != set(site.get("attached", [])):
        return None
    allowed = {addr}
    for lot, parts in extra.items():
        other = address({**site, "lot": lot})
        if (not parts or len(parts) >= 100 or other in allowed or not any(
                a.get("atchPlatGbCd") == "0" and tuple(a.get(k) for k in
                    ("atchSigunguCd", "atchBjdongCd", "atchBun", "atchJi")) == other
                and tuple(a.get(k) for k in ("sigunguCd", "bjdongCd", "bun", "ji")) == addr
                for a in attachments)):
            return None
        allowed.add(other)
        titles = [*titles, *parts]
    seen, towers, roads, units = set(), set(), set(), 0
    for item in [*titles, *recap]:
        key = item.get("mgmBldrgstPk")
        if (tuple(item.get(k) for k in ("sigunguCd", "bjdongCd", "bun", "ji")) not in allowed
                or item.get("platGbCd") != "0" or not key or key in seen):
            return None
        seen.add(key)
    for item in titles:
        n = int(item.get("hhldCnt") or 0)
        if n <= 0:
            continue
        if item.get("mainPurpsCdNm") != "공동주택" or item.get("useAprDay") != approved:
            return None
        units += n
        roads.add(item.get("newPlatPlc", "").partition("(")[0].strip())
        match = re.fullmatch(r"([1-9][0-9]{0,3})동?", item.get("dongNm", ""))
        if match:
            if match[1] in towers:
                return None
            towers.add(match[1])
    if partial and (units != count or len(towers) != int(row[13])):
        return None
    if units <= 0 or units > count or not any(r.endswith(" " + road) for r in roads):
        return None
    if extra and units != count:
        return None
    if recap:
        head = recap[0]
        def label(name):
            return ci.comparison_name(name).replace("에스케이", "sk")
        if ((not extra and int(head.get("hhldCnt") or 0) != count) or head.get("mainPurpsCdNm") != "공동주택"
                or head.get("useAprDay") not in (approved, "", None)
                or label(head.get("bldNm") or "") != label(site["name"])):
            return None
    if units != count and (not recap or recap[0].get("useAprDay") != approved):
        return None
    dong, old = site["dong"], site["site"]
    lot, former = ci.parcel_key(code, dong, site["lot"]), ci.parcel_key(code, dong, old)
    project = ci.project_key(code, dong, old + "번지 일대" if former else old)
    if not lot or not project or not towers:
        return None
    return {"seq": site["seq"], "dong": dong, "lot": lot, "former": former, "project": project,
            "trade": ci.comparison_name(site["trade"]), "kid": site["kid"], "approval": approved,
            "units": count, "names": sorted({ci.comparison_name(n) for n in [site["name"], *site["aliases"]]}),
            "towers": sorted(towers)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    path = parser.parse_args().workbook
    stamp = datetime.strptime(path.name, "%Y%m%d_단지_기본정보.xlsx").date()
    config.load_env()
    key = config.public_data_key()
    sites = json.loads(SITES.read_text(encoding="utf-8"))
    rows = defaultdict(list)
    wb = load_workbook(path, read_only=True, data_only=True)
    wb.active.reset_dimensions()
    for row in wb.active.iter_rows(max_col=15, values_only=True):
        rows[row[4]].append(row)
    wb.close()
    records = []
    for site in sites:
        def read(ep, lot=None):
            target = site if not lot else {**site, "lot": lot}
            items = building._items(ep, *address(target), key, complete=True)
            time.sleep(.3)
            return [{e.tag: (e.text or "").strip() for e in item} for item in items]

        extra = {lot: read("getBrTitleInfo", lot) for lot in site.get("attached", [])}
        record = validate(site, rows[site["kid"]], read("getBrTitleInfo"), read("getBrRecapTitleInfo"),
                          attachments=read("getBrAtchJibunInfo") if extra else (), extra=extra)
        if not record:
            raise ValueError(f'Check changed or missing public evidence for {site["seq"]}')
        records.append(record)
    payload = {"asof": stamp.isoformat(), "checked": today_kst().isoformat(), "records": records}
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
