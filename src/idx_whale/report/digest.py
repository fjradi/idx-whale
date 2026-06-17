"""
Daily digest — queries last day's data and renders a Markdown report.

Output is intentionally Markdown-only so it can be piped into a Telegram
bot, emailed as HTML, or written to a file without further transformation.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from sqlalchemy import select, func

from idx_whale.db.models import BrokerSignal, DisclosureEvent, TickerDailyFlow
from idx_whale.db.session import get_session


def _most_recent_signal_date() -> Optional[date]:
    with get_session() as session:
        row = session.execute(
            select(func.max(BrokerSignal.trade_date))
        ).fetchone()
    return row[0] if row else None


def _fetch_broker_signals(trade_date: date) -> list[dict]:
    with get_session() as session:
        rows = session.execute(
            select(
                BrokerSignal.ticker,
                BrokerSignal.broker_code,
                BrokerSignal.net_position,
                BrokerSignal.z_score,
                BrokerSignal.streak_length,
                BrokerSignal.signal_type,
            )
            .where(BrokerSignal.trade_date == trade_date)
            .where(BrokerSignal.signal_type.isnot(None))
            .order_by(BrokerSignal.ticker, BrokerSignal.z_score.desc().nullslast())
        ).fetchall()
    return [r._asdict() for r in rows]


def _fetch_ticker_flows(trade_date: date) -> dict[str, dict]:
    with get_session() as session:
        rows = session.execute(
            select(
                TickerDailyFlow.ticker,
                TickerDailyFlow.nbsa,
                TickerDailyFlow.top5_concentration,
                TickerDailyFlow.total_buy_value,
                TickerDailyFlow.total_sell_value,
            )
            .where(TickerDailyFlow.trade_date == trade_date)
        ).fetchall()
    return {r.ticker: r._asdict() for r in rows}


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


def build_digest(report_date: Optional[date] = None) -> str:
    if report_date is None:
        report_date = _most_recent_signal_date() or date.today()

    disclosure_since = report_date - timedelta(days=7)

    signals = _fetch_broker_signals(report_date)
    flows = _fetch_ticker_flows(report_date)
    disclosures = _fetch_disclosures(disclosure_since)

    lines: list[str] = []
    lines.append(f"# IDX Whale Digest — {report_date.isoformat()}")
    lines.append("")

    # ── Broker signals ──────────────────────────────────────────────────────
    lines.append("## Broker Accumulation / Distribution Signals")
    lines.append("")

    if not signals:
        lines.append("_No signals for this date._")
    else:
        # group by ticker
        by_ticker: dict[str, list[dict]] = {}
        for s in signals:
            by_ticker.setdefault(s["ticker"], []).append(s)

        for ticker, rows in by_ticker.items():
            flow = flows.get(ticker, {})
            nbsa = _fmt_idr(flow.get("nbsa"))
            c5 = f"{float(flow.get('top5_concentration') or 0)*100:.1f}%" if flow.get("top5_concentration") else "—"
            lines.append(f"### {ticker}")
            lines.append(f"- **NBSA (foreign net):** {nbsa}")
            lines.append(f"- **Top-5 broker concentration:** {c5}")
            lines.append("")
            lines.append("| Broker | Signal | Net Position | Z-Score | Streak |")
            lines.append("|--------|--------|-------------|---------|--------|")
            for r in rows:
                signal_label = "🟢 Accumulation" if r["signal_type"] == "accumulation" else "🔴 Distribution"
                z = f"{float(r['z_score']):.2f}" if r["z_score"] is not None else "—"
                lines.append(
                    f"| {r['broker_code']} | {signal_label} | {_fmt_idr(r['net_position'])} "
                    f"| {z} | {r['streak_length']}d |"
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
    lines.append("_Generated by idx-whale. Broker signals are statistical, not advisory. "
                 "Disclosure fields extracted by rule-based parser — verify against source PDF._")
    return "\n".join(lines)
