"""
Daily digest — queries last day's data and renders a Markdown report.

Output is intentionally Markdown-only so it can be piped into a Telegram
bot, emailed as HTML, or written to a file without further transformation.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from sqlalchemy import select, func

from idx_whale.db.models import (
    DisclosureEvent,
    ForeignFlowDaily,
    MarketBrokerDaily,
)
from idx_whale.db.session import get_session


def _most_recent_trade_date() -> Optional[date]:
    with get_session() as session:
        row = session.execute(
            select(func.max(ForeignFlowDaily.trade_date))
        ).fetchone()
    return row[0] if row else None


def _fetch_foreign_flow(trade_date: date) -> list[dict]:
    with get_session() as session:
        rows = session.execute(
            select(
                ForeignFlowDaily.ticker,
                ForeignFlowDaily.foreign_buy,
                ForeignFlowDaily.foreign_sell,
                ForeignFlowDaily.nbsa,
            )
            .where(ForeignFlowDaily.trade_date == trade_date)
            .order_by(ForeignFlowDaily.ticker)
        ).fetchall()
    return [r._asdict() for r in rows]


def _fetch_market_breadth(trade_date: date, limit: int = 10) -> list[dict]:
    """Top-N market-wide brokers by traded value (breadth / context only)."""
    with get_session() as session:
        rows = session.execute(
            select(
                MarketBrokerDaily.broker_code,
                MarketBrokerDaily.firm_name,
                MarketBrokerDaily.volume,
                MarketBrokerDaily.value,
                MarketBrokerDaily.frequency,
            )
            .where(MarketBrokerDaily.trade_date == trade_date)
            .order_by(MarketBrokerDaily.value.desc().nullslast())
            .limit(limit)
        ).fetchall()
    return [r._asdict() for r in rows]



def _fetch_disclosures(since: date) -> list[dict]:
    with get_session() as session:
        rows = session.execute(
            select(
                DisclosureEvent.ticker,
                DisclosureEvent.filed_at,
                DisclosureEvent.tx_date,
                DisclosureEvent.entity_name,
                DisclosureEvent.role,
                DisclosureEvent.shares_before,
                DisclosureEvent.shares_after,
                DisclosureEvent.pct_change,
                DisclosureEvent.transaction_type,
                DisclosureEvent.price_per_share,
                DisclosureEvent.ai_extracted,
                DisclosureEvent.source_url,
            )
            .where(DisclosureEvent.filed_at >= since)
            .order_by(DisclosureEvent.ticker, DisclosureEvent.filed_at.desc())
        ).fetchall()
    return [r._asdict() for r in rows]


def _fmt_idr(value) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
        if abs(v) >= 1e12:
            return f"Rp {v / 1e12:.2f}T"
        if abs(v) >= 1e9:
            return f"Rp {v / 1e9:.2f}B"
        if abs(v) >= 1e6:
            return f"Rp {v / 1e6:.2f}M"
        return f"Rp {v:,.0f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_pct(value) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
        return f"{v:+.2f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_shares(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def _fmt_shares_signed(value) -> str:
    """Signed, compact share count for NBSA (e.g. +58.3M, −9.5M)."""
    if value is None:
        return "—"
    try:
        v = float(value)
        sign = "+" if v >= 0 else "−"
        a = abs(v)
        if a >= 1e9:
            return f"{sign}{a / 1e9:.2f}B"
        if a >= 1e6:
            return f"{sign}{a / 1e6:.1f}M"
        if a >= 1e3:
            return f"{sign}{a / 1e3:.1f}K"
        return f"{sign}{a:,.0f}"
    except (TypeError, ValueError):
        return "—"


def build_digest(report_date: Optional[date] = None) -> str:
    if report_date is None:
        report_date = _most_recent_trade_date() or date.today()

    disclosure_since = report_date - timedelta(days=7)

    foreign_flow = _fetch_foreign_flow(report_date)
    breadth = _fetch_market_breadth(report_date)
    disclosures = _fetch_disclosures(disclosure_since)

    lines: list[str] = []
    lines.append(f"# IDX Whale Digest — {report_date.isoformat()}")
    lines.append("")

    # ── Foreign flow (raw ingestion) ────────────────────────────────────────
    lines.append("## Foreign Flow (NBSA)")
    lines.append("_Per-ticker net buy/sell by foreign investors (raw ingestion data)._")
    lines.append("")

    if not foreign_flow:
        lines.append("_No foreign-flow data for this date._")
    else:
        lines.append("| Ticker | Foreign Buy | Foreign Sell | NBSA |")
        lines.append("|--------|-------------|--------------|------|")
        for f in foreign_flow:
            lines.append(
                f"| {f['ticker']} | {_fmt_shares(f['foreign_buy'])} "
                f"| {_fmt_shares(f['foreign_sell'])} | {_fmt_shares_signed(f['nbsa'])} |"
            )
        lines.append("")

    # ── Market broker breadth (context) ────────────────────────────────────
    lines.append("## Market Broker Breadth")
    lines.append("_Market-wide per-broker totals (no per-ticker split). "
                 "Context only — shows which firms were most active overall._")
    lines.append("")

    if not breadth:
        lines.append("_No market broker data for this date._")
    else:
        lines.append("| Broker | Firm | Value | Volume | Trades |")
        lines.append("|--------|------|-------|--------|--------|")
        for b in breadth:
            lines.append(
                f"| {b['broker_code']} | {b['firm_name'] or '—'} "
                f"| {_fmt_idr(b['value'])} | {_fmt_shares(b['volume'])} "
                f"| {int(b['frequency']) if b['frequency'] is not None else '—'} |"
            )
        lines.append("")

    # ── Disclosures ─────────────────────────────────────────────────────────
    lines.append("## Insider / Substantial Shareholder Disclosures")
    lines.append(f"_(last 7 days, through {report_date.isoformat()})_")
    lines.append("")

    if not disclosures:
        lines.append("_No new disclosures detected._")
    else:
        for d in disclosures:
            tx_label = f"{'📈' if d['transaction_type'] == 'buy' else '📉' if d['transaction_type'] == 'sell' else '📋'}"
            ai_flag = " ⚠️ _ai_extracted_" if d["ai_extracted"] else ""
            filed = d["filed_at"].strftime("%Y-%m-%d") if d["filed_at"] else "unknown"
            tx_date = d["tx_date"].isoformat() if d["tx_date"] else "—"
            lines.append(f"### {d['ticker']} — {d['entity_name'] or 'Unknown'} ({d['role'] or '—'}){ai_flag}")
            lines.append(f"- **Filed:** {filed}  **Tx Date:** {tx_date}")
            lines.append(
                f"- {tx_label} {d['transaction_type'] or '—'}: "
                f"{_fmt_shares(d['shares_before'])} → {_fmt_shares(d['shares_after'])} shares "
                f"({_fmt_pct(d['pct_change'])})"
            )
            if d["price_per_share"]:
                lines.append(f"- **Price:** {_fmt_idr(d['price_per_share'])}/share")
            lines.append(f"- **Source:** [{d['source_url']}]({d['source_url']})")
            lines.append("")

    lines.append("---")
    lines.append("_Generated by idx-whale. Foreign-flow signals are statistical, not advisory. "
                 "Disclosure fields extracted by rule-based parser — verify against source PDF._")
    return "\n".join(lines)
