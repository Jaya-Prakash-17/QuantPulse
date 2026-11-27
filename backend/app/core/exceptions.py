"""QuantPulse custom exceptions.

AGENT-005 / PRD-001: PaperOnlyGuardError enforces V1 paper-only hard lock.
All broker order methods MUST raise this in V1.
"""

from __future__ import annotations


class QuantPulseError(Exception):
    """Base exception for all QuantPulse application errors."""


class PaperOnlyGuardError(QuantPulseError):
    """Raised when a live broker order is attempted in V1 (PAPER_ONLY mode).

    See PRD-001, AGENT-005, DATA-001.
    """

    def __init__(self, method_name: str = "unknown") -> None:
        super().__init__(
            f"V1 PAPER_ONLY: Live order method '{method_name}' is disabled. "
            "Real-money broker order endpoints are locked until V2 (DEC-01)."
        )
        self.method_name = method_name


class StorageCapExceededError(QuantPulseError):
    """Raised when data/ exceeds the configured storage cap (ARCH-004)."""


class DiskSpaceLowError(QuantPulseError):
    """Raised when free OS disk space falls below safety margin (ARCH-004)."""


class StaleFeedException(QuantPulseError):
    """Raised/flagged when no tick arrives for > stale_threshold_sec (DATA-006)."""


class RiskCircuitBreakerError(QuantPulseError):
    """Raised when a trade is attempted while risk state is QUIT (RISK-004)."""
