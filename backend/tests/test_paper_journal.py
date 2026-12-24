"""Phase 6 gate tests: Paper simulator, -1 penalty, safe Excel export, CSV import & alerts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from backend.app.brokers.base import TickEvent
from backend.app.core.config import REPO_ROOT
from backend.app.core.credentials import CredentialService, InMemoryCredentialBackend
from backend.app.core.exceptions import RiskCircuitBreakerError
from backend.app.journal.alerts import (
    AlertEventType,
    AlertService,
    TelegramAlertSink,
    sanitize_alert_text,
)
from backend.app.journal.excel_exporter import (
    MAX_CSV_IMPORT_BYTES,
    export_journal_workbook,
    import_groww_pnl_csv,
    sanitize_spreadsheet_cell,
)
from backend.app.journal.paper_simulator import (
    SIMULATED_FILLS_BADGE,
    PaperOrderStageRequest,
    PaperTradingSimulator,
)
from backend.app.models.tables import PaperTrade, RiskAuditLog, RiskState
from backend.app.risk.circuit_breaker import RiskEngineService


class _FakeSink:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send(self, *, title: str, body: str) -> None:
        self.sent.append((title, body))


async def _init_test_db(tmp_path: Path, name: str = "paper.db"):
    db_path = tmp_path / name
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
    return db_path, async_eng, session_factory


class TestPaperSimulatorAndJournal:
    """PAPER-001 to PAPER-004, RISK-004."""

    async def test_tick_lifecycle_lot1_target_stop_and_circuit_breaker_block(
        self, tmp_path: Path
    ) -> None:
        db_path, async_eng, session_factory = await _init_test_db(tmp_path)
        desktop_sink = _FakeSink()
        alerts = AlertService(
            desktop_enabled=True,
            telegram_enabled=False,
            desktop_sink=desktop_sink,
        )
        risk = RiskEngineService(session_factory=session_factory)
        sim = PaperTradingSimulator(
            session_factory=session_factory,
            risk_engine=risk,
            alert_service=alerts,
        )

        try:
            staged = await sim.stage_order(
                PaperOrderStageRequest(
                    symbol="RELIANCE",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    direction="LONG",
                    order_type="BUY_STOP",
                    trigger_price=100.0,
                    initial_sl=90.0,
                    lot1_target=115.0,
                    five_param_snapshot={"adx": 32.0, "rsi": 24.0},
                ),
                total_capital=1_000_000.0,
            )
            assert staged.status == "PENDING"
            assert staged.fill_badge == SIMULATED_FILLS_BADGE

            t0 = int(datetime(2026, 6, 15, 4, 0, tzinfo=UTC).timestamp() * 1000)
            # Tick crosses BUY_STOP 100 -> fills OPEN
            upd_open = await sim.process_tick(
                TickEvent("NSE", "CASH", "2885", "RELIANCE", t0, 100.5)
            )
            assert len(upd_open) == 1
            assert upd_open[0].status == "OPEN"

            # Tick reaches Lot 1 target 115 -> partial exit + alert
            upd_t1 = await sim.process_tick(
                TickEvent("NSE", "CASH", "2885", "RELIANCE", t0 + 60_000, 116.0)
            )
            assert len(upd_t1) == 1
            assert upd_t1[0].status == "OPEN"
            assert any("Lot 1 Target Hit" in t for t, _ in desktop_sink.sent)

            # Tick drops to SL 90 -> trade closes
            upd_close = await sim.process_tick(
                TickEvent("NSE", "CASH", "2885", "RELIANCE", t0 + 120_000, 89.5)
            )
            assert len(upd_close) == 1
            assert upd_close[0].status == "CLOSED"
            assert upd_close[0].net_pnl is not None

            # Force QUIT circuit breaker -> stage_order MUST raise RiskCircuitBreakerError
            await risk.get_or_create_state(
                strategy_key="sahil_5param", style_profile="swing_core"
            )
            for _ in range(52):
                snap = await risk.record_closed_trade(
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    net_pnl=-500.0,
                )
                if snap.circuit_state.value == "QUIT":
                    break
            assert snap.circuit_state.value == "QUIT"

            with pytest.raises(RiskCircuitBreakerError, match="QUIT"):
                await sim.stage_order(
                    PaperOrderStageRequest(
                        symbol="TCS",
                        segment="CASH",
                        strategy_key="sahil_5param",
                        style_profile="swing_core",
                        direction="LONG",
                        order_type="BUY_STOP",
                        trigger_price=3500.0,
                        initial_sl=3450.0,
                    )
                )
        finally:
            await async_eng.dispose()

        sync_eng = create_engine(f"sqlite:///{db_path}")
        with sync_eng.connect() as conn:
            row = conn.execute(
                text("SELECT status, lot1_status, lot2_status FROM paper_trades WHERE id=1")
            ).fetchone()
            assert row == ("CLOSED", "CLOSED", "CLOSED")
        sync_eng.dispose()

    async def test_behavioral_penalty_flag_minus_one_vs_gap_event(
        self, tmp_path: Path
    ) -> None:
        _, async_eng, session_factory = await _init_test_db(tmp_path, "penalty.db")
        sim = PaperTradingSimulator(session_factory=session_factory)
        try:
            # Planned R ~ 1,923 INR (1M / 520). Entry 100, SL 90 -> qty ~192.
            s1 = await sim.stage_order(
                PaperOrderStageRequest(
                    symbol="SBIN",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    direction="LONG",
                    order_type="BUY_LIMIT",
                    trigger_price=100.0,
                    initial_sl=90.0,
                ),
                total_capital=1_000_000.0,
            )
            t0 = int(datetime(2026, 6, 15, 4, 0, tzinfo=UTC).timestamp() * 1000)
            await sim.process_tick(TickEvent("NSE", "CASH", "3045", "SBIN", t0, 100.0))

            # Non-gap exit far beyond SL (80.0 -> ~2x planned R loss) -> behavior_penalty = -1
            c1 = await sim.close_trade_manually(
                trade_id=s1.trade_id,
                exit_price=80.0,
                is_gap_event=False,
            )
            assert c1.behavior_penalty == -1

            # Same loss size explicitly tagged GAP_EVENT -> excluded (behavior_penalty = 0)
            s2 = await sim.stage_order(
                PaperOrderStageRequest(
                    symbol="INFY",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    direction="LONG",
                    order_type="BUY_LIMIT",
                    trigger_price=100.0,
                    initial_sl=90.0,
                ),
                total_capital=1_000_000.0,
            )
            await sim.process_tick(TickEvent("NSE", "CASH", "1594", "INFY", t0 + 1000, 100.0))
            c2 = await sim.close_trade_manually(
                trade_id=s2.trade_id,
                exit_price=80.0,
                is_gap_event=True,
                capa_notes="GAP_EVENT overnight earnings drop",
            )
            assert c2.behavior_penalty == 0
        finally:
            await async_eng.dispose()

    async def test_lot2_sl_auto_ratchets_to_breakeven_after_lot1_target(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import pandas as pd

        from backend.app.core.config import settings
        from backend.app.storage.parquet_store import write_candles

        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        db_path, async_eng, session_factory = await _init_test_db(tmp_path, "trail.db")
        sim = PaperTradingSimulator(session_factory=session_factory)
        try:
            staged = await sim.stage_order(
                PaperOrderStageRequest(
                    symbol="LT",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    direction="LONG",
                    order_type="BUY_LIMIT",
                    trigger_price=100.0,
                    initial_sl=95.0,
                    lot1_target=108.0,
                ),
                total_capital=1_000_000.0,
            )
            t0 = datetime(2026, 6, 15, 4, 0, tzinfo=UTC)
            t0_ms = int(t0.timestamp() * 1000)
            await sim.process_tick(TickEvent("NSE", "CASH", "11483", "LT", t0_ms, 100.0))

            # Build 16 closed 1H candles after Lot 1 exit (swing_core 1H min_base_bars=15)
            exit_dt = t0 + timedelta(hours=1)
            df = pd.DataFrame(
                {
                    "bar_open_time": [exit_dt + timedelta(hours=i) for i in range(16)],
                    "bar_close_time": [exit_dt + timedelta(hours=i + 1) for i in range(16)],
                    "open": [109.0] * 16,
                    "high": [112.0] * 16,
                    "low": [105.0] * 16,
                    "close": [110.5] * 16,
                    "volume": [10_000] * 16,
                    "oi": [None] * 16,
                    "is_closed": [True] * 16,
                    "source": ["GROWW_HIST"] * 16,
                }
            )
            write_candles(df, "NSE", "CASH", "1H", "LT")

            # Tick hits Lot 1 target -> Lot 2 SL automatically ratchets to entry price
            await sim.process_tick(
                TickEvent("NSE", "CASH", "11483", "LT", int(exit_dt.timestamp() * 1000), 108.5)
            )
        finally:
            await async_eng.dispose()

        sync_eng = create_engine(f"sqlite:///{db_path}")
        with sync_eng.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT lot1_status, current_sl, entry_price "
                    "FROM paper_trades WHERE id = :tid"
                ),
                {"tid": staged.trade_id},
            ).fetchone()
            assert row is not None
            assert row[0] == "CLOSED"
            assert row[1] == row[2]
        sync_eng.dispose()


class TestExcelFormulaInjectionAndCSV:
    """PAPER-005 / SEC-006: Formula sanitization, 4-sheet integrity, and 25 MB CSV guard."""

    def test_sanitize_spreadsheet_cell_prefixes_all_dangerous_leads(self) -> None:
        for payload in (
            "=CMD|'/C calc'!A0",
            "+SUM(1,2)",
            "-2+3",
            "@SUM(A1:A2)",
            "\t=1+1",
            "\r+1+1",
            "  =HYPERLINK(\"http://evil\")",
        ):
            cleaned = sanitize_spreadsheet_cell(payload)
            assert cleaned == f"'{payload}"

        assert sanitize_spreadsheet_cell("RELIANCE") == "RELIANCE"
        assert sanitize_spreadsheet_cell(123.45) == 123.45

    def test_4_sheet_workbook_escapes_user_cells_and_keeps_audit_formulas(
        self, tmp_path: Path
    ) -> None:
        now = datetime(2026, 6, 15, 5, 0, tzinfo=UTC)
        trades = [
            PaperTrade(
                id=1,
                symbol="=CMD|'/C calc'!A0",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="swing_core",
                direction="LONG",
                order_type="BUY_STOP",
                entry_time_utc=now,
                entry_price=100.0,
                initial_sl=95.0,
                current_sl=100.0,
                planned_r_rupees=1000.0,
                total_qty=200,
                lot1_qty=100,
                lot2_qty=100,
                lot1_exit_price=105.0,
                lot2_exit_price=110.0,
                lot2_exit_time_utc=now,
                gross_pnl=1500.0,
                total_charges=120.0,
                net_pnl=1380.0,
                realized_r=1.38,
                behavior_penalty=0,
                status="CLOSED",
                capa_notes="+1+1 malicious note",
            ),
            PaperTrade(
                id=2,
                symbol="TCS",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="swing_core",
                direction="SHORT",
                order_type="SELL_STOP",
                entry_time_utc=now,
                entry_price=200.0,
                initial_sl=205.0,
                current_sl=205.0,
                planned_r_rupees=1000.0,
                total_qty=200,
                lot1_qty=100,
                lot2_qty=100,
                lot2_exit_price=205.0,
                lot2_exit_time_utc=now,
                gross_pnl=-1000.0,
                total_charges=100.0,
                net_pnl=-1100.0,
                realized_r=-1.1,
                behavior_penalty=-1,
                status="CLOSED",
                capa_notes="@EVIL_TRIGGER",
            ),
        ]
        risk_states = [
            RiskState(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                total_capital=1_000_000.0,
                risk_mode="CONSERVATIVE",
                logged_losses_count=1,
                system_accuracy_pct=21.0,
                current_loss_streak=1,
                circuit_state="INDIFFERENT",
                current_obs_pct=0.19,
                current_oas=520,
                current_r_value=1923.08,
                size_multiplier=1.0,
                updated_at_utc=now,
            )
        ]
        logs = [
            RiskAuditLog(
                id=1,
                strategy_key="sahil_5param",
                style_profile="swing_core",
                event_time_utc=now,
                prev_state="QUIT",
                new_state="INDIFFERENT",
                trigger_reason="CAPA manual unlock",
                capa_note="-2+3=evil",
                operator_confirmed=True,
            )
        ]

        xlsx_path = export_journal_workbook(
            trades=trades,
            risk_states=risk_states,
            risk_audit_logs=logs,
            output_path=tmp_path / "journal.xlsx",
        )
        assert xlsx_path.is_file()

        wb = load_workbook(xlsx_path, data_only=False)
        assert wb.sheetnames == [
            "Trade_Log",
            "12_Metric_Audit",
            "Risk_Circuit_Tracker",
            "Monthly_Heatmap",
        ]

        # Trade_Log free-text cells MUST be escaped with leading "'"
        ws_log = wb["Trade_Log"]
        assert ws_log["B2"].value == "'=CMD|'/C calc'!A0"
        assert ws_log["T2"].value == "'+1+1 malicious note"
        assert ws_log["T3"].value == "'@EVIL_TRIGGER"

        # Risk_Circuit_Tracker CAPA note MUST also be escaped
        ws_risk = wb["Risk_Circuit_Tracker"]
        assert ws_risk["G5"].value == "'-2+3=evil"

        # 12_Metric_Audit MUST keep genuine live Excel formulas (SEC-006)
        ws_audit = wb["12_Metric_Audit"]
        assert str(ws_audit["B2"].value).startswith("=COUNT(")
        assert str(ws_audit["B12"].value).startswith("=IF(")
        assert "STDEV.S(" in str(ws_audit["B12"].value)
        assert "SKEW(" in str(ws_audit["B13"].value)

        # Monthly_Heatmap contains 2026-06 aggregate
        ws_heat = wb["Monthly_Heatmap"]
        assert ws_heat["A2"].value == "2026-06"
        assert ws_heat["B2"].value == 2

    def test_groww_csv_import_validation_and_sanitization(self) -> None:
        csv_text = (
            b"Symbol,Quantity,Buy Value,Sell Value,Realised PnL,Notes\n"
            b"=EVIL_SYM,10,1000,1200,200,=CMD|calc\n"
            b"INFY,5,5000,4800,-200,normal\n"
        )
        rows = import_groww_pnl_csv(
            raw_bytes=csv_text, filename="groww_pnl.csv", content_type="text/csv"
        )
        assert len(rows) == 2
        assert rows[0].symbol == "'=EVIL_SYM"
        assert rows[0].notes == "'=CMD|calc"

        with pytest.raises(ValueError, match="25 MB"):
            import_groww_pnl_csv(
                raw_bytes=b"x" * (MAX_CSV_IMPORT_BYTES + 1),
                filename="huge.csv",
            )


class TestOptInAlertsAndPrivacy:
    """PAPER-006 / SEC-008: Disabled by default & privacy-scrubbed payloads."""

    async def test_alerts_disabled_by_default_and_privacy_scrubbed_when_opted_in(
        self,
    ) -> None:
        sink = _FakeSink()
        default_svc = AlertService(desktop_sink=sink)
        assert default_svc.desktop_enabled is False
        assert default_svc.telegram_enabled is False
        assert (
            await default_svc.notify(
                event_type=AlertEventType.CONFIRMED_CLOSE,
                title="Signal",
                message="RELIANCE confirmed",
            )
            == []
        )
        assert sink.sent == []

        # Sanitizer removes account IDs, net worth, API keys
        scrubbed = sanitize_alert_text(
            "Signal fired account_id=GRW12345 net_worth=5000000 bot_token=secret123"
        )
        assert "GRW12345" not in scrubbed
        assert "5000000" not in scrubbed
        assert "secret123" not in scrubbed

        # Telegram sink reads bot token from keyring & sends via httpx when opted in
        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.set_telegram_bot_token("12345:FAKE_BOT_TOKEN")
        captured: list[dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append({"url": str(request.url), "body": request.content.decode("utf-8")})
            return httpx.Response(200, json={"ok": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            tg_sink = TelegramAlertSink(
                chat_id="999999", credentials=creds, http_client=client
            )
            opted_svc = AlertService(telegram_enabled=True, telegram_sink=tg_sink)
            sent = await opted_svc.notify(
                event_type=AlertEventType.STALE_FEED,
                title="Feed Stale",
                message="No ticks >15s; account_id=ACC99",
            )
        assert len(sent) == 1
        assert len(captured) == 1
        assert "ACC99" not in captured[0]["body"]
