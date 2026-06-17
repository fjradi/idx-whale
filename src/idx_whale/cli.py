"""
idx-whale CLI

Commands:
  init          Create DB tables and seed watchlist from watchlist.yaml
  ingest        Run all ingesters for today (or a specific date)
  backfill      Ingest broker + price data for the last N trading days
  report        Print the daily Markdown digest to stdout
  status        Show ingestion run summary
"""

from __future__ import annotations

import logging
import sys
from datetime import date, timedelta
from typing import Optional

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from idx_whale.config import get_settings, get_watchlist

app = typer.Typer(
    name="idx-whale",
    help="IDX whale / large-player activity tracker",
    add_completion=False,
)
console = Console()
err = Console(stderr=True)


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        handlers=[RichHandler(console=err, show_path=False, markup=True)],
    )


def _trading_dates(since: date, until: date) -> list[date]:
    """Return weekdays in [since, until] as a proxy for trading dates."""
    days = []
    d = since
    while d <= until:
        if d.weekday() < 5:  # Mon–Fri
            days.append(d)
        d += timedelta(days=1)
    return days


# ── init ─────────────────────────────────────────────────────────────────────

@app.command()
def init(
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Create DB tables and sync watchlist from watchlist.yaml."""
    _setup_logging(verbose)
    from idx_whale.db.session import check_connection, init_db
    from idx_whale.db.models import Watchlist
    from idx_whale.db.session import get_session
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    if not check_connection():
        err.print("[red]Cannot connect to database. Check DATABASE_URL in .env[/red]")
        raise typer.Exit(1)

    init_db()
    console.print("[green]✓[/green] Tables created (or already exist)")

    wl = get_watchlist()
    with get_session() as session:
        for tc in wl.tickers:
            stmt = (
                pg_insert(Watchlist)
                .values(
                    ticker=tc.ticker,
                    name=tc.name,
                    baseline_days=tc.baseline_days,
                    min_streak=tc.min_streak,
                    disclosure_source=tc.disclosure_source,
                )
                .on_conflict_do_update(
                    index_elements=["ticker"],
                    set_={
                        "name": pg_insert(Watchlist).excluded.name,
                        "baseline_days": pg_insert(Watchlist).excluded.baseline_days,
                        "min_streak": pg_insert(Watchlist).excluded.min_streak,
                        "disclosure_source": pg_insert(Watchlist).excluded.disclosure_source,
                    },
                )
            )
            session.execute(stmt)

    console.print(f"[green]✓[/green] Synced {len(wl.tickers)} tickers to watchlist")


# ── ingest ────────────────────────────────────────────────────────────────────

@app.command()
def ingest(
    trade_date: Optional[str] = typer.Option(None, "--date", "-d", help="YYYY-MM-DD (default: today)"),
    ticker: Optional[str] = typer.Option(None, "--ticker", "-t", help="Single ticker (default: all watchlist)"),
    skip_disclosures: bool = typer.Option(False, "--skip-disclosures"),
    skip_broker: bool = typer.Option(False, "--skip-broker"),
    skip_price: bool = typer.Option(False, "--skip-price"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run ingesters for a single date (default: today)."""
    _setup_logging(verbose)
    from idx_whale.config import TickerConfig
    from idx_whale.ingestion.disclosures import DisclosureIngester
    from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
    from idx_whale.price.fetcher import ingest_price
    from idx_whale.signals.broker_scoring import score_ticker

    run_date = date.fromisoformat(trade_date) if trade_date else date.today()
    wl = get_watchlist()
    tickers = [t for t in wl.tickers if t.ticker == ticker] if ticker else wl.tickers

    for tc in tickers:
        console.print(f"[bold]{tc.ticker}[/bold]")

        if not skip_disclosures:
            ing = DisclosureIngester(tc)
            results = ing.ingest(tc.ticker, [run_date])
            for r in results:
                _print_result(r)

        if not skip_broker:
            ing = BrokerSummaryIngester(tc)
            results = ing.ingest(tc.ticker, [run_date])
            for r in results:
                _print_result(r)

        if not skip_price:
            ok = ingest_price(tc.ticker, run_date)
            console.print(f"  price: {'ok' if ok else 'no data'}")

        if not skip_broker:
            n = score_ticker(tc.ticker, run_date, tc.baseline_days, tc.min_streak)
            console.print(f"  signals computed: {n}")


# ── backfill ──────────────────────────────────────────────────────────────────

@app.command()
def backfill(
    days: int = typer.Option(None, "--days", "-n", help="Trading days to backfill (default: BACKFILL_DAYS from .env)"),
    ticker: Optional[str] = typer.Option(None, "--ticker", "-t"),
    skip_price: bool = typer.Option(False, "--skip-price"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Backfill broker + price data for the last N trading days."""
    _setup_logging(verbose)
    from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
    from idx_whale.price.fetcher import ingest_price
    from idx_whale.signals.broker_scoring import score_ticker

    settings = get_settings()
    n_days = days or settings.backfill_days
    today = date.today()
    dates = _trading_dates(today - timedelta(days=n_days * 2), today - timedelta(days=1))
    dates = dates[-n_days:]  # keep exactly n_days most recent trading days

    wl = get_watchlist()
    tickers = [t for t in wl.tickers if t.ticker == ticker] if ticker else wl.tickers

    console.print(f"Backfilling {n_days} trading days for {len(tickers)} tickers")

    for tc in tickers:
        console.print(f"\n[bold]{tc.ticker}[/bold]")
        ing = BrokerSummaryIngester(tc)
        results = ing.ingest(tc.ticker, dates)
        ok = sum(1 for r in results if r.status == "ok")
        skipped = sum(r.skipped for r in results)
        console.print(f"  broker: {ok} dates ingested, {skipped} already loaded")

        if not skip_price:
            price_ok = 0
            for d in dates:
                if ingest_price(tc.ticker, d):
                    price_ok += 1
            console.print(f"  price: {price_ok}/{len(dates)} dates")

        # score all loaded dates
        signals_total = 0
        for d in dates:
            signals_total += score_ticker(tc.ticker, d, tc.baseline_days, tc.min_streak)
        console.print(f"  signals computed: {signals_total} rows")


# ── report ────────────────────────────────────────────────────────────────────

@app.command()
def report(
    report_date: Optional[str] = typer.Option(None, "--date", "-d", help="YYYY-MM-DD"),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Write to file instead of stdout"),
) -> None:
    """Print (or save) the Markdown daily digest."""
    from idx_whale.report.digest import build_digest

    d = date.fromisoformat(report_date) if report_date else None
    md = build_digest(d)

    if output:
        with open(output, "w") as fh:
            fh.write(md)
        console.print(f"[green]✓[/green] Digest written to {output}")
    else:
        print(md)


# ── status ────────────────────────────────────────────────────────────────────

@app.command()
def status(
    days: int = typer.Option(7, "--days", "-n"),
) -> None:
    """Show recent ingestion run summary."""
    from idx_whale.db.models import IngestionRun
    from idx_whale.db.session import get_session
    from sqlalchemy import select
    from datetime import datetime, timezone

    since = date.today() - timedelta(days=days)
    with get_session() as session:
        rows = session.execute(
            select(IngestionRun)
            .where(IngestionRun.ran_at >= since)
            .order_by(IngestionRun.ran_at.desc())
            .limit(100)
        ).scalars().all()

    table = Table(title=f"Ingestion runs (last {days} days)")
    table.add_column("Time", style="dim")
    table.add_column("Source")
    table.add_column("Ticker")
    table.add_column("Date")
    table.add_column("Status")
    table.add_column("Records")
    table.add_column("Error", max_width=40)

    for r in rows:
        status_style = "green" if r.status == "ok" else ("yellow" if r.status == "partial" else "red")
        table.add_row(
            r.ran_at.strftime("%m-%d %H:%M"),
            r.source_type,
            r.ticker or "—",
            str(r.run_date or "—"),
            f"[{status_style}]{r.status}[/{status_style}]",
            str(r.records_upserted or 0),
            r.error_message or "",
        )

    console.print(table)


# ── helpers ───────────────────────────────────────────────────────────────────

def _print_result(result) -> None:
    icon = "✓" if result.status == "ok" else ("~" if result.status == "partial" else "✗")
    style = "green" if result.status == "ok" else ("yellow" if result.status == "partial" else "red")
    msg = f"  [{style}]{icon}[/{style}] {result.source_type}: {result.records_upserted} upserted"
    if result.status != "ok" and result.error_message:
        msg += f" — {result.error_message}"
    console.print(msg)


if __name__ == "__main__":
    app()
