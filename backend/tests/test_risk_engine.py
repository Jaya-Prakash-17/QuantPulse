"""Phase 4 gate tests: 13-tier matrix, sizer, Breakeven-Trailed Stop, and SQLite state machine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from backend.app.core.config import REPO_ROOT
from backend.app.risk.circuit_breaker import CircuitState, RiskEngineService
from backend.app.risk.matrix import (
    RISK_MATRIX_13_TIERS,
    RiskCapitalMode,
    RiskSizingMode,
    compute_one_r,
    resolve_risk_tier,
)
from backend.app.risk.sizer import calculate_position_size, evaluate_breakeven_trailed_stop

# Expected verbatim table from docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md §4.4
_EXPECTED_13_ROWS = [
    (81, 4, 5, 7, 8, 1.25, 80, 125_000),
    (76, 4, 6, 8, 10, 1.00, 100, 100_000),
    (71, 4, 7, 9, 11, 0.91, 110, 90_909),
    (66, 5, 8, 10, 14, 0.71, 140, 71_429),
    (61, 6, 8, 11, 15, 0.67, 150, 66_667),
    (56, 6, 9, 12, 17, 0.59, 170, 58_824),
    (51, 7, 10, 13, 20, 0.50, 200, 50_000),
    (46, 8, 11, 15, 23, 0.43, 230, 43_478),
    (41, 9, 13, 17, 25, 0.40, 250, 40_000),
    (36, 10, 15, 20, 35, 0.29, 350, 28_571),
    (31, 12, 17, 23, 39, 0.26, 390, 25_641),
    (26, 14, 20, 27, 42, 0.24, 420, 23_810),
    (21, 16, 24, 33, 52, 0.19, 520, 19_231),
]


class TestRiskMatrix13Tiers:
    """RISK-001 / RISK-002 / DEC-02 / DEC-03."""

    @pytest.mark.parametrize(
        ("acc", "indiff", "alert", "react", "quit_at", "obs", "oas", "r_1cr"),
        _EXPECTED_13_ROWS,
    )
    def test_all_13_tiers_match_spec_verbatim(
        self,
        acc: int,
        indiff: int,
        alert: int,
        react: int,
        quit_at: int,
        obs: float,
        oas: int,
        r_1cr: int,
    ) -> None:
        assert len(RISK_MATRIX_13_TIERS) == 13
        tier = resolve_risk_tier(empirical_accuracy_pct=float(acc), logged_losses_count=30)
        assert tier.accuracy_pct == acc
        assert tier.indifferent_max == indiff
        assert tier.alert_at == alert
        assert tier.react_at == react
        assert tier.quit_at == quit_at
        assert tier.table_obs_pct == pytest.approx(obs)
        assert tier.oas == 10 * quit_at == oas

        one_r = compute_one_r(total_capital=10_000_000.0, tier=tier)
        assert round(one_r) == r_1cr

    def test_30_loss_sample_lock_rule(self) -> None:
        # Even with 81% empirical accuracy, <30 losses locks at 21% (OAS=520)
        locked = resolve_risk_tier(empirical_accuracy_pct=81.0, logged_losses_count=29)
        assert locked.accuracy_pct == 21
        assert locked.oas == 520

        unlocked = resolve_risk_tier(empirical_accuracy_pct=81.0, logged_losses_count=30)
        assert unlocked.accuracy_pct == 81
        assert unlocked.oas == 80

    def test_sizing_modes_and_dedicated_risk_capital(self) -> None:
        tier = resolve_risk_tier(empirical_accuracy_pct=21.0, logged_losses_count=0)
        exact_r = compute_one_r(
            total_capital=1_000_000.0, tier=tier, sizing_mode=RiskSizingMode.EXACT_OAS
        )
        rounded_r = compute_one_r(
            total_capital=1_000_000.0, tier=tier, sizing_mode=RiskSizingMode.ROUNDED_OBS
        )
        dedicated_r = compute_one_r(
            total_capital=100_000.0,
            tier=tier,
            risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
        )
        assert exact_r == pytest.approx(1_000_000.0 / 520.0)
        assert rounded_r == pytest.approx(1_900.0)
        assert dedicated_r == pytest.approx(100_000.0 / 52.0)


class TestPositionSizerAndBreakevenTrail:
    """RISK-003, RISK-005, RISK-006, DEC-04."""

    def test_cash_2_lot_split_and_caps(self) -> None:
        res = calculate_position_size(
            segment="CASH",
            total_capital=1_000_000.0,
            one_r_rupees=2000.0,
            size_multiplier=1.0,
            entry_price=500.0,
            stop_loss=480.0,
            max_notional_pct=20.0,
        )
        assert res.approved is True
        assert res.total_qty == 100
        assert res.lot1_qty == 50
        assert res.lot2_qty == 50
        assert res.split_mode == "TWO_LOT_SPLIT"

        # Single-share fallback
        one_share = calculate_position_size(
            segment="CASH",
            total_capital=1_000_000.0,
            one_r_rupees=100.0,
            size_multiplier=1.0,
            entry_price=150.0,
            stop_loss=70.0,
        )
        assert one_share.approved is True
        assert one_share.total_qty == 1
        assert one_share.lot1_qty == 0
        assert one_share.lot2_qty == 1
        assert one_share.split_mode == "SINGLE_LOT_FALLBACK"

        # Portfolio concurrent cap rejects
        capped = calculate_position_size(
            segment="CASH",
            total_capital=1_000_000.0,
            one_r_rupees=2000.0,
            size_multiplier=1.0,
            entry_price=500.0,
            stop_loss=480.0,
            open_positions_count=5,
            max_concurrent_positions=5,
        )
        assert capped.approved is False
        assert capped.rejection_reason == "MAX_CONCURRENT_POSITIONS_REACHED"

    def test_futures_2_lot_cap_single_lot_fallback_and_zero_lot_reject(self) -> None:
        # 2-lot cap enforced even when 1R would fund more
        two_lots = calculate_position_size(
            segment="FNO",
            total_capital=5_000_000.0,
            one_r_rupees=25_000.0,
            size_multiplier=1.0,
            entry_price=24_000.0,
            stop_loss=23_950.0,  # 50 pts * 75 = 3,750/lot
            lot_size=75,
            max_futures_lots=2,
        )
        assert two_lots.approved is True
        assert two_lots.lots_count == 2
        assert two_lots.lot1_qty == 75
        assert two_lots.lot2_qty == 75
        assert two_lots.split_mode == "TWO_LOT_SPLIT"

        # 1-lot fallback (DEC-04)
        one_lot = calculate_position_size(
            segment="FNO",
            total_capital=1_000_000.0,
            one_r_rupees=5_000.0,
            size_multiplier=1.0,
            entry_price=24_000.0,
            stop_loss=23_950.0,
            lot_size=75,
        )
        assert one_lot.approved is True
        assert one_lot.lots_count == 1
        assert one_lot.lot1_qty == 0
        assert one_lot.lot2_qty == 75
        assert one_lot.split_mode == "SINGLE_LOT_FALLBACK"
        assert one_lot.warning is not None

        # 0 lots -> rejected as oversized
        rejected = calculate_position_size(
            segment="FNO",
            total_capital=500_000.0,
            one_r_rupees=1_500.0,
            size_multiplier=1.0,
            entry_price=24_000.0,
            stop_loss=23_950.0,
            lot_size=75,
        )
        assert rejected.approved is False
        assert rejected.rejection_reason == "OVERSIZED_FOR_ACCOUNT_CAPITAL"

    def test_breakeven_trailed_stop_long_and_short_labels(self) -> None:
        base = datetime(2026, 11, 1, 3, 45, tzinfo=UTC)
        long_bars = pd.DataFrame(
            [
                {
                    "bar_open_time": pd.Timestamp(base + timedelta(hours=i)),
                    "high": 106.0,
                    "low": 101.0,
                    "close": 104.0,
                }
                for i in range(6)
            ]
        )
        # Before Lot 1 exit -> no ratchet
        before = evaluate_breakeven_trailed_stop(
            direction="LONG",
            entry_price=100.0,
            current_sl=95.0,
            lot1_exited=False,
            recent_closed_bars=long_bars,
        )
        assert before.should_ratchet is False
        assert before.new_sl == pytest.approx(95.0)

        # After Lot 1 exit + >= 5 base bars -> ratchets to entry & never says "zero risk"
        after = evaluate_breakeven_trailed_stop(
            direction="LONG",
            entry_price=100.0,
            current_sl=95.0,
            lot1_exited=True,
            recent_closed_bars=long_bars,
        )
        assert after.should_ratchet is True
        assert after.new_sl == pytest.approx(100.0)
        assert after.stop_label == "Breakeven-Trailed Stop"
        assert "zero risk" not in after.stop_label.lower()
        assert "risk-free" not in after.stop_label.lower()
        assert "Residual" in after.residual_risk_disclosure

        # Symmetric SHORT ratchet
        short_bars = pd.DataFrame(
            [
                {
                    "bar_open_time": pd.Timestamp(base + timedelta(hours=i)),
                    "high": 99.0,
                    "low": 94.0,
                    "close": 96.0,
                }
                for i in range(6)
            ]
        )
        short_after = evaluate_breakeven_trailed_stop(
            direction="SHORT",
            entry_price=100.0,
            current_sl=105.0,
            lot1_exited=True,
            recent_closed_bars=short_bars,
        )
        assert short_after.should_ratchet is True
        assert short_after.new_sl == pytest.approx(100.0)
        assert short_after.stop_label == "Breakeven-Trailed Stop"


class TestRiskCircuitBreakerPersistence:
    """RISK-004: SQLite state transitions, restart survival, and CAPA unlock audit."""

    async def test_all_transitions_restart_persistence_and_capa_unlock(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "risk_test.db"
        alembic_cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        alembic_command.upgrade(alembic_cfg, "head")

        async_eng = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", pool_size=1, max_overflow=0
        )
        session_factory = async_sessionmaker(
            async_eng, class_=AsyncSession, expire_on_commit=False
        )

        try:
            svc = RiskEngineService(session_factory=session_factory)
            snap = await svc.get_or_create_state(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                total_capital=1_000_000.0,
            )
            assert snap.circuit_state == CircuitState.INDIFFERENT
            assert snap.system_accuracy_pct == 21.0
            assert snap.current_oas == 520

            # 23 losses at 21% -> still INDIFFERENT (Alert at 24)
            for _ in range(23):
                snap = await svc.record_closed_trade(
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    net_pnl=-500.0,
                )
            assert snap.circuit_state == CircuitState.INDIFFERENT
            assert snap.current_loss_streak == 23

            # Loss #24 -> ALERT
            snap = await svc.record_closed_trade(
                strategy_key="sahil_5param", style_profile="swing_core", net_pnl=-500.0
            )
            assert snap.circuit_state == CircuitState.ALERT
            assert snap.size_multiplier == pytest.approx(1.0)

            # Single win from ALERT resets streak to 0 -> INDIFFERENT (RISK-004)
            snap = await svc.record_closed_trade(
                strategy_key="sahil_5param", style_profile="swing_core", net_pnl=1000.0
            )
            assert snap.circuit_state == CircuitState.INDIFFERENT
            assert snap.current_loss_streak == 0
            assert snap.logged_losses_count == 24  # Total closed losses preserved

            # Now reach 30+ total losses & unlock 81% tier (Indiff=4, Alert=5, React=7, Quit=8)
            for _ in range(6):
                snap = await svc.record_closed_trade(
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    net_pnl=-500.0,
                    empirical_accuracy_pct=81.0,
                )
            assert snap.logged_losses_count == 30
            assert snap.system_accuracy_pct == 81.0
            assert snap.circuit_state == CircuitState.ALERT  # streak=6 >= Alert(5)

            # Loss #7 -> REACT (0.5R)
            snap = await svc.record_closed_trade(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                net_pnl=-500.0,
                empirical_accuracy_pct=81.0,
            )
            assert snap.circuit_state == CircuitState.REACT
            assert snap.size_multiplier == pytest.approx(0.5)

            # Single win in REACT retains 0.5R (RISK-004)
            snap = await svc.record_closed_trade(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                net_pnl=750.0,
                empirical_accuracy_pct=81.0,
            )
            assert snap.circuit_state == CircuitState.REACT
            assert snap.size_multiplier == pytest.approx(0.5)

            # Loss #8 -> QUIT (0.0R Hard Lock)
            snap = await svc.record_closed_trade(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                net_pnl=-500.0,
                empirical_accuracy_pct=81.0,
            )
            assert snap.circuit_state == CircuitState.QUIT
            assert snap.size_multiplier == pytest.approx(0.0)

            # Simulate restart: instantiate fresh service pointing at same SQLite DB
            restarted_svc = RiskEngineService(session_factory=session_factory)
            reloaded = await restarted_svc.get_or_create_state(
                strategy_key="sahil_5param", style_profile="swing_core"
            )
            assert reloaded.circuit_state == CircuitState.QUIT
            assert reloaded.size_multiplier == pytest.approx(0.0)
            assert reloaded.current_loss_streak == 8

            # Sizer refuses trade during QUIT lock
            blocked = calculate_position_size(
                segment="CASH",
                total_capital=reloaded.total_capital,
                one_r_rupees=reloaded.current_r_value,
                size_multiplier=reloaded.size_multiplier,
                entry_price=500.0,
                stop_loss=480.0,
                circuit_state=reloaded.circuit_state.value,
            )
            assert blocked.approved is False
            assert blocked.rejection_reason == "CIRCUIT_BREAKER_QUIT_LOCK"

            # P1-1: Already-open positions may close while QUIT is active, staying QUIT (0.0R)
            closed_during_quit = await restarted_svc.record_closed_trade(
                strategy_key="sahil_5param", style_profile="swing_core", net_pnl=100.0
            )
            assert closed_during_quit.circuit_state == CircuitState.QUIT
            assert closed_during_quit.size_multiplier == pytest.approx(0.0)

            # CAPA unlock rejects blank note
            with pytest.raises(ValueError, match="CAPA"):
                await restarted_svc.unlock_capa(
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    capa_note="   ",
                )

            # Valid CAPA note unlocks back to INDIFFERENT & writes audit row
            unlocked = await restarted_svc.unlock_capa(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                capa_note="Reviewed 8-loss streak: avoided choppy morning sessions.",
                empirical_accuracy_pct=81.0,
            )
            assert unlocked.circuit_state == CircuitState.INDIFFERENT
            assert unlocked.current_loss_streak == 0
            assert unlocked.size_multiplier == pytest.approx(1.0)
        finally:
            await async_eng.dispose()

        sync_eng = create_engine(f"sqlite:///{db_path}")
        with sync_eng.connect() as conn:
            logs = conn.execute(
                text("SELECT prev_state, new_state, capa_note FROM risk_audit_log ORDER BY id")
            ).fetchall()
            assert len(logs) >= 5
            assert logs[-1][0] == "QUIT"
            assert logs[-1][1] == "INDIFFERENT"
            assert "Reviewed 8-loss streak" in str(logs[-1][2])
        sync_eng.dispose()
