"""Tests for broker scoring — pure pandas / Python logic, no DB."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
import pytest

from idx_whale.signals.broker_scoring import (
    _classify_signals,
    _compute_ticker_flow,
    _compute_z_scores,
)


def _make_broker_df(
    broker_code: str,
    dates: list[date],
    net_positions: list[float],
    ticker: str = "BBCA",
) -> pd.DataFrame:
    rows = []
    for d, net in zip(dates, net_positions):
        buy_val = max(net, 0)
        sell_val = max(-net, 0)
        rows.append({
            "trade_date": d,
            "broker_code": broker_code,
            "buy_volume": int(buy_val / 9000),
            "sell_volume": int(sell_val / 9000),
            "buy_value": float(buy_val),
            "sell_value": float(sell_val),
            "net_position": float(net),
        })
    df = pd.DataFrame(rows)
    return df


class TestComputeZScores:
    def test_z_score_none_when_insufficient_history(self):
        today = date(2024, 2, 1)
        dates = [today - timedelta(days=i) for i in range(5, -1, -1)]
        nets = [100.0, 200.0, -50.0, 300.0, 150.0, 180.0]  # 5 history + 1 today
        df = _make_broker_df("BK", dates, nets)

        result = _compute_z_scores(df, today, baseline_days=20)
        bk_row = result[result["broker_code"] == "BK"].iloc[0]
        assert bk_row["z_score"] is None  # only 5 history rows < 20 baseline

    def test_z_score_computed_with_sufficient_history(self):
        today = date(2024, 2, 1)
        # 21 days of varied history + spike today = 22 rows
        # history must have variance for std > 0; use a linear ramp
        dates = [today - timedelta(days=i) for i in range(21, -1, -1)]
        history_nets = [100_000.0 + i * 5_000.0 for i in range(21)]  # varied
        nets = history_nets + [5_000_000.0]  # large spike today
        df = _make_broker_df("BK", dates, nets)

        result = _compute_z_scores(df, today, baseline_days=20)
        bk_row = result[result["broker_code"] == "BK"].iloc[0]
        assert bk_row["z_score"] is not None
        assert bk_row["z_score"] > 0  # spike is positive → positive z-score

    def test_streak_counted_correctly(self):
        today = date(2024, 2, 5)
        dates = [today - timedelta(days=i) for i in range(4, -1, -1)]
        # 5 consecutive net-buy days
        nets = [500_000.0, 400_000.0, 600_000.0, 300_000.0, 700_000.0]
        df = _make_broker_df("BK", dates, nets)

        result = _compute_z_scores(df, today, baseline_days=20)
        bk_row = result[result["broker_code"] == "BK"].iloc[0]
        assert bk_row["streak_length"] == 5

    def test_streak_resets_on_sign_change(self):
        today = date(2024, 2, 5)
        dates = [today - timedelta(days=i) for i in range(4, -1, -1)]
        # 3 buy, 1 sell, 1 buy (today)
        nets = [500_000.0, 400_000.0, -100_000.0, 300_000.0, 700_000.0]
        df = _make_broker_df("BK", dates, nets)

        result = _compute_z_scores(df, today, baseline_days=20)
        bk_row = result[result["broker_code"] == "BK"].iloc[0]
        assert bk_row["streak_length"] == 2  # only today + previous buy day

    def test_empty_df_returns_empty(self):
        result = _compute_z_scores(pd.DataFrame(), date(2024, 2, 1), baseline_days=20)
        assert result.empty

    def test_no_data_for_today_returns_empty(self):
        today = date(2024, 2, 1)
        yesterday = today - timedelta(days=1)
        df = _make_broker_df("BK", [yesterday], [100_000.0])
        result = _compute_z_scores(df, today, baseline_days=20)
        # BK has no row for today → not in result
        assert "BK" not in result.get("broker_code", pd.Series()).values if not result.empty else True


class TestClassifySignals:
    def _scored_df(self, net: float, z: float | None, streak: int) -> pd.DataFrame:
        return pd.DataFrame([{
            "broker_code": "BK",
            "net_position": net,
            "z_score": z,
            "streak_length": streak,
        }])

    def test_accumulation_signal(self):
        df = self._scored_df(net=1_000_000, z=2.5, streak=4)
        result = _classify_signals(df, price_flat_or_declining=True, min_streak=3)
        assert result.iloc[0]["signal_type"] == "accumulation"

    def test_no_signal_when_price_rising(self):
        df = self._scored_df(net=1_000_000, z=2.5, streak=4)
        result = _classify_signals(df, price_flat_or_declining=False, min_streak=3)
        # accumulation requires flat/declining price
        assert result.iloc[0]["signal_type"] != "accumulation"

    def test_distribution_signal(self):
        df = self._scored_df(net=-1_000_000, z=-2.5, streak=4)
        result = _classify_signals(df, price_flat_or_declining=False, min_streak=3)
        assert result.iloc[0]["signal_type"] == "distribution"

    def test_no_signal_below_min_streak(self):
        df = self._scored_df(net=1_000_000, z=2.5, streak=2)
        result = _classify_signals(df, price_flat_or_declining=True, min_streak=3)
        assert result.iloc[0]["signal_type"] is None

    def test_no_signal_when_z_none(self):
        df = self._scored_df(net=1_000_000, z=None, streak=5)
        result = _classify_signals(df, price_flat_or_declining=True, min_streak=3)
        assert result.iloc[0]["signal_type"] is None

    def test_empty_df(self):
        df = pd.DataFrame(columns=["broker_code", "net_position", "z_score", "streak_length"])
        result = _classify_signals(df, price_flat_or_declining=True, min_streak=3)
        assert result.empty


class TestComputeTickerFlow:
    def test_nbsa_uses_foreign_codes(self):
        today = date(2024, 2, 1)
        rows = [
            {"trade_date": today, "broker_code": "BK", "buy_volume": 0, "sell_volume": 0,
             "buy_value": 0.0, "sell_value": 500_000_000.0, "net_position": -500_000_000.0},
            {"trade_date": today, "broker_code": "YP", "buy_volume": 0, "sell_volume": 0,
             "buy_value": 200_000_000.0, "sell_value": 0.0, "net_position": 200_000_000.0},
            {"trade_date": today, "broker_code": "LN",  # domestic, not in FOREIGN_CODES
             "buy_volume": 0, "sell_volume": 0,
             "buy_value": 100_000_000.0, "sell_value": 0.0, "net_position": 100_000_000.0},
        ]
        df = pd.DataFrame(rows)
        flow = _compute_ticker_flow(df, today)

        # BK and YP are foreign; LN is domestic
        # BK net = -500M, YP net = +200M → nbsa = -300M
        assert flow["nbsa"] == pytest.approx(-300_000_000.0)

    def test_top5_concentration(self):
        today = date(2024, 2, 1)
        # 10 brokers; top 5 should dominate
        rows = []
        for i in range(10):
            net = (10 - i) * 100_000_000.0
            rows.append({
                "trade_date": today,
                "broker_code": f"B{i}",
                "buy_volume": 0, "sell_volume": 0,
                "buy_value": net, "sell_value": 0.0,
                "net_position": net,
            })
        df = pd.DataFrame(rows)
        flow = _compute_ticker_flow(df, today)

        assert 0.0 <= flow["top5_concentration"] <= 1.0

    def test_empty_df_returns_empty_dict(self):
        today = date(2024, 2, 1)
        yesterday = today - timedelta(days=1)
        df = _make_broker_df("BK", [yesterday], [100.0])
        flow = _compute_ticker_flow(df, today)
        # today has no rows → empty result
        assert flow == {}
