"""
idx-whale CLI

Commands:
  init          Create DB tables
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

from idx_whale.config import get_settings, fetch_all_ticker_codes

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
    """Create DB tables."""
    _setup_logging(verbose)
    from idx_whale.db.session import check_connection, init_db

    if not check_connection():
        err.print("[red]Cannot connect to database. Check DATABASE_URL in .env[/red]")
        raise typer.Exit(1)

    init_db()
    console.print("[green]✓[/green] Tables created (or already exist)")


# ── ingest ────────────────────────────────────────────────────────────────────

@app.command()
def ingest(
    trade_date: Optional[str] = typer.Option(None, "--date", "-d", help="YYYY-MM-DD (default: today)"),
    ticker: Optional[str] = typer.Option(None, "--ticker", "-t", help="Single ticker (default: all IDX tickers)"),
    skip_disclosures: bool = typer.Option(False, "--skip-disclosures"),
    skip_broker: bool = typer.Option(False, "--skip-broker"),
    skip_price: bool = typer.Option(False, "--skip-price"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run ingesters for a single date (default: today)."""
    _setup_logging(verbose)
    from idx_whale.ingestion.disclosures import DisclosureIngester
    from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
    from idx_whale.ingestion.stock_summary import StockSummaryIngester

    run_date = date.fromisoformat(trade_date) if trade_date else date.today()
    tickers = [ticker.upper()] if ticker else fetch_all_ticker_codes()

    # 1) Disclosures — per-ticker.
    if not skip_disclosures:
        ing = DisclosureIngester()
        for t in tickers:
            console.print(f"[bold]{t}[/bold]")
            for r in ing.ingest(t, [run_date]):
                _print_result(r)

    # 2) Stock summary — ONE fetch covers price + foreign flow for all tickers.
    console.print("[bold]stock summary (price + foreign flow)[/bold]")
    if not skip_price:
        ss = StockSummaryIngester()
        _print_result(ss.ingest_date(run_date))

    # 3) Broker summary — ONE fetch for market-wide breadth.
    console.print("[bold]market broker breadth[/bold]")
    if not skip_broker:
        bs = BrokerSummaryIngester()
        _print_result(bs.ingest_date(run_date))


# ── backfill ──────────────────────────────────────────────────────────────────

@app.command()
def backfill(
    days: int = typer.Option(None, "--days", "-n", help="Trading days to backfill (default: BACKFILL_DAYS from .env)"),
    skip_price: bool = typer.Option(False, "--skip-price"),
    skip_broker: bool = typer.Option(False, "--skip-broker"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Backfill price, foreign flow, and market breadth for the last N trading days."""
    _setup_logging(verbose)
    from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
    from idx_whale.ingestion.stock_summary import StockSummaryIngester

    settings = get_settings()
    n_days = days or settings.backfill_days
    today = date.today()
    dates = _trading_dates(today - timedelta(days=n_days * 2), today - timedelta(days=1))
    dates = dates[-n_days:]  # keep exactly n_days most recent trading days

    console.print(f"Backfilling {n_days} trading days (all IDX tickers)")

    stock_ing = StockSummaryIngester()
    broker_ing = BrokerSummaryIngester()

    for d in dates:
        console.print(f"\n[bold]{d.isoformat()}[/bold]")
        if not skip_price:
            _print_result(stock_ing.ingest_date(d))
        if not skip_broker:
            _print_result(broker_ing.ingest_date(d))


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

def _honest(result) -> None:
    """Downgrade an 'ok' run that produced nothing and wasn't a deliberate skip.

    The original ingest path reported green '✓ ... 0 upserted' when an endpoint
    silently returned no data — masking real failures. A genuine success must
    write ≥1 row; an empty-but-skipped run keeps 'ok'.
    """
    if (
        result.status == "ok"
        and (result.records_upserted or 0) == 0
        and (result.skipped or 0) == 0
    ):
        result.status = "partial"
        result.error_message = result.error_message or "0 rows upserted"


def _print_result(result) -> None:
    _honest(result)
    icon = "✓" if result.status == "ok" else ("~" if result.status == "partial" else "✗")
    style = "green" if result.status == "ok" else ("yellow" if result.status == "partial" else "red")
    msg = f"  [{style}]{icon}[/{style}] {result.source_type}: {result.records_upserted} upserted"
    if result.status != "ok" and result.error_message:
        msg += f" — {result.error_message}"
    console.print(msg)


if __name__ == "__main__":
    app()
