"""
Stock summary ingester — per-ticker price + foreign flow (NBSA).

IDX endpoint (one call returns ALL listed stocks for a date):
  GET /primary/TradingSummary/GetStockSummary
  ?date=<YYYY-MM-DD>&length=9999&start=0

Each row carries, per stock:
  OpenPrice / High / Low / Close / Volume / Value (OHLCV)
  ForeignBuy / ForeignSell            (shares — the NBSA signal)
  NonRegularVolume / NonRegularValue  (block/cross trades)

This single endpoint is the primary source for BOTH price_daily and
foreign_flow_daily. It is more reliable than the per-ticker
GetIndexStockPrice endpoint (which frequently 503s) and gives us foreign
flow — the realistic per-ticker whale signal on public IDX data.

Note: per-ticker per-broker buy/sell is NOT available here (nor anywhere in
IDX's public API); that data lives behind paid IDX Data Services. See
broker_summary.py for the market-wide breadth layer.

For each watchlist ticker found in the payload we upsert, in one session:
  price_daily        (OHLCV, source='idx_summary')
  foreign_flow_daily (foreign_buy, foreign_sell, nbsa)
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert

from idx_whale.db.models import (
    ForeignFlowDaily,
    IngestionRun,
    PriceDaily,
)
from idx_whale.db.session import get_session
from idx_whale.ingestion.base import BaseIngester, IngestionResult
from idx_whale.utils.http import polite_get

log = logging.getLogger(__name__)

_IDX_STOCK_SUMMARY_URL = "https://www.idx.co.id/primary/TradingSummary/GetStockSummary"


def _fetch_stock_summary(trade_date: date) -> list[dict[str, Any]]:
    """Return all stock rows for *trade_date* from IDX (one HTTP call)."""
    params = {
        "date": trade_date.strftime("%Y-%m-%d"),
        "length": 9999,
        "start": 0,
    }
    resp = polite_get(_IDX_STOCK_SUMMARY_URL, params=params)
    data = resp.json().get("data", [])
    return data or []


def _to_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def _to_decimal(v: Any) -> Optional[Decimal]:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except Exception:
        return None


def _price_record(row: dict[str, Any], ticker: str, trade_date: date) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "trade_date": trade_date,
        "open": _to_decimal(row.get("OpenPrice")),
        "high": _to_decimal(row.get("High")),
        "low": _to_decimal(row.get("Low")),
        "close": _to_decimal(row.get("Close")),
        "volume": _to_int(row.get("Volume")),
        "source": "idx_summary",
    }


def _foreign_flow_record(row: dict[str, Any], ticker: str, trade_date: date) -> dict[str, Any]:
    fb = _to_int(row.get("ForeignBuy"))
    fs = _to_int(row.get("ForeignSell"))
    nbsa = (fb - fs) if (fb is not None and fs is not None) else None
    return {
        "ticker": ticker,
        "trade_date": trade_date,
        "foreign_buy": fb,
        "foreign_sell": fs,
        "nbsa": nbsa,
    }



def _upsert_price(session, records: list[dict[str, Any]]) -> None:
    if not records:
        return
    stmt = (
        pg_insert(PriceDaily)
        .values(records)
        .on_conflict_do_update(
            index_elements=["ticker", "trade_date"],
            set_={
                "open": pg_insert(PriceDaily).excluded.open,
                "high": pg_insert(PriceDaily).excluded.high,
                "low": pg_insert(PriceDaily).excluded.low,
                "close": pg_insert(PriceDaily).excluded.close,
                "volume": pg_insert(PriceDaily).excluded.volume,
                "source": pg_insert(PriceDaily).excluded.source,
            },
        )
    )
    session.execute(stmt)


def _upsert_foreign_flow(session, records: list[dict[str, Any]]) -> None:
    if not records:
        return
    stmt = (
        pg_insert(ForeignFlowDaily)
        .values(records)
        .on_conflict_do_update(
            index_elements=["ticker", "trade_date"],
            set_={
                "foreign_buy": pg_insert(ForeignFlowDaily).excluded.foreign_buy,
                "foreign_sell": pg_insert(ForeignFlowDaily).excluded.foreign_sell,
                "nbsa": pg_insert(ForeignFlowDaily).excluded.nbsa,
            },
        )
    )
    session.execute(stmt)



def _log_run(session, result: IngestionResult) -> None:
    session.add(
        IngestionRun(
            source_type=result.source_type,
            ticker=result.ticker,
            run_date=result.run_date,
            status=result.status,
            records_upserted=result.records_upserted,
            error_message=result.error_message,
        )
    )


def _select_rows(rows: list[dict[str, Any]], tickers: set[str] | None) -> dict[str, dict[str, Any]]:
    """Map stock_code → row. If *tickers* is None, return all stocks in the payload."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = (row.get("StockCode") or "").strip().upper()
        if not code:
            continue
        if tickers is None or code in tickers:
            if code not in out:
                out[code] = row
    return out


class StockSummaryIngester(BaseIngester):
    """Ingests GetStockSummary for a date, applying it to all watchlist tickers.

    Because one IDX call returns every listed stock, this is invoked ONCE per
    date (not per ticker). The per-ticker `ingest()` form is provided for the
    BaseIngester contract and delegates to the date-oriented ingest.
    """

    source_type = "stock_summary"

    def __init__(self) -> None:
        pass

    def ingest(self, ticker: str, dates: list[date]) -> list[IngestionResult]:
        """Per-ticker entry point (BaseIngester contract).

        Returns one result per date, scoped to *ticker*. CLI callers should
        prefer ingest_date() which covers all tickers in a single fetch.
        """
        return [self._ingest_date(d, only_ticker=ticker) for d in dates]

    def ingest_date(self, trade_date: date) -> IngestionResult:
        """Fetch once for *trade_date* and upsert all listed tickers."""
        return self._ingest_date(trade_date, only_ticker=None)

    # ── private ──────────────────────────────────────────────────────────────

    def _ingest_date(self, trade_date: date, only_ticker: str | None) -> IngestionResult:
        result = IngestionResult(
            ticker=only_ticker,
            source_type=self.source_type,
            run_date=trade_date,
            status="ok",
        )

        try:
            wanted: set[str] | None = {only_ticker.upper()} if only_ticker else None

            rows = _fetch_stock_summary(trade_date)
            selected = _select_rows(rows, wanted)

            if not selected:
                result.status = "partial"
                result.error_message = (
                    f"no stocks found in payload ({len(rows)} rows returned)"
                )
                with get_session() as session:
                    _log_run(session, result)
                return result

            price_records: list[dict[str, Any]] = []
            ff_records: list[dict[str, Any]] = []

            for ticker, row in selected.items():
                price_records.append(_price_record(row, ticker, trade_date))
                ff_records.append(_foreign_flow_record(row, ticker, trade_date))

            with get_session() as session:
                _upsert_price(session, price_records)
                _upsert_foreign_flow(session, ff_records)

            result.records_upserted = len(selected)

        except Exception as exc:
            result.status = "error"
            result.error_message = str(exc)
            log.error("Stock summary ingestion failed for %s: %s", trade_date, exc)
            with get_session() as session:
                _log_run(session, result)

        else:
            with get_session() as session:
                _log_run(session, result)

        return result
