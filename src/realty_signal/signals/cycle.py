"""KB 주간 가격 흐름 기반의 지역 경기국면 추정.

현재 배지와 과거 밴드는 같은 26주 가격 모형을 사용한다. 매수심리는
보조 지표로만 표시하며, 가격이 보합이면 회복/상승을 단정하지 않는다.
"""

from __future__ import annotations

from datetime import date

from realty_signal.signals.freshness import kb_window
from realty_signal.time_kst import today_kst


def _dir(mom: float, up: float = 0.03, down: float = -0.03) -> str:
    return "상승" if mom >= up else "하락" if mom <= down else "보합"


def current_phase(kb, region: str = "서울", *, today: date | None = None) -> dict | None:
    sale = kb.series(region, "sale_change").dropna()
    if sale.empty:
        return None
    observations = _price_phases(sale)
    if not observations:
        return None
    bands = _merge_bands(observations)
    asof = sale.index[-1].date()
    window = kb_window(asof, today or today_kst())
    age_days = window["age_days"]
    if not window["current"]:
        return {"region": region, "phase": None, "status": "held",
                "observed_phase": bands[-1]["phase"], "asof": asof.isoformat(),
                "age_days": age_days,
                "reason": (f"KB 매매 자료의 마지막 관측일이 {asof.isoformat()}입니다. "
                           "새 주간 자료를 확인하기 전에는 현재 국면으로 표시하지 않습니다.")}
    bs = kb.series(region, "buyer_superiority").dropna()
    js = kb.series(region, "jeonse_supply").dropna()
    # A companion metric from a different KB week is not a current observation.
    if not bs.empty and bs.index[-1].date() != asof:
        bs = bs.iloc[0:0]
    if not js.empty and js.index[-1].date() != asof:
        js = js.iloc[0:0]

    mom = float(sale.tail(8).mean())                     # 최근 8주 매매 모멘텀
    prev = float(sale.tail(16).head(8).mean()) if len(sale) >= 16 else mom
    accel = round(mom - prev, 3)
    price_dir = _dir(mom)

    bs_now = float(bs.tail(4).mean()) if not bs.empty else None
    bs_prev = float(bs.tail(12).head(4).mean()) if len(bs) >= 12 else bs_now
    demand_dir = "회복" if (bs_now is not None and bs_prev is not None and bs_now > bs_prev + 2) else \
                 "둔화" if (bs_now is not None and bs_prev is not None and bs_now < bs_prev - 2) else "보합"
    jsv = round(float(js.tail(4).mean()), 1) if not js.empty else None

    phase = bands[-1]["phase"]
    # The UI must distinguish the latest price direction from a smoothed band.
    latest = observations[-1][1]
    first = len(observations) - 1
    while first and observations[first-1][1] == latest:
        first -= 1

    reasons = [
        "국면은 아파트 매매가격 변동률의 최근 26회 평균을 직전 기간과 비교합니다. 거래 건수는 포함하지 않습니다.",
        f"단기 매매 모멘텀 {price_dir} (최근 8주 평균 {mom:+.2f}%, 직전 대비 {accel:+.2f}%p)",
        f"보조 매수심리(매수우위) {demand_dir}" + (f" — 현재 {bs_now:.0f}" if bs_now is not None else " (자료 없음)"),
    ]
    if jsv is not None:
        reasons.append(f"전세수급 {jsv:.0f} ({'전세난' if jsv >= 170 else '타이트' if jsv >= 140 else '보통' if jsv >= 100 else '공급우위'})")

    return {
        "region": region, "phase": phase, "status": "ready", "reasons": reasons,
        "latest_price_phase": {"phase": latest, "since": observations[first][0].date().isoformat(),
                               "count": len(observations) - first},
        "phase_basis": {"recent": round(float(sale.tail(26).mean()), 3),
                        "previous": round(float(sale.iloc[-52:-26].mean()), 3),
                        "previous_count": len(sale.iloc[-52:-26])},
        "price": {"dir": price_dir, "mom": round(mom, 3), "accel": accel,
                  "weekly": [{"date": day.date().isoformat(), "change": round(float(value), 3)}
                             for day, value in sale.tail(12).items()]},
        "demand": {"dir": demand_dir, "now": round(bs_now) if bs_now is not None else None},
        "jeonse": jsv,
        "asof": asof.isoformat(), "next_release": window["next_release"],
    }


def cycle_history(kb, region: str = "서울") -> list[dict]:
    """매매 모멘텀·가속도 기반 국면 밴드. 현재 배지도 이 마지막 밴드를 사용한다.

    가격만으로 산출(지역별 고유) → 지역마다 곡선이 다름. 잡음 방지 위해 26개 관측 평활 + 짧은 밴드 반복 병합.
    """
    sale = kb.series(region, "sale_change").dropna()
    return _merge_bands(_price_phases(sale))


def _price_phases(sale) -> list[tuple]:
    import pandas as pd
    if len(sale) < 38:
        return []
    # 매크로 사이클용 평활 — 26개 주간 관측 모멘텀 방향×가속으로 판정해 상승↔후퇴 잔파동 억제
    mom = sale.rolling(26, min_periods=12).mean()
    prev = mom.shift(26)
    seq = []
    for d in sale.index:
        m, p = mom.get(d), prev.get(d)
        if m is None or p is None or pd.isna(m) or pd.isna(p):
            continue
        # 작은 변화는 방향이 아니라 관망으로 둔다. 0과 양수/음수의 경계에서
        # 관찰 노이즈가 자동 매수 신호로 승격되는 것을 막는다.
        if abs(m) < 0.03:
            phase = "관망"
        elif m >= 0.03:
            phase = "후퇴기" if m - p < -0.02 else "상승기"
        else:
            phase = "회복기" if m - p > 0.02 else "침체기"
        seq.append((d, phase))
    return seq


def _merge_bands(seq) -> list[dict]:
    # 연속 동일 국면 병합
    bands = []
    for d, ph in seq:
        if bands and bands[-1]["phase"] == ph:
            bands[-1]["end"] = str(d.date()); bands[-1]["_n"] += 1
        else:
            bands.append({"start": str(d.date()), "end": str(d.date()), "phase": ph, "_n": 1})
    # 짧은 밴드(<20주 ≈ 5개월) 를 반복적으로 직전 밴드에 흡수 → 매크로 국면만 남김
    changed = True
    while changed and len(bands) > 1:
        changed = False
        merged = []
        for i, b in enumerate(bands):
            # 같은 국면 인접 → 합치고, 짧은(<20주) 밴드 → 직전에 흡수(직전 국면 유지)
            recent_neutral = i == len(bands) - 1 and b["phase"] == "관망" and b["_n"] >= 4
            if merged and (merged[-1]["phase"] == b["phase"] or
                           (b["_n"] < 20 and not recent_neutral)):
                merged[-1]["end"] = b["end"]; merged[-1]["_n"] += b["_n"]; changed = True
            else:
                merged.append(b)
        bands = merged
    for b in bands:
        b.pop("_n", None)
    return bands
