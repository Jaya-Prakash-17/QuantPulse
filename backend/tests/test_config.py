"""Smoke test: config loads and enforces PAPER_ONLY."""

from __future__ import annotations

import pytest

from backend.app.core.config import REPO_ROOT, AppSettings, ExecutionMode, load_settings
from backend.app.core.exceptions import PaperOnlyGuardError


class TestAppSettings:
    """Phase 0 gate tests for config and V1 hard lock."""

    def test_repo_root_exists(self) -> None:
        """AGENT-001: Repo root resolved and contains AGENTS.md."""
        assert REPO_ROOT.is_dir()
        assert (REPO_ROOT / "AGENTS.md").is_file()

    def test_default_execution_mode_is_paper_only(self) -> None:
        """PRD-001 / AGENT-005: Default must be PAPER_ONLY."""
        s = AppSettings()
        assert s.execution_mode == ExecutionMode.PAPER_ONLY

    def test_reject_non_paper_mode(self) -> None:
        """AGENT-005: Any non-PAPER_ONLY value must raise ValueError."""
        with pytest.raises(ValueError, match="PAPER_ONLY"):
            AppSettings(execution_mode="LIVE")  # type: ignore[arg-type]

    def test_load_settings_from_config_yaml(self) -> None:
        """Load settings from the repo's config.yaml."""
        s = load_settings()
        assert s.execution_mode == ExecutionMode.PAPER_ONLY
        assert s.bind_host == "127.0.0.1"
        assert s.bind_port == 8000
        assert s.duckdb.live_limit_mb == 256
        assert s.duckdb.backtest_limit_mb == 512
        assert s.storage.data_storage_cap_gb == 2.0
        assert s.risk.default_accuracy_pct == 21

    def test_paper_only_guard_error(self) -> None:
        """PaperOnlyGuardError carries the method name."""
        err = PaperOnlyGuardError("place_order")
        assert "place_order" in str(err)
        assert err.method_name == "place_order"
