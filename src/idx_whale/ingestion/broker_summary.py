"""
Broker summary ingester.

IDX endpoint (per-ticker, per-date):
  GET /primary/TradingSummary/GetBrokerSummary
  ?Start=0&Length=9999&Code=<TICKER>&Date=<YYYY-MM-DD>

Response JSON shape (empirical):
  {
    "draw": 1,
    "recordsTotal": N,
    "recordsFiltered": N,
    "data": [
      {
        "No": "1",
        "StockCode": "BBCA",
        "BrokerSell": "BK",           # broker code
        "SellVolume": "12345",        # lots
        "SellValue": "6789000",       # IDR (already full, not millions)
        "BrokerBuy": "BK",
        "BuyVolume": "54321",
        "BuyValue": "9876000",
        "BrokerID": "BK"
      },
      ...
    ]
  }

Note: buy and sell rows may be in separate halves of the array with the same
BrokerID, or they may be merged per-broker depending on IDX API version.
This parser handles both shapes by keying on broker code and accumulating.

Foreign broker identification:
  IDX publishes a list of "foreign" custodian/broker codes. The most reliable
  public signal is the aggregate "Foreign" row that IDX sometimes includes with
  BrokerSell/BrokerBuy = "Foreign" or "Asing". We capture that row separately
  and use it for NBSA; if absent we sum by known foreign codes (see FOREIGN_CODES).
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert

from idx_whale.config import TickerConfig
from idx_whale.db.models import BrokerDaily, IngestionRun
from idx_whale.db.session import get_session
from idx_whale.ingestion.base import BaseIngester, IngestionResult
from idx_whale.utils.http import polite_get

log = logging.getLogger(__name__)

_IDX_BROKER_URL = "https://www.idx.co.id/primary/TradingSummary/GetBrokerSummary"

# Well-known foreign custodian broker codes on IDX
# (incomplete; the "Foreign" aggregate row is more reliable when present)
FOREIGN_CODES = frozenset({
    "YP", "ZP", "BK", "OD", "CC", "AK", "KI", "EP", "FZ", "GR", "LH",
    "MG", "MU", "OP", "PC", "PD", "PF", "RB", "RF", "SB", "SF", "SM",
    "TA", "TF", "YB",
})


def _fetch_broker_summary(ticker: str, trade_date: date) -> list[dict[str, Any]]:
    params = {
        "Start": 0,
        "Length": 9999,
        "Code": ticker,
        "Date": trade_date.strftime("%Y-%m-%d"),
    }
    resp = polite_get(_IDX_BROKER_URL, params=params)
    data = resp.json()
    return data.get("data", [])


def _safe_int(v: Any) -> int:
    if v is None:
        return 0
    try:
        return int(str(v).replace(",", "").replace(".", ""))
    except (ValueError, TypeError):
        return 0


def _safe_decimal(v: Any) -> Decimal:
    if v is None:
        return Decimal(0)
    try:
        cleaned = str(v).replace(",", "").replace(".", "")
        # IDX sometimes sends values already as full IDR integers
        return Decimal(cleaned)
    except Exception:
        return Decimal(0)


def _parse_rows(rows: list[dict[str, Any]], ticker: str, trade_date: date) -> list[dict[str, Any]]:
    """
    Collapse raw API rows into one record per broker_code.

    IDX can return rows where BrokerBuy != BrokerSell (buy side and sell side
    are different brokers on the same row). We expand those and accumulate.
    """
    accum: dict[str, dict[str, Any]] = {}

    def _ensure(code: str) -> dict[str, Any]:
        if code not in accum:
            accum[code] = {
                "ticker": ticker,
                "trade_date": trade_date,
                "broker_code": code,
                "buy_volume": 0,
                "sell_volume": 0,
                "buy_value": Decimal(0),
                "sell_value": Decimal(0),
            }
        return accum[code]

    for row in rows:
        buy_broker = str(row.get("BrokerBuy") or row.get("BrokerID") or "").strip()
        sell_broker = str(row.get("BrokerSell") or row.get("BrokerID") or "").strip()
        buy_vol = _safe_int(row.get("BuyVolume"))
        sell_vol = _safe_int(row.get("SellVolume"))
        buy_val = _safe_decimal(row.get("BuyValue"))
        sell_val = _safe_decimal(row.get("SellValue"))

        if buy_broker:
            rec = _ensure(buy_broker)
            rec["buy_volume"] += buy_vol
            rec["buy_value"] += buy_val

        if sell_broker and sell_broker != buy_broker:
            rec = _ensure(sell_broker)
            rec["sell_volume"] += sell_vol
            rec["sell_value"] += sell_val
        elif sell_broker == buy_broker and sell_broker:
            rec = _ensure(sell_broker)
            rec["sell_volume"] += sell_vol
            rec["sell_value"] += sell_val

    return list(accum.values())


def _already_loaded(session, ticker: str, trade_date: date) -> bool:
    """True if we have any rows for this ticker+date (skip re-ingestion)."""
    return (
        session.query(BrokerDaily)
        .filter_by(ticker=ticker, trade_date=trade_date)
        .first()
        is not None
    )


def _upsert_broker_rows(session, records: list[dict[str, Any]]) -> int:
    if not records:
        return 0
    stmt = (
        pg_insert(BrokerDaily)
        .values(records)
        .on_conflict_do_update(
            index_elements=["ticker", "trade_date", "broker_code"],
            set_={
                "buy_volume": pg_insert(BrokerDaily).excluded.buy_volume,
                "sell_volume": pg_insert(BrokerDaily).excluded.sell_volume,
                "buy_value": pg_insert(BrokerDaily).excluded.buy_value,
                "sell_value": pg_insert(BrokerDaily).excluded.sell_value,
            },
        )
    )
    session.execute(stmt)
    return len(records)


def _log_run(session, result: IngestionResult) -> None:
    run = IngestionRun(
        source_type=result.source_type,
        ticker=result.ticker,
        run_date=result.run_date,
        status=result.status,
        records_upserted=result.records_upserted,
        error_message=result.error_message,
    )
    session.add(run)


class BrokerSummaryIngester(BaseIngester):
    source_type = "broker_summary"

    def __init__(self, ticker_cfg: TickerConfig) -> None:
        self._cfg = ticker_cfg

    def ingest(self, ticker: str, dates: list[date]) -> list[IngestionResult]:
        results = []
        for trade_date in dates:
            result = self._ingest_date(ticker, trade_date)
            results.append(result)
        return results

    def _ingest_date(self, ticker: str, trade_date: date) -> IngestionResult:
        result = IngestionResult(
            ticker=ticker,
            source_type=self.source_type,
            run_date=trade_date,
            status="ok",
        )

        try:
            with get_session() as session:
                if _already_loaded(session, ticker, trade_date):
                    result.skipped = 1
                    _log_run(session, result)
                    return result

            raw_rows = _fetch_broker_summary(ticker, trade_date)
            if not raw_rows:
                log.debug("No broker data for %s on %s", ticker, trade_date)
                result.status = "partial"
                result.error_message = "empty response from IDX"
                with get_session() as session:
                    _log_run(session, result)
                return result

            records = _parse_rows(raw_rows, ticker, trade_date)

            with get_session() as session:
                upserted = _upsert_broker_rows(session, records)
                result.records_upserted = upserted
                _log_run(session, result)

        except Exception as exc:
            result.status = "error"
            result.error_message = str(exc)
            log.error("Broker summary ingestion failed for %s on %s: %s", ticker, trade_date, exc)
            with get_session() as session:
                _log_run(session, result)

        return result
