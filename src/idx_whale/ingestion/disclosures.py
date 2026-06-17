"""
Disclosure ingester — polls IDX Keterbukaan Informasi and issuer pages.

Two modes controlled by TickerConfig.disclosure_source:
  'idx_central'  →  IDX's own announcement search API
  <URL>          →  Issuer's own disclosure page (best-effort HTML scrape)

For each new PDF (deduped by source_url + SHA-256):
  1. Download PDF
  2. Save to PDF_DIR/<ticker>/<filename>
  3. Parse with pdfplumber
  4. Upsert to disclosure_events
  5. Log to ingestion_runs
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from sqlalchemy.dialects.postgresql import insert as pg_insert

from idx_whale.config import TickerConfig, get_settings
from idx_whale.db.models import DisclosureEvent, IngestionRun
from idx_whale.db.session import get_session
from idx_whale.extraction.pdf_parser import parse_e013
from idx_whale.ingestion.base import BaseIngester, IngestionResult
from idx_whale.utils.hashing import sha256_bytes
from idx_whale.utils.http import polite_get, polite_get_bytes

log = logging.getLogger(__name__)

# IDX central announcement search endpoint
_IDX_ANNOUNCE_URL = "https://www.idx.co.id/primary/NewsAnnouncement/GetAllAnnouncement"

# Only pull these announcement type codes (ownership changes / Form E013)
# IDX uses "KepSaham" or empty to mean all; filter client-side by title keyword
_OWNERSHIP_KEYWORDS = (
    "kepemilikan saham",
    "perubahan kepemilikan",
    "keterbukaan informasi",
    "transaksi saham",
    "e013",
)

_PDF_CONTENT_TYPES = ("application/pdf", "application/octet-stream")


# ── IDX Central helpers ───────────────────────────────────────────────────────

def _fetch_idx_announcements(ticker: str, page: int = 1, size: int = 50) -> list[dict[str, Any]]:
    """Return raw announcement list from IDX API for one ticker."""
    params = {
        "KodeEmiten": ticker,
        "PageNumber": page,
        "PageSize": size,
        "AnnouncementType": "",
        "EfektifStart": "",
        "EfektifEnd": "",
        "Keyword": "",
        "IdAnnouncement": "",
    }
    resp = polite_get(_IDX_ANNOUNCE_URL, params=params)
    data = resp.json()
    # IDX API returns {"Items": [...], "ItemCount": N}
    return data.get("Items", [])


def _is_ownership_announcement(row: dict[str, Any]) -> bool:
    title = (row.get("Title") or row.get("Perihal") or row.get("Judul") or "").lower()
    return any(kw in title for kw in _OWNERSHIP_KEYWORDS)


def _extract_pdf_url_idx(row: dict[str, Any]) -> str | None:
    """Pull the attachment PDF URL from an IDX announcement row."""
    # New schema: Attachments is a list of {"FullSavePath": ..., "IsAttachment": 0|1, ...}
    attachments = row.get("Attachments") or []
    if isinstance(attachments, list):
        for att in attachments:
            url = att.get("FullSavePath") or att.get("Url") or att.get("url")
            if url and url.lower().endswith(".pdf"):
                return url if url.startswith("http") else f"https://www.idx.co.id{url}"
    # Fallback: legacy list fields with Url key
    for key in ("Files", "Attachment"):
        val = row.get(key)
        if isinstance(val, list) and val:
            url = val[0].get("Url") or val[0].get("url") or val[0].get("FileName")
            if url and url.lower().endswith(".pdf"):
                return url if url.startswith("http") else f"https://www.idx.co.id{url}"
    # Fallback: legacy flat string fields
    for key in ("AttachmentFile", "PdfPath", "File"):
        val = row.get(key)
        if isinstance(val, str) and val.lower().endswith(".pdf"):
            return val if val.startswith("http") else f"https://www.idx.co.id{val}"
    return None


def _parse_idx_filed_at(row: dict[str, Any]) -> datetime | None:
    for key in ("PublishDate", "EfektifDate", "SubmitDate", "Tanggal"):
        val = row.get(key)
        if val:
            for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y"):
                try:
                    dt = datetime.strptime(val[:19], fmt)
                    return dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
    return None


# ── Issuer page helpers ───────────────────────────────────────────────────────

def _scrape_issuer_pdf_links(base_url: str) -> list[tuple[str, datetime | None]]:
    """
    Best-effort scrape of an issuer's own disclosure page.
    Returns list of (pdf_url, filed_at) tuples.
    """
    resp = polite_get(base_url)
    html = resp.text

    pdf_urls: list[tuple[str, datetime | None]] = []
    for href in re.findall(r'href=["\']([^"\']+\.pdf[^"\']*)["\']', html, re.IGNORECASE):
        full_url = href if href.startswith("http") else urljoin(base_url, href)
        # Try to find a date near the link in the surrounding HTML (rough heuristic)
        pdf_urls.append((full_url, None))

    return pdf_urls


# ── PDF processing ────────────────────────────────────────────────────────────

def _save_pdf(ticker: str, pdf_bytes: bytes, filename: str) -> Path:
    settings = get_settings()
    dest_dir = settings.pdf_dir / ticker
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    dest.write_bytes(pdf_bytes)
    return dest


def _filename_from_url(url: str) -> str:
    name = urlparse(url).path.split("/")[-1]
    if not name.lower().endswith(".pdf"):
        name = name + ".pdf"
    # sanitise
    name = re.sub(r"[^\w.\-]", "_", name)
    return name or "disclosure.pdf"


def _already_ingested(session, source_url: str, content_hash: str) -> bool:
    return (
        session.query(DisclosureEvent)
        .filter_by(source_url=source_url, content_hash=content_hash)
        .first()
        is not None
    )


def _upsert_disclosure(session, record: dict[str, Any]) -> None:
    stmt = (
        pg_insert(DisclosureEvent)
        .values(**record)
        .on_conflict_do_nothing(index_elements=["source_url", "content_hash"])
    )
    session.execute(stmt)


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


# ── Ingester ──────────────────────────────────────────────────────────────────

class DisclosureIngester(BaseIngester):
    source_type = "disclosure"

    def __init__(self, ticker_cfg: TickerConfig) -> None:
        self._cfg = ticker_cfg

    def ingest(self, ticker: str, dates: list[date]) -> list[IngestionResult]:
        """
        dates is ignored for disclosures (we always fetch the latest N announcements
        and rely on content_hash dedup to skip already-stored PDFs).
        The run_date on the result reflects today.
        """
        today = date.today()
        result = IngestionResult(
            ticker=ticker,
            source_type=self.source_type,
            run_date=today,
            status="ok",
        )

        try:
            pdf_candidates = self._collect_pdf_candidates(ticker)
            upserted = 0
            skipped = 0

            for pdf_url, filed_at in pdf_candidates:
                try:
                    ingested = self._process_pdf(ticker, pdf_url, filed_at)
                    if ingested:
                        upserted += 1
                    else:
                        skipped += 1
                except Exception as exc:
                    log.warning("Failed to process PDF %s: %s", pdf_url, exc)

            result.records_upserted = upserted
            result.skipped = skipped

        except Exception as exc:
            result.status = "error"
            result.error_message = str(exc)
            log.error("Disclosure ingestion failed for %s: %s", ticker, exc)

        with get_session() as session:
            _log_run(session, result)

        return [result]

    # ── private ──────────────────────────────────────────────────────────────

    def _collect_pdf_candidates(self, ticker: str) -> list[tuple[str, datetime | None]]:
        source = self._cfg.disclosure_source
        if source == "idx_central":
            return self._from_idx_central(ticker)
        return self._from_issuer_page(source)

    def _from_idx_central(self, ticker: str) -> list[tuple[str, datetime | None]]:
        rows = _fetch_idx_announcements(ticker)
        candidates = []
        for row in rows:
            if not _is_ownership_announcement(row):
                continue
            pdf_url = _extract_pdf_url_idx(row)
            if pdf_url:
                filed_at = _parse_idx_filed_at(row)
                candidates.append((pdf_url, filed_at))
        return candidates

    def _from_issuer_page(self, base_url: str) -> list[tuple[str, datetime | None]]:
        return _scrape_issuer_pdf_links(base_url)

    def _process_pdf(self, ticker: str, pdf_url: str, filed_at: datetime | None) -> bool:
        """Download, deduplicate, parse, and store one PDF. Returns True if newly inserted."""
        pdf_bytes = polite_get_bytes(pdf_url)
        content_hash = sha256_bytes(pdf_bytes)

        with get_session() as session:
            if _already_ingested(session, pdf_url, content_hash):
                return False

            filename = _filename_from_url(pdf_url)
            pdf_path = _save_pdf(ticker, pdf_bytes, filename)

            fields = parse_e013(pdf_bytes)
            if fields.parse_warnings:
                log.debug("Parse warnings for %s: %s", pdf_url, fields.parse_warnings)

            record = {
                "ticker": ticker,
                "filed_at": filed_at,
                "tx_date": fields.tx_date,
                "source_url": pdf_url,
                "content_hash": content_hash,
                "pdf_path": str(pdf_path),
                "entity_name": fields.entity_name,
                "role": fields.role,
                "shares_before": fields.shares_before,
                "shares_after": fields.shares_after,
                "pct_change": fields.pct_change,
                "price_per_share": fields.price_per_share,
                "transaction_type": fields.transaction_type,
                "ai_extracted": False,
                "raw_text": fields.raw_text,
            }
            _upsert_disclosure(session, record)

        return True
