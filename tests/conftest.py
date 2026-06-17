"""
Shared fixtures.

All HTTP is mocked with pytest-httpx — no live network calls.
DB uses an in-memory SQLite engine so tests need no Postgres.
"""

from __future__ import annotations

import io
import os
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# ── patch env before any app import ──────────────────────────────────────────
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("PDF_DIR", "/tmp/idx_whale_test_pdfs")
os.environ.setdefault("IDX_REQUEST_DELAY", "0")

from idx_whale.db.models import Base


# ── in-memory SQLite DB ───────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def engine():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def db_session(engine):
    """Fresh session per test; rolls back after each test."""
    connection = engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()

    yield session

    session.close()
    transaction.rollback()
    connection.close()


# ── minimal E013 PDF fixture ──────────────────────────────────────────────────

def _make_e013_pdf(text: str) -> bytes:
    """Create a minimal single-page PDF containing *text* using fpdf2."""
    try:
        from fpdf import FPDF

        pdf = FPDF()
        pdf.add_page()
        pdf.set_font("Helvetica", size=10)
        for line in text.split("\n"):
            pdf.cell(0, 6, line, ln=True)
        return pdf.output()
    except ImportError:
        # fallback: minimal hand-crafted PDF that pdfplumber can parse
        content = text.encode("latin-1", errors="replace")
        stream = (
            b"BT\n/F1 10 Tf\n12 700 Td\n"
            + b"(" + content + b") Tj\nET"
        )
        pdf = (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]\n"
            b"   /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
            b"4 0 obj\n<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
            + stream + b"\nendstream\nendobj\n"
            b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
            b"xref\n0 6\n0000000000 65535 f\n"
            b"0000000009 00000 n\n0000000058 00000 n\n"
            b"0000000115 00000 n\n0000000274 00000 n\n"
            b"0000000400 00000 n\n"
            b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n490\n%%EOF"
        )
        return pdf


E013_TEXT = """\
FORM KETERBUKAAN INFORMASI E013
Laporan Kepemilikan Saham Direktur, Komisaris, dan Pemegang Saham Utama

Nama Pelapor: SOEBROTO BUDI SANTOSO
Jabatan: Direktur Utama
Kode Emiten: BBCA
Jenis Transaksi: Pembelian
Tanggal Transaksi: 15 Januari 2024
Jumlah Saham Sebelum Transaksi: 1.234.567
Jumlah Saham Setelah Transaksi: 1.334.567
Persentase Kepemilikan Sebelum: 0,50%
Persentase Kepemilikan Setelah: 0,54%
Harga per Saham: 9.350
"""

E013_PDF_BYTES = _make_e013_pdf(E013_TEXT)


@pytest.fixture()
def e013_pdf_bytes() -> bytes:
    return E013_PDF_BYTES


@pytest.fixture()
def e013_text() -> str:
    return E013_TEXT


# ── broker summary API fixture ────────────────────────────────────────────────

BROKER_SUMMARY_JSON = {
    "draw": 1,
    "recordsTotal": 3,
    "recordsFiltered": 3,
    "data": [
        {
            "No": "1",
            "StockCode": "BBCA",
            "BrokerBuy": "BK",
            "BuyVolume": "50000",
            "BuyValue": "455000000",
            "BrokerSell": "BK",
            "SellVolume": "10000",
            "SellValue": "91000000",
        },
        {
            "No": "2",
            "StockCode": "BBCA",
            "BrokerBuy": "YP",
            "BuyVolume": "20000",
            "BuyValue": "182000000",
            "BrokerSell": "YP",
            "SellVolume": "30000",
            "SellValue": "273000000",
        },
        {
            "No": "3",
            "StockCode": "BBCA",
            "BrokerBuy": "CC",
            "BuyVolume": "5000",
            "BuyValue": "45500000",
            "BrokerSell": "AK",
            "SellVolume": "8000",
            "SellValue": "72800000",
        },
    ],
}


@pytest.fixture()
def broker_summary_json() -> dict:
    return BROKER_SUMMARY_JSON


# ── IDX announcement list fixture ─────────────────────────────────────────────

IDX_ANNOUNCE_JSON = {
    "Rows": [
        {
            "Judul": "Keterbukaan Informasi Perubahan Kepemilikan Saham Direktur",
            "EfektifDate": "2024-01-15T09:00:00",
            "AttachmentFile": "/files/e013_bbca_20240115.pdf",
            "KodeEmiten": "BBCA",
        },
        {
            "Judul": "Laporan Tahunan 2023",  # should be filtered out
            "EfektifDate": "2024-01-10T09:00:00",
            "AttachmentFile": "/files/annual_report.pdf",
            "KodeEmiten": "BBCA",
        },
    ]
}


@pytest.fixture()
def idx_announce_json() -> dict:
    return IDX_ANNOUNCE_JSON
