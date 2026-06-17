from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date


@dataclass
class IngestionResult:
    ticker: str
    source_type: str
    run_date: date | None
    status: str  # ok | error | partial
    records_upserted: int = 0
    error_message: str | None = None
    skipped: int = 0


class BaseIngester(ABC):
    """
    Contract for all ingestion sources.

    Adding a new source (block trades, UMA, etc.) means:
      1. Create a new file in ingestion/
      2. Subclass BaseIngester
      3. Implement ingest()
    Nothing else in the pipeline changes.
    """

    source_type: str  # set by subclass

    @abstractmethod
    def ingest(self, ticker: str, dates: list[date]) -> list[IngestionResult]:
        """Ingest data for *ticker* over the given list of trading dates."""
        ...
