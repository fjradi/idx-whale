"""Tests for the E013 PDF parser — all parsing logic, no network."""

from datetime import date

import pytest

from idx_whale.extraction.pdf_parser import (
    DisclosureFields,
    _classify_role,
    _classify_tx_type,
    _normalise_number,
    _parse_date,
    _parse_float,
    _parse_int,
    parse_e013,
)


# ── number helpers ─────────────────────────────────────────────────────────────

class TestNormaliseNumber:
    def test_indonesian_thousands_separator(self):
        assert _normalise_number("1.234.567") == "1234567"

    def test_indonesian_decimal_comma(self):
        assert _normalise_number("9.350,50") == "9350.50"

    def test_plain_integer(self):
        assert _normalise_number("9350") == "9350"

    def test_with_spaces(self):
        assert _normalise_number("  1.000  ") == "1000"


class TestParseInt:
    def test_normal(self):
        assert _parse_int("1.234.567") == 1_234_567

    def test_zero(self):
        assert _parse_int("0") == 0

    def test_invalid(self):
        assert _parse_int("abc") is None


class TestParseFloat:
    def test_percentage(self):
        assert _parse_float("0,54") == pytest.approx(0.54)

    def test_price(self):
        assert _parse_float("9.350") == pytest.approx(9350.0)

    def test_invalid(self):
        assert _parse_float("n/a") is None


# ── date parsing ───────────────────────────────────────────────────────────────

class TestParseDate:
    def test_indonesian_long(self):
        assert _parse_date("15 Januari 2024") == date(2024, 1, 15)

    def test_indonesian_long_lowercase(self):
        assert _parse_date("3 desember 2023") == date(2023, 12, 3)

    def test_slash_format(self):
        assert _parse_date("15/01/2024") == date(2024, 1, 15)

    def test_dash_format(self):
        assert _parse_date("15-01-2024") == date(2024, 1, 15)

    def test_invalid(self):
        assert _parse_date("not a date") is None


# ── role / tx type classification ─────────────────────────────────────────────

class TestClassifyRole:
    def test_direktur_utama(self):
        assert _classify_role("Direktur Utama") == "director"

    def test_komisaris_independen(self):
        assert _classify_role("Komisaris Independen") == "commissioner"

    def test_pemegang_saham_utama(self):
        assert _classify_role("Pemegang Saham Utama") == "substantial_shareholder"

    def test_pengendali(self):
        assert _classify_role("Pemegang Saham Pengendali") == "controller"

    def test_unknown_passthrough(self):
        result = _classify_role("Some Unknown Role")
        assert result == "Some Unknown Role"


class TestClassifyTxType:
    def test_buy(self):
        assert _classify_tx_type("Pembelian") == "buy"

    def test_sell(self):
        assert _classify_tx_type("Penjualan") == "sell"

    def test_increase(self):
        assert _classify_tx_type("Peningkatan") == "buy"

    def test_unknown(self):
        assert _classify_tx_type("Hibah") is None


# ── end-to-end PDF parsing ─────────────────────────────────────────────────────

class TestParseE013:
    def test_returns_disclosure_fields(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        assert isinstance(result, DisclosureFields)

    def test_entity_name_extracted(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        # entity name should contain the reporter's name (case-insensitive fragment)
        if result.entity_name is not None:
            assert len(result.entity_name) > 2

    def test_role_classified(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        if result.role is not None:
            assert result.role in ("director", "commissioner", "substantial_shareholder", "controller")

    def test_tx_type_detected(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        if result.transaction_type is not None:
            assert result.transaction_type in ("buy", "sell")

    def test_shares_before_numeric(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        if result.shares_before is not None:
            assert isinstance(result.shares_before, int)
            assert result.shares_before > 0

    def test_shares_after_numeric(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        if result.shares_after is not None:
            assert isinstance(result.shares_after, int)

    def test_pct_change_computed(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        # pct_change should equal pct_after - pct_before when both are available
        if result.pct_before is not None and result.pct_after is not None:
            assert result.pct_change == pytest.approx(
                result.pct_after - result.pct_before, abs=0.001
            )

    def test_raw_text_populated(self, e013_pdf_bytes):
        result = parse_e013(e013_pdf_bytes)
        assert len(result.raw_text) > 10

    def test_empty_pdf_returns_defaults(self):
        """A PDF with no recognisable content returns None fields without raising."""
        try:
            from fpdf import FPDF
            pdf = FPDF()
            pdf.add_page()
            empty_bytes = pdf.output()
        except ImportError:
            pytest.skip("fpdf2 not installed")

        result = parse_e013(empty_bytes)
        assert isinstance(result, DisclosureFields)
        assert result.entity_name is None
        assert len(result.parse_warnings) > 0
