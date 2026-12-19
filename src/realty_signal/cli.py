"""CLI — KB 주간 시계열 엑셀에서 지역별 매수·매도 시그널 리포트/대시보드.

사용:
  signal report <엑셀경로>                 # 시그널 요약 테이블
  signal report <엑셀경로> --region 서울    # 특정 지역 시계열 추이
  signal report <엑셀경로> --only STRONG_BUY,BUY
  signal build  <엑셀경로>                 # parquet 캐시 생성(대시보드용)
  signal serve                            # 대시보드 웹서버 실행
"""

from __future__ import annotations

import time

import os
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from realty_signal import db, store
from realty_signal.brain import snapshots
from realty_signal.ingest import kb_weekly
from realty_signal.signals.engine import SignalConfig, evaluate

app = typer.Typer(add_completion=False, help="KB 주간 시계열 아파트 시그널 분석")
console = Console()

_COLOR = {
    "STRONG_BUY": "bold green",
    "BUY": "green",
    "WATCH": "yellow",
    "NEUTRAL": "white",
    "SELL_RISK": "bold red",
}


@app.command()
def build(path: Path = typer.Argument(..., exists=True, help="KB 주간 시계열 .xlsx")):
    """엑셀을 파싱해 parquet 캐시 생성 (대시보드/반복조회용)."""
    console.print(f"[dim]파싱: {path.name}[/dim]")
    kb = store.build(path)
    console.print(f"[green]캐시 저장 완료[/green] → {store.CACHE_FILE} "
                  f"(지역 {len(kb.regions)} · 최신 {kb.last_date.date()})")


@app.command("collect-external")
def collect_external(source: str = typer.Option("hank", help="쉼표로 구분. 기본은 hank. aptgin 은 건너뛴다")):
    """외부 목록 수집. 행크 진행 아파트를 캐시에 쓴다. 세션은 저장하지 않는다."""
    from realty_signal.ingest.external import collect, write_hank_cache

    names = [part.strip() for part in source.split(",") if part.strip()]
    try:
        results = collect(names)
    except Exception as exc:
        console.print(f"[red]수집 불가:[/red] {exc}")
        raise typer.Exit(1) from exc
    for result in results:
        if result.skipped:
            console.print(f"[yellow]{result.name}[/yellow] 건너뜀 — {result.error}")
            continue
        if not result.ok:
            console.print(f"[red]{result.name}[/red] 실패 — {result.error}")
            continue
        if result.name == "hank":
            write_hank_cache(result)
            tail = " · 페이지 상한" if result.truncated else ""
            console.print(f"[green]hank[/green] {result.count}건{tail}")
        else:
            console.print(f"[green]{result.name}[/green] {result.count}건")


@app.command()
def fetch():
    """KB 데이터허브에서 최신 지표를 자동 수집해 캐시 갱신 (엑셀 불필요)."""
    console.print("[dim]KB 데이터허브 수집 중…[/dim]")
    kb = store.fetch()
    # 수집 경로가 CLI 든 서버든 '마지막 수집 시각'은 한 곳에 남긴다 —
    # 예전엔 서버(_do_refresh)만 기록해, launchd 로 매주 받아도 신선도 패널이
    # '47일 전'이라고 표시했다(2026-09-06 조사).
    db.kv_set("last_kb_fetch", time.time())
    console.print(f"[green]수집 완료[/green] → {store.CACHE_FILE} "
                  f"(지역 {len(kb.regions)} · 지표 {len(kb.metrics)} · 최신 {kb.last_date.date()})")


@app.command("region-audit")
def region_audit_cmd():
    """운영 DB의 지역 키 상태를 개인정보 없는 집계로만 읽는다. 자료는 변경하지 않는다."""
    import json
    from realty_signal import region_identity_audit

    try:
        kb = store.load()
        report = region_identity_audit.audit(db.DB, kb)
    except (FileNotFoundError, ValueError, OSError) as exc:
        console.print(f"[red]지역 감사 불가:[/red] {type(exc).__name__}")
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(report, ensure_ascii=False, sort_keys=True))


@app.command("issued-outcomes")
def issued_outcomes_cmd():
    """실제 발행 판정의 성숙한 12주 결과를 개인정보 없이 읽기 전용 집계한다."""
    import json
    import sqlite3
    from realty_signal.services import issued_outcomes

    try:
        report = issued_outcomes.audit_database(store.load(), db.DB)
    except (FileNotFoundError, ValueError, OSError, sqlite3.DatabaseError) as exc:
        console.print(f"[red]발행 판정 감사 불가:[/red] {type(exc).__name__}")
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(report, ensure_ascii=False, sort_keys=True))


def _macos_notify(title: str, message: str):
    """macOS 알림 센터로 푸시 (실패해도 무시)."""
    import shutil
    import subprocess

    osa = shutil.which("osascript")
    if not osa:
        return
    safe = message.replace('"', "'")[:240]
    subprocess.run(
        [osa, "-e", f'display notification "{safe}" with title "{title}"'],
        capture_output=True,
    )


@app.command()
def watch(
    quiet: bool = typer.Option(False, help="변화 없으면 출력 생략(cron용)"),
    notify: bool = typer.Option(False, help="변화 시 macOS 알림 센터로 푸시"),
):
    """최신 지표 수집 → 지난주 대비 등급 변화 지역 알림 + 스냅샷 갱신."""
    kb = store.fetch()
    db.kv_set("last_kb_fetch", time.time())   # fetch 와 같은 이유 — 수집 시각은 한 곳에
    df = evaluate(kb, SignalConfig(), store.load_supply())
    as_of = str(kb.last_date.date())
    prev = snapshots.load()
    changes = snapshots.diff(prev, df)

    if prev.get("as_of") == as_of and not changes:
        if not quiet:
            console.print(f"[dim]변화 없음 (데이터 {as_of}, 이전과 동일)[/dim]")
        return
    cur = dict(zip(df["region"], df["signal"]))
    if not changes:
        snapshots.advance(cur, as_of, df)
        if not quiet:
            console.print(f"[dim]등급 변화 없음 (데이터 {as_of})[/dim]")
        return

    table = Table(title=f"시그널 변화 ({as_of}, 지난주 대비)", header_style="bold")
    for col in ["지역", "방향", "이전→현재", "근거"]:
        table.add_column(col, overflow="fold")
    for ch in changes:
        color = "green" if ch["delta"] > 0 and ch["new"] != "SELL_RISK" else "red"
        table.add_row(ch["region"], f"[{color}]{ch['direction']}[/{color}]",
                      f"{ch['old']} → {ch['new']}", ch["근거"])
    console.print(table)
    console.print(f"\n[bold]{len(changes)}개 지역 등급 변화[/bold]")
    if notify:
        top = ", ".join(f"{c['region']} {c['old']}→{c['new']}" for c in changes[:3])
        _macos_notify(f"부동산 시그널 변화 {len(changes)}건 ({as_of})", top)
    snapshots.advance(cur, as_of, df)   # 스냅샷을 당길 땐 알림 로그도 같이 — 서버만 쓰면 주가 통째로 빈다
    _warm_favorites_quiet(quiet)


@app.command("brief")
def brief_cmd(
    send: bool = typer.Option(False, help="TELEGRAM_BOT_TOKEN 설정 시 실제 발송"),
    quiet: bool = typer.Option(False, help="dry-run 본문 출력 생략"),
    force: bool = typer.Option(False, help="변화가 없어도 생성"),
):
    """텔레그램 연결 유저에게 Nick 데일리 브리핑 생성(·발송).

    서버가 매일 자동 발송(BRIEFING_HOUR, 기본 KST 08시)하므로 보통은 확인용.
    """
    from realty_signal import briefing, config, telegram

    config.load_env()
    telegram.poll_updates()          # 대기 중인 연결 먼저 처리
    if send and not telegram.available():
        console.print("[yellow]TELEGRAM_BOT_TOKEN 미설정[/yellow] — dry-run으로 출력합니다.")
        send = False
    stats = briefing.run(send=send, quiet=quiet, force=force)
    console.print(
        f"[green]브리핑[/green] 대상 {stats['total']} · 발송 {stats['sent']} · "
        f"변화없음 {stats['skipped']} · dry-run {stats['dry_run']} · 오류 {stats['errors']}"
    )


def _warm_favorites_quiet(quiet: bool) -> None:
    """관심단지 실거래 캐시 주간 워밍 — 사용자 콜드스타트 제거. best-effort."""
    try:
        from realty_signal.api import warm_favorite_complexes
        r = warm_favorite_complexes()
        if not quiet:
            console.print(f"[dim]관심단지 워밍: 신규 {r.get('warmed',0)} · 스킵 {r.get('skipped',0)}[/dim]")
    except Exception as e:  # noqa: BLE001
        if not quiet:
            console.print(f"[dim]관심단지 워밍 생략: {e}[/dim]")


@app.command()
def localities():
    """수도권 시군구 저평가 분석 데이터 수집 (국토부·ODsay·상가·OSM, 수 분 소요)."""
    console.print("[dim]수도권 시군구 입지·가격 수집 중… (수 분)[/dim]")
    df = store.build_localities()
    console.print(f"[green]완료[/green] → {store.LOCALITY_FILE} ({len(df)}개 지역)")
    if len(df):
        top = df.nlargest(5, "저평가도")[["region", "입지점수", "price", "저평가도"]]
        console.print(top.to_string(index=False))


@app.command()
def volumes():
    """시군구 월별 거래량 수집 (국토부, 수 분 소요)."""
    console.print("[dim]시군구 거래량 수집 중…[/dim]")
    v = store.build_volumes()
    console.print(f"[green]완료[/green] → {store.VOLUME_FILE} ({len(v)}개 지역)")


@app.command("v2-collect")
def v2_collect(
    start: str = typer.Option("200801", help="수집 시작월 YYYYMM"),
    end: str = typer.Option("202609", help="수집 종료월 YYYYMM"),
    workers: int = typer.Option(4, min=1, max=8, help="국토부 API 병렬 요청 수"),
    retries: int = typer.Option(2, min=0, max=5, help="실패 월의 추가 재시도 횟수"),
):
    """V-2 실거래 검증용 시군구 월별 중위 평단가를 재개 가능 캐시로 수집한다."""
    from realty_signal import config, real_trade

    config.load_env()
    key = config.public_data_key()
    if not key:
        console.print("[red]PUBLIC_DATA_KEY 없음[/red]")
        raise typer.Exit(1)
    kb = store.load()
    lawds = real_trade.target_lawds(kb.codes)
    months = real_trade.month_range(start, end)
    console.print(f"[dim]V-2 실거래 수집: 시군구 {len(lawds)} × {len(months)}개월 = {len(lawds) * len(months):,}건[/dim]")
    stats = real_trade.collect(
        lawds, months, key, store.V2_REAL_TRADE_DIR, workers=workers, retries=retries,
        progress=lambda done, total: console.print(f"[dim]진행 {done:,}/{total:,}[/dim]"),
    )
    console.print(f"[green]V-2 수집[/green] 신규 {stats['fetched']:,} · 캐시 {stats['cached']:,} · 재시도 {stats['retried']:,} · 실패 {stats['failed']:,} / {stats['total']:,}")


@app.command()
def serve(
    host: str = typer.Option(lambda: os.environ.get("HOST", "127.0.0.1")),
    port: int = typer.Option(lambda: int(os.environ.get("PORT", "8765"))),
):
    """대시보드 웹서버 실행. 캐시 없으면 기동 시 자동 수집(lifespan)."""
    import uvicorn
    from realty_signal.services import offline_reclaim

    offline_reclaim.before_serve()
    console.print(f"[green]대시보드:[/green] http://{host}:{port}")
    uvicorn.run("realty_signal.api:app", host=host, port=port, log_level="warning")


@app.command()
def strength(
    rebuild: bool = typer.Option(False, "--rebuild", help="캐시 재계산"),
):
    """시장강도 프록시 요약 (거래량비+급매)."""
    from realty_signal.ingest import pipeline
    if rebuild or not pipeline.load_market_strength():
        if not store.CACHE_FILE.exists():
            console.print("[yellow]캐시 없음 — signal fetch 먼저[/yellow]")
            raise typer.Exit(1)
        data = pipeline.build_market_strength()
        console.print(f"[green]재계산[/green] {data.get('count')}지역 → {pipeline.STRENGTH_FILE}")
    else:
        data = pipeline.load_market_strength()
    health = pipeline.cache_health()
    console.print(f"[dim]pipeline status: {health['status']}[/dim]")
    rows = sorted((data.get("regions") or {}).items(),
                  key=lambda kv: kv[1].get("시장강도") or 0, reverse=True)[:15]
    table = Table(title="시장강도 TOP")
    table.add_column("지역")
    table.add_column("강도")
    table.add_column("라벨")
    table.add_column("거래량비")
    for region, v in rows:
        table.add_row(region, str(v.get("시장강도")), v.get("시장강도라벨") or "",
                      str(v.get("거래량비") if v.get("거래량비") is not None else "–"))
    console.print(table)


@app.command("outcomes-label")
def outcomes_label_cmd():
    """outcome 스냅샷 → N주 후 KB 가격 라벨 (Phase 2)."""
    from realty_signal.brain import outcomes
    if not store.CACHE_FILE.exists():
        console.print("[yellow]캐시 없음 — signal fetch 먼저[/yellow]")
        raise typer.Exit(1)
    kb = store.load()
    r = outcomes.label_from_kb(kb)
    console.print(f"[green]라벨 {r['labeled']}건[/green] (snapshots {r['snapshots']})")
    s = outcomes.label_summary()
    console.print(f"[dim]시그널별: {list(s.get('by_signal', {}).keys())}[/dim]")


@app.command()
def calibrate(
    save: bool = typer.Option(False, help="제안을 kv에 저장"),
):
    """백테스트 기반 SignalConfig 보정 제안 (자동 적용 안 함)."""
    from realty_signal.brain import calibrate as cal
    if not store.CACHE_FILE.exists():
        console.print("[yellow]캐시 없음 — signal fetch 먼저[/yellow]")
        raise typer.Exit(1)
    kb = store.load()
    prop = cal.build_proposal(kb)
    if save:
        cal.save_proposal(prop)
        console.print("[green]제안 저장됨[/green]")
    table = Table(title=f"CalibrationProposal ({prop['generated_at']})")
    table.add_column("param")
    table.add_column("변경")
    table.add_column("근거")
    for s in prop.get("suggestions") or []:
        table.add_row(s["param"], f"{s['from']}→{s['to']}", s.get("reason", ""))
    if prop.get("suggestions"):
        console.print(table)
    else:
        console.print("[dim]개선 제안 없음 (baseline 유지)[/dim]")
    console.print(f"[dim]{prop.get('disclaimer', '')}[/dim]")


@app.command()
def backup():
    """app.db 를 S3 호환 스토리지로 백업 (env 설정 시). 수동/cron 실행용."""
    from realty_signal import backup as bk
    if not bk.enabled():
        console.print("[yellow]백업 env 미설정[/yellow] (BACKUP_S3_BUCKET/KEY_ID/SECRET)")
        raise typer.Exit(1)
    key = bk.run_backup()
    console.print(f"[green]백업 완료:[/green] {key}" if key else "[red]백업 실패[/red]")


@app.command("backup-verify")
def backup_verify(key: str = typer.Argument(..., help="검증할 signalapt/app-*.db.gz 오브젝트 키")):
    """S3 백업을 임시 DB에 복원·검증한다. 운영 DB는 변경하지 않는다."""
    from realty_signal import backup as bk
    try:
        result = bk.verify_remote(key)
    except Exception as exc:  # noqa: BLE001 — 운영 명령은 실패를 종료 코드로 드러낸다.
        console.print(f"[red]백업 복원 검증 실패:[/red] {type(exc).__name__}")
        raise typer.Exit(1) from exc
    console.print(f"[green]임시 복원 검증 완료[/green] · sha256 {result['sha256']}")
    console.print(f"용량 {result['restored_bytes']} bytes · 무결성 {result['integrity']}")
    console.print("핵심 테이블 행 수: " + ", ".join(f"{name}={count}" for name, count in result["row_counts"].items()))


@app.command()
def report(
    path: Path = typer.Argument(..., exists=True, help="KB 주간 시계열 .xlsx 경로"),
    region: str = typer.Option(None, help="특정 지역의 최근 추이만 보기"),
    only: str = typer.Option(None, help="표시할 시그널 (쉼표구분: STRONG_BUY,BUY,...)"),
    weeks: int = typer.Option(4, help="모멘텀 산정 주 수"),
):
    """시그널 리포트 출력."""
    console.print(f"[dim]로딩: {path.name}[/dim]")
    kb = kb_weekly.load(path)
    console.print(
        f"[dim]지역 {len(kb.regions)}개 · 지표 {len(kb.metrics)}종 · 최신 {kb.last_date.date()}[/dim]\n"
    )

    if region:
        _region_trend(kb, region, weeks)
        return

    df = evaluate(kb, SignalConfig(momentum_weeks=weeks))
    if only:
        keep = {s.strip().upper() for s in only.split(",")}
        df = df[df["signal"].isin(keep)]

    table = Table(title=f"지역별 시그널 (최신 {kb.last_date.date()})", header_style="bold")
    for col in df.columns:
        table.add_column(col, overflow="fold")
    for _, r in df.iterrows():
        style = _COLOR.get(r["signal"], "white")
        table.add_row(*[f"[{style}]{r['signal']}[/{style}]" if c == "signal"
                        else ("" if r[c] is None else str(r[c])) for c in df.columns])
    console.print(table)

    counts = df["signal"].value_counts()
    summary = "  ".join(f"[{_COLOR.get(k,'white')}]{k}={v}[/]" for k, v in counts.items())
    console.print(f"\n{summary}")


def _region_trend(kb, region: str, weeks: int):
    if region not in kb.regions:
        cand = [r for r in kb.regions if region in r]
        console.print(f"[red]'{region}' 없음.[/red] 유사: {', '.join(cand[:10]) or '없음'}")
        raise typer.Exit(1)

    table = Table(title=f"{region} — 최근 {weeks}주", header_style="bold")
    table.add_column("주")
    metrics = [m for m in ["jeonse_supply", "buyer_demand", "buyer_superiority",
                           "sale_change", "jeonse_change"] if m in kb.metrics]
    label = {"jeonse_supply": "전세수급", "buyer_demand": "매수세우위",
             "buyer_superiority": "매수우위지수", "sale_change": "매매증감%",
             "jeonse_change": "전세증감%"}
    for m in metrics:
        table.add_column(label[m])

    series = {m: kb.series(region, m) for m in metrics}
    dates = sorted(set().union(*[s.tail(weeks).index for s in series.values()]))
    for d in dates:
        cells = [str(d.date())]
        for m in metrics:
            v = series[m].get(d)
            cells.append("" if v is None else f"{v:.2f}")
        table.add_row(*cells)
    console.print(table)


if __name__ == "__main__":
    app()
