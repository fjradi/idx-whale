"""Tests for the disclosure ingester — all HTTP mocked, no live calls."""

from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from idx_whale.ingestion.disclosures import (
    _extract_pdf_url_idx,
    _filename_from_url,
    _is_ownership_announcement,
    _parse_idx_filed_at,
    _scrape_issuer_pdf_links,
)


# ── unit tests for helpers ────────────────────────────────────────────────────

class TestIsOwnershipAnnouncement:
    def test_matches_kepemilikan(self):
        assert _is_ownership_announcement({"Judul": "Keterbukaan Informasi Kepemilikan Saham"})

    def test_matches_perubahan_kepemilikan(self):
        assert _is_ownership_announcement({"Judul": "Perubahan Kepemilikan Direktur"})

    def test_ignores_annual_report(self):
        assert not _is_ownership_announcement({"Judul": "Laporan Tahunan 2023"})

    def test_ignores_dividend(self):
        assert not _is_ownership_announcement({"Judul": "Pengumuman Dividen Interim"})

    def test_empty_title(self):
        assert not _is_ownership_announcement({"Judul": ""})

    def test_missing_title_key(self):
        assert not _is_ownership_announcement({})


class TestExtractPdfUrlIdx:
    def test_attachment_file_relative(self):
        row = {"AttachmentFile": "/files/e013.pdf"}
        url = _extract_pdf_url_idx(row)
        assert url == "https://www.idx.co.id/files/e013.pdf"

    def test_attachment_file_absolute(self):
        row = {"AttachmentFile": "https://cdn.idx.co.id/files/e013.pdf"}
        url = _extract_pdf_url_idx(row)
        assert url == "https://cdn.idx.co.id/files/e013.pdf"

    def test_files_list(self):
        row = {"Files": [{"Url": "https://cdn.idx.co.id/e013.pdf"}]}
        url = _extract_pdf_url_idx(row)
        assert url == "https://cdn.idx.co.id/e013.pdf"

    def test_no_attachment(self):
        assert _extract_pdf_url_idx({}) is None

    def test_non_pdf_ignored(self):
        # AttachmentFile must end with .pdf
        row = {"AttachmentFile": "/files/report.xlsx"}
        assert _extract_pdf_url_idx(row) is None


class TestParseIdxFiledAt:
    def test_iso_format(self):
        row = {"EfektifDate": "2024-01-15T09:00:00"}
        dt = _parse_idx_filed_at(row)
        assert dt == datetime(2024, 1, 15, 9, 0, 0, tzinfo=timezone.utc)

    def test_date_only_format(self):
        row = {"SubmitDate": "2024-01-15"}
        dt = _parse_idx_filed_at(row)
        assert dt is not None
        assert dt.year == 2024

    def test_missing_date_keys(self):
        assert _parse_idx_filed_at({}) is None

    def test_prefers_efektif_date(self):
        row = {"EfektifDate": "2024-01-15T09:00:00", "SubmitDate": "2024-01-10T00:00:00"}
        dt = _parse_idx_filed_at(row)
        assert dt.day == 15  # EfektifDate wins


class TestFilenameFromUrl:
    def test_normal_pdf_url(self):
        name = _filename_from_url("https://cdn.idx.co.id/files/e013_bbca.pdf")
        assert name == "e013_bbca.pdf"

    def test_url_without_extension(self):
        name = _filename_from_url("https://cdn.idx.co.id/download/12345")
        assert name.endswith(".pdf")

    def test_sanitises_special_chars(self):
        name = _filename_from_url("https://cdn.idx.co.id/files/e013%20bbca.pdf")
        assert " " not in name


class TestScrapeIssuerPdfLinks:
    def test_extracts_pdf_hrefs(self):
        html = """
        <html><body>
        <a href="/docs/keterbukaan-2024-01.pdf">Jan 2024</a>
        <a href="https://issuer.co.id/annual.pdf">Annual</a>
        <a href="/page.html">Not a PDF</a>
        </body></html>
        """
        mock_resp = MagicMock()
        mock_resp.text = html

        with patch("idx_whale.ingestion.disclosures.polite_get", return_value=mock_resp):
            links = _scrape_issuer_pdf_links("https://issuer.co.id/disclosure")

        assert len(links) == 2
        urls = [url for url, _ in links]
        assert any("keterbukaan-2024-01.pdf" in u for u in urls)
        assert any("annual.pdf" in u for u in urls)

    def test_returns_empty_for_no_pdfs(self):
        mock_resp = MagicMock()
        mock_resp.text = "<html><body><p>No PDFs here</p></body></html>"
        with patch("idx_whale.ingestion.disclosures.polite_get", return_value=mock_resp):
            links = _scrape_issuer_pdf_links("https://issuer.co.id/disclosure")
        assert links == []


class TestDisclosureIngesterIntegration:
    """Integration-style tests using mocked HTTP and a mocked DB session."""

    def test_skips_duplicate_pdf(self, e013_pdf_bytes):
        """If a PDF is already in the DB, _process_pdf returns False."""
        from idx_whale.ingestion.disclosures import DisclosureIngester
        from idx_whale.config import TickerConfig

        tc = TickerConfig(
            ticker="BBCA", name="BCA", baseline_days=20,
            min_streak=3, disclosure_source="idx_central"
        )
        ingester = DisclosureIngester(tc)

        with (
            patch("idx_whale.ingestion.disclosures.polite_get_bytes", return_value=e013_pdf_bytes),
            patch("idx_whale.ingestion.disclosures._already_ingested", return_value=True),
            patch("idx_whale.ingestion.disclosures.get_session"),
        ):
            result = ingester._process_pdf("BBCA", "https://cdn.idx.co.id/e013.pdf", None)

        assert result is False

    def test_processes_new_pdf(self, e013_pdf_bytes, tmp_path):
        """A new PDF is saved and upserted."""
        from idx_whale.ingestion.disclosures import DisclosureIngester
        from idx_whale.config import TickerConfig

        tc = TickerConfig(
            ticker="BBCA", name="BCA", baseline_days=20,
            min_streak=3, disclosure_source="idx_central"
        )
        ingester = DisclosureIngester(tc)

        with (
            patch("idx_whale.ingestion.disclosures.polite_get_bytes", return_value=e013_pdf_bytes),
            patch("idx_whale.ingestion.disclosures._already_ingested", return_value=False),
            patch("idx_whale.ingestion.disclosures._save_pdf", return_value=tmp_path / "e013.pdf"),
            patch("idx_whale.ingestion.disclosures._upsert_disclosure") as mock_upsert,
            patch("idx_whale.ingestion.disclosures.get_session") as mock_sess,
        ):
            mock_sess.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_sess.return_value.__exit__ = MagicMock(return_value=False)
            result = ingester._process_pdf("BBCA", "https://cdn.idx.co.id/e013.pdf", None)

        assert result is True
        assert mock_upsert.called
        call_args = mock_upsert.call_args[0][1]  # second positional arg = record dict
        assert call_args["ticker"] == "BBCA"
        assert call_args["ai_extracted"] is False
        assert "content_hash" in call_args
