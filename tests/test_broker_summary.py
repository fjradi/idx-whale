"""Tests for broker summary ingestion — all HTTP mocked."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from idx_whale.ingestion.broker_summary import (
    _parse_rows,
    _safe_decimal,
    _safe_int,
)


class TestSafeInt:
    def test_normal_string(self):
        assert _safe_int("50000") == 50_000

    def test_with_commas(self):
        assert _safe_int("1,234,567") == 1_234_567

    def test_none(self):
        assert _safe_int(None) == 0

    def test_invalid(self):
        assert _safe_int("abc") == 0


class TestSafeDecimal:
    def test_integer_string(self):
        assert _safe_decimal("455000000") == Decimal("455000000")

    def test_none(self):
        assert _safe_decimal(None) == Decimal(0)

    def test_invalid(self):
        assert _safe_decimal("xyz") == Decimal(0)


class TestParseRows:
    def test_same_broker_buy_and_sell(self, broker_summary_json):
        rows = broker_summary_json["data"]
        trade_date = date(2024, 1, 15)
        result = _parse_rows(rows, "BBCA", trade_date)

        # Should have one record per unique broker code
        codes = {r["broker_code"] for r in result}
        assert "BK" in codes
        assert "YP" in codes

    def test_buy_sell_accumulated_per_broker(self, broker_summary_json):
        rows = broker_summary_json["data"]
        trade_date = date(2024, 1, 15)
        result = _parse_rows(rows, "BBCA", trade_date)

        bk = next(r for r in result if r["broker_code"] == "BK")
        assert bk["buy_volume"] == 50_000
        assert bk["sell_volume"] == 10_000
        assert bk["buy_value"] == Decimal("455000000")
        assert bk["sell_value"] == Decimal("91000000")

    def test_split_broker_row(self):
        """Row where BrokerBuy != BrokerSell creates two separate records."""
        rows = [
            {
                "BrokerBuy": "AA",
                "BuyVolume": "1000",
                "BuyValue": "10000000",
                "BrokerSell": "BB",
                "SellVolume": "500",
                "SellValue": "5000000",
            }
        ]
        result = _parse_rows(rows, "BBCA", date(2024, 1, 15))
        codes = {r["broker_code"] for r in result}
        assert "AA" in codes
        assert "BB" in codes

    def test_empty_rows(self):
        result = _parse_rows([], "BBCA", date(2024, 1, 15))
        assert result == []

    def test_ticker_and_date_set(self, broker_summary_json):
        rows = broker_summary_json["data"]
        trade_date = date(2024, 1, 15)
        result = _parse_rows(rows, "BBCA", trade_date)
        for r in result:
            assert r["ticker"] == "BBCA"
            assert r["trade_date"] == trade_date


class TestBrokerSummaryIngesterIntegration:
    def test_skips_already_loaded_date(self):
        from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
        from idx_whale.config import TickerConfig

        tc = TickerConfig(
            ticker="BBCA", name="BCA", baseline_days=20,
            min_streak=3, disclosure_source="idx_central"
        )
        ingester = BrokerSummaryIngester(tc)

        with (
            patch("idx_whale.ingestion.broker_summary._already_loaded", return_value=True),
            patch("idx_whale.ingestion.broker_summary._log_run"),
            patch("idx_whale.ingestion.broker_summary.get_session") as mock_sess,
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = ingester._ingest_date("BBCA", date(2024, 1, 15))

        assert result.skipped == 1
        assert result.records_upserted == 0

    def test_ingests_new_date(self, broker_summary_json):
        from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
        from idx_whale.config import TickerConfig

        tc = TickerConfig(
            ticker="BBCA", name="BCA", baseline_days=20,
            min_streak=3, disclosure_source="idx_central"
        )
        ingester = BrokerSummaryIngester(tc)
        mock_resp = MagicMock()
        mock_resp.json.return_value = broker_summary_json

        with (
            patch("idx_whale.ingestion.broker_summary._already_loaded", return_value=False),
            patch("idx_whale.ingestion.broker_summary.polite_get", return_value=mock_resp),
            patch("idx_whale.ingestion.broker_summary._upsert_broker_rows", return_value=4) as mock_upsert,
            patch("idx_whale.ingestion.broker_summary._log_run"),
            patch("idx_whale.ingestion.broker_summary.get_session") as mock_sess,
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = ingester._ingest_date("BBCA", date(2024, 1, 15))

        assert result.status == "ok"
        assert result.records_upserted == 4

    def test_handles_empty_api_response(self):
        from idx_whale.ingestion.broker_summary import BrokerSummaryIngester
        from idx_whale.config import TickerConfig

        tc = TickerConfig(
            ticker="BBCA", name="BCA", baseline_days=20,
            min_streak=3, disclosure_source="idx_central"
        )
        ingester = BrokerSummaryIngester(tc)
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}

        with (
            patch("idx_whale.ingestion.broker_summary._already_loaded", return_value=False),
            patch("idx_whale.ingestion.broker_summary.polite_get", return_value=mock_resp),
            patch("idx_whale.ingestion.broker_summary._log_run"),
            patch("idx_whale.ingestion.broker_summary.get_session") as mock_sess,
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = ingester._ingest_date("BBCA", date(2024, 1, 15))

        assert result.status == "partial"
