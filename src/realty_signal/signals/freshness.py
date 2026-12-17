"""KB 주간 통계의 조사일과 다음 정기 공표일을 구분한다."""

from datetime import date, timedelta

MAX_KB_OBSERVATION_AGE_DAYS = 8  # 비정기 기준일은 종전 기준 유지


def kb_window(asof: date, today: date) -> dict:
    # KB 데이터허브 안내서 p.34: 월요일 조사, 금요일 발표.
    # 다음 주 금요일(KST)부터는 새 관측을 확인한 뒤에만 판정한다.
    release = asof + timedelta(days=11) if asof.weekday() == 0 else None
    limit = (release - asof).days - 1 if release else MAX_KB_OBSERVATION_AGE_DAYS
    age = (today - asof).days
    return {"asof": asof.isoformat(), "age_days": age, "max_age_days": limit,
            "release_day": today == release,
            "next_release": release.isoformat() if release else None, "current": 0 <= age <= limit}
