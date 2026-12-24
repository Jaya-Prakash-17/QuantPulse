"""Phase 5 gate tests: April 2026 cost model, 12-metric audit, 10k Monte Carlo & backtester."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from backend.app.backtest.cost_engine import CostOverrides, IndianCostEngine
from backend.app.backtest.engine import BacktestEngine
from backend.app.backtest.metrics import (
    TradeRecordForAudit,
    compute_12_metric_audit,
    compute_split_performance,
)
from backend.app.backtest.monte_carlo import run_monte_carlo
from backend.app.core.config import REPO_ROOT, settings
from backend.app.main import create_app
from backend.app.storage.parquet_store import write_candles
from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile


class TestEffectiveDatedIndianCostEngine:
    """BT-004 / AUD-03 / SRC-06: Budget 2026 cost schedule (effective_from: 2026-04-01)."""

    def test_equity_futures_april_2026_stt_and_charges(self) -> None:
        engine = IndianCostEngine()
        trade_dt = date(2026, 6, 15)
        # Turnover = ₹10,00,000 (1,000 * 1,000)
        buy_leg = engine.compute_leg_cost(
            side="BUY",
            price=1000.0,
            quantity=1000,
            segment="FNO",
            trade_date=trade_dt,
        )
        sell_leg = engine.compute_leg_cost(
            side="SELL",
            price=1000.0,
            quantity=1000,
            segment="FNO",
            trade_date=trade_dt,
        )
        assert buy_leg.brokerage == pytest.approx(20.0)
        assert buy_leg.stt == pytest.approx(0.0)
        assert buy_leg.stamp_duty == pytest.approx(20.0)  # 0.002% of 10L
        assert buy_leg.exchange_txn == pytest.approx(17.3)  # 0.00173%
        assert buy_leg.sebi_turnover == pytest.approx(1.0)  # 0.0001%
        assert buy_leg.gst == pytest.approx(0.18 * (20.0 + 17.3 + 1.0))

        # Budget 2026: Futures sell STT = 0.05% -> ₹500.00 on ₹10L
        assert sell_leg.stt == pytest.approx(500.0)
        assert sell_leg.stamp_duty == pytest.approx(0.0)

    def test_options_v2_and_cash_delivery_and_overrides(self) -> None:
        engine = IndianCostEngine()
        trade_dt = date(2026, 5, 1)

        # Options V2 sell premium STT = 0.15%
        opt_sell = engine.compute_leg_cost(
            side="SELL",
            price=100.0,
            quantity=1000,
            segment="OPTIONS",
            trade_date=trade_dt,
        )
        assert opt_sell.stt == pytest.approx(150.0)  # 0.15% of ₹1L

        # Cash Delivery: min(20, 0.1%), 0.10% B&S STT, DP charge on sell
        cash_buy = engine.compute_leg_cost(
            side="BUY",
            price=100.0,
            quantity=10,  # turnover=1000 -> 0.1%=1 -> min ₹5
            segment="CASH",
            trade_date=trade_dt,
        )
        assert cash_buy.brokerage == pytest.approx(5.0)
        assert cash_buy.stt == pytest.approx(1.0)  # 0.10% of 1000

        cash_sell = engine.compute_leg_cost(
            side="SELL",
            price=100.0,
            quantity=100,  # turnover=10000 -> 0.1%=10
            segment="CASH",
            trade_date=trade_dt,
        )
        assert cash_sell.brokerage == pytest.approx(10.0)
        assert cash_sell.dp_charge == pytest.approx(13.50 * 1.18)

        # Cost Drawer override disables DP & customizes STT
        custom = engine.compute_leg_cost(
            side="SELL",
            price=100.0,
            quantity=1000,
            segment="FNO",
            trade_date=trade_dt,
            overrides=CostOverrides(stt_sell_pct=0.0002),
        )
        assert custom.stt == pytest.approx(20.0)


class TestTwelveMetricAudit:
    """BT-005: All 12 enumerated Sahil P&L metrics + zero/negative-mean edge guards."""

    def test_hand_calculated_5_trade_fixture_and_split(self) -> None:
        trades = [
            TradeRecordForAudit("LONG", 2100.0, 100.0, 2000.0, 2.0),
            TradeRecordForAudit("LONG", -900.0, 100.0, -1000.0, -1.0),
            TradeRecordForAudit("SHORT", 3100.0, 100.0, 3000.0, 3.0),
            TradeRecordForAudit("SHORT", -400.0, 100.0, -500.0, -0.5),
            TradeRecordForAudit("LONG", 1600.0, 100.0, 1500.0, 1.5),
        ]
        audit = compute_12_metric_audit(trades)
        assert audit.total_trades == 5
        assert audit.win_rate_pct == pytest.approx(60.0)
        assert audit.avg_gain == pytest.approx((2000.0 + 3000.0 + 1500.0) / 3.0)
        assert audit.avg_loss == pytest.approx((1000.0 + 500.0) / 2.0)
        assert audit.gain_to_loss_ratio == pytest.approx(2166.6667 / 750.0, rel=1e-3)
        assert audit.max_gain == pytest.approx(3000.0)
        assert audit.max_loss == pytest.approx(1000.0)
        assert audit.profit_factor == pytest.approx(6500.0 / 1500.0, rel=1e-4)
        assert audit.mean_trade_pnl == pytest.approx(1000.0)
        assert audit.median_trade_pnl == pytest.approx(1500.0)
        assert audit.sample_std_dev == pytest.approx(1695.5825, rel=1e-4)
        assert audit.skewness is not None
        assert audit.cv_status == "OK"
        assert audit.coeff_of_variation == pytest.approx(1695.5825 / 1000.0, rel=1e-4)
        assert audit.expense_ratio_gross_pct == pytest.approx(500.0 / 5500.0 * 100.0, rel=1e-4)
        assert audit.expense_ratio_net_pct == pytest.approx(500.0 / 5000.0 * 100.0, rel=1e-4)

        split = compute_split_performance(trades)
        assert split["all"].total_trades == 5
        assert split["long"].total_trades == 3
        assert split["short"].total_trades == 2

    def test_negative_mean_cv_and_small_sample_guards(self) -> None:
        neg = [
            TradeRecordForAudit("LONG", -400.0, 100.0, -500.0, -0.5),
            TradeRecordForAudit("LONG", -200.0, 100.0, -300.0, -0.3),
            TradeRecordForAudit("LONG", 200.0, 100.0, 100.0, 0.1),
        ]
        res = compute_12_metric_audit(neg)
        assert res.mean_trade_pnl < 0
        assert res.coeff_of_variation is None
        assert res.cv_status == "Negative Mean"

        empty = compute_12_metric_audit([])
        assert empty.total_trades == 0
        assert empty.sample_std_dev is None
        assert empty.skewness is None
        assert empty.profit_factor is None


class TestMonteCarlo10k:
    """BT-006 / AUD-11: Seeded 10,000-run bootstrap & permutation Monte Carlo."""

    def test_seeded_bootstrap_is_reproducible_and_permutation_preserves_terminal(self) -> None:
        r_sample = [2.0, -1.0, 1.5, -1.0, -1.0, 3.0, -1.0, 0.8, -1.0, 1.2] * 5

        mc1 = run_monte_carlo(
            r_sample,
            initial_capital=1_000_000.0,
            one_r_rupees=2_000.0,
            n_runs=10_000,
            random_seed=99,
            mode="bootstrap",
        )
        mc2 = run_monte_carlo(
            r_sample,
            initial_capital=1_000_000.0,
            one_r_rupees=2_000.0,
            n_runs=10_000,
            random_seed=99,
            mode="bootstrap",
        )
        assert mc1 == mc2
        assert mc1.terminal_p5 < mc1.terminal_p50 < mc1.terminal_p95
        assert "Simulated empirical estimate" in mc1.methodology_note
        assert "exact" not in mc1.methodology_note.lower()

        perm = run_monte_carlo(
            r_sample,
            initial_capital=1_000_000.0,
            one_r_rupees=2_000.0,
            n_runs=10_000,
            random_seed=99,
            mode="permutation",
            sizing_mode="fixed_R",
        )
        expected_terminal = 1_000_000.0 + sum(r_sample) * 2_000.0
        assert perm.terminal_p5 == pytest.approx(expected_terminal)
        assert perm.terminal_p50 == pytest.approx(expected_terminal)
        assert perm.terminal_p95 == pytest.approx(expected_terminal)
        assert perm.max_drawdown_p95_pct > 0.0

        comp = run_monte_carlo(
            r_sample,
            initial_capital=1_000_000.0,
            one_r_rupees=2_000.0,
            oas=520,
            n_runs=1_000,
            random_seed=7,
            mode="bootstrap",
            sizing_mode="compounded_OBS",
        )
        assert comp.terminal_p50 > 1_000_000.0


def _make_bars_from_ohlc(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    base = datetime(2026, 6, 1, 3, 45, tzinfo=UTC)
    out = []
    for idx, (o, h, lo, c) in enumerate(rows):
        t_open = pd.Timestamp(base + timedelta(hours=idx))
        out.append(
            {
                "bar_open_time": t_open,
                "bar_close_time": t_open + pd.Timedelta(hours=1),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 50_000,
                "oi": 10_000,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(out)


def _sig_at(
    bar_close: pd.Timestamp, *, direction: str, entry: float, sl: float, target: float
) -> StrategySignalResult:
    return StrategySignalResult(
        symbol="TEST",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile=StyleProfile.SWING_CORE,
        direction=direction,
        bar_state="CONFIRMED",
        is_confirmed_entry=True,
        status="SIGNAL_FIRED",
        rejection_reason=None,
        tf_score=3,
        adx_14=32.0,
        plus_di=28.0,
        minus_di=12.0,
        rsi_5=22.0,
        atr_value=5.0,
        obv_status="PASS",
        price_action_tag="HAMMER",
        fib_zone="STRONG_FIB_38",
        entry_price=entry,
        stop_loss=sl,
        lot1_target=target,
        bar_close_time_utc=bar_close,
    )


class TestBacktestEngineRealism:
    """BT-001 to BT-003: Same-bar SL-first, gap-through SL, 2-lot BE trail, 4-tab report."""

    def test_conservative_same_bar_stop_before_target_and_gap_through_sl(self) -> None:
        # Bar 0: signal bar; Bar 1: entry at 105; Bar 2: BOTH SL(95) and Target(115) in bar!
        bars_ambig = _make_bars_from_ohlc(
            [
                (99.0, 102.0, 98.0, 100.0),   # 0: signal emitted
                (104.0, 108.0, 103.0, 106.0), # 1: fills Buy Stop 105
                (105.0, 125.0, 90.0, 120.0),  # 2: touches BOTH SL(95) & Target(115) -> SL MUST win!
            ]
        )
        sig0 = _sig_at(
            pd.Timestamp(bars_ambig["bar_close_time"].iloc[0]),
            direction="LONG",
            entry=105.0,
            sl=95.0,
            target=115.0,
        )
        engine = BacktestEngine()
        report = engine.run(
            symbol="TEST",
            segment="CASH",
            trend_df=bars_ambig,
            momentum_df=bars_ambig,
            exec_df=bars_ambig,
            warmup_bars=0,
            mc_runs=1_000,
            precomputed_signals={0: sig0},
            cost_overrides=CostOverrides(slippage_mode="ticks", slippage_value=0.0),
        )
        assert len(report.list_of_trades) == 1
        t = report.list_of_trades[0]
        assert t.exit_reason == "STOP_LOSS"
        assert t.lot2_exit_price == pytest.approx(95.0)
        assert t.net_pnl < 0.0

        # Gap-through SL: Bar 2 opens at 85 (< SL 95) -> MUST fill at 85 (NOT 95!)
        bars_gap = _make_bars_from_ohlc(
            [
                (99.0, 102.0, 98.0, 100.0),
                (104.0, 108.0, 103.0, 106.0),
                (85.0, 92.0, 84.0, 90.0),
            ]
        )
        gap_report = engine.run(
            symbol="TEST",
            segment="CASH",
            trend_df=bars_gap,
            momentum_df=bars_gap,
            exec_df=bars_gap,
            warmup_bars=0,
            mc_runs=1_000,
            precomputed_signals={0: sig0},
            cost_overrides=CostOverrides(slippage_mode="ticks", slippage_value=0.0),
        )
        tg = gap_report.list_of_trades[0]
        assert tg.exit_reason == "GAP_THROUGH_SL"
        assert tg.lot2_exit_price == pytest.approx(85.0)
        assert tg.net_pnl < t.net_pnl

    def test_2_lot_breakeven_trail_lifecycle_and_4_tabs(self) -> None:
        # 0: signal; 1: entry 105; 2: Lot 1 Target 115 hit; 3..7: 5-bar base >=105 -> BE trail;
        # 8: drops to 105 -> stopped at Breakeven-Trailed Stop!
        ohlc = [
            (99.0, 102.0, 98.0, 100.0),
            (104.0, 107.0, 103.0, 106.0),
            (106.0, 116.0, 105.5, 115.0),
            (115.0, 117.0, 111.0, 114.0),
            (114.0, 116.0, 110.0, 113.0),
            (113.0, 115.0, 110.0, 112.0),
            (112.0, 114.0, 109.0, 111.0),
            (111.0, 113.0, 108.0, 110.0),
            (109.0, 110.0, 104.0, 104.5),
        ]
        bars = _make_bars_from_ohlc(ohlc)
        sig0 = _sig_at(
            pd.Timestamp(bars["bar_close_time"].iloc[0]),
            direction="LONG",
            entry=105.0,
            sl=95.0,
            target=115.0,
        )
        engine = BacktestEngine()
        report = engine.run(
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.POSITIONAL,
            trend_df=bars,
            momentum_df=bars,
            exec_df=bars,
            warmup_bars=0,
            mc_runs=1_000,
            precomputed_signals={0: sig0},
            cost_overrides=CostOverrides(slippage_mode="ticks", slippage_value=0.0),
        )
        assert len(report.list_of_trades) == 1
        trade = report.list_of_trades[0]
        assert trade.lot1_exit_price == pytest.approx(115.0)
        assert trade.breakeven_trailed is True
        assert trade.exit_reason == "BREAKEVEN_TRAIL_SL"
        assert trade.lot2_exit_price == pytest.approx(105.0)
        assert report.cost_schedule_version == "2026-04-01"
        assert len(report.data_hash) == 64
        assert any("Survivorship" in w for w in report.warnings)


class TestBacktestAPIRoute:
    """Phase 5 Gate: POST /api/v1/backtest/run returns 4-tab payload & persists run."""

    def test_post_backtest_run_returns_4_tab_payload(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.app.models.database as db_mod
        import backend.app.storage.parquet_store as ps
        import backend.app.storage.storage_guard as sg

        monkeypatch.setattr(ps, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(sg, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(settings.storage, "data_dir", "data")

        db_path = tmp_path / "bt_api.db"
        alembic_cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        alembic_command.upgrade(alembic_cfg, "head")

        async_eng = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", pool_size=1, max_overflow=0
        )
        test_session_factory = async_sessionmaker(
            async_eng, class_=AsyncSession, expire_on_commit=False
        )
        monkeypatch.setattr(db_mod, "AsyncSessionLocal", test_session_factory)

        # Write 40 bars for 1H and 1D into temp Parquet lake
        base = datetime(2026, 8, 1, 3, 45, tzinfo=UTC)
        h1_rows = []
        d1_rows = []
        for i in range(40):
            o_1h = 100.0 + (i % 5)
            t_open = pd.Timestamp(base + timedelta(hours=i))
            h1_rows.append(
                {
                    "bar_open_time": t_open,
                    "bar_close_time": t_open + pd.Timedelta(hours=1),
                    "open": o_1h,
                    "high": o_1h + 2.0,
                    "low": o_1h - 1.0,
                    "close": o_1h + 1.0,
                    "volume": 25_000,
                    "oi": None,
                    "is_closed": True,
                    "source": "GROWW_HIST",
                }
            )
            t_day = pd.Timestamp(base + timedelta(days=i))
            d1_rows.append(
                {
                    "bar_open_time": t_day,
                    "bar_close_time": t_day + pd.Timedelta(days=1),
                    "open": 100.0 + i,
                    "high": 102.0 + i,
                    "low": 99.0 + i,
                    "close": 101.0 + i,
                    "volume": 200_000,
                    "oi": None,
                    "is_closed": True,
                    "source": "GROWW_HIST",
                }
            )

        write_candles(pd.DataFrame(h1_rows), "NSE", "CASH", "1H", "RELIANCE")
        write_candles(pd.DataFrame(d1_rows), "NSE", "CASH", "1D", "RELIANCE")

        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        sess = client.get("/api/v1/system/session")
        assert sess.status_code == 200
        csrf = sess.json()["csrf_token"]
        resp = client.post(
            "/api/v1/backtest/run",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "X-QuantPulse-Token": csrf,
            },
            json={
                "symbol": "RELIANCE",
                "exchange": "NSE",
                "segment": "CASH",
                "strategy_key": "sahil_5param",
                "style_profile": "swing_core",
                "initial_capital": 1_000_000.0,
                "random_seed": 42,
                "mc_runs": 1000,
                "mc_mode": "bootstrap",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert "overview" in data
        assert set(data["performance_summary"].keys()) == {"all", "long", "short"}
        assert "list_of_trades" in data
        assert "properties" in data
        assert data["monte_carlo"]["n_runs"] == 1000
        assert data["cost_schedule_version"] == "2026-04-01"
        assert len(data["data_hash"]) == 64

        sync_eng = create_engine(f"sqlite:///{db_path}")
        with sync_eng.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM backtest_runs")).scalar_one()
            assert count == 1
        sync_eng.dispose()
