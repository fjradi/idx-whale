"""
Market-wide broker summary ingester (breadth / context layer).

IDX endpoint (one call per date, returns ALL brokers market-wide):
  GET /primary/TradingSummary/GetBrokerSummary
  ?date=<YYYY-MM-DD>&length=9999&start=0

Response JSON shape (empirical, 2026):
  {
    "draw": 1,
    "recordsTotal": N,
    "recordsFiltered": N,
    "data": [
      {
        "No": 1,
        "IDBrokerSummary": 957465,
        "Date": "2026-06-17T00:00:00",
        "IDFirm": "BK",                       # broker code
        "FirmName": "CITI ...",               # broker legal name
        "Volume": 5480200.0,                  # lots traded market-wide
        "Value": 1057721200.0,                # IDR value market-wide
        "Frequency": 212.0                    # number of trades
      },
      ...
    ]
  }

⚠️ IMPORTANT — why this is breadth-only, not a per-ticker signal:
  GetBrokerSummary is MARKET-WIDE. The `Code` parameter is IGNORED (BBCA and
  TLKM return byte-identical payloads). Rows carry NO stock code and NO
  buy/sell split — just each broker's aggregate Volume/Value/Frequency across
  the entire exchange. Per-ticker per-broker buy/sell is only available via
  IDX's paid Data Services (SISCA feed).

  This ingester stores those market-wide totals in `market_broker_daily` as a
  market-breadth / context layer. The per-ticker whale signal lives in
  foreign_flow_daily (see stock_summary.py).
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert

from idx_whale.db.models import IngestionRun, MarketBrokerDaily
from idx_whale.db.session import get_session
from idx_whale.ingestion.base import BaseIngester, IngestionResult
from idx_whale.utils.http import polite_get

log = logging.getLogger(__name__)

_IDX_BROKER_URL = "https://www.idx.co.id/primary/TradingSummary/GetBrokerSummary"

# Well-known foreign custodian broker codes on IDX. Kept for reference and
# for downstream breadth analysis (e.g. "foreign broker share of market value").
# Incomplete by design — IDX's "Foreign" aggregate is the more reliable signal.
FOREIGN_CODES = frozenset({
    "YP", "ZP", "BK", "OD", "CC", "AK", "KI", "EP", "FZ", "GR", "LH",
    "MG", "MU", "OP", "PC", "PD", "PF", "RB", "RF", "SB", "SF", "SM",
    "TA", "TF", "YB",
})


def _fetch_broker_summary(trade_date: date) -> list[dict[str, Any]]:
    """Return all market-wide broker rows for *trade_date* (one HTTP call)."""
    params = {
        "date": trade_date.strftime("%Y-%m-%d"),
        "length": 9999,
        "start": 0,
    }
    resp = polite_get(_IDX_BROKER_URL, params=params)
    return resp.json().get("data", []) or []


def _safe_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def _safe_decimal(v: Any) -> Optional[Decimal]:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except Exception:
        return None


def _parse_rows(rows: list[dict[str, Any]], trade_date: date) -> list[dict[str, Any]]:
    """Collapse raw market-wide broker rows into market_broker_daily records.

    One record per broker_code (IDFirm). IDX returns one row per broker
    already; we key defensively in case duplicates appear.
    """
    accum: dict[str, dict[str, Any]] = {}

    def _ensure(code: str, name: str) -> dict[str, Any]:
        if code not in accum:
            accum[code] = {
                "trade_date": trade_date,
                "broker_code": code,
                "firm_name": name,
                "volume": 0,
                "value": Decimal(0),
                "frequency": 0,
            }
        return accum[code]

    for row in rows:
        code = str(row.get("IDFirm") or "").strip()
        if not code:
            continue
        name = str(row.get("FirmName") or "").strip() or None
        rec = _ensure(code, name)
        vol = _safe_int(row.get("Volume")) or 0
        val = _safe_decimal(row.get("Value")) or Decimal(0)
        freq = _safe_int(row.get("Frequency")) or 0
        rec["volume"] += vol
        rec["value"] += val
        rec["frequency"] += freq

    return list(accum.values())


def _already_loaded(session, trade_date: date) -> bool:
    """True if we already have any broker rows for this date (skip re-fetch)."""
    return (
        session.query(MarketBrokerDaily)
        .filter_by(trade_date=trade_date)
        .first()
        is not None
    )


def _upsert_broker_rows(session, records: list[dict[str, Any]]) -> int:
    if not records:
        return 0
    stmt = (
        pg_insert(MarketBrokerDaily)
        .values(records)
        .on_conflict_do_update(
            index_elements=["trade_date", "broker_code"],
            set_={
                "firm_name": pg_insert(MarketBrokerDaily).excluded.firm_name,
                "volume": pg_insert(MarketBrokerDaily).excluded.volume,
                "value": pg_insert(MarketBrokerDaily).excluded.value,
                "frequency": pg_insert(MarketBrokerDaily).excluded.frequency,
            },
        )
    )
    session.execute(stmt)
    return len(records)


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


class BrokerSummaryIngester(BaseIngester):
    """Ingests market-wide broker totals for a date.

    Invoked ONCE per date (covers all brokers in a single fetch). The
    per-ticker `ingest()` form exists for the BaseIngester contract but
    delegates to the date-oriented ingest and ignores the ticker argument.
    """

    source_type = "broker_summary"

    def __init__(self) -> None:
        pass

    def ingest(self, ticker: str, dates: list[date]) -> list[IngestionResult]:
        return [self._ingest_date(d) for d in dates]

    def ingest_date(self, trade_date: date) -> IngestionResult:
        """Fetch once for *trade_date* and upsert all brokers market-wide."""
        return self._ingest_date(trade_date)

    # ── private ──────────────────────────────────────────────────────────────

    def _ingest_date(self, trade_date: date) -> IngestionResult:
        result = IngestionResult(
            ticker=None,
            source_type=self.source_type,
            run_date=trade_date,
            status="ok",
        )

        try:
            with get_session() as session:
                if _already_loaded(session, trade_date):
                    result.skipped = 1
                    result.records_upserted = 0
                    _log_run(session, result)
                    return result

            raw_rows = _fetch_broker_summary(trade_date)
            if not raw_rows:
                result.status = "partial"
                result.error_message = "empty response from IDX"
                with get_session() as session:
                    _log_run(session, result)
                return result

            records = _parse_rows(raw_rows, trade_date)

            with get_session() as session:
                upserted = _upsert_broker_rows(session, records)
                result.records_upserted = upserted
                _log_run(session, result)

        except Exception as exc:
            result.status = "error"
            result.error_message = str(exc)
            log.error("Broker summary ingestion failed for %s: %s", trade_date, exc)
            with get_session() as session:
                _log_run(session, result)

        return result
