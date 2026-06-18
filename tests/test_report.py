"""Tests for the Markdown digest builder."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from idx_whale.report.digest import (
    _fmt_idr,
    _fmt_pct,
    _fmt_shares,
    _fmt_shares_signed,
    build_digest,
)


class TestFormatHelpers:
    def test_fmt_idr_trillions(self):
        assert "T" in _fmt_idr(1_500_000_000_000)

    def test_fmt_idr_billions(self):
        assert "B" in _fmt_idr(2_500_000_000)

    def test_fmt_idr_millions(self):
        assert "M" in _fmt_idr(5_000_000)

    def test_fmt_idr_small(self):
        assert "Rp" in _fmt_idr(500)

    def test_fmt_idr_none(self):
        assert _fmt_idr(None) == "—"

    def test_fmt_pct_positive(self):
        assert _fmt_pct(0.54) == "+0.54%"

    def test_fmt_pct_negative(self):
        assert _fmt_pct(-1.23) == "-1.23%"

    def test_fmt_pct_none(self):
        assert _fmt_pct(None) == "—"

    def test_fmt_shares_formats_with_commas(self):
        assert "1,234,567" in _fmt_shares(1_234_567)

    def test_fmt_shares_none(self):
        assert _fmt_shares(None) == "—"

    def test_fmt_shares_signed_positive_millions(self):
        assert "M" in _fmt_shares_signed(58_300_000)
        assert "+" in _fmt_shares_signed(58_300_000)

    def test_fmt_shares_signed_negative(self):
        out = _fmt_shares_signed(-9_500_000)
        assert "−" in out and "M" in out

    def test_fmt_shares_signed_none(self):
        assert _fmt_shares_signed(None) == "—"


class TestBuildDigest:
    def _empty_db_patches(self):
        return [
            patch("idx_whale.report.digest._fetch_foreign_flow", return_value=[]),
            patch("idx_whale.report.digest._fetch_market_breadth", return_value=[]),
            patch("idx_whale.report.digest._fetch_disclosures", return_value=[]),
        ]

    def test_returns_string(self):
        with self._empty_db_patches()[0], self._empty_db_patches()[1], \
             self._empty_db_patches()[2]:
            md = build_digest(date(2024, 1, 15))
        assert isinstance(md, str)

    def test_contains_date_header(self):
        with self._empty_db_patches()[0], self._empty_db_patches()[1], \
             self._empty_db_patches()[2]:
            md = build_digest(date(2024, 1, 15))
        assert "2024-01-15" in md

    def test_empty_state_shows_no_foreign_data_message(self):
        with self._empty_db_patches()[0], self._empty_db_patches()[1], \
             self._empty_db_patches()[2]:
            md = build_digest(date(2024, 1, 15))
        assert "No foreign-flow data" in md

    def test_foreign_flow_rendered(self):
        flows = [{
            "ticker": "BBCA",
            "foreign_buy": 10_000_000,
            "foreign_sell": 3_000_000,
            "nbsa": 7_000_000,
        }]
        with (
            patch("idx_whale.report.digest._fetch_foreign_flow", return_value=flows),
            patch("idx_whale.report.digest._fetch_market_breadth", return_value=[]),
            patch("idx_whale.report.digest._fetch_disclosures", return_value=[]),
        ):
            md = build_digest(date(2024, 1, 15))

        assert "BBCA" in md
        assert "7,000,000" in md or "+7.0M" in md

    def test_market_breadth_rendered(self):
        breadth = [{
            "broker_code": "BK",
            "firm_name": "CITI Securitas Indonesia",
            "volume": 5_480_200,
            "value": Decimal("1057721200"),
            "frequency": 212,
        }]
        with (
            patch("idx_whale.report.digest._fetch_foreign_flow", return_value=[]),
            patch("idx_whale.report.digest._fetch_market_breadth", return_value=breadth),
            patch("idx_whale.report.digest._fetch_disclosures", return_value=[]),
        ):
            md = build_digest(date(2024, 1, 15))

        assert "Market Broker Breadth" in md
        assert "BK" in md
        assert "CITI Securitas Indonesia" in md

    def test_disclosure_rendered_with_source_link(self):
        disclosures = [{
            "ticker": "BBCA",
            "filed_at": datetime(2024, 1, 15, 9, 0, tzinfo=timezone.utc),
            "tx_date": date(2024, 1, 14),
            "entity_name": "SOEBROTO BUDI SANTOSO",
            "role": "director",
            "shares_before": 1_234_567,
            "shares_after": 1_334_567,
            "pct_change": Decimal("0.04"),
            "transaction_type": "buy",
            "price_per_share": Decimal("9350"),
            "ai_extracted": False,
            "source_url": "https://cdn.idx.co.id/e013_bbca.pdf",
        }]

        with (
            patch("idx_whale.report.digest._fetch_foreign_flow", return_value=[]),
            patch("idx_whale.report.digest._fetch_market_breadth", return_value=[]),
            patch("idx_whale.report.digest._fetch_disclosures", return_value=disclosures),
        ):
            md = build_digest(date(2024, 1, 15))

        assert "SOEBROTO BUDI SANTOSO" in md
        assert "director" in md
        assert "https://cdn.idx.co.id/e013_bbca.pdf" in md
        assert "1,234,567" in md

    def test_ai_extracted_flag_shown(self):
        disclosures = [{
            "ticker": "BBCA",
            "filed_at": datetime(2024, 1, 15, 9, 0, tzinfo=timezone.utc),
            "tx_date": None,
            "entity_name": "Test Entity",
            "role": "director",
            "shares_before": None,
            "shares_after": None,
            "pct_change": None,
            "transaction_type": None,
            "price_per_share": None,
            "ai_extracted": True,
            "source_url": "https://cdn.idx.co.id/e013.pdf",
        }]

        with (
            patch("idx_whale.report.digest._fetch_foreign_flow", return_value=[]),
            patch("idx_whale.report.digest._fetch_market_breadth", return_value=[]),
            patch("idx_whale.report.digest._fetch_disclosures", return_value=disclosures),
        ):
            md = build_digest(date(2024, 1, 15))

        assert "ai_extracted" in md

    def test_uses_most_recent_trade_date_when_none_given(self):
        with (
            patch("idx_whale.report.digest._most_recent_trade_date", return_value=date(2024, 1, 10)),
            patch("idx_whale.report.digest._fetch_foreign_flow", return_value=[]) as mock_flow,
            patch("idx_whale.report.digest._fetch_market_breadth", return_value=[]),
            patch("idx_whale.report.digest._fetch_disclosures", return_value=[]),
        ):
            build_digest(None)

        called_date = mock_flow.call_args[0][0]
        assert called_date == date(2024, 1, 10)
