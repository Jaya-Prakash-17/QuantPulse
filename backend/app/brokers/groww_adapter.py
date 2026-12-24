"""Groww Trade API adapter implementing BaseBrokerAdapter (DATA-001 to DATA-006).

CRITICAL BOUNDARY (DATA-001 / PRD-005):
This is the ONLY file in the repository permitted to import ``growwapi``.
All historical calls use ``get_historical_candles``, ``get_expiries``, and
``get_contracts`` (never the deprecated v1 endpoint, DATA-002).
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
from growwapi import GrowwAPI, GrowwFeed

from backend.app.brokers.base import (
    BaseBrokerAdapter,
    CandleBar,
    InstrumentRecord,
    OrderRequest,
    OrderResponse,
    QuoteSnapshot,
    TickEvent,
    enforce_paper_only_guard,
)
from backend.app.core.config import settings
from backend.app.core.credentials import CredentialService, generate_totp_code
from backend.app.core.rate_limiter import RateCategory, RateLimiterRegistry
from backend.app.core.time_utils import compute_nse_bar_close_time

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

# DATA-002: Verified per-request max duration limits per interval
INTERVAL_MAP: dict[str, tuple[str, int, int]] = {
    # canonical -> (groww_interval, max_days_per_request, duration_minutes)
    "1m": (GrowwAPI.CANDLE_INTERVAL_MIN_1, 30, 1),
    "2m": (GrowwAPI.CANDLE_INTERVAL_MIN_2, 30, 2),
    "3m": (GrowwAPI.CANDLE_INTERVAL_MIN_3, 30, 3),
    "5m": (GrowwAPI.CANDLE_INTERVAL_MIN_5, 30, 5),
    "10m": (GrowwAPI.CANDLE_INTERVAL_MIN_10, 90, 10),
    "15m": (GrowwAPI.CANDLE_INTERVAL_MIN_15, 90, 15),
    "30m": (GrowwAPI.CANDLE_INTERVAL_MIN_30, 90, 30),
    "1H": (GrowwAPI.CANDLE_INTERVAL_HOUR_1, 180, 60),
    "4H": (GrowwAPI.CANDLE_INTERVAL_HOUR_4, 180, 240),
    "1D": (GrowwAPI.CANDLE_INTERVAL_DAY, 180, 1440),
    "1W": (GrowwAPI.CANDLE_INTERVAL_WEEK, 180, 10080),
    "1M": (GrowwAPI.CANDLE_INTERVAL_MONTH, 180, 43200),
}


def _to_ist_string(dt: datetime) -> str:
    """Format a timezone-aware datetime as Groww API's IST timestamp string."""
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return aware.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")


def _parse_groww_timestamp(raw_ts: Any) -> datetime:
    """Parse epoch seconds, epoch millis, or ISO/IST string to UTC datetime."""
    if isinstance(raw_ts, int | float):
        # Epoch >= 10^12 is milliseconds
        secs = raw_ts / 1000.0 if raw_ts >= 1_000_000_000_000 else float(raw_ts)
        return datetime.fromtimestamp(secs, tz=UTC)
    text = str(raw_ts).strip()
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(UTC)


def _safe_int(value: Any) -> int | None:
    if value is None or value == "" or pd.isna(value):
        return None
    return int(float(value))


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "" or pd.isna(value):
        return default
    return float(value)


class GrowwBrokerAdapter(BaseBrokerAdapter):
    """Concrete broker adapter wrapping GrowwAPI and GrowwFeed."""

    def __init__(
        self,
        *,
        credentials: CredentialService | None = None,
        rate_limiter: RateLimiterRegistry | None = None,
        api_factory: Callable[[str], Any] | None = None,
        feed_factory: Callable[[Any], Any] | None = None,
        token_fetcher: Callable[..., str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._credentials = credentials or CredentialService()
        self._limiter = rate_limiter or RateLimiterRegistry(
            auth_per_day=settings.groww_rate_limits.auth_max_per_day,
            live_per_sec=settings.groww_rate_limits.live_data_req_per_sec,
            live_per_min=settings.groww_rate_limits.live_data_req_per_min,
            non_trading_per_sec=settings.groww_rate_limits.non_trading_req_per_sec,
            non_trading_per_min=settings.groww_rate_limits.non_trading_req_per_min,
        )
        self._api_factory = api_factory or (lambda token: GrowwAPI(token))
        self._feed_factory = feed_factory or (lambda api: GrowwFeed(api))
        self._token_fetcher = token_fetcher or self._default_token_fetch
        self._http_client = http_client
        self._api: Any = None
        self._feed: Any = None
        self._subscribed_instruments: list[dict[str, str]] = []

    @staticmethod
    def _default_token_fetch(
        *,
        api_key: str,
        api_secret: str | None = None,
        totp: str | None = None,
    ) -> str:
        # GrowwAPI accepts either totp OR secret cleanly (never pass both at once)
        if totp:
            return str(GrowwAPI.get_access_token(api_key=api_key, totp=totp))
        return str(GrowwAPI.get_access_token(api_key=api_key, secret=api_secret))

    async def authenticate(self, *, force_refresh: bool = False) -> str:
        """Reuse daily keyring-cached token or mint once per IST trading day (DATA-005)."""
        if not force_refresh:
            cached = self._credentials.get_valid_daily_token()
            if cached:
                self._api = self._api_factory(cached)
                return "AUTHENTICATED_CACHED"

        api_key, api_secret, totp_secret = self._credentials.get_groww_credentials()
        if not api_key or (not api_secret and not totp_secret):
            raise ValueError(
                "Groww API key and secret/TOTP missing from OS Credential Manager (SEC-001)."
            )

        otp_code = generate_totp_code(totp_secret) if totp_secret else None

        await self._limiter.acquire(RateCategory.AUTH)
        token: str
        if otp_code is not None:
            try:
                token = await asyncio.to_thread(
                    self._token_fetcher,
                    api_key=api_key,
                    totp=otp_code,
                )
            except Exception:
                if not api_secret:
                    raise
                token = await asyncio.to_thread(
                    self._token_fetcher,
                    api_key=api_key,
                    api_secret=api_secret,
                )
        else:
            token = await asyncio.to_thread(
                self._token_fetcher,
                api_key=api_key,
                api_secret=api_secret,
            )

        self._credentials.cache_daily_token(token)
        self._api = self._api_factory(token)
        logger.info("Minted and cached daily Groww access token.")
        return "AUTHENTICATED_FRESH"

    def _ensure_api(self) -> Any:
        if self._api is None:
            cached = self._credentials.get_valid_daily_token()
            if not cached:
                raise RuntimeError("GrowwBrokerAdapter is not authenticated; call authenticate().")
            self._api = self._api_factory(cached)
        return self._api

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        """Download Groww instruments CSV via httpx without writing outside repo root."""
        await self._limiter.acquire(RateCategory.NON_TRADING)

        if self._http_client is not None:
            resp = await self._http_client.get(GrowwAPI.INSTRUMENT_CSV_URL)
            resp.raise_for_status()
            csv_text = resp.text
        else:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(GrowwAPI.INSTRUMENT_CSV_URL)
                resp.raise_for_status()
                csv_text = resp.text

        df = pd.read_csv(io.StringIO(csv_text), dtype=str).fillna("")
        records: list[InstrumentRecord] = []
        for row in df.to_dict(orient="records"):
            token = str(row.get("exchange_token", "")).strip()
            groww_sym = str(row.get("groww_symbol", "")).strip()
            trading_sym = str(row.get("trading_symbol", "")).strip()
            if not token or not groww_sym or not trading_sym:
                continue
            records.append(
                InstrumentRecord(
                    groww_symbol=groww_sym,
                    exchange=str(row.get("exchange", "NSE")).strip(),
                    segment=str(row.get("segment", "CASH")).strip(),
                    trading_symbol=trading_sym,
                    exchange_token=token,
                    lot_size=max(1, _safe_int(row.get("lot_size")) or 1),
                    tick_size=_safe_float(row.get("tick_size"), default=0.05) or 0.05,
                    expiry_date=str(row.get("expiry_date", "")).strip() or None,
                    strike_price=(
                        float(row["strike_price"]) if row.get("strike_price") else None
                    ),
                    option_type=str(row.get("instrument_type", "")).strip() or None,
                )
            )
        return records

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
        """Chunk requests per DATA-002 (30d/90d/180d) using get_historical_candles()."""
        if interval not in INTERVAL_MAP:
            raise ValueError(f"Unsupported candle interval: {interval!r}")

        groww_interval, max_days, duration_mins = INTERVAL_MAP[interval]
        api = self._ensure_api()
        start_utc = (
            start_time_utc.replace(tzinfo=UTC)
            if start_time_utc.tzinfo is None
            else start_time_utc.astimezone(UTC)
        )
        end_utc = (
            end_time_utc.replace(tzinfo=UTC)
            if end_time_utc.tzinfo is None
            else end_time_utc.astimezone(UTC)
        )

        if end_utc <= start_utc:
            return []

        deduped: dict[datetime, CandleBar] = {}
        chunk_delta = timedelta(days=max_days)
        cursor = start_utc

        while cursor < end_utc:
            chunk_end = min(cursor + chunk_delta, end_utc)
            await self._limiter.acquire(RateCategory.LIVE_DATA)
            raw = await asyncio.to_thread(
                api.get_historical_candles,
                exchange=exchange,
                segment=segment,
                groww_symbol=groww_symbol,
                start_time=_to_ist_string(cursor),
                end_time=_to_ist_string(chunk_end),
                candle_interval=groww_interval,
            )
            for bar in self._parse_candles_payload(raw, duration_mins, interval=interval):
                deduped[bar.bar_open_time] = bar
            cursor = chunk_end

        return [deduped[k] for k in sorted(deduped)]

    @staticmethod
    def _parse_candles_payload(
        raw: dict[str, Any],
        duration_mins: int,
        interval: str = "15m",
    ) -> list[CandleBar]:
        candles = raw.get("candles") or []
        bars: list[CandleBar] = []
        for item in candles:
            if isinstance(item, dict):
                open_dt = _parse_groww_timestamp(item["timestamp"])
                o = float(item["open"])
                h = float(item["high"])
                low_px = float(item["low"])
                c = float(item["close"])
                vol = _safe_int(item.get("volume"))
                oi = _safe_int(item.get("open_interest", item.get("oi")))
            else:
                # Groww V2 list format: [timestamp, open, high, low, close, volume, oi?]
                open_dt = _parse_groww_timestamp(item[0])
                o = float(item[1])
                h = float(item[2])
                low_px = float(item[3])
                c = float(item[4])
                vol = _safe_int(item[5]) if len(item) > 5 else None
                oi = _safe_int(item[6]) if len(item) > 6 else None

            bars.append(
                CandleBar(
                    bar_open_time=open_dt,
                    bar_close_time=compute_nse_bar_close_time(
                        open_dt, interval, duration_mins
                    ),
                    open=o,
                    high=h,
                    low=low_px,
                    close=c,
                    volume=vol,
                    oi=oi,
                    is_closed=True,
                    source="GROWW_HIST",
                )
            )
        return bars

    async def get_expiries(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        year: int | None = None,
        month: int | None = None,
    ) -> list[str]:
        api = self._ensure_api()
        await self._limiter.acquire(RateCategory.LIVE_DATA)
        raw = await asyncio.to_thread(
            api.get_expiries,
            exchange=exchange,
            underlying_symbol=underlying_symbol,
            year=year,
            month=month,
        )
        return [str(x) for x in raw.get("expiries", [])]

    async def get_contracts(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        expiry_date: str,
    ) -> list[str]:
        api = self._ensure_api()
        await self._limiter.acquire(RateCategory.LIVE_DATA)
        raw = await asyncio.to_thread(
            api.get_contracts,
            exchange=exchange,
            underlying_symbol=underlying_symbol,
            expiry_date=expiry_date,
        )
        return [str(x) for x in raw.get("contracts", [])]

    async def get_quote(
        self,
        *,
        exchange: str,
        segment: str,
        trading_symbol: str,
    ) -> QuoteSnapshot:
        api = self._ensure_api()
        await self._limiter.acquire(RateCategory.LIVE_DATA)
        raw = await asyncio.to_thread(
            api.get_quote,
            trading_symbol=trading_symbol,
            exchange=exchange,
            segment=segment,
        )
        raw_ltt = raw.get("last_trade_time")
        if raw_ltt not in (None, ""):
            ts_ms = int(_parse_groww_timestamp(raw_ltt).timestamp() * 1000)
        else:
            ts_ms = int(datetime.now(UTC).timestamp() * 1000)
        return QuoteSnapshot(
            trading_symbol=trading_symbol,
            exchange=exchange,
            segment=segment,
            ltp=float(raw["last_price"]),
            volume=_safe_int(raw.get("volume")),
            oi=_safe_int(raw.get("open_interest")),
            timestamp_ms=ts_ms,
        )

    def start_ltp_stream(
        self,
        instruments: list[InstrumentRecord],
        on_tick: Callable[[TickEvent], None],
    ) -> Callable[[], None]:
        """Subscribe to Groww LTP WS (tsInMillis + ltp ONLY) & return blocking consume()."""
        max_subs = min(settings.groww_rate_limits.ws_max_instruments, 1000)
        if not instruments:
            raise ValueError("At least one instrument is required to start LTP stream.")
        if len(instruments) > max_subs:
            raise ValueError(
                f"Requested {len(instruments)} WS instruments exceeds cap {max_subs} (DATA-004)."
            )

        api = self._ensure_api()
        feed = self._feed_factory(api)
        self._feed = feed

        token_lookup: dict[tuple[str, str, str], InstrumentRecord] = {}
        sub_list: list[dict[str, str]] = []
        for inst in instruments:
            if not inst.exchange_token:
                raise ValueError(f"Instrument {inst.groww_symbol} missing exchange_token.")
            key = (inst.exchange, inst.segment, inst.exchange_token)
            token_lookup[key] = inst
            sub_list.append(
                {
                    "exchange": inst.exchange,
                    "segment": inst.segment,
                    "exchange_token": inst.exchange_token,
                }
            )
        self._subscribed_instruments = sub_list

        def _on_data_received(*args: Any) -> None:
            ltp_map = feed.get_ltp() or {}
            for exchange, seg_map in ltp_map.items():
                if not isinstance(seg_map, dict):
                    continue
                for segment, tok_map in seg_map.items():
                    if not isinstance(tok_map, dict):
                        continue
                    for token, payload in tok_map.items():
                        if not isinstance(payload, dict):
                            continue
                        if "ltp" not in payload or "tsInMillis" not in payload:
                            continue
                        inst = token_lookup.get((exchange, segment, str(token)))
                        if inst is None:
                            continue
                        on_tick(
                            TickEvent(
                                exchange=exchange,
                                segment=segment,
                                exchange_token=str(token),
                                trading_symbol=inst.trading_symbol,
                                ts_in_millis=int(payload["tsInMillis"]),
                                ltp=float(payload["ltp"]),
                            )
                        )

        feed.subscribe_ltp(sub_list, on_data_received=_on_data_received)
        return lambda: feed.consume()

    def stop_ltp_stream(self) -> None:
        if self._feed is not None and self._subscribed_instruments:
            try:
                self._feed.unsubscribe_ltp(self._subscribed_instruments)
            except Exception as exc:  # pragma: no cover - defensive cleanup
                logger.warning("Error unsubscribing GrowwFeed LTP: %s", exc)
        self._subscribed_instruments = []

    async def place_order(self, order: OrderRequest) -> OrderResponse:
        enforce_paper_only_guard("place_order")
        return await super().place_order(order)

    async def place_smart_order_gtt(self, payload: dict[str, Any]) -> OrderResponse:
        enforce_paper_only_guard("place_smart_order_gtt")
        return await super().place_smart_order_gtt(payload)

    async def place_smart_order_oco(self, payload: dict[str, Any]) -> OrderResponse:
        enforce_paper_only_guard("place_smart_order_oco")
        return await super().place_smart_order_oco(payload)
