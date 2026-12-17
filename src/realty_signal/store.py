"""파싱 결과 캐시 — 대용량 엑셀을 매번 파싱하지 않도록 parquet 로 보관.

build(xlsx) → data/cache/long.parquet  (tidy long)
load()      → KBWeekly  (캐시에서 즉시 로드)
"""

from __future__ import annotations

import json
from datetime import date
from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd

from realty_signal import config
from realty_signal.ingest import kb_datahub, kb_supply, kb_weekly, locality, volume
from realty_signal.ingest.kb_weekly import KBWeekly

CACHE_DIR = Path("data/cache")
CACHE_FILE = CACHE_DIR / "long.parquet"
SUPPLY_FILE = CACHE_DIR / "supply.parquet"
CODES_FILE = CACHE_DIR / "codes.json"
IDENTITY_FILE = CACHE_DIR / "identity.json"
IDENTITY_VERSION = "kb-datahub-identity-v1"
LOCALITY_FILE = CACHE_DIR / "locality.parquet"
LOCALITY_MODEL_VERSION = "locality-complete-v2"
MACRO_FILE = CACHE_DIR / "macro.json"
VOLUME_FILE = CACHE_DIR / "volume.json"
V2_REAL_TRADE_DIR = CACHE_DIR / "v2_real_trade"


def _recent_months(n: int = 3) -> list[str]:
    """실거래 신고지연 감안, 직전 n개월 YYYYMM."""
    from realty_signal.time_kst import previous_months
    return previous_months(n)


def build_localities(out: Path = LOCALITY_FILE) -> "pd.DataFrame":
    """수도권 시군구 입지·가격 수집 → 저평가 랭킹 캐시 (느림: 수 분, 외부 API)."""
    config.load_env()
    if not (config.odsay_analysis_approved() and config.odsay_cache_approved()):
        return pd.DataFrame()  # 경로 분석·결과 저장 허가 전에는 새 캐시를 만들지 않는다
    codes = json.loads(CODES_FILE.read_text(encoding="utf-8")) if CODES_FILE.exists() else {}
    sg = {r: c for r, c in codes.items() if c and c.isdigit() and c[:2] in ("11", "41", "28")}
    rows = locality.build_localities(sg, _recent_months(3))
    df = pd.DataFrame(rows)
    if df.empty:
        return df  # 일시 장애로 기존 정상 캐시를 덮어쓰지 않는다
    df["자료검증버전"] = LOCALITY_MODEL_VERSION
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return df


def load_localities(cache: Path = LOCALITY_FILE) -> "pd.DataFrame":
    if not cache.exists() or not (config.odsay_analysis_approved() and config.odsay_cache_approved()):
        return pd.DataFrame()
    df = pd.read_parquet(cache)
    if "자료검증버전" not in df or "accessibility" not in df:
        return pd.DataFrame()  # 구 버전의 999분·0개 대체 점수는 표시하지 않는다
    return df[(df["자료검증버전"] == LOCALITY_MODEL_VERSION)
              & df["accessibility"].notna() & (df["accessibility"] > -900)]


def load_macro(cache: Path = MACRO_FILE) -> dict:
    return json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}


def build_volumes(out: Path = VOLUME_FILE) -> dict:
    """시군구별 월별 거래량 수집 → volume.json (느림: 수 분, 국토부)."""
    config.load_env()
    codes = json.loads(CODES_FILE.read_text(encoding="utf-8")) if CODES_FILE.exists() else {}
    vols = volume.build_volumes(codes, config.public_data_key(), months=24)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(vols, ensure_ascii=False), encoding="utf-8")
    return vols


def load_volumes(cache: Path = VOLUME_FILE) -> dict:
    return json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}


def _save(kb: KBWeekly, out: Path) -> KBWeekly:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out == CACHE_FILE:
        IDENTITY_FILE.unlink(missing_ok=True)  # 새 parquet와 기존 증명이 섞이지 않게 한다.
    kb.long.to_parquet(out, index=False)
    return kb


def _digest(path: Path) -> str:
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build(xlsx_path: str | Path, out: Path = CACHE_FILE) -> KBWeekly:
    """엑셀을 파싱해 parquet 캐시로 저장하고 KBWeekly 반환."""
    return _save(kb_weekly.load(xlsx_path), out)


def fetch(out: Path | None = None, with_supply: bool = True, *, not_before: date | None = None) -> KBWeekly:
    """Stage the complete release before replacing the previous verified cache."""
    out = out or CACHE_FILE
    kb = kb_datahub.fetch()
    if out == CACHE_FILE and (out.exists() or not_before is not None):
        previous = load(out) if out.exists() else None
        kb_datahub.validate_release(kb, previous=previous, not_before=not_before)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as folder:
        stage = Path(folder)
        prices, codes, identity = stage / "prices", stage / "codes", stage / "identity"
        kb.long.to_parquet(prices, index=False)
        codes.write_text(json.dumps(kb.codes, ensure_ascii=False), encoding="utf-8")
        if out == CACHE_FILE:
            manifest = {"version": IDENTITY_VERSION, "long_sha256": _digest(prices),
                        "codes_sha256": _digest(codes)}
            identity.write_text(json.dumps(manifest), encoding="utf-8")
        try:
            macro = kb_datahub.fetch_macro()
        except Exception:
            macro = None
        if macro:
            (stage / "macro").write_text(json.dumps(macro, ensure_ascii=False), encoding="utf-8")
        if with_supply and kb.codes:
            supply = kb_supply.fetch_supply(kb.codes)
            if not supply.empty:
                supply.to_parquet(stage / "supply", index=False)
        for src, dst in ((stage / "macro", MACRO_FILE), (stage / "supply", SUPPLY_FILE),
                         (codes, CODES_FILE), (prices, out), (identity, IDENTITY_FILE)):
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.replace(dst)
    return kb


def load(cache: Path = CACHE_FILE) -> KBWeekly:
    """캐시(parquet)에서 KBWeekly 로드. 없으면 안내."""
    if not cache.exists():
        raise FileNotFoundError(
            f"캐시 없음: {cache}. 먼저 `signal fetch` 또는 `signal build <xlsx>` 로 생성하세요."
        )
    codes = json.loads(CODES_FILE.read_text(encoding="utf-8")) if CODES_FILE.exists() else {}
    verified = False
    if cache == CACHE_FILE and IDENTITY_FILE.exists() and CODES_FILE.exists():
        try:
            proof = json.loads(IDENTITY_FILE.read_text(encoding="utf-8"))
            verified = (proof.get("version") == IDENTITY_VERSION
                        and proof.get("long_sha256") == _digest(cache)
                        and proof.get("codes_sha256") == _digest(CODES_FILE))
        except (OSError, ValueError, TypeError):
            verified = False
    return KBWeekly(long=pd.read_parquet(cache), codes=codes,
                    identity_verified=verified)


def load_supply(cache: Path = SUPPLY_FILE) -> pd.DataFrame:
    """입주물량 공급압력 캐시 로드 (없으면 빈 DataFrame)."""
    if not cache.exists():
        return pd.DataFrame(columns=["region", "future_units", "base_units", "supply_pressure"])
    return pd.read_parquet(cache)
