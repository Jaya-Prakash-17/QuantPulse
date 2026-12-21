"""Broker-agnostic domain models and BaseBrokerAdapter contract (PRD-005, DATA-001).

SOLID Compliance (AGENT-013):
- Dependency Inversion: All domain services depend strictly on BaseBrokerAdapter
  and these value objects; only backend/app/brokers/groww_adapter.py may import
  ``growwapi``.
- Liskov Substitution: All adapters MUST honor BaseBrokerAdapter signatures and
  raise PaperOnlyGuardError on live order methods when EXECUTION_MODE=PAPER_ONLY.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.app.core.config import ExecutionMode, settings
from backend.app.core.exceptions import PaperOnlyGuardError


@dataclass(frozen=True, slots=True)
class CandleBar:
    """Normalized UTC OHLCV+OI bar returned by any broker adapter."""

    bar_open_time: datetime
    bar_close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int | None
    oi: int | None
    is_closed: bool = True
    source: str = "GROWW_HIST"


@dataclass(frozen=True, slots=True)
class InstrumentRecord:
    """Normalized instrument master row (DATA-003)."""

    groww_symbol: str
    exchange: str
    segment: str
    trading_symbol: str
    exchange_token: str
    lot_size: int = 1
    tick_size: float = 0.05
    expiry_date: str | None = None
    strike_price: float | None = None
    option_type: str | None = None


@dataclass(frozen=True, slots=True)
class QuoteSnapshot:
    """Snapshot returned by get_quote() — used for optional DEC-07 Chart polling."""

    trading_symbol: str
    exchange: str
    segment: str
    ltp: float
    volume: int | None
    oi: int | None
    timestamp_ms: int


@dataclass(frozen=True, slots=True)
class TickEvent:
    """Raw live LTP tick emitted by GrowwFeed.subscribe_ltp() (DATA-006).

    Note: Groww's LTP WS stream contains ONLY tsInMillis and ltp (no volume/OI).
    """

    exchange: str
    segment: str
    exchange_token: str
    trading_symbol: str
    ts_in_millis: int
    ltp: float


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """Broker order payload (blocked in V1 by PaperOnlyGuardError)."""

    trading_symbol: str
    exchange: str
    segment: str
    transaction_type: str
    order_type: str
    quantity: int
    price: float | None = None
    trigger_price: float | None = None
    product: str = "CNC"


@dataclass(frozen=True, slots=True)
class OrderResponse:
    """Broker order response (unused in V1 PAPER_ONLY)."""

    broker_order_id: str
    status: str


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Declares what market-data features a provider supports cleanly."""

    provider_name: str
    supports_ws: bool = False
    supports_intraday: bool = False
    supports_eod: bool = True
    supports_oi: bool = False


def enforce_paper_only_guard(method_name: str) -> None:
    """Raise PaperOnlyGuardError whenever EXECUTION_MODE == PAPER_ONLY (PRD-001)."""
    if settings.execution_mode == ExecutionMode.PAPER_ONLY:
        raise PaperOnlyGuardError(method_name)


class BaseMarketDataProvider(ABC):
    """Read-only market-data contract decoupled from order execution (AGENT-013)."""

    @property
    def capabilities(self) -> ProviderCapabilities:
        """Return default capability flags; concrete providers may override."""
        return ProviderCapabilities(
            provider_name=self.__class__.__name__,
            supports_ws=True,
            supports_intraday=True,
            supports_eod=True,
            supports_oi=True,
        )

    @abstractmethod
    async def authenticate(self, *, force_refresh: bool = False) -> str:
        """Authenticate (or reuse daily cached 2FA token) and return session status."""

    @abstractmethod
    async def fetch_instruments(self) -> list[InstrumentRecord]:
        """Download full instrument master rows with valid exchange_token (DATA-003)."""

    @abstractmethod
    async def get_historical_candles(
        self,
        *,
        exchange: str,
        segment: str,
        groww_symbol: str,
        interval: str,
        start_time_utc: datetime,
        end_time_utc: datetime,
    ) -> list[CandleBar]:
        """Fetch historical OHLCV+OI bars using chunk-safe broker API (DATA-002)."""

    @abstractmethod
    async def get_expiries(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        year: int | None = None,
        month: int | None = None,
    ) -> list[str]:
        """Fetch derivative expiry dates (YYYY-MM-DD) for an underlying (DATA-002)."""

    @abstractmethod
    async def get_contracts(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        expiry_date: str,
    ) -> list[str]:
        """Fetch contract symbols for an underlying and expiry date (DATA-002)."""

    @abstractmethod
    async def get_quote(
        self,
        *,
        exchange: str,
        segment: str,
        trading_symbol: str,
    ) -> QuoteSnapshot:
        """Fetch point-in-time quote (used by toggleable DEC-07 Chart Inspector polling)."""

    @abstractmethod
    def start_ltp_stream(
        self,
        instruments: list[InstrumentRecord],
        on_tick: Callable[[TickEvent], None],
    ) -> Callable[[], None]:
        """Return a blocking consume() callable and wire LTP callbacks (ARCH-002)."""

    @abstractmethod
    def stop_ltp_stream(self) -> None:
        """Signal the active live feed to disconnect cleanly."""


class BaseBrokerAdapter(BaseMarketDataProvider):
    """Abstract interface for Indian retail broker integrations (PRD-005).

    Inherits BaseMarketDataProvider and adds V1 PAPER_ONLY-locked order methods.
    """

    # -----------------------------------------------------------------------
    # V1 Paper-Only Hard Lock (PRD-001 / AGENT-005 / DATA-001)
    # -----------------------------------------------------------------------
    async def place_order(self, order: OrderRequest) -> OrderResponse:
        enforce_paper_only_guard("place_order")
        raise PaperOnlyGuardError("place_order")

    async def place_smart_order_gtt(self, payload: dict[str, Any]) -> OrderResponse:
        enforce_paper_only_guard("place_smart_order_gtt")
        raise PaperOnlyGuardError("place_smart_order_gtt")

    async def place_smart_order_oco(self, payload: dict[str, Any]) -> OrderResponse:
        enforce_paper_only_guard("place_smart_order_oco")
        raise PaperOnlyGuardError("place_smart_order_oco")
