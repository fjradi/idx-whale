from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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


@dataclass
class TickerConfig:
    ticker: str
    name: str
    baseline_days: int
    min_streak: int
    disclosure_source: str  # 'idx_central' or a URL


@dataclass
class WatchlistConfig:
    defaults: dict[str, Any]
    tickers: list[TickerConfig]

    def get(self, ticker: str) -> TickerConfig | None:
        for t in self.tickers:
            if t.ticker == ticker:
                return t
        return None

    @property
    def active_tickers(self) -> list[TickerConfig]:
        return self.tickers


def load_watchlist(path: str | Path = "watchlist.yaml") -> WatchlistConfig:
    with open(path) as fh:
        raw = yaml.safe_load(fh)

    defaults = raw.get("defaults", {})
    default_baseline = defaults.get("baseline_days", 20)
    default_streak = defaults.get("min_streak", 3)
    default_source = defaults.get("disclosure_source", "idx_central")

    tickers = []
    for entry in raw.get("tickers", []):
        tickers.append(
            TickerConfig(
                ticker=entry["ticker"],
                name=entry["name"],
                baseline_days=entry.get("baseline_days", default_baseline),
                min_streak=entry.get("min_streak", default_streak),
                disclosure_source=entry.get("disclosure_source", default_source),
            )
        )

    return WatchlistConfig(defaults=defaults, tickers=tickers)


_settings: Settings | None = None
_watchlist: WatchlistConfig | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    return _settings


def get_watchlist() -> WatchlistConfig:
    global _watchlist
    if _watchlist is None:
        _watchlist = load_watchlist()
    return _watchlist
