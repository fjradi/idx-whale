"""
E013 / ownership-change PDF parser.

IDX Form E013 ("Laporan Kepemilikan Saham") follows a consistent BAPEPAM layout.
Key fields (Indonesian labels → mapped field):

  Nama Pihak / Nama Pelapor      → entity_name
  Jabatan                         → role
  Jenis Transaksi                 → transaction_type
  Tanggal Transaksi               → tx_date
  Jumlah Saham Sebelum Transaksi  → shares_before
  Jumlah Saham Setelah Transaksi  → shares_after
  Persentase Kepemilikan          → pct_change  (after - before)
  Harga per Saham                 → price_per_share

Number format in Indonesian PDFs uses dots as thousand-separators and
commas as decimal marks (e.g. "1.234.567,00").  All parsing normalises to
standard Python floats / ints before returning.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

import pdfplumber


# ── Data container ────────────────────────────────────────────────────────────

@dataclass
class DisclosureFields:
    entity_name: Optional[str] = None
    role: Optional[str] = None                 # director | commissioner | substantial_shareholder | controller
    transaction_type: Optional[str] = None     # buy | sell
    tx_date: Optional[date] = None
    shares_before: Optional[int] = None
    shares_after: Optional[int] = None
    pct_before: Optional[float] = None         # % ownership before
    pct_after: Optional[float] = None          # % ownership after
    pct_change: Optional[float] = None         # signed delta (after - before)
    price_per_share: Optional[float] = None
    raw_text: str = ""
    parse_warnings: list[str] = field(default_factory=list)


# ── Helpers ───────────────────────────────────────────────────────────────────

_ID_MONTH = {
    "januari": 1, "februari": 2, "maret": 3, "april": 4,
    "mei": 5, "juni": 6, "juli": 7, "agustus": 8,
    "september": 9, "oktober": 10, "november": 11, "desember": 12,
}

_ROLE_MAP = {
    "direktur utama": "director",
    "direktur": "director",
    "presiden direktur": "director",
    "komisaris utama": "commissioner",
    "komisaris independen": "commissioner",
    "komisaris": "commissioner",
    "presiden komisaris": "commissioner",
    "pemegang saham utama": "substantial_shareholder",
    "pemegang saham pengendali": "controller",
    "pengendali": "controller",
    "pemegang saham": "substantial_shareholder",
}


def _normalise_number(s: str) -> str:
    """Convert Indonesian number format (1.234.567,89) to Python float string (1234567.89)."""
    s = s.strip().replace(" ", "")
    # If there's a comma followed by digits at the end, treat comma as decimal
    if re.search(r",\d+$", s):
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(".", "").replace(",", "")
    return s


def _parse_int(s: str) -> Optional[int]:
    try:
        return int(_normalise_number(s))
    except (ValueError, AttributeError):
        return None


def _parse_float(s: str) -> Optional[float]:
    try:
        v = float(_normalise_number(s))
        return v
    except (ValueError, AttributeError):
        return None


def _parse_date(s: str) -> Optional[date]:
    s = s.strip().lower()
    # dd month_name yyyy  e.g. "15 januari 2024"
    m = re.match(r"(\d{1,2})\s+(\w+)\s+(\d{4})", s)
    if m:
        day, month_name, year = m.group(1), m.group(2), m.group(3)
        month = _ID_MONTH.get(month_name)
        if month:
            try:
                return date(int(year), month, int(day))
            except ValueError:
                pass
    # dd/mm/yyyy or dd-mm-yyyy
    m = re.match(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    return None


def _classify_role(raw: str) -> str:
    raw_lower = raw.strip().lower()
    for key, value in _ROLE_MAP.items():
        if key in raw_lower:
            return value
    return raw.strip()


def _classify_tx_type(raw: str) -> Optional[str]:
    raw_lower = raw.strip().lower()
    if any(w in raw_lower for w in ("beli", "pembelian", "peningkatan", "buy", "penambahan")):
        return "buy"
    if any(w in raw_lower for w in ("jual", "penjualan", "penurunan", "sell", "pengurangan")):
        return "sell"
    return None


# ── Core patterns ─────────────────────────────────────────────────────────────

_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("entity_name", re.compile(
        r"(?:nama\s+(?:pihak|pelapor|direktur|komisaris|pemegang\s+saham)"
        r"[\s:]*)([\w\s,./()-]+?)(?:\n|jabatan|kode\s+emiten)",
        re.IGNORECASE,
    )),
    ("role", re.compile(
        r"jabatan[\s:]*([\w\s]+?)(?:\n|kode\s+emiten|tanggal|jenis)",
        re.IGNORECASE,
    )),
    ("tx_type", re.compile(
        r"jenis\s+transaksi[\s:]*([\w\s]+?)(?:\n|tanggal|jumlah)",
        re.IGNORECASE,
    )),
    ("tx_date", re.compile(
        r"tanggal\s+transaksi[\s:]*([\d\w\s,./]+?)(?:\n|jumlah|harga|kode)",
        re.IGNORECASE,
    )),
    ("shares_before", re.compile(
        r"(?:jumlah\s+saham\s+(?:sebelum|sebelumnya|sebelum\s+transaksi)"
        r"|saham\s+sebelum)[\s:]*([\d.,]+)",
        re.IGNORECASE,
    )),
    ("shares_after", re.compile(
        r"(?:jumlah\s+saham\s+(?:sesudah|setelah|setelah\s+transaksi)"
        r"|saham\s+sesudah|saham\s+setelah)[\s:]*([\d.,]+)",
        re.IGNORECASE,
    )),
    ("pct_before", re.compile(
        r"(?:persentase\s+kepemilikan\s+(?:sebelum|sebelumnya)|"
        r"kepemilikan\s+sebelum)[\s:]*([\d.,]+)\s*%?",
        re.IGNORECASE,
    )),
    ("pct_after", re.compile(
        r"(?:persentase\s+kepemilikan\s+(?:sesudah|setelah)|"
        r"kepemilikan\s+(?:sesudah|setelah))[\s:]*([\d.,]+)\s*%?",
        re.IGNORECASE,
    )),
    ("price", re.compile(
        r"harga\s+(?:per\s+)?(?:lembar\s+)?saham[\s:]*([\d.,]+)",
        re.IGNORECASE,
    )),
]


# ── Public API ────────────────────────────────────────────────────────────────

def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Return all page text concatenated with newlines."""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        pages = []
        for page in pdf.pages:
            text = page.extract_text(x_tolerance=3, y_tolerance=3)
            if text:
                pages.append(text)
    return "\n".join(pages)


def parse_e013(pdf_bytes: bytes) -> DisclosureFields:
    """
    Extract structured fields from an E013 disclosure PDF.

    Returns a DisclosureFields dataclass.  parse_warnings lists any fields
    that could not be parsed so callers can decide how to handle partial results.
    """
    fields = DisclosureFields()
    fields.raw_text = extract_text_from_pdf(pdf_bytes)
    text = fields.raw_text

    # normalise whitespace for pattern matching
    normalised = re.sub(r"[ \t]+", " ", text)

    for name, pattern in _PATTERNS:
        m = pattern.search(normalised)
        if not m:
            fields.parse_warnings.append(f"pattern not found: {name}")
            continue

        raw_value = m.group(1).strip()

        if name == "entity_name":
            fields.entity_name = raw_value
        elif name == "role":
            fields.role = _classify_role(raw_value)
        elif name == "tx_type":
            fields.transaction_type = _classify_tx_type(raw_value)
        elif name == "tx_date":
            fields.tx_date = _parse_date(raw_value)
            if fields.tx_date is None:
                fields.parse_warnings.append(f"could not parse tx_date: {raw_value!r}")
        elif name == "shares_before":
            fields.shares_before = _parse_int(raw_value)
        elif name == "shares_after":
            fields.shares_after = _parse_int(raw_value)
        elif name == "pct_before":
            fields.pct_before = _parse_float(raw_value)
        elif name == "pct_after":
            fields.pct_after = _parse_float(raw_value)
        elif name == "price":
            fields.price_per_share = _parse_float(raw_value)

    # derive pct_change from before/after percentages when available
    if fields.pct_before is not None and fields.pct_after is not None:
        fields.pct_change = round(fields.pct_after - fields.pct_before, 4)
    elif fields.shares_before is not None and fields.shares_after is not None:
        # can't compute % without total shares outstanding — leave None
        pass

    return fields
