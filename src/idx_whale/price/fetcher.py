"""
Price fetcher — IDX OHLCV with yfinance fallback.

IDX endpoint (undocumented, used by the website):
  GET /primary/StockData/GetIndexStockPrice
  ?code=BBCA&start=0&length=1

Response:
  { "data": [{ "Date": "2024-01-15", "Open": 9000, "High": 9200,
               "Low": 8950, "Close": 9100, "Volume": 12345678 }] }

If IDX returns empty or errors, fall back to yfinance (tickers use .JK suffix).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert

from idx_whale.db.models import PriceDaily
from idx_whale.db.session import get_session
from idx_whale.utils.http import polite_get

log = logging.getLogger(__name__)

_IDX_PRICE_URL = "https://www.idx.co.id/primary/StockData/GetIndexStockPrice"


def _fetch_idx_ohlcv(ticker: str, trade_date: date) -> dict[str, Any] | None:
    params = {
        "code": ticker,
        "start": 0,
        "length": 1,
        "date": trade_date.strftime("%Y-%m-%d"),
    }
    try:
        resp = polite_get(_IDX_PRICE_URL, params=params)
        rows = resp.json().get("data", [])
        if not rows:
            return None
        row = rows[0]
        return {
            "open": row.get("Open"),
            "high": row.get("High"),
            "low": row.get("Low"),
            "close": row.get("Close"),
            "volume": row.get("Volume"),
            "source": "idx",
        }
    except Exception as exc:
        log.debug("IDX price fetch failed for %s on %s: %s", ticker, trade_date, exc)
        return None


def _fetch_yfinance_ohlcv(ticker: str, trade_date: date) -> dict[str, Any] | None:
    try:
        import yfinance as yf  # lazy import — not always needed

        yf_ticker = f"{ticker}.JK"
        start = trade_date
        end = trade_date + timedelta(days=1)
        hist = yf.download(yf_ticker, start=start, end=end, progress=False, auto_adjust=True)
        if hist.empty:
            return None
        # yfinance ≥0.2.37 returns MultiIndex columns; flatten to simple column names
        if isinstance(hist.columns, __import__("pandas").MultiIndex):
            hist.columns = hist.columns.get_level_values(0)
        row = hist.iloc[0]
        return {
            "open": float(row["Open"]),
            "high": float(row["High"]),
            "low": float(row["Low"]),
            "close": float(row["Close"]),
            "volume": int(row["Volume"]),
            "source": "yfinance",
        }
    except Exception as exc:
        log.warning("yfinance fetch failed for %s on %s: %s", ticker, trade_date, exc)
        return None


def fetch_price(ticker: str, trade_date: date) -> dict[str, Any] | None:
    """Return OHLCV dict or None. Tries IDX first, falls back to yfinance."""
    result = _fetch_idx_ohlcv(ticker, trade_date)
    if result is None:
        result = _fetch_yfinance_ohlcv(ticker, trade_date)
    return result


def ingest_price(ticker: str, trade_date: date) -> bool:
    """Fetch and persist price for ticker/date. Returns True if new row inserted."""
    data = fetch_price(ticker, trade_date)
    if data is None:
        log.debug("No price data available for %s on %s", ticker, trade_date)
        return False

    record = {
        "ticker": ticker,
        "trade_date": trade_date,
        "open": Decimal(str(data["open"])) if data.get("open") is not None else None,
        "high": Decimal(str(data["high"])) if data.get("high") is not None else None,
        "low": Decimal(str(data["low"])) if data.get("low") is not None else None,
        "close": Decimal(str(data["close"])) if data.get("close") is not None else None,
        "volume": int(data["volume"]) if data.get("volume") is not None else None,
        "source": data.get("source", "idx"),
    }

    with get_session() as session:
        stmt = (
            pg_insert(PriceDaily)
            .values(record)
            .on_conflict_do_update(
                index_elements=["ticker", "trade_date"],
                set_={k: pg_insert(PriceDaily).excluded[k] for k in record if k not in ("ticker", "trade_date")},
            )
        )
        session.execute(stmt)

    return True
