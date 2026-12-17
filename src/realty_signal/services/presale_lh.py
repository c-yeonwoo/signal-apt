"""LH public-sale attachments for ApplyHome notices linked to LH's generic list.

Only the ordinary winner's 기본형 schedule is comparable with the published
maximum. Never mix advance winners or the separate minus-option quote.
"""

import re
from datetime import date
from urllib.parse import quote

from realty_signal.services.presale_schedule import valid_day
from realty_signal.services.presale_tables import compact, require

_BASE = "https://apply.lh.or.kr/lhapply/"
_LIST = _BASE + "apply/wt/wrtanc/selectWrtancList.do?mi=1027"
_DETAIL = (
    _BASE
    + "apply/wt/wrtanc/selectWrtancInfo.do?aisTpCd=05&ccrCnntSysDsCd=02&mi=1027&panId="
)
_LINK = re.compile(
    r'data-id1="([0-9]{1,18})" data-id2="02" data-id3="05" data-id4="05" class="wrtancInfoBtn">[^<]*(?:<!--.*?-->\s*)?<span>([^<]+)',
    re.S,
)
_FILE = re.compile(r"""fileDownLoad\('([0-9]{1,18})'\);">([^<]+\.pdf)<""", re.I)
_TITLE = "분양가격 납부조건 등 안내"


def _name(value):
    return (
        compact(value)
        .removeprefix("[정정공고]")
        .split("공공분양")[0]
        .replace("지구", "")
        .replace("-", "")
    )


def attachment(row, read):
    title = row.get("단지명") or ""
    require(
        "공공분양" in title and "블록" in title and row["관리번호"] == row["공고번호"],
        "attachment",
    )
    term = title.removeprefix("[정정공고]").strip().split()[0].removesuffix("지구")
    require(2 <= len(term) <= 35, "attachment")
    listing = read(
        _LIST + "&panNm=" + quote(term) + "&srchY=Y&panSs=&srchUppAisTpCd=053954",
        1024**2,
    ).decode()
    candidates = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", listing, re.S):
        m = _LINK.search(tr)
        if not m or _name(m[2]) != _name(title):
            continue
        days = re.findall(r"<td>\s*(20\d\d\.\d\d\.\d\d)\s*</td>", tr)
        require(len(days) == 2 and "취소" not in tr and "철회" not in tr, "revision")
        posted, deadline = [d.replace(".", "-") for d in days]
        require(valid_day(posted) and deadline == row["청약접수마감"], "revision")
        candidates.append((posted, "정정" in m[2], m[1]))
    require(candidates and len(candidates) < 10, "attachment")
    candidates.sort(reverse=True)
    published, corrected, pid = candidates[0]
    require(
        len(candidates) == 1 or (corrected and published > candidates[1][0]), "revision"
    )
    require(
        published >= row["모집공고일"] if corrected else published == row["모집공고일"],
        "revision",
    )
    url = _DETAIL + pid + "&uppAisTpCd=05"
    page = read(url, 2 * 1024**2).decode()
    header = re.search(r"<h3>([^<]*공공분양[^<]*)</h3>", page)
    require(
        header
        and _name(header[1]) == _name(title)
        and ("정정" in header[1]) == corrected,
        "identity",
    )
    terms = re.findall(r'id="sta_ctrtStDt">\s*(20[\d.]+)\s*~\s*(20[\d.]+)', page)
    require(
        len(terms) == 1
        and [d.replace(".", "-") for d in terms[0]]
        == [row["계약시작"], row["계약종료"]],
        "contract",
    )
    files = {
        fid
        for fid, name in _FILE.findall(page)
        if "공고문" in name and "정정대비" not in name
    }
    require(len(files) == 1, "attachment")
    file_url = _BASE + "lhFile.do?fileid=" + files.pop()
    pdf = read(file_url, 16 * 1024**2)
    require(pdf.startswith(b"%PDF-"), "pdf")
    point = None
    coords = re.findall(r'var (lat|lng)_\d+ = "([0-9]{2,3}\.[0-9]{3,12})"', page)
    if [k for k, _ in coords] == ["lat", "lng"]:
        lat, lng = [float(x) for _, x in coords]
        if 33 <= lat <= 39 and 124 <= lng <= 132:
            point = [lat, lng]
    return (
        file_url,
        pdf,
        {"lh": url, "point": point, "revision": published if corrected else None},
    )


def _calendar(header, start):
    h = compact(header)
    days = [
        date(2000 + int(y), int(m), int(d)).isoformat()
        for y, m, d in re.findall(r"[‘’'](\d\d)\.(\d{1,2})\.(\d{1,2})", h)
    ]
    require(
        len(days) in (4, 6) and days == sorted(set(days)) and days[0] >= start, "dates"
    )
    rates = [int(r) for r in re.findall(r"(\d+)%", header)]
    require(
        all(
            t in h
            for t in ("계약금", "잔금", "입주시", "융자금", "주택도시기금", "계약시")
        )
        and h.count("중도금") == len(days)
        and rates == [10] + [60 // len(days)] * len(days),
        "header",
    )
    return days, rates


def parse(text, row, models, revision):
    require(
        models
        and len(text) <= 2_000_000
        and not row.get("공고취소")
        and not row.get("stale"),
        "source",
    )
    h = compact(text)[:15000]
    require(
        re.search("관리번호는" + re.escape(row["관리번호"]) + r"(?!\d)", h)
        and "공공분양주택" + str(row["총세대"]) + "세대" in h,
        "identity",
    )
    require("취소공고" not in h[:350] and "철회공고" not in h[:350], "withdrawn")
    for k in ("계약시작", "계약종료", "모집공고일"):
        require(valid_day(row[k]), "contract")
    require(row["모집공고일"] <= row["계약시작"] <= row["계약종료"], "contract")
    # LH counts can include advance winners missing in ApplyHome's model counts.
    # Verify the published project total and every full type code and high instead.
    parts = text.split(_TITLE)
    require(
        len(parts) == 2
        or (
            len(parts) == 3 and "사전청약당첨자외당첨자대상" in compact(parts[-2])[-35:]
        ),
        "table",
    )
    require("사전청약당첨자대상" not in compact(parts[-2])[-35:], "table")
    block = parts[-1].split("※", 1)[0]
    page = text[: text.rfind(_TITLE)].count("\f") + 1
    require(
        "단위:천원" in compact(block[:330])
        and block.count("기본형") == block.count("마이너스옵션")
        and 0 < block.count("기본형") <= 300,
        "layout",
    )
    types = {}
    for model in models:
        code = model.get("주택형", "").strip()
        token = re.fullmatch(r"0?(\d{2,3})\.\d{4}([A-Z])", code)
        require(
            token and code in block and model.get("모델번호") and model.get("분양가"),
            "model",
        )
        types[token[1] + token[2]] = model
    require(len(types) == len(models), "model")
    groups = []
    days = rates = None
    for pg, fragment in enumerate(block.split("\f"), page):
        if "기본형" not in fragment:
            continue
        header = fragment.split("기본형", 1)[0]
        if header.strip() or not days:
            this_days, this_rates = _calendar(header, row["계약시작"])
            require(not days or (this_days == days and rates == this_rates), "dates")
            days, rates = this_days, this_rates
        prev = 0
        for match in re.finditer(r"기본형([^\n]+)\n(.*?)마이너스옵션", fragment, re.S):
            prefix = fragment[prev : match.start()].splitlines()
            prev = match.end()
            labels = " ".join(prefix[-2:]) + " " + match[2]
            markers = re.findall(r"(?<![.\d])\b(\d{2,3}[A-Z](?:L|[1-9])?)\b", labels)
            floor = compact(
                re.sub(
                    r"\b(?:0?\d{2,3}\.\d{4}[A-Z]|\d{2,3}[A-Z](?:L|[1-9])?)\b",
                    "",
                    labels,
                )
            )
            numbers = re.findall(r"(\d{1,2})(?=층|~)", floor)
            require(1 <= len(numbers) <= 2, "floor")
            low = int(numbers[0])
            if not groups or low <= groups[-1]["last"]:
                groups.append({"markers": set(), "rows": []})
            g = groups[-1]
            g["last"] = low
            g["markers"].update(markers)
            label = str(low) + "층"
            if len(numbers) > 1:
                label += "~" + numbers[1] + "층"
            elif "최상층" in floor or "최고층" in floor:
                label += " 이상"
            values = match[1].split()
            require(
                len(values) == len(days) + 4
                and all(re.fullmatch(r"\d{1,3}(?:,\d{3})+", v) for v in values),
                "columns",
            )
            price, *dues = [int(v.replace(",", "")) * 1000 for v in values]
            require(sum(dues) == price and min(dues) > 0, "sum")
            # LH truncates installments to either 천원 or 십만원.
            for amount, rate in zip(dues[:-2], rates, strict=True):
                require(
                    any(
                        amount == price * rate // (100 * unit) * unit
                        for unit in (1000, 100000)
                    ),
                    "percentage",
                )
            amounts = dues[:-2] + [sum(dues[-2:])]
            names = (
                ["계약금"] + [f"중도금 {i + 1}회" for i in range(len(days))] + ["잔금"]
            )
            payments = [
                {"label": name, "due": day, "won": amount, "self_pay": False}
                for name, day, amount in zip(
                    names, ["계약일", *days, "입주 지정일"], amounts, strict=True
                )
            ]
            g["rows"].append(
                {"label": label, "page": pg, "price": price, "payments": payments}
            )
    require(sum(len(g["rows"]) for g in groups) == block.count("기본형"), "units")
    result = {}
    for group in groups:
        require(len(group["markers"]) == 1, "type_order")
        variant = group["markers"].pop()
        code = re.match(r"\d{2,3}[A-Z]", variant)[0]
        require(code in types, "model")
        number = types[code]["모델번호"]
        for opt in group["rows"]:
            opt["label"] = variant + " · " + opt["label"]
            result.setdefault(number, []).append(opt)
    require(len(result) == len(models), "model")
    for model in models:
        opts = result[model["모델번호"]]
        require(
            len({o["label"] for o in opts}) == len(opts)
            and max(o["price"] for o in opts) == model["분양가"] * 10000,
            "price",
        )
    return {
        "models": result,
        "page": page,
        "revision": revision,
        "contract": [row["계약시작"], row["계약종료"]],
        "fund": True,
        "excluded": {k: [] for k in result},
    }
