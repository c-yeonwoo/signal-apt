"""Conservative, offline reader for positional ApplyHome PDF payment tables.

The provider sells units by *model*, not by area alone. A merged type cell may
sit halfway through its rows. Partition by published unit counts, then verify
the printed type, per-model high, contract window and all installment totals.
"""

import re
import unicodedata
from dataclasses import dataclass

from realty_signal.services.presale_schedule import valid_day

_MONEY = re.compile(r"(?<![\d,.-])\d{1,3}(?:,\d{3}){1,3}(?![\d,])")
_DAY = re.compile(r"(?<!\d)(20\d{2})[-.](\d\d)[-.](\d\d)(?!\d)")
_TITLE = re.compile(
    r"^[■▣●※▶□]*(기존|변경전|정정전|변경후|정정후|변경|정정)?(?:공급금액(?:표|및납부일정)|분양가격납부조건등안내)"
)
_FLOOR = re.compile(r"(?:\d{1,3}층,\s*)*\d{1,3}(?:\s*[~-]\s*\d{1,3})?층(?:\s*이상|\([^)]{1,14}\))?")
_UNIT = re.compile(r"(\d{3,4})동\s*(\d{2,4})호|(\d{3,4})-(\d{3,4})(?!층)")
_TYPE = re.compile(r"^(?:PH)?0*(\d{2,3})(?:\.\d{4})?([A-Z]{0,2})(?=\s|$)")
_LIMIT = 300


class Unverified(ValueError):
    """Only a short, controlled reason may leave this parser."""


def require(condition, reason):
    if not condition:
        raise Unverified(reason)


def compact(text):
    return re.sub(r"\s+", "", text)


def dates(text):
    return ["-".join(m.groups()) for m in _DAY.finditer(text)]


def _identity(text, row):
    def normalized(s):
        s = re.sub(r"무순위\s*\(사후\)|임의공급|^\[정정(?:공고)?\]", "", s)
        return re.sub(r"[\s()[\]·,.-]", "", s)

    name = normalized(row["단지명"])
    require(name and name in normalized(text[:4500]), "identity")
    require(re.search(r"(?<!\d)" + re.escape(row["관리번호"]) + r"(?!\d)", text), "identity")
    start, end = row.get("계약시작"), row.get("계약종료")
    dates_text = re.sub(r"[ \t]+", "", text)
    days = set(dates(dates_text))
    require(valid_day(start) and valid_day(end) and start <= end and {start, end} <= days, "contract")
    # Both ends must occur together near contract wording, not merely
    # somewhere in the PDF (e.g. in a preceding application window).
    flat = compact(text).replace(".", "-")
    require(
        any(
            (
                "계약" in flat[max(0, m.start() - 360) : m.end() + 90]
                and end in flat[m.start() : m.end() + 210]
            )
            for m in re.finditer(re.escape(start), flat)
        ),
        "contract",
    )
    heading = flat[:520].replace("-", ".")
    require(not re.search(r"모집공고(?:를)?(?:취소|철회)|취소공고", heading), "withdrawn")
    corrected = "정정" in heading or bool(row.get("정정대상")) or "정정" in row["단지명"]
    if not corrected:
        return None
    # Do not infer the correction date from the original posting date.
    match = re.search(
        r"(20\d\d\.\d\d\.\d\d)\.?(?:\([월화수목금토일]\))?(?:자|일자)로[^0-9]{0,18}정정(?:공고)?(?:합니다|함)",
        heading,
    )
    revision = match[1].replace(".", "-") if match else None
    if revision:
        require(valid_day(revision) and revision >= (row.get("모집공고일") or ""), "revision")
    return revision or "일자 확인"


@dataclass
class Line:
    page: int
    prefix: str
    label: str
    units: int
    price: int
    payments: list[int]
    disputed: bool = False


def _money(line):
    hits = list(_MONEY.finditer(line))
    if len(hits) < 3:
        return None
    values = [int(m[0].replace(",", "")) for m in hits]
    if max(values) < 10_000_000:
        return None
    # Reject missing/split columns, non-won text and ambiguous totals.
    require(len(values) <= 26, "columns")
    totals = [i for i in range(len(values) - 2) if values[i] == sum(values[i + 1 :])]
    require(len(totals) == 1 and min(values[totals[0] + 1 :]) > 0, "sum")
    i = totals[0]
    require(not re.search(r"[^\s원]", _MONEY.sub("", line[hits[i].start() :])), "columns")
    return line[: hits[0].start()].strip(), values[i], values[i + 1 :]


def _unit(prefix, header):
    floors = _FLOOR.findall(prefix)
    if floors:
        units = re.search(r"\s(\d{1,4})$", prefix)
        require(units and "세대" in header, "units")
        return compact(floors[-1]), int(units[1])
    if m := _UNIT.search(prefix):
        return m[0], 1
    if "호실" in header:
        unit = re.search(r"\b(\d{3,4})$", prefix)
        require(unit, "units")
        return unit[1] + "호", 1
    if "동호" in header and (m := re.search(r"\b(\d{3,4})\s+(\d{3,4})$", prefix)):
        return f"{m[1]}동 {m[2]}호", 1
    if "층" in header and (m := re.search(r"(?:^|\s)(\d{1,2})\s+(\d{1,4})$", prefix)):
        return m[1] + "층", int(m[2])
    raise Unverified("units")


def _schedule(lines, values):
    """Return (role, source deadline, self-funded) in printed column order."""
    h = compact(" ".join(lines))
    require(all(k in h for k in ("계약금", "계약시", "잔금", "원")), "header")
    require(not any(k in h for k in ("천원", "만원", "외별도")), "layout")
    positions = sorted((m.start(), "-".join(m.groups())) for line in lines for m in _DAY.finditer(line))
    days = [d for _, d in positions]
    require(all(valid_day(d) for d in days) and days == sorted(days), "dates")
    balance = "입주 지정일" if re.search(r"입주.{0,180}지정(?:일|기간)", h) else None
    if "입주시" in h:
        balance = "입주 지정일"
    if "선도래일" in h:
        require("종료일또는" in h and "입주일중" in h, "balance")
        balance = "입주일과 지정기간 종료일 중 이른 날"
    if "2차계약금납부후" in h:
        require(
            "2개월이내" in h and "15일이내" in h and len(values) == 4 and balance and not days, "relative"
        )
        return [
            ("계약금 1차", "계약일", False),
            ("계약금 2차", "계약 후 15일 이내", False),
            ("중도금 1회", "2차 계약금 납부 후 2개월 이내", False),
            ("잔금", balance, False),
        ]
    second = None
    if "계약후" in h or "계약일로부터" in h:
        if "30일" in h:
            relative = "계약 후 30일 이내"
        elif "1개월" in h:
            relative = "계약 후 1개월"
        else:
            raise Unverified("relative")
        if len(values) == 2:
            balance = relative
        else:
            second = relative
            if "계약후3개월" in h:
                balance = "계약 후 3개월"
    elif "계약금2차" in h and days:
        second = days.pop(0)
        positions.pop(0)
    if not balance and days and "까지" in h:
        balance = days.pop()
        positions.pop()
    require(balance, "balance")
    rounds = len(values) - 2 - int(bool(second))
    # Some tables merge rounds 1 and 2 into one date cell. Accept only an
    # explicit pair or a date centered between the first two printed headings.
    if rounds == 6 and len(days) == 5:
        headings = [(int(m[1]), m.start() + 3) for line in lines for m in re.finditer(r"(\d)회\s*\(10%\)", line)]
        require([i for i, _ in headings] == list(range(1, 7)) and "자납" not in h, "dates")
        centers = [pos for _, pos in headings]
        require(
            abs(positions[0][0] + 5 - (centers[0] + centers[1]) / 2) <= 3
            and all(abs(pos + 5 - x) <= 4 for (pos, _), x in zip(positions[1:], centers[2:], strict=True)),
            "dates",
        )
        days.insert(0, days[0])
    require(rounds == len(days) and (("중도금" in h) == bool(rounds)), "dates")
    own = set()
    for line in lines:
        for mark in re.finditer("자납", line):
            near = [i for i, (pos, _) in enumerate(positions) if abs(pos + 4 - mark.start()) <= 5]
            require(len(near) == 1, "self_pay")
            own.add(near[0])
    sequence = [("계약금 1차" if second else "계약금", "계약일", False)]
    if second:
        sequence.append(("계약금 2차", second, False))
    sequence.extend((f"중도금 {i + 1}회", d, i in own) for i, d in enumerate(days))
    sequence.append(("잔금", balance, False))
    return sequence


def _groups(models, lines, markers, text):
    """Model order is established by printed type labels, not API ordering."""
    types = {}
    for model in models:
        m = _TYPE.fullmatch((model.get("주택형") or "").strip())
        require(m and model.get("모델번호") and model.get("분양가"), "model")
        code = str(int(m[1])) + m[2]
        require(code not in types, "ambiguous_type")
        types[code] = model
    ordered = []
    for offset, token in markers:
        for code, model in types.items():
            if (
                token != code
                and token.startswith(code)
                and re.search(re.escape(model["주택형"].strip()) + r"\s+" + re.escape(token) + r"\s", text)
            ):
                token = code
                break
        if token in types and (not ordered or ordered[-1][0] != token):
            ordered.append((token, offset))
    require(len(ordered) == len(types) and set(t for t, _ in ordered) == set(types), "type_order")
    start = 0
    for code, offset in ordered:
        model = types[code]
        require(model.get("일반공급") is not None, "units")
        units = model["일반공급"] + (model.get("특별공급") or 0)
        end = start
        while units > 0 and end < len(lines):
            units -= lines[end].units
            end += 1
        require(units == 0 and start < end and start <= offset <= end, "units")
        group = lines[start:end]
        require(max(line.price for line in group) // 10000 == model["분양가"], "price")
        yield model["모델번호"], group
        start = end
    require(start == len(lines), "units")


def _table(pages, start, stop, models, row, text):
    header, lines, markers = [], [], []
    for pg, idx, raw in pages[start:stop]:
        # A price table can continue across pages, but never into an options table.
        if lines and (
            re.match(r"^\s*[※■●▣•]", raw)
            or re.search(r"발코니\s*확장|추가\s*선택품목|유의사항|납부계좌", raw)
        ):
            break
        if not lines and idx != pages[start][1] and len(header) > 24:
            break
        money = _money(raw)
        if not lines and not money:
            header.append(raw)
            continue
        if not money and pg != lines[-1].page and idx > 7:
            break
        prefix = money[0] if money else raw.strip()
        if m := _TYPE.match(prefix):
            markers.append((len(lines), str(int(m[1])) + m[2]))
        if not money:
            continue
        require(len(lines) < _LIMIT, "size")
        label, units = _unit(prefix, compact(" ".join(header)))
        require(units > 0, "units")
        lines.append(Line(pg, prefix, label, units, money[1], money[2]))
    require(lines and sum(line.units for line in lines) == row.get("총세대"), "units")
    h = compact(" ".join(header))
    if "융자금" in h:
        require(
            "융자금제외융자금" in h and "주택도시기금" in h and all(len(line.payments) == 9 for line in lines),
            "fund",
        )
        for line in lines:
            line.payments[-2:] = [sum(line.payments[-2:])]
    schedule = _schedule(header, lines[0].payments)
    rates = re.findall(r"(\d+)(?:차|회)\((\d+)%\)", h)
    for line in lines:
        require(len(line.payments) == len(schedule), "columns")
        for role in ("계약금", "중도금", "잔금"):
            vals = [v for (key, _, _), v in zip(schedule, line.payments, strict=True) if key.startswith(role)]
            if match := re.search(role + r"\((\d+)%\)", h):
                # A printed percentage can be truncated to whole 만원, with
                # the remainder in the balance. Never reconstruct the money.
                expected = line.price * int(match[1])
                actual = sum(vals) * 100
                if not (
                    abs(actual - expected) < 100
                    or (
                        actual % 1000000 == 0
                        and (
                            0 <= expected - actual < 1000000
                            if role != "잔금"
                            else 0 <= actual - expected < 2000000
                        )
                    )
                ):
                    line.disputed = True
            if rates and (role == "중도금" if "중도금" in h else role == "계약금"):
                require(
                    len(vals) == len(rates) and all(int(idx) == i for i, (idx, _) in enumerate(rates, 1)),
                    "columns",
                )
                if any(
                    abs(v * 100 - line.price * int(rate)) >= 100
                    for v, (_, rate) in zip(vals, rates, strict=True)
                ):
                    line.disputed = True
    require(all(d >= row["계약시작"] for _, d, _ in schedule if valid_day(d)), "dates")
    result = {}
    for number, group in _groups(models, lines, markers, text):
        options = []
        for line in group:
            label = line.label
            if sum(x.label == label for x in group) > 1:
                label += f" · 표 {lines.index(line) + 1}행"
            options.append(
                {
                    "disputed": line.disputed,
                    "label": label,
                    "price": line.price,
                    "page": line.page,
                    "payments": [
                        {"label": role, "due": day, "self_pay": own, "won": value}
                        for (role, day, own), value in zip(schedule, line.payments, strict=True)
                    ],
                }
            )
        result[number] = options
    require(len(result) == len(models), "model")
    return result


def parse(text, row, models):
    """Require full coverage and check revisions before quarantining inconsistent rows."""
    text = unicodedata.normalize("NFC", text)
    require(
        len(text) <= 2_000_000
        and all(len(line) <= 4000 for line in text.splitlines())
        and models
        and not row.get("공고취소")
        and not row.get("stale"),
        "source",
    )
    revision = _identity(text, row)
    lines = [
        (p, i, line)
        for p, page in enumerate(text.split("\f")[:25], 1)
        for i, line in enumerate(page.splitlines())
    ]
    starts = [(j, m[1]) for j, (_, _, line) in enumerate(lines) if (m := _TITLE.match(compact(line)))]
    require(starts and len(starts) <= 5, "table")
    changed = any(kind in ("변경후", "정정후", "변경", "정정") for _, kind in starts)
    require(changed or not any(k in ("기존", "변경전", "정정전") for _, k in starts), "revision")
    candidates = []
    for i, (start, kind) in enumerate(starts):
        if kind in ("기존", "변경전", "정정전"):
            continue
        stop = starts[i + 1][0] if i + 1 < len(starts) else len(lines)
        result = _table(lines, start, stop, models, row, text)
        candidates.append((result, lines[start][0]))
    require(candidates, "revision")

    def amounts(result):
        return {k: [(v["label"], v["price"], v["payments"]) for v in group] for k, group in result.items()}

    require(all(amounts(r) == amounts(candidates[0][0]) for r, _ in candidates), "revision")
    result, page = candidates[-1]
    # Quarantine only after verifying full coverage against every model.
    # The dropped rows can no longer influence any budget classification.
    excluded = {k: [v["label"] for v in entries if v["disputed"]] for k, entries in result.items()}
    result = {k: [v for v in entries if not v["disputed"]] for k, entries in result.items()}
    require(any(result.values()), "percentage")
    return {
        "excluded": excluded,
        "fund": "주택도시기금" in compact(text) and "융자금제외융자금" in compact(text),
        "models": result,
        "page": page,
        "revision": revision,
        "contract": [row["계약시작"], row["계약종료"]],
    }
