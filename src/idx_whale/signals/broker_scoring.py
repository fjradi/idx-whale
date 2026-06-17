"""
Broker scoring — computes per-broker z-scores, streaks, and ticker-level flow.

Called after BrokerSummaryIngester has written broker_daily rows.

Algorithm
---------
For each ticker on a given trade_date:

1. Load broker_daily rows for the last (baseline_days + max_streak + 5) calendar
   days to have enough history for both the rolling window and streak detection.

2. For each broker, compute:
   net_position = buy_value - sell_value   (positive = net buy)

3. Rolling baseline (pandas):
   mean_i  = mean of broker's net_position over the previous baseline_days sessions
   std_i   = std  of broker's net_position over the previous baseline_days sessions
   z_score = (net_position_today - mean_i) / std_i
   → NULL if fewer than baseline_days rows are available

4. Streak:
   streak_length  = consecutive sessions the broker has been net-buy (positive) or
                    net-sell (negative), counting backwards from today.
   signal_type    = 'accumulation' if streak >= min_streak AND z_score > 0
                    AND (price today <= price N days ago OR price unavailable)
                  = 'distribution' for the mirror condition
                  = None otherwise

5. Ticker-level aggregates (ticker_daily_flow):
   total_buy_value, total_sell_value — sum across all brokers
   nbsa = net of brokers whose code is in FOREIGN_CODES or equals "Foreign"/"Asing"
   top5_concentration = |net_position of top-5 brokers| / |total net position|
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

import pandas as pd
from sqlalchemy import select

from idx_whale.db.models import BrokerDaily, BrokerSignal, PriceDaily, TickerDailyFlow
from idx_whale.db.session import get_session
from idx_whale.ingestion.broker_summary import FOREIGN_CODES

log = logging.getLogger(__name__)

_LOOKBACK_BUFFER = 10  # extra days beyond baseline_days to handle non-trading days


def _load_broker_history(
    session,
    ticker: str,
    up_to: date,
    days: int,
) -> pd.DataFrame:
    since = up_to - timedelta(days=days * 2 + _LOOKBACK_BUFFER)
    rows = (
        session.execute(
            select(
                BrokerDaily.trade_date,
                BrokerDaily.broker_code,
                BrokerDaily.buy_volume,
                BrokerDaily.sell_volume,
                BrokerDaily.buy_value,
                BrokerDaily.sell_value,
            )
            .where(BrokerDaily.ticker == ticker)
            .where(BrokerDaily.trade_date >= since)
            .where(BrokerDaily.trade_date <= up_to)
            .order_by(BrokerDaily.trade_date)
        )
        .fetchall()
    )
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["trade_date", "broker_code", "buy_volume", "sell_volume", "buy_value", "sell_value"])
    df["buy_value"] = df["buy_value"].astype(float)
    df["sell_value"] = df["sell_value"].astype(float)
    df["net_position"] = df["buy_value"] - df["sell_value"]
    return df


def _load_price(session, ticker: str, trade_date: date) -> Optional[float]:
    row = session.execute(
        select(PriceDaily.close)
        .where(PriceDaily.ticker == ticker)
        .where(PriceDaily.trade_date == trade_date)
    ).fetchone()
    return float(row[0]) if row and row[0] is not None else None


def _load_price_n_days_ago(session, ticker: str, trade_date: date, n: int) -> Optional[float]:
    since = trade_date - timedelta(days=n * 2 + 5)
    rows = session.execute(
        select(PriceDaily.trade_date, PriceDaily.close)
        .where(PriceDaily.ticker == ticker)
        .where(PriceDaily.trade_date >= since)
        .where(PriceDaily.trade_date < trade_date)
        .order_by(PriceDaily.trade_date.desc())
        .limit(n)
    ).fetchall()
    if len(rows) < n:
        return None
    return float(rows[-1][1]) if rows[-1][1] is not None else None


def _price_is_flat_or_declining(
    session, ticker: str, trade_date: date, lookback: int = 3
) -> bool:
    """True if close today <= close lookback trading sessions ago (or data unavailable)."""
    today_price = _load_price(session, ticker, trade_date)
    past_price = _load_price_n_days_ago(session, ticker, trade_date, lookback)
    if today_price is None or past_price is None:
        return True  # conservative: assume flat when data missing
    return today_price <= past_price


def _compute_z_scores(
    broker_df: pd.DataFrame,
    trade_date: date,
    baseline_days: int,
) -> pd.DataFrame:
    """
    Returns a DataFrame with columns:
      broker_code, net_position, z_score, streak_length
    for the given trade_date only.
    """
    if broker_df.empty or "trade_date" not in broker_df.columns:
        return pd.DataFrame(columns=["broker_code", "net_position", "z_score", "streak_length"])

    results = []
    for broker_code, grp in broker_df.groupby("broker_code"):
        grp = grp.sort_values("trade_date")
        today_row = grp[grp["trade_date"] == trade_date]
        if today_row.empty:
            continue

        net_today = float(today_row["net_position"].iloc[0])

        # rolling baseline: all sessions strictly before today
        history = grp[grp["trade_date"] < trade_date]["net_position"]
        if len(history) >= baseline_days:
            # use the most recent baseline_days sessions
            window = history.iloc[-baseline_days:]
            mean = window.mean()
            std = window.std()
            z = (net_today - mean) / std if std > 1e-9 else None
        else:
            z = None

        # streak: count consecutive same-sign days ending today
        net_series = grp["net_position"].values
        streak = 0
        sign_today = 1 if net_today > 0 else (-1 if net_today < 0 else 0)
        if sign_today != 0:
            for val in reversed(net_series):
                if (val > 0) == (sign_today > 0):
                    streak += 1
                else:
                    break

        results.append({
            "broker_code": broker_code,
            "net_position": net_today,
            "z_score": round(z, 4) if z is not None else None,
            "streak_length": streak,
        })

    return pd.DataFrame(results) if results else pd.DataFrame(
        columns=["broker_code", "net_position", "z_score", "streak_length"]
    )


def _classify_signals(
    scored_df: pd.DataFrame,
    price_flat_or_declining: bool,
    min_streak: int,
) -> pd.DataFrame:
    """Add signal_type column to the scored DataFrame."""
    if scored_df.empty:
        scored_df["signal_type"] = pd.Series(dtype=str)
        return scored_df

    def _signal(row) -> Optional[str]:
        sl = row["streak_length"]
        z = row["z_score"]
        net = row["net_position"]
        if sl < min_streak or z is None:
            return None
        if net > 0 and z > 1.5 and price_flat_or_declining:
            return "accumulation"
        if net < 0 and z < -1.5 and not price_flat_or_declining:
            return "distribution"
        return None

    scored_df = scored_df.copy()
    scored_df["signal_type"] = scored_df.apply(_signal, axis=1)
    return scored_df


def _compute_ticker_flow(
    broker_df: pd.DataFrame,
    trade_date: date,
) -> dict:
    today = broker_df[broker_df["trade_date"] == trade_date]
    if today.empty:
        return {}

    total_buy = float(today["buy_value"].sum())
    total_sell = float(today["sell_value"].sum())

    foreign_mask = today["broker_code"].isin(FOREIGN_CODES) | today["broker_code"].str.lower().isin(
        {"foreign", "asing"}
    )
    nbsa = float((today.loc[foreign_mask, "net_position"]).sum())

    # top-5 by absolute net position
    abs_net_total = today["net_position"].abs().sum()
    top5_net = today.nlargest(5, "net_position")["net_position"].abs().sum()
    top5_concentration = float(top5_net / abs_net_total) if abs_net_total > 0 else 0.0

    return {
        "total_buy_value": total_buy,
        "total_sell_value": total_sell,
        "nbsa": nbsa,
        "top5_concentration": round(top5_concentration, 4),
    }


def _upsert_signals(session, ticker: str, trade_date: date, rows: list[dict]) -> int:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    if not rows:
        return 0
    stmt = (
        pg_insert(BrokerSignal)
        .values(rows)
        .on_conflict_do_update(
            index_elements=["ticker", "trade_date", "broker_code"],
            set_={
                "net_position": pg_insert(BrokerSignal).excluded.net_position,
                "z_score": pg_insert(BrokerSignal).excluded.z_score,
                "streak_length": pg_insert(BrokerSignal).excluded.streak_length,
                "signal_type": pg_insert(BrokerSignal).excluded.signal_type,
            },
        )
    )
    session.execute(stmt)
    return len(rows)


def _upsert_flow(session, ticker: str, trade_date: date, flow: dict) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    if not flow:
        return
    record = {"ticker": ticker, "trade_date": trade_date, **flow}
    stmt = (
        pg_insert(TickerDailyFlow)
        .values(record)
        .on_conflict_do_update(
            index_elements=["ticker", "trade_date"],
            set_={k: pg_insert(TickerDailyFlow).excluded[k] for k in flow},
        )
    )
    session.execute(stmt)


def score_ticker(
    ticker: str,
    trade_date: date,
    baseline_days: int = 20,
    min_streak: int = 3,
) -> int:
    """
    Compute and persist broker signals for ticker on trade_date.
    Returns number of signal rows written.
    """
    with get_session() as session:
        broker_df = _load_broker_history(session, ticker, trade_date, baseline_days)
        if broker_df.empty:
            log.debug("No broker history for %s up to %s", ticker, trade_date)
            return 0

        scored = _compute_z_scores(broker_df, trade_date, baseline_days)
        if scored.empty:
            return 0

        price_flat = _price_is_flat_or_declining(session, ticker, trade_date)
        scored = _classify_signals(scored, price_flat, min_streak)

        signal_rows = []
        for _, row in scored.iterrows():
            signal_rows.append({
                "ticker": ticker,
                "trade_date": trade_date,
                "broker_code": row["broker_code"],
                "net_position": Decimal(str(row["net_position"])),
                "z_score": Decimal(str(row["z_score"])) if row["z_score"] is not None else None,
                "streak_length": int(row["streak_length"]),
                "signal_type": row["signal_type"],
            })

        n = _upsert_signals(session, ticker, trade_date, signal_rows)

        flow = _compute_ticker_flow(broker_df, trade_date)
        _upsert_flow(session, ticker, trade_date, flow)

    return n
