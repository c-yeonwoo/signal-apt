"""SQLite 통합 저장소 (data/cache/app.db).

저장 전략 분리:
  - parquet  : 분석 시계열 (KB 주간 long, 입주물량 supply, 저평가 locality)
  - JSON     : 소형 파생·휘발성 (codes, macro, volume, quicksale)
  - SQLite   : 키-값/대용량/외부조회 캐시 ← 이 파일
      geocode        주소·단지명 → 좌표 (Nominatim 캐시)
      region_geo     시군구 → 중심좌표
      redev_progress 서울 정비사업 추진경과 (≈3만 행, sgg5 인덱스)
      building       건축물대장 표제부 (지번 키, 외부조회 캐시)

기존 파일(geocode.db, region_geo.json, redev_progress.json)은 최초 접속 시 자동 이관.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

DB = Path("data/cache/app.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS geocode(q TEXT PRIMARY KEY, lat REAL, lng REAL, ts INTEGER);
CREATE TABLE IF NOT EXISTS region_geo(region TEXT PRIMARY KEY, lat REAL, lng REAL, ts INTEGER);
CREATE TABLE IF NOT EXISTS redev_progress(biz TEXT, sgg5 TEXT, stage TEXT, cd INTEGER, day TEXT);
CREATE INDEX IF NOT EXISTS ix_redev_sgg ON redev_progress(sgg5);
CREATE TABLE IF NOT EXISTS building(k TEXT PRIMARY KEY, vlrat REAL, bcrat REAL,
    useapr TEXT, hhld INTEGER, floors INTEGER, ts INTEGER);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE, pwhash TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, uid INTEGER, ts INTEGER);
CREATE TABLE IF NOT EXISTS telegram_link_codes(
    uid INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(name TEXT PRIMARY KEY, owner TEXT,
    lease_until REAL DEFAULT 0, due_at REAL DEFAULT 0, last_success REAL,
    last_attempt REAL, failures INTEGER DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS job_runs(
    owner TEXT PRIMARY KEY, name TEXT NOT NULL, started REAL NOT NULL, finished REAL, outcome TEXT NOT NULL, reason TEXT);
CREATE INDEX IF NOT EXISTS ix_job_runs_started ON job_runs(started);
CREATE INDEX IF NOT EXISTS ix_job_runs_active ON job_runs(name) WHERE outcome='running';
CREATE TABLE IF NOT EXISTS auth_budget(k BLOB PRIMARY KEY, attempts INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_auth_budget_expiry ON auth_budget(expires);
CREATE TABLE IF NOT EXISTS profile(uid INTEGER PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS favorites(uid INTEGER, kind TEXT, key TEXT, label TEXT, ts INTEGER,
    PRIMARY KEY(uid, kind, key));
CREATE TABLE IF NOT EXISTS listing_watch(uid INTEGER NOT NULL, key TEXT NOT NULL,
    kind TEXT NOT NULL, name TEXT NOT NULL, region TEXT, saved_price REAL,
    created_at INTEGER NOT NULL, PRIMARY KEY(uid, key));
CREATE TABLE IF NOT EXISTS listing_watch_complex_link(
    uid INTEGER NOT NULL, listing_key TEXT NOT NULL, complex_key TEXT NOT NULL,
    owns_favorite INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(uid, listing_key));
CREATE INDEX IF NOT EXISTS ix_listing_watch_complex_link ON listing_watch_complex_link(uid, complex_key);
CREATE TABLE IF NOT EXISTS listing_locality(
    uid INTEGER NOT NULL, listing_key TEXT NOT NULL, dong TEXT NOT NULL,
    updated_at INTEGER NOT NULL, PRIMARY KEY(uid, listing_key));
CREATE TABLE IF NOT EXISTS listing_entrance(uid INTEGER NOT NULL, listing_key TEXT NOT NULL,
    lat REAL NOT NULL, lng REAL NOT NULL, ts INTEGER NOT NULL,
    PRIMARY KEY(uid, listing_key));
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS news(link TEXT PRIMARY KEY, title TEXT, descr TEXT,
    source TEXT, topic TEXT, pubdate TEXT, ts INTEGER);
CREATE INDEX IF NOT EXISTS ix_news_ts ON news(ts);
CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT, category TEXT, region TEXT, tags TEXT, source TEXT, eff_date TEXT, body TEXT, ts INTEGER);
CREATE INDEX IF NOT EXISTS ix_policy_ts ON policy(ts);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER, name TEXT, props TEXT, ts INTEGER);
CREATE INDEX IF NOT EXISTS ix_events_name_ts ON events(name, ts);
CREATE INDEX IF NOT EXISTS ix_events_uid_ts ON events(uid, ts);
CREATE TABLE IF NOT EXISTS nbhd_snap(uid INTEGER, region TEXT, week TEXT, data TEXT, ts INTEGER,
    PRIMARY KEY(uid, region, week));
CREATE INDEX IF NOT EXISTS ix_nbhd_snap_uid_region ON nbhd_snap(uid, region, ts);
CREATE TABLE IF NOT EXISTS imjang_visit(id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER, region TEXT, cx TEXT, visited TEXT, checks TEXT, memo TEXT,
    verdict TEXT, score INTEGER, ts INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS ix_imjang_uid_cx ON imjang_visit(uid, region, cx, visited);
CREATE TABLE IF NOT EXISTS decision_snap(uid INTEGER NOT NULL, entity_id TEXT NOT NULL,
    week TEXT NOT NULL, data TEXT NOT NULL, ts INTEGER NOT NULL,
    PRIMARY KEY(uid, entity_id, week));
CREATE INDEX IF NOT EXISTS ix_decision_snap_uid_week ON decision_snap(uid, week);
CREATE TABLE IF NOT EXISTS signal_assessments(
    id TEXT PRIMARY KEY, region_id TEXT NOT NULL, region TEXT NOT NULL,
    asof TEXT NOT NULL, issued_at INTEGER NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_signal_assessments_region ON signal_assessments(region_id, asof DESC, issued_at DESC);
CREATE TABLE IF NOT EXISTS decision_notes_v2(
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, subject_type TEXT NOT NULL,
    subject_key TEXT NOT NULL, thesis TEXT NOT NULL, counter_condition TEXT NOT NULL,
    horizon_weeks INTEGER NOT NULL, report_id TEXT, revision INTEGER NOT NULL,
    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_decision_notes_v2_uid ON decision_notes_v2(uid, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_decision_notes_v2_page ON decision_notes_v2(uid, updated_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS decision_note_revisions_v2(
    note_id INTEGER NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY(note_id, revision));
CREATE TABLE IF NOT EXISTS report_snapshots_v2(
    uid INTEGER NOT NULL, report_id TEXT NOT NULL, subject_key TEXT NOT NULL,
    kind TEXT NOT NULL, data TEXT NOT NULL, saved_at INTEGER NOT NULL,
    PRIMARY KEY(uid, report_id));
CREATE INDEX IF NOT EXISTS ix_report_snapshots_v2_user ON report_snapshots_v2(uid, saved_at DESC);
CREATE INDEX IF NOT EXISTS ix_report_snapshots_v2_page ON report_snapshots_v2(uid, saved_at DESC, report_id DESC);
CREATE TABLE IF NOT EXISTS report_explanation_jobs_v2(
    id TEXT PRIMARY KEY, dedupe_key TEXT NOT NULL UNIQUE, uid INTEGER NOT NULL,
    report_id TEXT NOT NULL, report_kind TEXT NOT NULL, private_source INTEGER NOT NULL,
    mode TEXT NOT NULL, question TEXT NOT NULL, report_data TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    lease_until INTEGER NOT NULL DEFAULT 0, result TEXT,
    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_report_explanation_jobs_v2_queue
    ON report_explanation_jobs_v2(status, created_at);
CREATE INDEX IF NOT EXISTS ix_report_explanation_jobs_v2_user
    ON report_explanation_jobs_v2(uid, created_at);
CREATE INDEX IF NOT EXISTS ix_report_explanation_jobs_v2_retention
    ON report_explanation_jobs_v2(created_at);
CREATE TABLE IF NOT EXISTS presale_watch_schedule(
    uid INTEGER NOT NULL, key TEXT NOT NULL, notice TEXT NOT NULL,
    dates TEXT NOT NULL, revision INTEGER NOT NULL, checked REAL NOT NULL,
    PRIMARY KEY(uid,key));
CREATE TRIGGER IF NOT EXISTS clear_presale_schedule AFTER DELETE ON listing_watch
BEGIN DELETE FROM presale_watch_schedule WHERE uid=old.uid AND key=old.key; END;
CREATE TABLE IF NOT EXISTS listing_watch_state_v2(
    uid INTEGER NOT NULL, key TEXT NOT NULL, last_price REAL,
    alternative_keys TEXT NOT NULL, revision INTEGER NOT NULL,
    updated_at INTEGER NOT NULL, PRIMARY KEY(uid,key));
CREATE TABLE IF NOT EXISTS listing_watch_price_targets_v2(
    uid INTEGER NOT NULL, key TEXT NOT NULL, target_price REAL NOT NULL,
    updated_at INTEGER NOT NULL, PRIMARY KEY(uid,key));
CREATE TABLE IF NOT EXISTS listing_price_history_v1(
    listing_hash TEXT NOT NULL, observed_at INTEGER NOT NULL, price_manwon REAL NOT NULL,
    PRIMARY KEY(listing_hash,observed_at));
CREATE TABLE IF NOT EXISTS listing_price_seen_v1(
    listing_hash TEXT PRIMARY KEY, seen_at INTEGER NOT NULL, unit_hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_listing_price_history_observed
    ON listing_price_history_v1(observed_at);
CREATE TABLE IF NOT EXISTS alert_outbox_v2(
    id TEXT PRIMARY KEY, uid INTEGER NOT NULL, subject_type TEXT NOT NULL,
    subject_key TEXT NOT NULL, kind TEXT NOT NULL, evidence_revision TEXT NOT NULL,
    payload TEXT NOT NULL, created_at INTEGER NOT NULL, seen_at INTEGER);
CREATE INDEX IF NOT EXISTS ix_alert_outbox_v2_user
    ON alert_outbox_v2(uid,created_at DESC);
CREATE INDEX IF NOT EXISTS ix_alert_outbox_v2_unread
    ON alert_outbox_v2(uid,seen_at,created_at DESC);
CREATE TABLE IF NOT EXISTS telegram_alert_delivery(
    uid INTEGER NOT NULL, event_id TEXT NOT NULL, sent_at INTEGER NOT NULL,
    PRIMARY KEY(uid,event_id));
CREATE TABLE IF NOT EXISTS region_watch_state_v2(
    uid INTEGER NOT NULL, favorite_key TEXT NOT NULL,
    assessment_id TEXT NOT NULL, updated_at INTEGER NOT NULL,
    PRIMARY KEY(uid,favorite_key));
"""

_migrated = [False]
_schema_lock = threading.Lock()
_schema_db = None
SESSION_MAX_AGE = 30 * 86400
SESSION_IDLE_AGE = 7 * 86400
_SESSION_TOUCH = 300


def use_existing_cache() -> None:
    """Standalone cache workers must not create a DB or run any application migrations."""
    global _existing_cache
    existing = sqlite3.connect(DB.resolve().as_uri() + "?mode=rw", uri=True)
    try:
        existing.execute("SELECT k,v,ts FROM kv LIMIT 0")
    finally:
        existing.close()
    _existing_cache = True


_existing_cache = False


def conn() -> sqlite3.Connection:
    global _schema_db
    if _existing_cache:
        return sqlite3.connect(DB.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    try:
        file = DB.stat()
        identity = (DB, file.st_dev, file.st_ino)
        if not _migrated[0] or _schema_db != identity:
            with _schema_lock:
                if not _migrated[0] or _schema_db != identity:
                    _migrated[0] = False
                    c.executescript(_SCHEMA)
                    _migrate(c)
                    _schema_db = identity
                    _migrated[0] = True
        return c
    except Exception:
        c.close()
        raise


def _empty(c: sqlite3.Connection, table: str) -> bool:
    return c.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is None


def _migrate(c: sqlite3.Connection) -> None:
    if _migrated[0]:
        return
    # Legacy cookies keep their original absolute expiry. Start idle tracking
    # on first use rather than inventing a last activity date for old sessions.
    if "last_used" not in {r[1] for r in c.execute("PRAGMA table_info(sessions)")}:
        try:
            c.execute("ALTER TABLE sessions ADD COLUMN last_used INTEGER")
        except sqlite3.OperationalError:
            if "last_used" not in {r[1] for r in c.execute("PRAGMA table_info(sessions)")}:
                raise
    # koczip 제거(2026-09-06) — 운영자가 저장·재배포를 명시적으로 금지했으므로
    # 남은 테이블도 지운다. 수집이 403 으로 막히면서 이미 0건이었다.
    c.executescript("DROP TABLE IF EXISTS koczip_article;"
                    "DROP TABLE IF EXISTS koczip_complex;")
    d = DB.parent
    # geocode.db → geocode
    old = d / "geocode.db"
    if old.exists() and _empty(c, "geocode"):
        try:
            o = sqlite3.connect(old)
            c.executemany("INSERT OR IGNORE INTO geocode VALUES(?,?,?,?)",
                          list(o.execute("SELECT q,lat,lng,ts FROM geo")))
            o.close()
        except Exception:
            pass
    # region_geo.json → region_geo
    rg = d / "region_geo.json"
    if rg.exists() and _empty(c, "region_geo"):
        try:
            for region, v in json.loads(rg.read_text(encoding="utf-8")).items():
                if v:
                    c.execute("INSERT OR IGNORE INTO region_geo VALUES(?,?,?,?)", (region, v[0], v[1], 0))
        except Exception:
            pass
    # redev_progress.json → redev_progress
    rp = d / "redev_progress.json"
    if rp.exists() and _empty(c, "redev_progress"):
        try:
            rows = json.loads(rp.read_text(encoding="utf-8"))
            c.executemany("INSERT INTO redev_progress(biz,sgg5,stage,cd,day) VALUES(?,?,?,?,?)",
                          [(r["biz"], r["sgg5"], r["단계"], r["cd"], r["day"]) for r in rows])
        except Exception:
            pass
    c.commit()


# ---------- geocode ----------
def geo_get_many(queries: list[str]) -> dict[str, list]:
    if not queries:
        return {}
    c = conn()
    out, qs = {}, list({q for q in queries if q})
    for i in range(0, len(qs), 400):
        chunk = qs[i:i + 400]
        ph = ",".join("?" * len(chunk))
        for q, lat, lng in c.execute(
                f"SELECT q,lat,lng FROM geocode WHERE q IN ({ph}) AND lat IS NOT NULL", chunk):
            out[q] = [lat, lng]
    c.close()
    return out


def geo_get(q: str):
    c = conn()
    row = c.execute("SELECT lat,lng FROM geocode WHERE q=?", (q,)).fetchone()
    c.close()
    return row  # None=미조회, (None,None)=조회했으나 실패, (lat,lng)=성공


def geo_set(q: str, lat, lng) -> None:
    c = conn()
    c.execute("INSERT OR REPLACE INTO geocode(q,lat,lng,ts) VALUES(?,?,?,?)",
              (q, lat, lng, int(time.time())))
    c.commit()
    c.close()


# ---------- region_geo ----------
def region_get(region: str):
    c = conn()
    row = c.execute("SELECT lat,lng FROM region_geo WHERE region=?", (region,)).fetchone()
    c.close()
    return list(row) if row and row[0] is not None else None


def region_set(region: str, coord) -> None:
    c = conn()
    c.execute("INSERT OR REPLACE INTO region_geo(region,lat,lng,ts) VALUES(?,?,?,?)",
              (region, coord[0] if coord else None, coord[1] if coord else None, int(time.time())))
    c.commit()
    c.close()


# ---------- redev_progress ----------
def redev_rows(sgg5: str | None = None) -> list[dict]:
    c = conn()
    if sgg5:
        cur = c.execute("SELECT biz,sgg5,stage,cd,day FROM redev_progress WHERE sgg5=?", (sgg5,))
    else:
        cur = c.execute("SELECT biz,sgg5,stage,cd,day FROM redev_progress")
    rows = [{"biz": b, "sgg5": s, "단계": st, "cd": cd, "day": d} for b, s, st, cd, d in cur]
    c.close()
    return rows


def redev_count() -> int:
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM redev_progress").fetchone()[0]
    c.close()
    return n


def redev_replace(rows: list[dict]) -> None:
    c = conn()
    c.execute("DELETE FROM redev_progress")
    c.executemany("INSERT INTO redev_progress(biz,sgg5,stage,cd,day) VALUES(?,?,?,?,?)",
                  [(r["biz"], r["sgg5"], r["단계"], r["cd"], r["day"]) for r in rows])
    c.commit()
    c.close()


# ---------- building (건축물대장 캐시) ----------
def building_get(key: str):
    c = conn()
    row = c.execute("SELECT vlrat,bcrat,useapr,hhld,floors FROM building WHERE k=?", (key,)).fetchone()
    c.close()
    if row is None:
        return None
    return {"용적률": row[0], "건폐율": row[1], "사용승인일": row[2], "세대수": row[3], "최고층": row[4]}


def building_set(key: str, b: dict | None) -> None:
    c = conn()
    b = b or {}
    c.execute("INSERT OR REPLACE INTO building(k,vlrat,bcrat,useapr,hhld,floors,ts) VALUES(?,?,?,?,?,?,?)",
              (key, b.get("용적률"), b.get("건폐율"), b.get("사용승인일"), b.get("세대수"),
               b.get("최고층"), int(time.time())))
    c.commit()
    c.close()


def entrance_get(uid: int, listing_key: str) -> dict | None:
    c = conn()
    row = c.execute("SELECT lat,lng,ts FROM listing_entrance WHERE uid=? AND listing_key=?",
                    (uid, listing_key)).fetchone()
    c.close()
    return {"lat": row[0], "lng": row[1], "updated_at": row[2]} if row else None


def entrance_set(uid: int, listing_key: str, lat: float, lng: float) -> None:
    c = conn()
    c.execute("INSERT OR REPLACE INTO listing_entrance VALUES(?,?,?,?,?)",
              (uid, listing_key, lat, lng, int(time.time())))
    c.commit()
    c.close()


def entrance_delete(uid: int, listing_key: str) -> None:
    c = conn()
    c.execute("DELETE FROM listing_entrance WHERE uid=? AND listing_key=?", (uid, listing_key))
    c.commit()
    c.close()


# ---------- users / sessions ----------
def user_create(email: str, pwhash: str) -> int | None:
    c = conn()
    try:
        cur = c.execute("INSERT INTO users(email,pwhash,created) VALUES(?,?,?)",
                        (email.lower().strip(), pwhash, int(time.time())))
        c.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None  # 이미 가입된 이메일
    finally:
        c.close()


def user_by_email(email: str):
    c = conn()
    row = c.execute("SELECT id,email,pwhash FROM users WHERE email=?", (email.lower().strip(),)).fetchone()
    c.close()
    return {"id": row[0], "email": row[1], "pwhash": row[2]} if row else None


def user_email(uid: int | None) -> str | None:
    if uid is None:
        return None
    c = conn()
    row = c.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()
    c.close()
    return row[0] if row else None


def user_set_pwhash(uid: int, pwhash: str) -> bool:
    """비밀번호 해시 갱신. 대상 없으면 False."""
    c = conn()
    cur = c.execute("UPDATE users SET pwhash=? WHERE id=?", (pwhash, uid))
    _revoke_access(c, uid)
    c.commit()
    n = cur.rowcount
    c.close()
    return n > 0


def consume_reset(key: str, uid: int, digest: str, new_hash: str) -> bool:
    """한 번의 트랜잭션으로 재설정 링크를 소모하고 해당 계정의 세션을 폐기한다."""
    c = conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
            if not row:
                return False
            data = json.loads(row[0])
            if (data.get("uid") != uid or data.get("digest") != digest
                    or int(data.get("exp") or 0) <= int(time.time())):
                return False
            if not c.execute("UPDATE users SET pwhash=? WHERE id=?", (new_hash, uid)).rowcount:
                return False
            _revoke_access(c, uid)
            c.execute("DELETE FROM kv WHERE k=?", (key,))
            return True
    finally:
        c.close()


def _revoke_access(c, uid: int) -> None:
    c.execute("DELETE FROM sessions WHERE uid=?", (uid,))
    c.execute("DELETE FROM telegram_link_codes WHERE uid=?", (uid,))
    c.execute("DELETE FROM kv WHERE k=?", (f"pwreset:v2:{uid}",))


def revoke_access(uid: int) -> None:
    """End sessions and pending links without touching a connected channel."""
    c = conn()
    try:
        with c:
            _revoke_access(c, uid)
    finally:
        c.close()


def expire_credentials() -> None:
    """Remove only unusable credentials. Legacy Telegram codes are no longer accepted."""
    c = conn()
    try:
        now = int(time.time())
        with c:
            c.execute("DELETE FROM sessions WHERE ts<=? OR last_used<=?",
                      (now - SESSION_MAX_AGE, now - SESSION_IDLE_AGE))
            c.execute("DELETE FROM telegram_link_codes WHERE expires<=?", (now,))
            c.execute("DELETE FROM kv WHERE k GLOB 'tg_link:*' OR (k GLOB 'pwreset:v2:*' AND ts<=?)",
                      (now - 3600,))
            c.execute("DELETE FROM auth_budget WHERE expires<=?", (now,))
    finally:
        c.close()


def session_create(token: str, uid: int, *, expected_hash=None) -> bool:
    now = int(time.time())
    c = conn()
    try:
        with c:
            # Password resets must also win against a login that already checked
            # the previous hash but hasn't yet issued its cookie.
            return bool(c.execute(
                """INSERT INTO sessions(token,uid,ts,last_used)
                   SELECT ?,id,?,? FROM users WHERE id=? AND (? IS NULL OR pwhash=?)""",
                (token, now, now, uid, expected_hash, expected_hash)).rowcount)
    finally:
        c.close()


def session_user(token: str):
    if not token:
        return None
    c = conn()
    now = int(time.time())
    try:
        row = c.execute("SELECT u.id,u.email,s.last_used FROM sessions s JOIN users u ON u.id=s.uid "
                        "WHERE s.token=? AND s.ts>? AND s.ts<=? "
                        "AND (s.last_used IS NULL OR (s.last_used>? AND s.last_used<=?))",
                        (token, now - SESSION_MAX_AGE, now, now - SESSION_IDLE_AGE, now)).fetchone()
        if not row:
            return None
        if row[2] is None or row[2] <= now - _SESSION_TOUCH:
            with c:
                if not c.execute("UPDATE sessions SET last_used=? WHERE token=? AND uid=?",
                                 (now, token, row[0])).rowcount:
                    return None
        return {"id": row[0], "email": row[1]}
    finally:
        c.close()


def session_delete(token: str) -> None:
    c = conn()
    c.execute("DELETE FROM sessions WHERE token=?", (token,))
    c.commit()
    c.close()


# ---------- profile (uid → JSON) ----------
def profile_get(uid: int) -> dict:
    c = conn()
    row = c.execute("SELECT data FROM profile WHERE uid=?", (uid,)).fetchone()
    c.close()
    return json.loads(row[0]) if row and row[0] else {}


def profile_set(uid: int, data: dict) -> None:
    c = conn()
    c.execute("INSERT OR REPLACE INTO profile(uid,data) VALUES(?,?)",
              (uid, json.dumps(data, ensure_ascii=False)))
    c.commit()
    c.close()


_SERVER_PROFILE_FIELDS = frozenset({"telegram", "tos_accepted_at", "tos_version", "cohort", "invite_code"})


def profile_set_from_client(uid: int, data: dict) -> None:
    """Replace editable profile fields without trusting or deleting server-owned state."""
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT data FROM profile WHERE uid=?", (uid,)).fetchone()
        current = json.loads(row[0]) if row and row[0] else {}
        saved = {k: v for k, v in data.items() if k not in _SERVER_PROFILE_FIELDS}
        saved.update({k: current[k] for k in _SERVER_PROFILE_FIELDS if k in current})
        c.execute("INSERT OR REPLACE INTO profile(uid,data) VALUES(?,?)",
                  (uid, json.dumps(saved, ensure_ascii=False)))
        c.commit()
    finally:
        c.close()


def profile_patch(uid: int, changes: dict | None = None, *, remove: tuple[str, ...] = ()) -> dict:
    """Atomically change server-owned fields; return the previous profile."""
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT data FROM profile WHERE uid=?", (uid,)).fetchone()
        before = json.loads(row[0]) if row and row[0] else {}
        updated = dict(before)
        updated.update(changes or {})
        for key in remove:
            updated.pop(key, None)
        c.execute("INSERT OR REPLACE INTO profile(uid,data) VALUES(?,?)",
                  (uid, json.dumps(updated, ensure_ascii=False)))
        c.commit()
        return before
    finally:
        c.close()


# ---------- favorites ----------
def fav_list(uid: int) -> list[dict]:
    c = conn()
    rows = c.execute("SELECT kind,key,label FROM favorites WHERE uid=? ORDER BY ts DESC", (uid,)).fetchall()
    c.close()
    return [{"kind": k, "key": key, "label": lb} for k, key, lb in rows]


def fav_add(uid: int, kind: str, key: str, label: str) -> None:
    c = conn()
    c.execute("INSERT OR REPLACE INTO favorites(uid,kind,key,label,ts) VALUES(?,?,?,?,?)",
              (uid, kind, key, label, int(time.time())))
    if kind == "complex":
        c.execute("UPDATE listing_watch_complex_link SET owns_favorite=0 "
                  "WHERE uid=? AND complex_key=?", (uid, key))
    c.commit()
    c.close()


def fav_remove(uid: int, kind: str, key: str) -> None:
    c = conn()
    c.execute("DELETE FROM favorites WHERE uid=? AND kind=? AND key=?", (uid, kind, key))
    if kind == "complex":
        c.execute("UPDATE listing_watch_complex_link SET owns_favorite=0 "
                  "WHERE uid=? AND complex_key=?", (uid, key))
    if kind == "region":
        c.execute("DELETE FROM region_watch_state_v2 WHERE uid=? AND favorite_key=?", (uid, key))
        c.execute("DELETE FROM alert_outbox_v2 WHERE uid=? AND subject_type='region' AND subject_key=?",
                  (uid, key))
    c.commit()
    c.close()


def listing_watch_list(uid: int) -> list[dict]:
    c = conn()
    rows = c.execute("SELECT key,kind,name,region,saved_price,created_at FROM listing_watch "
                     "WHERE uid=? ORDER BY created_at DESC", (uid,)).fetchall()
    c.close()
    return [dict(zip(("key", "kind", "name", "region", "saved_price", "created_at"), row))
            for row in rows]


def listing_localities(uid: int, keys: list[str]) -> dict[str, str]:
    if not keys:
        return {}
    c = conn()
    try:
        out = {}
        for start in range(0, len(keys), 400):
            batch = keys[start:start + 400]
            marks = ",".join("?" for _ in batch)
            out.update(c.execute("SELECT listing_key,dong FROM listing_locality "
                                 f"WHERE uid=? AND listing_key IN ({marks})", [uid, *batch]).fetchall())
        return out
    finally:
        c.close()


def listing_locality_set(uid: int, key: str, dong: str) -> None:
    c = conn()
    try:
        c.execute("INSERT INTO listing_locality VALUES(?,?,?,?) "
                  "ON CONFLICT(uid,listing_key) DO UPDATE SET dong=excluded.dong, "
                  "updated_at=excluded.updated_at", (uid, key, dong, int(time.time())))
        c.commit()
    finally:
        c.close()


def listing_watch_add(uid: int, listing: dict, *, complex_key: str | None = None) -> None:
    c = conn()
    inserted = c.execute("INSERT OR IGNORE INTO listing_watch VALUES(?,?,?,?,?,?,?)",
                         (uid, listing["key"], listing["유형"], listing["단지명"], listing.get("지역"),
                          listing.get("총액"), int(time.time())))
    if inserted.rowcount:
        # A removed watch may race a background scan. A new save starts a fresh baseline.
        c.execute("DELETE FROM listing_watch_state_v2 WHERE uid=? AND key=?", (uid, listing["key"]))
        c.execute("DELETE FROM alert_outbox_v2 WHERE uid=? AND subject_type='listing' AND subject_key=?",
                  (uid, listing["key"]))
        if complex_key:
            existing = c.execute("SELECT 1 FROM favorites WHERE uid=? AND kind='complex' AND key=?",
                                 (uid, complex_key)).fetchone()
            if not existing:
                c.execute("INSERT INTO favorites(uid,kind,key,label,ts) VALUES(?,'complex',?,?,?)",
                          (uid, complex_key, listing["단지명"], int(time.time())))
            c.execute("INSERT INTO listing_watch_complex_link VALUES(?,?,?,?)",
                      (uid, listing["key"], complex_key, int(not bool(existing))))
    c.commit()
    c.close()


def listing_watch_remove(uid: int, key: str) -> None:
    c = conn()
    link = c.execute("SELECT complex_key,owns_favorite FROM listing_watch_complex_link "
                     "WHERE uid=? AND listing_key=?", (uid, key)).fetchone()
    c.execute("DELETE FROM listing_watch_complex_link WHERE uid=? AND listing_key=?", (uid, key))
    if link and link[1]:
        successor = c.execute("SELECT listing_key FROM listing_watch_complex_link "
                              "WHERE uid=? AND complex_key=? LIMIT 1", (uid, link[0])).fetchone()
        if successor:
            c.execute("UPDATE listing_watch_complex_link SET owns_favorite=1 "
                      "WHERE uid=? AND listing_key=?", (uid, successor[0]))
        else:
            c.execute("DELETE FROM favorites WHERE uid=? AND kind='complex' AND key=?", (uid, link[0]))
    c.execute("DELETE FROM listing_watch WHERE uid=? AND key=?", (uid, key))
    c.execute("DELETE FROM listing_watch_state_v2 WHERE uid=? AND key=?", (uid, key))
    c.execute("DELETE FROM listing_watch_price_targets_v2 WHERE uid=? AND key=?", (uid, key))
    c.execute("DELETE FROM alert_outbox_v2 WHERE uid=? AND subject_type='listing' AND subject_key=?",
              (uid, key))
    c.commit()
    c.close()


def listing_watch_price_targets(uid: int) -> dict[str, float]:
    c = conn()
    try:
        return dict(c.execute("SELECT key,target_price FROM listing_watch_price_targets_v2 WHERE uid=?",
                              (uid,)).fetchall())
    finally:
        c.close()


def listing_watch_price_target_set(uid: int, key: str, target_price: float) -> bool:
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        watch = c.execute("SELECT kind FROM listing_watch WHERE uid=? AND key=?", (uid, key)).fetchone()
        if watch is None or watch[0] not in {"일반매물", "급매", "찐매물"}:
            c.rollback()
            return False
        c.execute("INSERT OR REPLACE INTO listing_watch_price_targets_v2 VALUES(?,?,?,?)",
                  (uid, key, target_price, int(time.time())))
        c.commit()
        return True
    finally:
        c.close()


def listing_watch_price_target_remove(uid: int, key: str) -> None:
    c = conn()
    try:
        c.execute("DELETE FROM listing_watch_price_targets_v2 WHERE uid=? AND key=?", (uid, key))
        c.commit()
    finally:
        c.close()


def all_fav_complexes() -> list[tuple[str, str]]:
    """전체 사용자 관심단지(kind='complex', key='region|name') → (region, name) 중복 제거. 주간 프리페치용."""
    c = conn()
    rows = c.execute("SELECT DISTINCT key FROM favorites WHERE kind='complex'").fetchall()
    c.close()
    out = []
    for (key,) in rows:
        if key and "|" in key:
            region, name = key.split("|", 1)
            out.append((region, name))
    return out


def all_fav_regions() -> list[str]:
    """전체 사용자 관심지역(kind='region') → 지역명 중복 제거. 급매 스캔 커버리지 확대용."""
    c = conn()
    rows = c.execute("SELECT DISTINCT key FROM favorites WHERE kind='region'").fetchall()
    c.close()
    return list(dict.fromkeys(name for (key,) in rows
                              if (name := _favorite_region_name(key))))


def users_with_telegram() -> list[dict]:
    """텔레그램을 연결한 유저 [{id,email,chat_id}]. 데일리 브리핑 대상."""
    c = conn()
    rows = c.execute(
        "SELECT u.id, u.email, p.data FROM users u JOIN profile p ON p.uid=u.id "
        "WHERE p.data LIKE '%telegram%'"
    ).fetchall()
    c.close()
    out = []
    for uid, email, data in rows:
        try:
            cid = (json.loads(data or "{}").get("telegram") or {}).get("chat_id")
        except Exception:  # noqa: BLE001
            cid = None
        if type(cid) is int and cid > 0:
            out.append({"id": uid, "email": email, "chat_id": cid})
    return out


def users_with_region_favs() -> list[dict]:
    """검증 가능한 관심지역(kind=region)이 1개 이상인 유저 목록."""
    c = conn()
    rows = c.execute(
        "SELECT u.id, u.email, GROUP_CONCAT(f.key, '|') "
        "FROM users u JOIN favorites f ON f.uid=u.id AND f.kind='region' "
        "GROUP BY u.id, u.email"
    ).fetchall()
    c.close()
    out = []
    for uid, email, keys in rows:
        identities = list({identity["region_id"]: identity for key in (keys or "").split("|")
                           if (identity := verified_region_favorite_identity(key))}.values())
        if identities:
            out.append({"id": uid, "email": email,
                        "regions": [identity["name"] for identity in identities],
                        "region_ids": [identity["region_id"] for identity in identities]})
    return out


# A name-only favorite for a district shared by multiple provinces cannot
# prove which province the user selected. Keep the original row for removal,
# but do not silently attach it to whichever district the current KB cache names.
AMBIGUOUS_LEGACY_REGION_KEYS = frozenset({
    "중구", "서구", "동구", "남구", "강서구", "북구", "인천 중구",
})


def complex_favorite_region(ref: str) -> dict:
    """Resolve a complex favorite's saved region without upgrading an old name key."""
    if ref in AMBIGUOUS_LEGACY_REGION_KEYS:
        message = ("이름만 저장된 중구는 서울·개편 전 인천을 구별할 수 없습니다."
                   if ref == "중구" else f"이름만 저장된 {ref}의 시·도와 현행 구역을 확인할 수 없습니다.")
        return {"status": "needs_reselection", "message": message}
    if ref.startswith("kb:"):
        try:
            from realty_signal.services import market_data as md
            identity = md.current_region_identity(ref)
            if identity:
                return {"status": "ready", "name": identity["name"],
                        "code": identity["code"], "sido": identity["sido"],
                        "label": f'{identity["sido"]} · {identity["name"]}'}
        except Exception:  # noqa: BLE001 — identity failure must not borrow another region's cache
            pass
        return {"status": "unverified", "message": "저장한 지역 코드를 현재 자료에서 확인할 수 없습니다."}
    try:
        from realty_signal.services import market_data as md
        name = _favorite_region_name(ref)
        code = str(md.code_of(ref) or "")
        if code[:5].isdigit() and code[2:5] == "000":
            return {"status": "unverified", "message": f"'{ref}' 처럼 시·도 단위로 등록된 단지는 실거래를 특정할 수 없습니다 — 시군구로 다시 등록해 주세요"}
        if name == ref and code[:5].isdigit() and code[2:5] != "000":
            return {"status": "ready", "name": ref, "code": code,
                    "sido": md.SIDO_LABELS.get(code[:2], ""), "label": ref}
    except Exception:  # noqa: BLE001
        pass
    return {"status": "unverified", "message": "관심단지의 지역 코드를 확인할 수 없습니다."}


def verified_region_favorite_identity(key: str) -> dict | None:
    """Resolve a saved favorite to a source-proven current ID; never migrate its key."""
    if not isinstance(key, str) or not key or key in AMBIGUOUS_LEGACY_REGION_KEYS:
        return None
    try:
        from realty_signal.services import market_data as md
        if key.startswith("kb:"):
            return md.current_region_identity(key)
        source = md.kb()
        code = str((source.codes or {}).get(key) or "")
        if not source.identity_verified or key not in source.regions:
            return None
        identity = md.current_region_identity(f"kb:{code}")
        return identity if identity and identity["name"] == key else None
    except Exception:  # noqa: BLE001 — 원천 장애 시 과거 이름을 현행 지역으로 추측하지 않는다.
        return None


def _favorite_region_name(key: str) -> str | None:
    """Compatibility view for name-based display consumers; identity remains code-first."""
    identity = verified_region_favorite_identity(key)
    return identity["name"] if identity else None


def actionable_region_favs(uid: int) -> list[str]:
    """Return only regions with current verified identities; signal gates still apply."""
    return list(dict.fromkeys(name for f in fav_list(uid) if f["kind"] == "region"
                              if (name := _favorite_region_name(f["key"]))))


# ---------- funnel events ----------
# 이 집합이 이벤트 이름의 **정본**이다. 프론트가 오타를 내면 여기서 걸려 조용히 버려진다.
# 새 이벤트를 심을 때는 반드시 여기에 먼저 추가한다.
_ALLOWED_EVENTS = frozenset({
    "signup", "profile_complete", "fav_add", "report_open", "nick_ask", "nbhd_open",
    "listing_detail_open", "listing_click", "timing_card_expand", "alert_feedback",
    # 2026-08-17 진단 — 세 가지를 못 재고 있었다
    "weekly_open",            # 주 1회 갱신 제품의 북극성 후보. 이번 주 화면을 실제로 열었나
    "buying_power_confirm",   # V1(타이밍) → V2(매물) 파이프가 작동하나
    "evidence_open",          # "근거가 증명되는"이 카피인가 기능인가 — 성적표를 실제로 여나
    "listing_analysis_start", "listing_analysis_ready", "listing_evidence_open",
    "listing_compare_open", "listing_commute_compare", "listing_watch_add", "imjang_visit_save",
    "report_task_feedback",
})


def event_log(uid: int | None, name: str, props: dict | None = None) -> bool:
    """퍼널 이벤트 1건 기록. 허용 이름만 저장. uid 없으면 스킵."""
    if not uid or name not in _ALLOWED_EVENTS:
        return False
    # Keep only attributes used by ranking and aggregate feedback. In particular,
    # legacy clients can still send financial amounts on count-only events.
    allowed = {"listing_detail_open": ("region", "kind", "유형"), "listing_click": ("region", "kind", "유형"),
               "timing_card_expand": ("region", "kind", "유형"), "alert_feedback": ("kind",),
               "report_task_feedback": ("type", "answer"), "listing_evidence_open": ("section",)}
    attrs = props if isinstance(props, dict) else {}
    props = {k: attrs[k][:80] for k in allowed.get(name, ()) if isinstance(attrs.get(k), str)}
    if name == "alert_feedback" and type(attrs.get("useful")) is bool:
        props["useful"] = attrs["useful"]
    c = conn()
    c.execute(
        "INSERT INTO events(uid,name,props,ts) VALUES(?,?,?,?)",
        (uid, name, json.dumps(props or {}, ensure_ascii=False), int(time.time())),
    )
    c.commit()
    c.close()
    return True


def event_counts(days: int = 30) -> list[dict]:
    """최근 N일 이벤트명별 건수 (관리·검증용)."""
    since = int(time.time()) - max(1, days) * 86400
    c = conn()
    rows = c.execute(
        "SELECT name, COUNT(*), COUNT(DISTINCT uid) FROM events WHERE ts>=? GROUP BY name ORDER BY COUNT(*) DESC",
        (since,),
    ).fetchall()
    c.close()
    return [{"name": n, "count": cnt, "users": users} for n, cnt, users in rows]


def report_feedback_counts(days: int = 30) -> dict:
    """Admin-only aggregate; never return report IDs, listing keys or individual answers."""
    since = int(time.time()) - max(1, days) * 86400
    c = conn()
    try:
        rows = c.execute("SELECT uid,props FROM events WHERE ts>=? AND name='report_task_feedback'",
                         (since,)).fetchall()
    finally:
        c.close()
    grouped = {answer: {"count": 0, "users": set()} for answer in ("yes", "no")}
    for uid, props in rows:
        try:
            payload = json.loads(props)
        except (TypeError, ValueError):
            continue
        answer = payload.get("answer") if isinstance(payload, dict) else None
        if isinstance(answer, str) and answer in grouped and payload.get("type") == "listing":
            grouped[answer]["count"] += 1
            grouped[answer]["users"].add(uid)
    return {answer: {"count": values["count"], "users": len(values["users"])}
            for answer, values in grouped.items()}


def _iso_week() -> str:
    from realty_signal.time_kst import today_kst
    return today_kst().strftime("%G-W%V")


def usage_get(uid: int, kind: str) -> int:
    """주간 사용량(kind=nick|report)."""
    v = kv_get(f"usage:{kind}:{uid}:{_iso_week()}")
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def usage_inc(uid: int, kind: str) -> int:
    """주간 사용량 +1 후 현재값."""
    return usage_reserve(uid, kind, None)[1]


def usage_reserve(uid: int, kind: str, limit: int | None) -> tuple[bool, int]:
    """원자적 확인+선차감. 실패·취소에도 이미 발생한 호출 비용은 반환하지 않는다."""
    key = f"usage:{kind}:{uid}:{_iso_week()}"
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        n = int(json.loads(row[0])) if row else 0
        if limit is not None and n >= limit:
            return False, n
        n += 1
        c.execute("INSERT OR REPLACE INTO kv VALUES(?,?,?)", (key, json.dumps(n), int(time.time())))
        c.commit()
        return True, n
    finally:
        c.close()


# ---------- 동네 리포트 스냅샷 (주간 diff·비교) ----------
def nbhd_snap_save(uid: int, region: str, week: str, data: dict) -> None:
    c = conn()
    c.execute(
        "INSERT OR REPLACE INTO nbhd_snap(uid,region,week,data,ts) VALUES(?,?,?,?,?)",
        (uid, region, week, json.dumps(data, ensure_ascii=False), int(time.time())),
    )
    c.commit()
    c.close()


def nbhd_snap_get(uid: int, region: str, week: str) -> dict | None:
    c = conn()
    row = c.execute(
        "SELECT data FROM nbhd_snap WHERE uid=? AND region=? AND week=?",
        (uid, region, week),
    ).fetchone()
    c.close()
    return json.loads(row[0]) if row and row[0] else None


def nbhd_snap_prev(uid: int, region: str, before_week: str) -> dict | None:
    """before_week 이전 가장 최근 스냅샷 {week, data}."""
    c = conn()
    row = c.execute(
        "SELECT week, data FROM nbhd_snap WHERE uid=? AND region=? AND week<? "
        "ORDER BY week DESC LIMIT 1",
        (uid, region, before_week),
    ).fetchone()
    c.close()
    if not row:
        return None
    return {"week": row[0], "data": json.loads(row[1]) if row[1] else {}}


def nbhd_snap_weeks(uid: int, region: str, limit: int = 8) -> list[str]:
    c = conn()
    rows = c.execute(
        "SELECT week FROM nbhd_snap WHERE uid=? AND region=? ORDER BY week DESC LIMIT ?",
        (uid, region, limit),
    ).fetchall()
    c.close()
    return [w for (w,) in rows]


# ---------- 임장 방문 기록 ----------
def imjang_save(uid: int, region: str, cx: str, visited: str, *, checks: dict,
                memo: str = "", verdict: str = "", score: int | None = None) -> int:
    """같은 단지·같은 날짜는 덮어쓴다(현장에서 여러 번 저장하는 흐름)."""
    c = conn()
    c.execute(
        "INSERT INTO imjang_visit(uid,region,cx,visited,checks,memo,verdict,score,ts) "
        "VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(uid,region,cx,visited) DO UPDATE SET "
        "checks=excluded.checks, memo=excluded.memo, verdict=excluded.verdict, "
        "score=excluded.score, ts=excluded.ts",
        (uid, region, cx, visited, json.dumps(checks or {}, ensure_ascii=False),
         memo or "", verdict or "", score, int(time.time())),
    )
    c.commit()
    row = c.execute(
        "SELECT id FROM imjang_visit WHERE uid=? AND region=? AND cx=? AND visited=?",
        (uid, region, cx, visited)).fetchone()
    c.close()
    return row[0] if row else 0


def _imjang_row(r) -> dict:
    return {"id": r[0], "region": r[1], "단지": r[2], "방문일": r[3],
            "checks": json.loads(r[4] or "{}"), "memo": r[5], "verdict": r[6], "score": r[7]}


def imjang_list(uid: int, limit: int = 50) -> list[dict]:
    c = conn()
    rows = c.execute(
        "SELECT id,region,cx,visited,checks,memo,verdict,score FROM imjang_visit "
        "WHERE uid=? ORDER BY visited DESC, ts DESC LIMIT ?", (uid, limit)).fetchall()
    c.close()
    return [_imjang_row(r) for r in rows]


def imjang_latest(uid: int) -> dict:
    """단지키(region|단지) → 최근 방문 요약. 코스에서 '이미 본 곳'을 뒤로 미는 데 쓴다."""
    out = {}
    for v in imjang_list(uid, limit=200):
        key = f"{v['region']}|{v['단지']}"
        if key not in out:
            out[key] = {"방문일": v["방문일"], "score": v["score"], "verdict": v["verdict"]}
    return out


def imjang_delete(uid: int, visit_id: int) -> bool:
    c = conn()
    cur = c.execute("DELETE FROM imjang_visit WHERE uid=? AND id=?", (uid, visit_id))
    c.commit()
    n = cur.rowcount
    c.close()
    return n > 0


# ---------- alert prefs (kv) ----------
def alert_prefs_get(uid: int) -> dict:
    v = kv_get(f"alert_prefs:{uid}")
    return v if isinstance(v, dict) else {}


def alert_prefs_set(uid: int, prefs: dict) -> dict:
    from realty_signal.brain.alerts import merge_prefs
    clean = merge_prefs(prefs)
    kv_set(f"alert_prefs:{uid}", clean)
    return clean


# ---------- 콕집 매물 (개인 확인용 · quicksale.json 과 분리) ----------






def kv_get_stamped(k: str):
    """Read the content and its timestamp from the same SQLite snapshot."""
    c = conn()
    try:
        row = c.execute("SELECT v, ts FROM kv WHERE k=?", (k,)).fetchone()
    finally:
        c.close()
    if not row:
        return None, None
    try:
        return json.loads(row[0]), row[1]
    except (TypeError, ValueError):
        return None, row[1]


def kv_get(k: str, max_age: int | None = None):
    """캐시 값(JSON 역직렬화). 없거나 max_age(초) 초과 시 None."""
    c = conn()
    row = c.execute("SELECT v, ts FROM kv WHERE k=?", (k,)).fetchone()
    c.close()
    if not row:
        return None
    if max_age is not None and (time.time() - row[1]) > max_age:
        return None
    return json.loads(row[0])


def _publish_price_revision(c, keys, now):
    # The global version also covers legacy writers. Keep a district delta in the
    # same transaction so readers can prove that all changes are accounted for.
    codes = {k.split(":", 2)[1] for k in keys}
    markers = ["revision:complex"]
    if len(codes) == 1:
        code = codes.pop()
        if len(code) == 5 and code.isdigit():
            markers.append(f"revision:prices:{code}")
    c.executemany("INSERT INTO kv(k,v,ts) VALUES(?,'1',?) ON CONFLICT(k) "
                  "DO UPDATE SET v=CAST(v AS INTEGER)+1,ts=excluded.ts", [(k, now) for k in markers])


def price_revisions():
    c = conn()
    try:
        return {k.rsplit(":", 1)[1]: int(v) for k, v in c.execute(
            "SELECT k,v FROM kv WHERE k GLOB 'revision:prices:*' OR k='revision:complex'")}
    finally:
        c.close()


def kv_set(k: str, v) -> None:
    c = conn()
    try:
        with c:
            now = int(time.time())
            c.execute("INSERT OR REPLACE INTO kv(k,v,ts) VALUES(?,?,?)",
                      (k, json.dumps(v, ensure_ascii=False), now))
            # Same transaction and monotone revision even for two writes in one second.
            if k.startswith(("complex:", "listing_prices:")):
                _publish_price_revision(c, (k,), now)
    finally:
        c.close()


def put_complex_batch(updates: dict, *, samples: dict | None = None) -> None:
    """Publish one district atomically and invalidate the shared listing model once."""
    if not updates:
        return
    if not all(k.startswith("complex:") for k in updates):
        raise ValueError("expected complex summaries")
    if samples and not all(k.startswith("region_trade_prices:v2:") for k in samples):
        raise ValueError("expected regional samples")
    now = int(time.time())
    rows = [(key, json.dumps(value, ensure_ascii=False), now) for key, value in updates.items()]
    c = conn()
    try:
        with c:
            c.executemany("INSERT OR REPLACE INTO kv(k,v,ts) VALUES(?,?,?)", rows)
            # A foreground read can finish while the rental months are still being loaded.
            for key, sample in (samples or {}).items():
                c.execute("INSERT INTO kv(k,v,ts) VALUES(?,?,?) ON CONFLICT(k) DO UPDATE "
                          "SET v=excluded.v, ts=excluded.ts WHERE kv.ts < ?",
                          (key, json.dumps(sample, ensure_ascii=False), now, now - 6 * 3600))
            _publish_price_revision(c, updates, now)
    finally:
        c.close()


def kv_get_many(keys: list[str], *, max_age: int, keep_identity_holds: bool = False) -> dict:
    """Expired prices are never returned. Optionally preserve only known identity conflicts."""
    keys = list(dict.fromkeys(keys))
    if not keys:
        return {}
    out, now = {}, time.time()
    c = conn()
    try:
        for start in range(0, len(keys), 400):
            batch = keys[start:start + 400]
            marks = ",".join("?" for _ in batch)
            for key, value, ts in c.execute(f"SELECT k,v,ts FROM kv WHERE k IN ({marks})", batch):
                try:
                    age = now - float(ts)
                except (ValueError, TypeError, OverflowError):
                    continue
                conflict_only = keep_identity_holds and key.startswith("complex:") and age > max_age
                if not conflict_only and not 0 <= age <= max_age:
                    continue
                try:
                    data = json.loads(value)
                except (ValueError, TypeError):
                    continue
                if conflict_only:
                    if isinstance(data, dict) and "ambiguous" in (data.get("status"), data.get("identity_status")):
                        out[key] = {"identity_status": "ambiguous"}
                else:
                    out[key] = data
    finally:
        c.close()
    return out


def kv_keys(prefix: str) -> list[str]:
    c = conn()
    rows = c.execute("SELECT k FROM kv WHERE k LIKE ?", (prefix + "%",)).fetchall()
    c.close()
    return [r[0] for r in rows]


def kv_ts(k: str) -> int | None:
    """캐시 키의 마지막 기록 시각(unix). 없으면 None. (데이터 신선도 표시용)"""
    c = conn()
    row = c.execute("SELECT ts FROM kv WHERE k=?", (k,)).fetchone()
    c.close()
    return row[0] if row else None


def kv_max_ts(prefix: str) -> int | None:
    """prefix 로 시작하는 캐시 키들 중 가장 최근 기록 시각(unix). 없으면 None."""
    c = conn()
    row = c.execute("SELECT MAX(ts) FROM kv WHERE k LIKE ?", (prefix + "%",)).fetchone()
    c.close()
    return row[0] if row and row[0] is not None else None


# ---------- 정책 KB (뉴스로 안 잡히는 제도·개발계획을 큐레이션) ----------
def _policy_row(r) -> dict:
    return {"id": r[0], "title": r[1], "category": r[2], "region": r[3],
            "tags": r[4], "source": r[5], "eff_date": r[6], "body": r[7], "ts": r[8]}


def policy_add(title: str, body: str, category: str = "", region: str = "",
               tags: str = "", source: str = "", eff_date: str = "") -> int:
    c = conn()
    cur = c.execute(
        "INSERT INTO policy(title,category,region,tags,source,eff_date,body,ts) VALUES(?,?,?,?,?,?,?,?)",
        (title, category, region, tags, source, eff_date, body, int(time.time())))
    c.commit()
    rid = cur.lastrowid
    c.close()
    return rid


def policy_all(limit: int = 200) -> list[dict]:
    c = conn()
    rows = c.execute("SELECT id,title,category,region,tags,source,eff_date,body,ts "
                     "FROM policy ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    c.close()
    return [_policy_row(r) for r in rows]


def policy_local_development(region: str, limit: int = 3) -> list[dict]:
    """District-specific development notes; national/metro policy is not a local project."""
    c = conn()
    rows = c.execute(
        "SELECT id,title,category,region,tags,source,eff_date,body,ts FROM policy "
        "WHERE region=? AND category IN ('개발계획','정비사업') "
        "ORDER BY ts DESC,id DESC LIMIT ?", (region, limit)).fetchall()
    c.close()
    return [_policy_row(row) for row in rows]


def policy_delete(pid: int) -> None:
    c = conn()
    c.execute("DELETE FROM policy WHERE id=?", (pid,))
    c.commit()
    c.close()


def policy_count() -> int:
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM policy").fetchone()[0]
    c.close()
    return n


# 동의어·별칭 그룹 — 사용자 표현과 KB 용어의 간극을 메워 리콜↑ (임베딩 없이 시맨틱 근접)
_POLICY_SYN = [
    {"dsr", "총부채", "원리금", "대출한도", "한도", "스트레스dsr", "상환능력"},
    {"ltv", "담보인정", "자기자본", "계약금", "대출비율"},
    {"gtx", "광역급행", "지하철", "전철", "교통", "역세권", "노선"},
    {"신도시", "택지", "공급", "분양", "사전청약", "본청약", "3기"},
    {"재건축", "재개발", "정비사업", "안전진단", "재초환", "초과이익", "리모델링"},
    {"규제", "규제지역", "조정대상", "투기과열", "완화", "해제"},
    {"금리", "기준금리", "이자", "대출금리"},
    {"청약", "가점", "특별공급", "특공", "생애최초"},
]


def _tok(s: str) -> set[str]:
    """한국어 토큰 집합 — 단어(영문·숫자·한글 런) + 한글 2-gram. 부분일치·표기차 흡수."""
    import re
    s = (s or "").lower()
    out: set[str] = set()
    for w in re.findall(r"[a-z0-9]+|[가-힣]+", s):
        if len(w) >= 2:
            out.add(w)
        if re.match(r"[가-힣]+", w) and len(w) >= 2:
            for i in range(len(w) - 1):        # 한글 2-gram
                out.add(w[i:i + 2])
    return out


def _expand(toks: set[str]) -> set[str]:
    """동의어 그룹에 걸리면 그룹 전체를 쿼리에 추가."""
    ex = set(toks)
    for g in _POLICY_SYN:
        if toks & g:
            ex |= g
    return ex


def policy_search(query: str, region: str = "", limit: int = 5) -> list[dict]:
    """한국어 토큰화 + 동의어 확장 검색. 지정 지역은 다른 지역과 혼합하지 않는다."""
    rows = policy_all(200)
    q = (query or "").strip()
    if not q and not region:
        return rows[:limit]
    import math
    qtoks = _expand(_tok(q))
    if not qtoks and not region:
        return rows[:limit]
    # idf — 여러 문서에 흔한 토큰은 가중치↓
    N = max(1, len(rows))
    df: dict[str, int] = {}
    doc_tok = []
    for r in rows:
        title_t = _tok(r["title"])
        meta_t = _tok((r["tags"] or "") + " " + (r["region"] or "") + " " + (r["category"] or ""))
        body_t = _tok(r["body"])
        allt = title_t | meta_t | body_t
        doc_tok.append((title_t, meta_t, body_t))
        for t in allt:
            df[t] = df.get(t, 0) + 1
    scored = []
    for r, (title_t, meta_t, body_t) in zip(rows, doc_tok):
        scope = (r["region"] or "").strip()
        if region and scope not in (region, "전국", ""):
            continue
        s = 0.0
        for t in qtoks:
            if t not in title_t and t not in meta_t and t not in body_t:
                continue
            idf = math.log(1 + N / (1 + df.get(t, 0)))
            w = 3 if t in title_t else (2 if t in meta_t else 1)
            s += w * idf
        if region and scope == region:
            s += 2.0
        if s > 0:
            scored.append((s, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    out = [r for _, r in scored[:limit]]
    return out


# ---------- news (부동산 뉴스 KB — 누적) ----------
def news_upsert(items: list[dict]) -> int:
    """뉴스 항목 누적(link PK 중복 무시). 새로 추가된 건수 반환."""
    if not items:
        return 0
    c = conn()
    before = c.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    c.executemany("INSERT OR IGNORE INTO news(link,title,descr,source,topic,pubdate,ts) "
                  "VALUES(?,?,?,?,?,?,?)",
                  [(i["link"], i.get("title"), i.get("descr"), i.get("source"),
                    i.get("topic"), i.get("pubdate"), int(time.time())) for i in items])
    c.commit()
    added = c.execute("SELECT COUNT(*) FROM news").fetchone()[0] - before
    c.close()
    return added


def news_list(topic: str | None = None, limit: int = 60) -> list[dict]:
    return _news_by_publication(topic, limit, since=0)


def news_since(topic: str | None, days: int = 30, limit: int = 40) -> list[dict]:
    """수집 시각으로 후보를 좁힌 뒤 실제 발행 시각순으로 최근 기사만 선택한다."""
    return _news_by_publication(topic, limit, since=time.time() - days * 86400)


def _news_by_publication(topic: str | None, limit: int, *, since: float) -> list[dict]:
    from realty_signal.ingest.news import housing_topic, published
    now = time.time()
    params = [int(since)]
    sql = "SELECT title,descr,source,pubdate,link FROM news WHERE ts>=?"
    # Bound unwindowed reads for listing discovery and the news archive.
    if not since:
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(max(600, limit * 2))
    c = conn()
    try:
        rows = c.execute(sql, params).fetchall()
    finally:
        c.close()
    dated = []
    for title, descr, source, pubdate, link in rows:
        # Older records were tagged with the first matching query. Recheck before filtering or limiting.
        label = housing_topic(title)
        if not label or topic not in (None, "", "전체", label):
            continue
        dt = published(pubdate)
        if dt and since <= dt.timestamp() <= now:
            dated.append((dt, {"title": title, "descr": descr, "source": source, "topic": label,
                               "pubdate": pubdate, "link": link}))
    dated.sort(key=lambda row: (row[0], row[1]["link"]), reverse=True)
    return [item for _, item in dated[:limit]]


def news_recent_for_ai(limit: int = 15) -> list[dict]:
    """AI 리포트용 최근 뉴스 요약(제목+토픽) — 정책·시장 맥락 주입용."""
    return [{"title": n["title"], "topic": n["topic"], "date": n["pubdate"]}
            for n in news_since(None, 30, limit)]


def decision_snap_put(uid: int, entity_id: str, week: str, payload: dict) -> None:
    c = conn()
    c.execute(
        "INSERT OR REPLACE INTO decision_snap(uid,entity_id,week,data,ts) VALUES(?,?,?,?,?)",
        (uid, entity_id, week, json.dumps(payload, ensure_ascii=False), int(time.time())),
    )
    c.commit()
    c.close()


def decision_snap_week(uid: int, week: str) -> list[dict]:
    c = conn()
    rows = c.execute(
        "SELECT entity_id, data FROM decision_snap WHERE uid=? AND week=?", (uid, week),
    ).fetchall()
    c.close()
    out = []
    for entity_id, data in rows:
        payload = json.loads(data)
        payload["entity_id"] = entity_id
        out.append(payload)
    return out


def decision_snap_weeks(uid: int) -> list[str]:
    c = conn()
    rows = c.execute(
        "SELECT DISTINCT week FROM decision_snap WHERE uid=? ORDER BY week", (uid,),
    ).fetchall()
    c.close()
    return [r[0] for r in rows]
