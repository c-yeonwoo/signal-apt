"""Refresh the public road index off the request path. Never retain the source CSV."""
from collections import Counter, defaultdict
import csv
from datetime import datetime
from functools import lru_cache
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import time
import zlib
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from realty_signal import db, jsonx
from realty_signal.ingest.redev_location import road_key
from realty_signal.ingest.transaction_source import room_for_prefetch

PROVINCE = {"서울특별시": "11", "인천광역시": "28", "경기도": "41"}
_PORTAL = "https://www.data.go.kr/"
_PAGE = _PORTAL + "data/15156424/fileData.do"
_TITLE = "한국승강기안전공단_승강기 설치 건물 좌표 목록_"
_MIN_DATE = "20251212"
_BASE_HASH = "4d4bae9fb5ced73c48c707a50f95d01fccd3c53e5fe5a06e02c7bb05c45e7237"
_ADDRESS = re.compile(r' ([^ ]+(?:로|길)) ([0-9]+)(?:-([0-9]+))?\s*\(\s*([가-힣0-9]+(?:동|가))\s*[,)]')
_MAX_BYTES = 64 * 1024**2


def road_index(rows, district_at):
    """One verified building per road number. Keep phases and block names distinct."""
    addresses = defaultdict(set)
    for label, address, x, y in rows:
        province = address.partition(" ")[0]
        if province not in PROVINCE or not x or not y:
            continue
        label = re.sub(r"\(아파트\)$", "아파트", label.strip())
        if not label.endswith(("아파트", "맨션", "타운", "타워", "단지", "스위트", "주상복합")):
            continue
        m = _ADDRESS.search(address)
        if not m:
            continue
        street, main, sub, town = m.groups()
        lat, lng = round(float(y), 6), round(float(x), 6)
        region, _, code = district_at(lat, lng) or ("", "", "")
        if (not code.startswith(PROVINCE[province]) or not address.startswith(f"{province} {region} ")
                or not (36 < lat < 39 and 124 < lng < 129)):
            continue
        key = road_key(code, town, street, main, sub or "0", label)
        if key:
            addresses[code, town, street, int(main), int(sub or 0)].add((key, lat, lng))
    return {key: [code, town, lat, lng] for (code, town, *_), entries in addresses.items()
            if len(entries) == 1 for key, lat, lng in entries}


def _path():
    return db.DB.parent / "redev-roads-v1.json.gz"


@lru_cache(maxsize=1)
def _read(path, stamp):
    with gzip.open(path, "rb") as f:
        raw = f.read(5_000_001)
    if len(raw) > 5_000_000:
        raise ValueError("oversized road index")
    snapshot = jsonx.loads(raw)
    if (not isinstance(snapshot, dict) or not isinstance(snapshot.get("roads"), dict)
            or not snapshot["roads"] or not isinstance(snapshot.get("version"), list)
            or len(snapshot["version"]) != 3 or not all(isinstance(v, str) for v in snapshot["version"])):
        raise ValueError("invalid road index")
    return snapshot


def current():
    path = _path()
    try:
        stat = path.stat()
        return _read(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size))
    except (OSError, EOFError, ValueError, zlib.error):
        return None


def _portal(path, fields):
    request = Request(_PORTAL + path, urlencode(fields).encode(),
                      headers={"Referer": _PAGE, "X-Requested-With": "XMLHttpRequest"})
    with urlopen(request, timeout=12) as response:
        return jsonx.loads(response.read(500_000))


def release():
    with urlopen(_PAGE, timeout=12) as response:
        page = response.read(1_000_000).decode()
    match = re.search(r"fn_fileDataDown\('15156424',\s*'(uddi:[0-9a-f-]+)'\s*,\s*''\s*,\s*'1'", page)
    if not match:
        raise ValueError("missing public file")
    data = _portal("tcs/dss/selectFileDataDownload.do", dict(
        publicDataDetailPk=match[1], publicDataPk="15156424", atchFileId="", fileDetailSn="1",
        publicDataTyCode="PR0051"))
    details = data["dataSetFileDetailInfo"]
    name, file_id = details["dataNm"], data["atchFileId"]
    if (data["status"] is not True or not re.fullmatch(re.escape(_TITLE) + r"[0-9]{8}", name)
            or not re.fullmatch(r"FILE_[0-9]+", file_id) or str(data["fileDetailSn"]) != "1"):
        raise ValueError("unexpected public file")
    date = datetime.strptime(name[-8:], "%Y%m%d").strftime("%Y%m%d")
    updated = datetime.fromisoformat(details["updtDt"]).isoformat()
    return [date, updated, file_id], int(details["atchFileCo"])


def _lines(response, expected, deadline):
    size = rows = 0
    digest = hashlib.sha256()
    while line := response.readline(16_385):
        size += len(line)
        if len(line) > 16_384 or size > _MAX_BYTES or time.monotonic() >= deadline:
            raise ValueError("file limit")
        digest.update(line)
        rows += 1
        yield line.decode("utf-8-sig" if rows == 1 else "utf-8")
    # The portal advertises 357,392 for the original release (357,387 records).
    # Accept that discrepancy only for the byte-identical, independently verified CSV.
    if rows - 1 != expected and not (expected == 357392 and digest.hexdigest() == _BASE_HASH):
        raise ValueError("incomplete public file")
    length = response.headers.get("Content-Length")
    if length and size != int(length):
        raise ValueError("truncated public file")


def _download(version, expected, district_at):
    info = {"atchFileId": version[2], "fileDetailSn": "1"}
    if _portal("cmm/cmm/check-limit.json", info).get("needCaptcha") is not False:
        raise ValueError("download unavailable")
    url = _PORTAL + "cmm/cmm/fileDownload.do?" + urlencode(dict(info, dataNm=_TITLE + version[0]))
    with urlopen(url, timeout=30) as response:
        rows = csv.reader(_lines(response, expected, time.monotonic() + 100), strict=True)
        if next(rows, None) != ["건물명", "건물주소", "경도", "위도"]:
            raise ValueError("unexpected CSV")
        return road_index(rows, district_at)


def refresh(district_at):
    """Check metadata once a week, publish a single atomic snapshot on the shared volume."""
    from realty_signal.ingest.redev_location import roads

    previous = current()
    old = previous["roads"] if previous else roads()
    version, expected = release()
    if previous and version == previous["version"]:
        return {"ok": True, "status": "unchanged", "as_of": version[0], "count": len(old)}
    if (version[0] < _MIN_DATE or (previous and version[:2] < previous["version"][:2])
            or not 300_000 <= expected <= 650_000 or not room_for_prefetch()):
        raise ValueError("release held")
    index = _download(version, expected, district_at)
    before = Counter(v[0][:2] for v in old.values())
    after = Counter(v[0][:2] for v in index.values())
    if (not 6000 <= len(index) <= 35000 or len(old.keys() & index.keys()) < .90 * len(old)
            or any(after[p] < max(400, .90 * before[p]) for p in PROVINCE.values())
            or not room_for_prefetch()):
        raise ValueError("coverage held")
    path = _path()
    temp = path.with_suffix(".tmp")  # One writer under the shared scheduler lease.
    try:
        with gzip.open(temp, "wt", encoding="utf-8", compresslevel=4) as f:
            json.dump({"version": version, "roads": index}, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if temp.stat().st_size > 2_000_000:
            raise ValueError("road file limit")
        with gzip.open(temp, "rb") as f:
            raw = f.read(5_000_001)
            if len(raw) > 5_000_000 or jsonx.loads(raw)["roads"] != index:
                raise ValueError("road index verification failed")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return {"ok": True, "status": "published", "as_of": version[0], "count": len(index),
            "new": len(index.keys() - old.keys()), "retired": len(old.keys() - index.keys())}
