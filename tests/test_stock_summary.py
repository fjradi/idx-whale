"""Tests for the stock summary ingester — price + foreign flow, HTTP mocked."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from idx_whale.ingestion.stock_summary import (
    _foreign_flow_record,
    _price_record,
    _select_rows,
)


def _bbca_row():
    return {
        "StockCode": "BBCA",
        "OpenPrice": 6400.0,
        "High": 6550.0,
        "Low": 6275.0,
        "Close": 6275.0,
        "Volume": 467494300.0,
        "Value": 2990187572500.0,
        "ForeignBuy": 342974000.0,
        "ForeignSell": 284625300.0,
    }


class TestRecordBuilders:
    def test_price_record(self):
        rec = _price_record(_bbca_row(), "BBCA", date(2024, 1, 15))
        assert rec["ticker"] == "BBCA"
        assert rec["trade_date"] == date(2024, 1, 15)
        assert rec["close"] == Decimal("6275.0")
        assert rec["open"] == Decimal("6400.0")
        assert rec["volume"] == 467494300
        assert rec["source"] == "idx_summary"

    def test_foreign_flow_record_nbsa(self):
        rec = _foreign_flow_record(_bbca_row(), "BBCA", date(2024, 1, 15))
        assert rec["foreign_buy"] == 342974000
        assert rec["foreign_sell"] == 284625300
        assert rec["nbsa"] == 342974000 - 284625300  # +58,348,700

    def test_foreign_flow_record_nbsa_negative(self):
        row = {"ForeignBuy": 141521100.0, "ForeignSell": 151041100.0}
        rec = _foreign_flow_record(row, "TLKM", date(2024, 1, 15))
        assert rec["nbsa"] == 141521100 - 151041100  # -9,520,000

    def test_foreign_flow_record_handles_missing(self):
        rec = _foreign_flow_record({}, "BBCA", date(2024, 1, 15))
        assert rec["foreign_buy"] is None
        assert rec["foreign_sell"] is None
        assert rec["nbsa"] is None


class TestSelectRows:
    def test_filters_to_given_tickers_and_dedups(self):
        rows = [
            {"StockCode": "BBCA", "Close": 6275.0},
            {"StockCode": "TLKM", "Close": 2960.0},
            {"StockCode": "UNWD", "Close": 100.0},
            {"StockCode": "bbcA", "Close": 9999.0},  # dup, different case
        ]
        out = _select_rows(rows, {"BBCA", "TLKM"})
        assert set(out.keys()) == {"BBCA", "TLKM"}
        assert out["BBCA"]["Close"] == 6275.0  # first occurrence wins

    def test_returns_empty_when_ticker_not_in_payload(self):
        assert _select_rows([{"StockCode": "UNWD"}], {"BBCA"}) == {}

    def test_none_tickers_returns_all_stocks(self):
        rows = [
            {"StockCode": "BBCA", "Close": 6275.0},
            {"StockCode": "TLKM", "Close": 2960.0},
            {"StockCode": "UNWD", "Close": 100.0},
            {"StockCode": "bbcA", "Close": 9999.0},  # dup — first wins
        ]
        out = _select_rows(rows, None)
        # All unique codes returned; "bbcA" deduped into "BBCA"
        assert set(out.keys()) == {"BBCA", "TLKM", "UNWD"}
        assert out["BBCA"]["Close"] == 6275.0

    def test_skips_rows_with_empty_stock_code(self):
        rows = [{"StockCode": ""}, {"StockCode": None}, {"StockCode": "BBCA"}]
        out = _select_rows(rows, None)
        assert set(out.keys()) == {"BBCA"}


class TestStockSummaryIngesterIntegration:
    def test_ingest_date_partial_when_payload_empty(self):
        from idx_whale.ingestion.stock_summary import StockSummaryIngester

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        with (
            patch("idx_whale.ingestion.stock_summary.polite_get", return_value=mock_resp),
            patch("idx_whale.ingestion.stock_summary.get_session") as mock_sess,
            patch("idx_whale.ingestion.stock_summary._upsert_price") as mock_p,
            patch("idx_whale.ingestion.stock_summary._upsert_foreign_flow") as mock_f,
            patch("idx_whale.ingestion.stock_summary._log_run"),
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = StockSummaryIngester().ingest_date(date(2024, 1, 15))

        assert result.status == "partial"
        assert "no stocks found" in (result.error_message or "")
        mock_p.assert_not_called()
        mock_f.assert_not_called()

    def test_ingest_date_upserts_all_stocks(self, stock_summary_json):
        from idx_whale.ingestion.stock_summary import StockSummaryIngester

        mock_resp = MagicMock()
        mock_resp.json.return_value = stock_summary_json
        with (
            patch("idx_whale.ingestion.stock_summary.polite_get", return_value=mock_resp),
            patch("idx_whale.ingestion.stock_summary.get_session") as mock_sess,
            patch("idx_whale.ingestion.stock_summary._upsert_price") as mock_p,
            patch("idx_whale.ingestion.stock_summary._upsert_foreign_flow") as mock_f,
            patch("idx_whale.ingestion.stock_summary._log_run"),
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = StockSummaryIngester().ingest_date(date(2024, 1, 15))

        assert result.status == "ok"
        assert result.records_upserted == 3  # BBCA + TLKM + UNWD all ingested
        price_records = mock_p.call_args[0][1]
        assert {r["ticker"] for r in price_records} == {"BBCA", "TLKM", "UNWD"}
