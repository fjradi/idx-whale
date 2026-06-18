from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)

_IDX_COMPANY_LIST_URL = (
    "https://www.idx.co.id/primary/ListedCompany/GetCompanyProfiles"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg2://localhost/idx_whale"
    pdf_dir: Path = Path("./pdfs")
    idx_request_delay: float = 1.5
    backfill_days: int = 20

    @field_validator("pdf_dir", mode="before")
    @classmethod
    def expand_path(cls, v: Any) -> Path:
        return Path(v).expanduser()


_settings: Settings | None = None
_ticker_codes: list[str] | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    return _settings


def fetch_all_ticker_codes() -> list[str]:
    """Return all IDX-listed ticker codes, cached for the process lifetime."""
    from idx_whale.utils.http import polite_get

    global _ticker_codes
    if _ticker_codes is not None:
        return _ticker_codes

    params = {"start": 0, "length": 9999, "keyword": "", "sortName": "", "sortOrder": ""}
    resp = polite_get(_IDX_COMPANY_LIST_URL, params=params)
    data = resp.json()

    rows: list[dict[str, Any]] = data.get("data", []) or data.get("Data", []) or []
    codes = []
    for row in rows:
        code = (row.get("KodeEmiten") or row.get("StockCode") or "").strip().upper()
        if code:
            codes.append(code)

    if not codes:
        log.warning("fetch_all_ticker_codes: IDX returned 0 tickers — check endpoint")

    _ticker_codes = codes
    log.info("Loaded %d tickers from IDX", len(codes))
    return _ticker_codes
