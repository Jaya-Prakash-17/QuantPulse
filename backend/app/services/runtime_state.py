"""Application runtime container injected into FastAPI app.state (AGENT-013)."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.app.brokers.base import BaseBrokerAdapter
from backend.app.brokers.mock_adapter import MockBrokerAdapter
from backend.app.core.security import generate_session_token
from backend.app.services.candle_aggregator import CandleAggregator
from backend.app.services.feed_worker import FeedWorker
from backend.app.services.reconciler import ActiveChartQuotePoller


@dataclass
class AppRuntimeState:
    """Shared service container attached to ``app.state.runtime``."""

    session_token: str = field(default_factory=generate_session_token)
    adapter: BaseBrokerAdapter = field(default_factory=MockBrokerAdapter)
    aggregator: CandleAggregator = field(
        default_factory=lambda: CandleAggregator(intervals=("1m", "5m", "15m", "1H"))
    )
    feed_worker: FeedWorker | None = None
    quote_poller: ActiveChartQuotePoller | None = None

    def __post_init__(self) -> None:
        if self.feed_worker is None:
            self.feed_worker = FeedWorker(self.adapter)
        if self.quote_poller is None:
            self.quote_poller = ActiveChartQuotePoller(self.adapter, self.aggregator)
