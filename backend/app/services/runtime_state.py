"""Runtime application state container holding active broker, feed worker & pollers.

Single Responsibility: Manage live adapter switching (MOCK <-> GROWW), watchlist
WS feed orchestration, tick-batch dispatch, and paper-simulator/reconciler hooks
without circular imports across routers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import func, select

from backend.app.brokers.base import BaseBrokerAdapter, InstrumentRecord, TickEvent
from backend.app.brokers.groww_adapter import GrowwBrokerAdapter
from backend.app.brokers.mock_adapter import MockBrokerAdapter
from backend.app.core.config import settings
from backend.app.core.credentials import CredentialService
from backend.app.core.logging_setup import redact_secrets
from backend.app.core.security import generate_session_token
from backend.app.journal.paper_simulator import PaperTradingSimulator
from backend.app.models.database import AsyncSessionLocal
from backend.app.models.tables import Instrument, PaperTrade, Watchlist
from backend.app.services.candle_aggregator import CandleAggregator, ClosedBarBoundary
from backend.app.services.feed_worker import FeedWorker
from backend.app.services.reconciler import (
    ActiveChartQuotePoller,
    ClosedBarReconciler,
    InstrumentSyncService,
)

logger = logging.getLogger(__name__)


@dataclass
class AppRuntimeState:
    """Shared service container attached to ``app.state.runtime``."""

    session_token: str = field(default_factory=generate_session_token)
    adapter: BaseBrokerAdapter = field(default_factory=MockBrokerAdapter)
    aggregator: CandleAggregator = field(
        default_factory=lambda: CandleAggregator(intervals=("1m", "5m", "15m", "1H"))
    )
    credentials: CredentialService = field(default_factory=CredentialService)
    feed_worker: FeedWorker | None = None
    quote_poller: ActiveChartQuotePoller | None = None
    paper_simulator: PaperTradingSimulator = field(
        default_factory=PaperTradingSimulator, repr=False
    )
    broker_mode: str = "MOCK"  # MOCK | GROWW
    broker_connected: bool = False
    broker_auth_status: str = "MOCK_MODE"
    broker_auth_error: str | None = None
    instruments_count: int = 0
    pump_running: bool = False
    last_paper_reconcile: dict[str, Any] | None = None
    credentials_status: dict[str, bool] = field(
        default_factory=lambda: {
            "has_groww_api_key": False,
            "has_groww_api_secret": False,
            "has_groww_totp_secret": False,
            "has_valid_daily_token": False,
            "has_telegram_bot_token": False,
        }
    )
    ws_subscribers: set[
        asyncio.Queue[tuple[list[TickEvent], list[ClosedBarBoundary]]]
    ] = field(default_factory=set, repr=False)
    _subscribed_keys: tuple[str, ...] = field(default=(), repr=False)
    _symbol_to_groww: dict[tuple[str, str, str], str] = field(
        default_factory=dict, repr=False
    )
    _process_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    _reconcile_sem: asyncio.Semaphore = field(
        default_factory=lambda: asyncio.Semaphore(2), repr=False
    )
    _background_tasks: set[asyncio.Task[None]] = field(
        default_factory=set, repr=False
    )

    def __post_init__(self) -> None:
        if self.feed_worker is None:
            self.feed_worker = FeedWorker(self.adapter)
        if self.quote_poller is None:
            self.quote_poller = ActiveChartQuotePoller(self.adapter, self.aggregator)

    def _rebuild_feed_and_poller(self) -> None:
        """Bind FeedWorker and ActiveChartQuotePoller cleanly to the active adapter."""
        if self.feed_worker is not None and self.feed_worker.is_running:
            self.feed_worker.stop()
        self.feed_worker = FeedWorker(self.adapter)
        self._subscribed_keys = ()

        prev_poller = self.quote_poller
        if prev_poller is not None:
            # AUDIT2-05: Update adapter in-place so background run_forever() polls live Groww.
            prev_poller.set_adapter(self.adapter)
        else:
            self.quote_poller = ActiveChartQuotePoller(self.adapter, self.aggregator)

    def refresh_credential_status(self) -> dict[str, bool]:
        """Refresh boolean-only credential presence flags from CredentialService."""
        self.credentials_status = self.credentials.get_credential_status()
        return dict(self.credentials_status)

    async def refresh_instruments_count(self) -> int:
        """Query current cached Groww instrument count from SQLite."""
        try:
            async with AsyncSessionLocal() as session:
                cnt = (
                    await session.execute(select(func.count()).select_from(Instrument))
                ).scalar_one()
                self.instruments_count = int(cnt or 0)
        except Exception:
            self.instruments_count = 0
        return self.instruments_count

    async def resolve_groww_symbol(
        self, *, exchange: str, segment: str, trading_symbol: str
    ) -> str:
        """Resolve Groww symbol for a trading symbol from cache or SQLite."""
        key = (exchange, segment, trading_symbol)
        if key in self._symbol_to_groww:
            return self._symbol_to_groww[key]
        try:
            async with AsyncSessionLocal() as session:
                stmt = (
                    select(Instrument.groww_symbol)
                    .where(
                        Instrument.exchange == exchange,
                        Instrument.segment == segment,
                        Instrument.trading_symbol == trading_symbol,
                    )
                    .limit(1)
                )
                row = (await session.execute(stmt)).scalar_one_or_none()
                if row:
                    self._symbol_to_groww[key] = str(row)
                    return str(row)
        except Exception:
            pass
        return f"{exchange}-{trading_symbol}"

    async def resolve_watchlist_instruments(self) -> list[InstrumentRecord]:
        """Build unique InstrumentRecord list across watchlists (capped at 200)."""
        max_ws = settings.groww_rate_limits.ws_max_instruments
        async with AsyncSessionLocal() as session:
            watchlists = list((await session.execute(select(Watchlist))).scalars().all())
            wanted: list[tuple[str, str]] = []
            seen: set[tuple[str, str]] = set()
            for wl in watchlists:
                try:
                    syms = json.loads(wl.symbols_json)
                except json.JSONDecodeError:
                    continue
                for raw_sym in syms:
                    sym = str(raw_sym).strip().upper()
                    pair = (wl.segment, sym)
                    if sym and pair not in seen:
                        seen.add(pair)
                        wanted.append(pair)

            if not wanted:
                return []

            sym_names = [p[1] for p in wanted]
            inst_rows = list(
                (
                    await session.execute(
                        select(Instrument).where(Instrument.trading_symbol.in_(sym_names))
                    )
                )
                .scalars()
                .all()
            )

        by_key: dict[tuple[str, str], Instrument] = {}
        for inst in inst_rows:
            k = (inst.segment, inst.trading_symbol.upper())
            # Prefer NSE over BSE when both share a trading_symbol
            if k not in by_key or inst.exchange == "NSE":
                by_key[k] = inst

        records: list[InstrumentRecord] = []
        for seg, sym in wanted:
            matched_inst = by_key.get((seg, sym))
            if matched_inst is None or not matched_inst.exchange_token:
                continue
            self._symbol_to_groww[
                (matched_inst.exchange, matched_inst.segment, matched_inst.trading_symbol)
            ] = matched_inst.groww_symbol
            records.append(
                InstrumentRecord(
                    groww_symbol=matched_inst.groww_symbol,
                    exchange=matched_inst.exchange,
                    segment=matched_inst.segment,
                    trading_symbol=matched_inst.trading_symbol,
                    exchange_token=matched_inst.exchange_token,
                    lot_size=matched_inst.lot_size,
                    tick_size=matched_inst.tick_size,
                    expiry_date=matched_inst.expiry_date,
                    strike_price=matched_inst.strike_price,
                    option_type=matched_inst.option_type,
                )
            )
            if len(records) >= max_ws:
                break
        return records

    async def start_watchlist_feed(self) -> int:
        """Start or update FeedWorker subscriptions for saved watchlist symbols."""
        if not self.broker_connected or self.feed_worker is None:
            return 0
        records = await self.resolve_watchlist_instruments()
        keys = tuple(r.groww_symbol for r in records)
        if not records:
            if self.feed_worker.is_running:
                self.feed_worker.stop()
            self._subscribed_keys = ()
            return 0
        if keys == self._subscribed_keys and self.feed_worker.is_running:
            return len(records)
        if self.feed_worker.is_running:
            self.feed_worker.stop()
            self.feed_worker = FeedWorker(self.adapter)
        self.feed_worker.start(records)
        self._subscribed_keys = keys
        return len(records)

    async def connect_groww(
        self,
        *,
        force_refresh: bool = False,
        sync_instruments: bool = True,
    ) -> dict[str, Any]:
        """Authenticate GrowwBrokerAdapter, sync instruments & start watchlist feed."""
        self.refresh_credential_status()
        if not self.credentials.has_groww_credentials():
            self.broker_connected = False
            self.broker_auth_status = "NOT_CONFIGURED"
            self.broker_auth_error = None
            await self.refresh_instruments_count()
            return self.get_broker_status()

        if not isinstance(self.adapter, GrowwBrokerAdapter):
            self.adapter = GrowwBrokerAdapter(credentials=self.credentials)
            self._rebuild_feed_and_poller()

        try:
            auth_res = await self.adapter.authenticate(force_refresh=force_refresh)
            self.broker_mode = "GROWW"
            self.broker_connected = True
            self.broker_auth_status = auth_res
            self.broker_auth_error = None

            existing_count = await self.refresh_instruments_count()
            if sync_instruments or existing_count == 0:
                await InstrumentSyncService(self.adapter).sync_daily_instruments()
                await self.refresh_instruments_count()

            await self.start_watchlist_feed()
        except Exception as exc:
            safe_err = redact_secrets(str(exc))[:300]
            self.broker_mode = "GROWW"
            self.broker_connected = False
            self.broker_auth_status = "AUTH_FAILED"
            self.broker_auth_error = safe_err
            logger.warning("Groww broker connection failed: %s", safe_err)

        self.refresh_credential_status()
        return self.get_broker_status()

    async def reconcile_paper_book(
        self,
        *,
        exchange: str = "NSE",
        trigger: Literal["startup", "post_sync", "manual"] = "manual",
        simulate_fno_rollover: bool = True,
        rollover_basis_pct: float = 0.0055,
    ) -> dict[str, Any]:
        """Expire stale PENDING orders & replay latest closed Parquet candles safely."""
        ran_at = datetime.now(UTC).isoformat()
        expired_ids: list[int] = []
        sim_res: dict[str, Any] = {
            "trades_checked": 0,
            "triggered_count": 0,
            "lot1_hit_count": 0,
            "closed_count": 0,
            "expired_count": 0,
            "updates": [],
        }
        err_msg: str | None = None
        try:
            expired_list = await self.paper_simulator.expire_stale_pending_orders()
            expired_ids = [u.trade_id for u in expired_list]
            sim_res = await self.paper_simulator.simulate_from_parquet_candles(
                exchange=exchange,
                simulate_fno_rollover=simulate_fno_rollover,
                rollover_basis_pct=rollover_basis_pct,
            )
        except Exception as exc:
            err_msg = redact_secrets(str(exc))[:300]
            logger.warning(
                "Paper book reconcile failed (trigger=%s, exchange=%s): %s",
                trigger,
                exchange,
                err_msg,
            )

        updated_ids_set: set[int] = set(expired_ids)
        for upd in sim_res.get("updates", []):
            tid = upd.get("trade_id")
            if isinstance(tid, int):
                updated_ids_set.add(tid)

        summary: dict[str, Any] = {
            "ran_at_utc": ran_at,
            "trigger": trigger,
            "checked": int(sim_res.get("trades_checked", 0)),
            "filled": int(sim_res.get("triggered_count", 0)),
            "lot1_booked": int(sim_res.get("lot1_hit_count", 0)),
            "closed": int(sim_res.get("closed_count", 0)),
            "expired": len(expired_ids) + int(sim_res.get("expired_count", 0)),
            "updated_trade_ids": sorted(updated_ids_set),
            "error": err_msg,
        }
        self.last_paper_reconcile = summary
        if err_msg is None:
            logger.info(
                "Paper book reconciled (trigger=%s): checked=%d filled=%d lot1=%d "
                "closed=%d expired=%d updated=%s",
                trigger,
                summary["checked"],
                summary["filled"],
                summary["lot1_booked"],
                summary["closed"],
                summary["expired"],
                summary["updated_trade_ids"],
            )
        return {"summary": summary, "simulation": sim_res}

    def get_broker_status(self) -> dict[str, Any]:
        """Return non-secret broker & credential telemetry."""
        return {
            "broker_mode": self.broker_mode,
            "broker_connected": self.broker_connected,
            "broker_auth_status": self.broker_auth_status,
            "broker_auth_error": self.broker_auth_error,
            "instruments_count": self.instruments_count,
            "credentials_status": dict(self.credentials_status),
        }

    async def _reconcile_safe(self, boundary: ClosedBarBoundary) -> None:
        async with self._reconcile_sem:
            try:
                groww_sym = await self.resolve_groww_symbol(
                    exchange=boundary.exchange,
                    segment=boundary.segment,
                    trading_symbol=boundary.trading_symbol,
                )
                reconciler = ClosedBarReconciler(self.adapter)
                await reconciler.reconcile_boundary(boundary, groww_symbol=groww_sym)
            except Exception as exc:
                logger.warning(
                    "Closed-bar reconciliation failed for %s (%s): %s",
                    boundary.trading_symbol,
                    boundary.interval,
                    redact_secrets(str(exc)),
                )

    async def _process_paper_ticks(self, ticks: list[TickEvent]) -> None:
        if not ticks:
            return
        try:
            async with AsyncSessionLocal() as session:
                stmt = (
                    select(PaperTrade.symbol)
                    .where(PaperTrade.status.in_(("PENDING", "OPEN", "PARTIAL")))
                    .distinct()
                )
                active_symbols = set((await session.execute(stmt)).scalars().all())
            if not active_symbols:
                return
            relevant = [t for t in ticks if t.trading_symbol in active_symbols]
            if not relevant:
                return
            for tick in relevant:
                await self.paper_simulator.process_tick(tick)
        except Exception as exc:
            logger.warning("Paper tick evaluation error: %s", redact_secrets(str(exc)))

    async def process_tick_batch(
        self, *, max_items: int = 200
    ) -> tuple[list[TickEvent], list[ClosedBarBoundary]]:
        """Drain bounded live ticks, update CandleAggregator, paper fills & reconciler."""
        async with self._process_lock:
            ticks = (
                self.feed_worker.drain_ticks(max_items=max_items)
                if self.feed_worker is not None
                else []
            )
            closed_boundaries: list[ClosedBarBoundary] = []
            for tick in ticks:
                closed_boundaries.extend(self.aggregator.process_tick(tick))
            # P1-5: Flush session-end (e.g. 15:15-15:30 IST) bars immediately at close
            closed_boundaries.extend(self.aggregator.flush_expired_bars(datetime.now(UTC)))

            if ticks:
                await self._process_paper_ticks(ticks)

            if closed_boundaries and self.broker_connected:
                for boundary in closed_boundaries[:20]:
                    task = asyncio.create_task(self._reconcile_safe(boundary))
                    self._background_tasks.add(task)
                    task.add_done_callback(self._background_tasks.discard)

            return ticks, closed_boundaries

    async def run_live_pump(self) -> None:
        """Background 0.5s tick dispatcher so bars & paper stops run even without open WS tabs."""
        self.pump_running = True
        last_ttl_sweep = 0.0
        try:
            while True:
                try:
                    ticks, boundaries = await self.process_tick_batch()
                    now_mono = time.monotonic()
                    if (now_mono - last_ttl_sweep) >= 30.0:
                        last_ttl_sweep = now_mono
                        try:
                            await self.paper_simulator.expire_stale_pending_orders()
                        except Exception as exc:
                            logger.warning(
                                "Silent-feed TTL sweep error: %s", redact_secrets(str(exc))
                            )
                    for q in list(self.ws_subscribers):
                        while q.qsize() >= 20:
                            try:
                                q.get_nowait()
                            except asyncio.QueueEmpty:
                                break
                        q.put_nowait((ticks, boundaries))
                except Exception as exc:
                    logger.warning("Live pump cycle error: %s", redact_secrets(str(exc)))
                await asyncio.sleep(0.5)
        finally:
            self.pump_running = False
