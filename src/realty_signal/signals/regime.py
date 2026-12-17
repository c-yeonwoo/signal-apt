"""국토부 전용 평단가 순위별 KB 가격 변화. 실제 자금 이동이나 매도 시점을 추론하지 않는다.

기존 수도권 판정의 호환 필드는 compute_regime에만 남긴다. 서비스는 독립적인
권역별 가격 경고와 수도권 기준 지역 가격대를 사용한다.
"""

from __future__ import annotations

import math

_METRO = ("11", "41", "28")  # 서울·경기·인천
_TIERS = ("A", "B", "C", "D", "E")  # A=최상급 … E=최하급
_LO = ("D", "E")                   # 끝물 주도·막차 후보
_HI = ("A", "B")
# 계단 한 칸이 노이즈로 뒤집히지 않게 최소 상승폭(%p, 8주 누적)
_STEP_EPS = 0.05
# 수도권 시군구 풀이 이보다 작으면 5분위가 불안정
_MIN_METRO = 30  # 5분위 안정 하한(정상 수도권 ~80)
# E급 중간 평단가(만/평) 상한 — 정상 E는 연천·가평·포천대(~500–1600).
# 이보다 크면 외곽이 빠진 채 수원·서울 중저가가 E/D로 밀려 끝물이 거짓 양성됨.
_E_MEDIAN_MAX = 2000


def _linfit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return (sxy / sxx) if sxx else 0.0


def _assign_tiers(rows: list) -> None:
    """평단가 순위 5분위 — 싼 쪽 E, 비싼 쪽 A. 빈 구간 없도록 순위 기반."""
    ranked = sorted(rows, key=lambda r: r["price"])
    n = len(ranked)
    for i, r in enumerate(ranked):
        q = min(4, (i * 5) // n)          # 0=최저가 … 4=최고가
        r["급지"] = "EDCBA"[q]


def _tier_avgs(rows: list) -> list[dict]:
    out = []
    for t in _TIERS:
        xs = [r["rise"] for r in rows if r["급지"] == t]
        if not xs:
            continue
        out.append({"급지": t, "avg_rise": round(sum(xs) / len(xs), 2), "n": len(xs)})
    return out


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[len(s) // 2]


def _ladder_stats(tier_avgs: list[dict]) -> tuple[int, int, float | None]:
    """A→E 방향 상승 계단·하락 계단 수, Spearman-ish corr(급지순위, 상승률)."""
    if len(tier_avgs) < 3:
        return 0, 0, None
    vals = [t["avg_rise"] for t in tier_avgs]
    ascents = sum(1 for i in range(len(vals) - 1) if round(vals[i + 1] - vals[i], 2) > _STEP_EPS)
    descents = sum(1 for i in range(len(vals) - 1) if round(vals[i] - vals[i + 1], 2) > _STEP_EPS)
    n = len(vals)
    mx = (n - 1) / 2
    my = sum(vals) / n
    sxx = sum((i - mx) ** 2 for i in range(n))
    sxy = sum((i - mx) * (v - my) for i, v in enumerate(vals))
    corr = (sxy / sxx) if sxx else 0.0
    return ascents, descents, round(corr, 3)


def _sample_skewed(rows: list) -> tuple[bool, float | None, str | None]:
    """외곽 누락으로 E/D가 중저가 도시로 채워졌는지."""
    if len(rows) < _MIN_METRO:
        return True, None, f"수도권 {len(rows)}곳만 확보(최소 {_MIN_METRO})."
    e_med = _median([r["price"] for r in rows if r["급지"] == "E"])
    if e_med is not None and e_med > _E_MEDIAN_MAX:
        return True, e_med, (
            f"E급 중간 평단가 {e_med:.0f}만/평(정상 ≤{_E_MEDIAN_MAX}). "
            "외곽 시군구가 빠져 수원·서울 중저가가 최하급으로 잡혔을 수 있어요."
        )
    return False, e_med, None


def compute_regime(kb, loc_df, codes: dict, window: int = 8) -> dict:
    """기존 연구용 수도권 계산 인터페이스."""
    if loc_df is None or loc_df.empty:
        return {}
    rows = []
    for _, lr in loc_df.iterrows():
        region = lr["region"]
        code = codes.get(region, "") or ""
        if code[:2] not in _METRO or not lr.get("price"):
            continue
        s = kb.series(region, "sale_change")
        if s.empty:
            continue
        rows.append({"region": region, "price": float(lr["price"]),
                     "rise": round(float(s.tail(window).sum()), 2)})
    return classify(rows, window=window)


def classify(rows: list[dict], *, window=8, seoul=False) -> dict:
    """Classify a single scope. Never mutate another scope's ranks."""
    rows = [r.copy() for r in rows]
    if seoul and len(rows) != 25:
        return {}
    if len(rows) < 15:
        return {}

    _assign_tiers(rows)
    tier_avgs = _tier_avgs(rows)
    ascents, descents, ladder_corr = _ladder_stats(tier_avgs)
    steps = max(len(tier_avgs) - 1, 1)
    if seoul:
        # Seoul has exactly 25 districts. The metropolitan outskirts cap is inapplicable.
        skewed, e_med, skew_note = False, _median([r["price"] for r in rows if r["급지"] == "E"]), None
    else:
        skewed, e_med, skew_note = _sample_skewed(rows)

    beta = _linfit([math.log(r["price"]) for r in rows], [r["rise"] for r in rows])
    lo = [r["rise"] for r in rows if r["급지"] in _LO]
    hi = [r["rise"] for r in rows if r["급지"] in _HI]
    gap = (sum(lo) / len(lo)) - (sum(hi) / len(hi)) if lo and hi else 0.0
    lo_avg = round(sum(lo) / len(lo), 2) if lo else None
    hi_avg = round(sum(hi) / len(hi), 2) if hi else None

    av = {t["급지"]: t["avg_rise"] for t in tier_avgs}
    e_gt_a = (av.get("E") is not None and av.get("A") is not None
              and round(av["E"] - av["A"], 2) > _STEP_EPS)

    if skewed:
        # 급지가 거짓말하는 상태 — 끝물/주의·막차 금지
        phase, color = "급지 표본 주의", "yellow"
        endgame, late = False, False
    elif gap > 0 and e_gt_a and descents == 0 and ascents >= 3:
        phase, color = "끝물(매도 경고)", "red"
        endgame, late = True, True
    elif gap > 0 and e_gt_a and descents <= 1 and ascents >= 2:
        phase, color = "하급지 순환(끝물 주의)", "orange"
        endgame, late = False, True
    elif descents >= 3 and ascents <= 1 and gap <= 0:
        phase, color = "상급지 주도", "green"
        endgame, late = False, False
    else:
        phase, color = "광역 확산", "yellow"
        endgame, late = False, False

    rises = sorted(r["rise"] for r in rows)
    thr = rises[int(len(rises) * 0.8)]
    for r in rows:
        r["막차"] = bool(late and r["급지"] in _LO and r["rise"] >= thr)

    # 표본 이상일 때도 계단·주도 지역을 펼쳐 보여 '왜 보류인지' 설명
    evidence = _evidence(rows, window, lo_avg, hi_avg, tier_avgs) if (late or skewed) else {}
    if skewed and evidence is not None:
        evidence["quality"] = "skewed"
        evidence["quality_note"] = skew_note

    desc = _desc(phase, ascents, gap, tier_avgs, skew_note)

    return {
        "phase": phase, "color": color, "endgame": endgame,
        "lower_mean": lo_avg, "upper_mean": hi_avg, "rotation_pattern": late,
        "beta": round(beta, 2), "gap": round(gap, 2), "window": window,
        "ascents": ascents, "descents": descents,
        "ladder_corr": ladder_corr, "ladder_steps": steps,
        "tier_avgs": tier_avgs,
        "n_regions": len(rows),
        "e_median_price": round(e_med) if e_med is not None else None,
        "quality": "skewed" if skewed else "ok",
        "quality_note": skew_note,
        "desc": desc,
        "evidence": evidence,
        "regions": {r["region"]: {"급지": r["급지"], "평단가": round(r["price"]),
                                  "rise": r["rise"], "막차": r["막차"]} for r in rows},
    }


def _evidence(rows: list, window: int, lo_avg: float | None, hi_avg: float | None,
              tier_avgs: list[dict]) -> dict:
    """끝물 판단 근거 — 급지 계단 + D·E 주도 지역 + A급 참고."""
    drivers = sorted(
        (r for r in rows if r["급지"] in _LO),
        key=lambda r: (-int(r["막차"]), -r["rise"]),
    )[:5]
    anchors = sorted(
        (r for r in rows if r["급지"] == "A"),
        key=lambda r: -r["price"],
    )[:3]
    return {
        "window": window,
        "하급지평균": lo_avg,   # D·E
        "상급지평균": hi_avg,   # A·B
        "ladder": tier_avgs,
        "drivers": [
            {"region": r["region"], "급지": r["급지"], "rise": r["rise"],
             "평단가": round(r["price"]), "막차": r["막차"]}
            for r in drivers
        ],
        "상급지참고": [
            {"region": r["region"], "급지": r["급지"], "rise": r["rise"],
             "평단가": round(r["price"])}
            for r in anchors
        ],
    }


def _desc(phase: str, ascents: int, gap: float, tier_avgs: list[dict],
          skew_note: str | None = None) -> str:
    if skew_note:
        return skew_note
    return f"하위 40%와 상위 40%의 매매가격 변동률 차이는 {gap:+.2f}%p입니다."


def warning(result: dict, volume: dict | None) -> dict:
    """A warning is a comparison of observations, never a purchase grade."""
    if not result or result["quality"] != "ok":
        return {"level": None, "label": "비교 보류"}
    bands = result["tier_avgs"]
    falling = bands[0]["avg_rise"] < 0
    thin = volume["ratio"] < .8 if volume is not None else None
    # Relative resilience in a widespread decline is not a lower-tier rally.
    rotating = result["rotation_pattern"] and result["lower_mean"] > 0
    level = 0
    if rotating:
        level = 1
        if result["endgame"]:
            level = 3 if falling and thin else 2
    return {"level": level, "label": ("역전 없음", "순환 관찰", "역전 주의", "복합 경고")[level],
            "upper_falling": falling, "volume_low": thin, "lower_rising": result["lower_mean"] > 0}
