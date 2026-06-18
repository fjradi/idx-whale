"""Tests for the market-wide broker summary ingester — HTTP mocked."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from idx_whale.ingestion.broker_summary import (
    _parse_rows,
    _safe_decimal,
    _safe_int,
)


class TestSafeInt:
    def test_normal_number(self):
        assert _safe_int(5480200.0) == 5_480_200

    def test_string_number(self):
        assert _safe_int("50000") == 50_000

    def test_none(self):
        # market-wide parser keeps None for absent values (not coerced to 0)
        assert _safe_int(None) is None

    def test_invalid(self):
        assert _safe_int("abc") is None


class TestSafeDecimal:
    def test_float(self):
        assert _safe_decimal(1057721200.0) == Decimal("1057721200.0")

    def test_none(self):
        assert _safe_decimal(None) is None

    def test_invalid(self):
        assert _safe_decimal("xyz") is None


class TestParseRows:
    def test_one_record_per_broker(self, broker_summary_json):
        rows = broker_summary_json["data"]
        result = _parse_rows(rows, date(2024, 1, 15))
        codes = {r["broker_code"] for r in result}
        assert codes == {"BK", "YP", "AD"}

    def test_fields_mapped_from_real_schema(self, broker_summary_json):
        rows = broker_summary_json["data"]
        result = _parse_rows(rows, date(2024, 1, 15))
        bk = next(r for r in result if r["broker_code"] == "BK")
        assert bk["firm_name"] == "CITI Securitas Indonesia"
        assert bk["volume"] == 5_480_200
        assert bk["value"] == Decimal("1057721200.0")
        assert bk["frequency"] == 212

    def test_trade_date_set(self, broker_summary_json):
        rows = broker_summary_json["data"]
        d = date(2024, 1, 15)
        for r in _parse_rows(rows, d):
            assert r["trade_date"] == d

    def test_empty_rows(self):
        assert _parse_rows([], date(2024, 1, 15)) == []

    def test_row_without_idfirm_skipped(self):
        rows = [{"IDFirm": "", "Volume": 100.0}, {"Volume": 200.0}]
        assert _parse_rows(rows, date(2024, 1, 15)) == []

    def test_duplicate_broker_accumulated(self):
        # If IDX returns the same broker twice, values accumulate.
        rows = [
            {"IDFirm": "BK", "FirmName": "CITI", "Volume": 100.0, "Value": 10.0, "Frequency": 1.0},
            {"IDFirm": "BK", "FirmName": "CITI", "Volume": 50.0, "Value": 5.0, "Frequency": 1.0},
        ]
        result = _parse_rows(rows, date(2024, 1, 15))
        assert len(result) == 1
        assert result[0]["volume"] == 150
        assert result[0]["frequency"] == 2


class TestBrokerSummaryIngesterIntegration:
    def test_skips_already_loaded_date(self):
        from idx_whale.ingestion.broker_summary import BrokerSummaryIngester

        with (
            patch("idx_whale.ingestion.broker_summary._already_loaded", return_value=True),
            patch("idx_whale.ingestion.broker_summary._log_run"),
            patch("idx_whale.ingestion.broker_summary.get_session") as mock_sess,
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = BrokerSummaryIngester()._ingest_date(date(2024, 1, 15))

        assert result.skipped == 1
        assert result.records_upserted == 0

    def test_ingests_new_date(self, broker_summary_json):
        from idx_whale.ingestion.broker_summary import BrokerSummaryIngester

        mock_resp = MagicMock()
        mock_resp.json.return_value = broker_summary_json
        with (
            patch("idx_whale.ingestion.broker_summary._already_loaded", return_value=False),
            patch("idx_whale.ingestion.broker_summary.polite_get", return_value=mock_resp),
            patch("idx_whale.ingestion.broker_summary._upsert_broker_rows", return_value=3) as mock_upsert,
            patch("idx_whale.ingestion.broker_summary._log_run"),
            patch("idx_whale.ingestion.broker_summary.get_session") as mock_sess,
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = BrokerSummaryIngester()._ingest_date(date(2024, 1, 15))

        assert result.status == "ok"
        assert result.records_upserted == 3
        mock_upsert.assert_called_once()

    def test_empty_api_response_is_partial(self):
        from idx_whale.ingestion.broker_summary import BrokerSummaryIngester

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
            result = BrokerSummaryIngester()._ingest_date(date(2024, 1, 15))

        assert result.status == "partial"
        assert result.error_message is not None
