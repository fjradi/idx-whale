from __future__ import annotations

import logging
import time
from typing import Any

from curl_cffi import requests as cffi_requests

from idx_whale.config import get_settings

log = logging.getLogger(__name__)

_session: cffi_requests.Session | None = None

_IDX_HEADERS = {
    "Accept": "application/json, text/html, */*",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.idx.co.id/",
}


def get_client() -> cffi_requests.Session:
    global _session
    if _session is None:
        _session = cffi_requests.Session(impersonate="chrome124")
    return _session


def polite_get(
    url: str,
    params: dict[str, Any] | None = None,
    delay: float | None = None,
    retries: int = 3,
    retry_delay: float = 5.0,
) -> cffi_requests.Response:
    """GET with polite delay and retry on transient 5xx errors."""
    sleep_for = delay if delay is not None else get_settings().idx_request_delay
    time.sleep(sleep_for)

    session = get_client()
    last_exc: Exception | None = None

    for attempt in range(retries):
        try:
            resp = session.get(url, params=params, headers=_IDX_HEADERS)
            if resp.status_code in (503, 502, 504) and attempt < retries - 1:
                log.warning("Transient %s from %s, retry %d/%d", resp.status_code, url, attempt + 1, retries)
                time.sleep(retry_delay * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp
        except cffi_requests.RequestsError as exc:
            last_exc = exc
            if attempt < retries - 1:
                log.warning("Request error for %s: %s, retry %d/%d", url, exc, attempt + 1, retries)
                time.sleep(retry_delay)

    if last_exc:
        raise last_exc
    resp.raise_for_status()
    return resp  # type: ignore[return-value]


def polite_get_bytes(url: str, delay: float | None = None) -> bytes:
    """GET raw bytes (for PDF downloads)."""
    resp = polite_get(url, delay=delay)
    return resp.content
