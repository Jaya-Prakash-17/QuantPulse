"""13-Tier Statistical Risk State Machine with SQLite persistence (RISK-001 to RISK-004).

State Transitions (RISK-004):
    INDIFFERENT (1.0R) -> ALERT (1.0R, Audit) -> REACT (0.5R) -> QUIT (0.0R Hard Lock)
- A single winning trade resets current_loss_streak = 0 ONLY from INDIFFERENT or ALERT.
- In REACT, 1 win preserves 0.5R until consecutive_react_wins (default 2) or CAPA review.
- Unlocking QUIT requires an explicit non-empty CAPA review note logged in risk_audit_log.

Single Responsibility: Persistent circuit-breaker state machine & audit logging.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import settings
from backend.app.models.database import write_session
from backend.app.models.tables import RiskAuditLog, RiskState
from backend.app.risk.matrix import (
    RiskCapitalMode,
    RiskSizingMode,
    RiskTierRow,
    compute_one_r,
    resolve_risk_tier,
)


class CircuitState(str, Enum):
    INDIFFERENT = "INDIFFERENT"
    ALERT = "ALERT"
    REACT = "REACT"
    QUIT = "QUIT"


_SIZE_MULTIPLIER: dict[CircuitState, float] = {
    CircuitState.INDIFFERENT: 1.0,
    CircuitState.ALERT: 1.0,
    CircuitState.REACT: 0.5,
    CircuitState.QUIT: 0.0,
}


@dataclass(frozen=True, slots=True)
class RiskSnapshot:
    """In-memory snapshot of persisted SQLite risk_state."""

    strategy_key: str
    style_profile: str
    total_capital: float
    risk_mode: str
    logged_losses_count: int
    system_accuracy_pct: float
    current_loss_streak: int
    circuit_state: CircuitState
    current_obs_pct: float
    current_oas: int
    current_r_value: float
    size_multiplier: float
    react_consecutive_wins: int = 0


def _to_snapshot(row: RiskState) -> RiskSnapshot:
    return RiskSnapshot(
        strategy_key=row.strategy_key,
        style_profile=row.style_profile,
        total_capital=row.total_capital,
        risk_mode=row.risk_mode,
        logged_losses_count=row.logged_losses_count,
        system_accuracy_pct=row.system_accuracy_pct,
        current_loss_streak=row.current_loss_streak,
        circuit_state=CircuitState(row.circuit_state),
        current_obs_pct=row.current_obs_pct,
        current_oas=row.current_oas,
        current_r_value=row.current_r_value,
        size_multiplier=row.size_multiplier,
        react_consecutive_wins=int(getattr(row, "react_consecutive_wins", 0) or 0),
    )


def _classify_streak(streak: int, tier: RiskTierRow) -> CircuitState:
    if streak >= tier.quit_at:
        return CircuitState.QUIT
    if streak >= tier.react_at:
        return CircuitState.REACT
    if streak >= tier.alert_at:
        return CircuitState.ALERT
    return CircuitState.INDIFFERENT


class RiskEngineService:
    """SQLite-backed 13-tier statistical risk state machine."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        *,
        sizing_mode: RiskSizingMode = RiskSizingMode.EXACT_OAS,
        risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
        min_losses_to_unlock: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._sizing_mode = sizing_mode
        self._capital_mode = risk_capital_mode
        self._min_losses = (
            min_losses_to_unlock
            if min_losses_to_unlock is not None
            else settings.risk.min_losses_to_unlock
        )

    async def get_or_create_state(
        self,
        *,
        strategy_key: str,
        style_profile: str,
        total_capital: float = 1_000_000.0,
    ) -> RiskSnapshot:
        """Load persisted risk_state or initialize at locked 21% default."""
        async with write_session(self._session_factory) as session:
            row = await self._fetch_row(session, strategy_key, style_profile)
            if row is None:
                tier = resolve_risk_tier(
                    empirical_accuracy_pct=21.0,
                    logged_losses_count=0,
                    min_losses_to_unlock=self._min_losses,
                )
                one_r = compute_one_r(
                    total_capital=total_capital,
                    tier=tier,
                    sizing_mode=self._sizing_mode,
                    risk_capital_mode=self._capital_mode,
                )
                row = RiskState(
                    strategy_key=strategy_key,
                    style_profile=style_profile,
                    total_capital=total_capital,
                    risk_mode=self._capital_mode.value,
                    logged_losses_count=0,
                    system_accuracy_pct=float(tier.accuracy_pct),
                    current_loss_streak=0,
                    react_consecutive_wins=0,
                    circuit_state=CircuitState.INDIFFERENT.value,
                    current_obs_pct=tier.table_obs_pct,
                    current_oas=tier.oas,
                    current_r_value=one_r,
                    size_multiplier=1.0,
                    updated_at_utc=datetime.now(UTC),
                )
                session.add(row)
                await session.flush()
            return _to_snapshot(row)

    async def record_closed_trade(
        self,
        *,
        strategy_key: str,
        style_profile: str,
        net_pnl: float,
        empirical_accuracy_pct: float = 21.0,
        total_capital: float | None = None,
    ) -> RiskSnapshot:
        """Update streak, 30-loss lock, 13-tier sizing, and circuit state on trade close."""
        async with write_session(self._session_factory) as session:
            row = await self._fetch_row(session, strategy_key, style_profile)
            if row is None:
                raise ValueError(
                    f"RiskState missing for ({strategy_key}, {style_profile}). "
                    "Initialize via get_or_create_state() first."
                )

            if total_capital is not None:
                row.total_capital = total_capital

            prev_state = CircuitState(row.circuit_state)
            if prev_state == CircuitState.QUIT:
                # P1-1: Allow closing already-open positions while QUIT is active; stay locked
                if net_pnl < 0:
                    row.logged_losses_count += 1
                    row.current_loss_streak += 1
                    row.react_consecutive_wins = 0
                tier = resolve_risk_tier(
                    empirical_accuracy_pct=empirical_accuracy_pct,
                    logged_losses_count=row.logged_losses_count,
                    min_losses_to_unlock=self._min_losses,
                )
                new_state = CircuitState.QUIT
                reason = f"Closed position during QUIT lock (net_pnl={net_pnl:.2f})"
            elif net_pnl < 0:
                row.logged_losses_count += 1
                row.current_loss_streak += 1
                row.react_consecutive_wins = 0
                tier = resolve_risk_tier(
                    empirical_accuracy_pct=empirical_accuracy_pct,
                    logged_losses_count=row.logged_losses_count,
                    min_losses_to_unlock=self._min_losses,
                )
                new_state = _classify_streak(row.current_loss_streak, tier)
                reason = f"Closed loss #{row.current_loss_streak} (net_pnl={net_pnl:.2f})"
            elif net_pnl > 0:
                tier = resolve_risk_tier(
                    empirical_accuracy_pct=empirical_accuracy_pct,
                    logged_losses_count=row.logged_losses_count,
                    min_losses_to_unlock=self._min_losses,
                )
                if prev_state in (CircuitState.INDIFFERENT, CircuitState.ALERT):
                    # RISK-004: Single winning trade resets streak only from INDIFFERENT/ALERT
                    row.current_loss_streak = 0
                    row.react_consecutive_wins = 0
                    new_state = CircuitState.INDIFFERENT
                    reason = f"Winning trade reset streak from {prev_state.value}"
                else:
                    # In REACT (0.5R): 1 win keeps 0.5R; 2 consecutive wins step back to ALERT
                    wins = int(row.react_consecutive_wins or 0) + 1
                    row.react_consecutive_wins = wins
                    if wins >= 2:
                        row.current_loss_streak = max(0, tier.alert_at)
                        new_state = CircuitState.ALERT
                        row.react_consecutive_wins = 0
                        reason = "Two consecutive REACT wins stepped back to ALERT"
                    else:
                        new_state = CircuitState.REACT
                        reason = "Single win in REACT retains 0.5R until 2nd consecutive win"
            else:
                tier = resolve_risk_tier(
                    empirical_accuracy_pct=empirical_accuracy_pct,
                    logged_losses_count=row.logged_losses_count,
                    min_losses_to_unlock=self._min_losses,
                )
                new_state = prev_state
                reason = "Breakeven trade"

            row.system_accuracy_pct = float(tier.accuracy_pct)
            row.current_obs_pct = tier.table_obs_pct
            row.current_oas = tier.oas
            row.current_r_value = compute_one_r(
                total_capital=row.total_capital,
                tier=tier,
                sizing_mode=self._sizing_mode,
                risk_capital_mode=self._capital_mode,
            )
            row.circuit_state = new_state.value
            row.size_multiplier = _SIZE_MULTIPLIER[new_state]
            row.updated_at_utc = datetime.now(UTC)

            if new_state != prev_state:
                session.add(
                    RiskAuditLog(
                        strategy_key=strategy_key,
                        style_profile=style_profile,
                        event_time_utc=datetime.now(UTC),
                        prev_state=prev_state.value,
                        new_state=new_state.value,
                        trigger_reason=reason,
                        capa_note=None,
                        operator_confirmed=False,
                    )
                )

            await session.flush()
            return _to_snapshot(row)

    async def unlock_capa(
        self,
        *,
        strategy_key: str,
        style_profile: str,
        capa_note: str,
        operator_confirmed: bool = True,
        empirical_accuracy_pct: float = 21.0,
    ) -> RiskSnapshot:
        """Unlock QUIT circuit-breaker state with mandatory logged CAPA note (RISK-004)."""
        clean_note = capa_note.strip()
        if not clean_note or not operator_confirmed:
            raise ValueError(
                "Unlocking QUIT requires a non-empty CAPA note and operator confirmation."
            )

        async with write_session(self._session_factory) as session:
            row = await self._fetch_row(session, strategy_key, style_profile)
            if row is None:
                raise ValueError(f"RiskState missing for ({strategy_key}, {style_profile}).")

            prev_state = CircuitState(row.circuit_state)
            tier = resolve_risk_tier(
                empirical_accuracy_pct=empirical_accuracy_pct,
                logged_losses_count=row.logged_losses_count,
                min_losses_to_unlock=self._min_losses,
            )
            row.current_loss_streak = 0
            row.react_consecutive_wins = 0
            row.circuit_state = CircuitState.INDIFFERENT.value
            row.size_multiplier = 1.0
            row.system_accuracy_pct = float(tier.accuracy_pct)
            row.current_obs_pct = tier.table_obs_pct
            row.current_oas = tier.oas
            row.current_r_value = compute_one_r(
                total_capital=row.total_capital,
                tier=tier,
                sizing_mode=self._sizing_mode,
                risk_capital_mode=self._capital_mode,
            )
            row.updated_at_utc = datetime.now(UTC)

            session.add(
                RiskAuditLog(
                    strategy_key=strategy_key,
                    style_profile=style_profile,
                    event_time_utc=datetime.now(UTC),
                    prev_state=prev_state.value,
                    new_state=CircuitState.INDIFFERENT.value,
                    trigger_reason="CAPA manual circuit-breaker unlock",
                    capa_note=clean_note,
                    operator_confirmed=True,
                )
            )
            await session.flush()
            return _to_snapshot(row)

    @staticmethod
    async def _fetch_row(
        session: AsyncSession, strategy_key: str, style_profile: str
    ) -> RiskState | None:
        stmt = select(RiskState).where(
            RiskState.strategy_key == strategy_key,
            RiskState.style_profile == style_profile,
        )
        res = await session.execute(stmt)
        return res.scalar_one_or_none()
