"""Regression tests for P1/P2 fixes from real-data E2E audit (5888928)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import patch

import yaml

from backend.app.backtest import options_backtest
from backend.app.backtest.exporter import _batch_row_values
from backend.app.backtest.options_backtest import OptionsBacktestConfig, _select_expiry_iso


def test_options_slippage_default_matches_cost_schedule() -> None:
    yaml_path = Path(__file__).resolve().parents[2] / "config" / "cost_schedules.yaml"
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    latest = sorted(data["schedules"], key=lambda s: str(s["effective_from"]))[-1]
    opt_slip = float(latest["segments"]["equity_options"]["slippage"]["default_value"])
    assert opt_slip == OptionsBacktestConfig().option_slippage_pct / 100.0


def test_batch_exporter_formats_zero_loss_profit_factor_clearly() -> None:
    row_win = _batch_row_values(
        {"symbol": "RELIANCE", "total_trades": 2, "win_rate_pct": 100.0, "profit_factor": None}
    )
    assert row_win[4] == "inf (No Losses)"

    row_empty = _batch_row_values(
        {"symbol": "TCS", "total_trades": 0, "win_rate_pct": 0.0, "profit_factor": None}
    )
    assert row_empty[4] is None

    row_fin = _batch_row_values(
        {"symbol": "INFY", "total_trades": 5, "win_rate_pct": 60.0, "profit_factor": 1.85}
    )
    assert row_fin[4] == 1.85


def test_select_expiry_iso_logs_malformed_date_and_returns_valid() -> None:
    with patch.object(options_backtest.logger, "debug") as mock_dbg:
        picked = _select_expiry_iso(["NOT-A-DATE", "2027-01-28"], date(2027, 1, 1), 10)
    assert picked is not None
    assert picked[0] == "2027-01-28"
    mock_dbg.assert_called_once()
    assert "Skipping malformed option expiry date" in str(mock_dbg.call_args[0][0])
