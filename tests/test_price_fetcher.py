"""Tests for price fetcher — IDX + yfinance fallback, all HTTP mocked."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from idx_whale.price.fetcher import _fetch_idx_ohlcv, _fetch_yfinance_ohlcv, fetch_price


class TestFetchIdxOhlcv:
    def test_returns_dict_on_success(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [{"Date": "2024-01-15", "Open": 9000, "High": 9200,
                       "Low": 8950, "Close": 9100, "Volume": 12_345_678}]
        }
        with patch("idx_whale.price.fetcher.polite_get", return_value=mock_resp):
            result = _fetch_idx_ohlcv("BBCA", date(2024, 1, 15))

        assert result is not None
        assert result["close"] == 9100
        assert result["source"] == "idx"

    def test_returns_none_on_empty_data(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": []}
        with patch("idx_whale.price.fetcher.polite_get", return_value=mock_resp):
            result = _fetch_idx_ohlcv("BBCA", date(2024, 1, 15))
        assert result is None

    def test_returns_none_on_http_error(self):
        with patch("idx_whale.price.fetcher.polite_get", side_effect=Exception("timeout")):
            result = _fetch_idx_ohlcv("BBCA", date(2024, 1, 15))
        assert result is None


class TestFetchYfinanceOhlcv:
    def test_returns_none_when_yfinance_unavailable(self):
        with patch.dict("sys.modules", {"yfinance": None}):
            result = _fetch_yfinance_ohlcv("BBCA", date(2024, 1, 15))
        assert result is None

    def test_returns_dict_with_yfinance_source(self):
        import pandas as pd

        mock_hist = pd.DataFrame([{
            "Open": 9000.0, "High": 9200.0, "Low": 8950.0,
            "Close": 9100.0, "Volume": 12_000_000,
        }])
        mock_yf = MagicMock()
        mock_yf.download.return_value = mock_hist

        with patch.dict("sys.modules", {"yfinance": mock_yf}):
            result = _fetch_yfinance_ohlcv("BBCA", date(2024, 1, 15))

        assert result is not None
        assert result["source"] == "yfinance"
        assert result["close"] == pytest.approx(9100.0)


class TestFetchPrice:
    def test_returns_idx_result_when_available(self):
        idx_data = {"open": 9000, "high": 9200, "low": 8950, "close": 9100,
                    "volume": 12_000_000, "source": "idx"}
        with patch("idx_whale.price.fetcher._fetch_idx_ohlcv", return_value=idx_data):
            result = fetch_price("BBCA", date(2024, 1, 15))
        assert result["source"] == "idx"

    def test_falls_back_to_yfinance(self):
        yf_data = {"open": 9000, "high": 9200, "low": 8950, "close": 9100,
                   "volume": 12_000_000, "source": "yfinance"}
        with (
            patch("idx_whale.price.fetcher._fetch_idx_ohlcv", return_value=None),
            patch("idx_whale.price.fetcher._fetch_yfinance_ohlcv", return_value=yf_data),
        ):
            result = fetch_price("BBCA", date(2024, 1, 15))
        assert result["source"] == "yfinance"

    def test_returns_none_when_both_fail(self):
        with (
            patch("idx_whale.price.fetcher._fetch_idx_ohlcv", return_value=None),
            patch("idx_whale.price.fetcher._fetch_yfinance_ohlcv", return_value=None),
        ):
            result = fetch_price("BBCA", date(2024, 1, 15))
        assert result is None
