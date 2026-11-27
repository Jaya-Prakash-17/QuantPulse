"""Phase 10 tests: safe local launchers, browser readiness helper, and benchmark harness."""

from __future__ import annotations

from pathlib import Path

from backend.app.core.launcher_helper import wait_and_open_browser
from backend.benchmarks.run_phase10_benchmark import BenchmarkReport, run_benchmark

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestSafeOneClickLaunchers:
    """Verify start_quantpulse.bat / .sh obey ARCH-001, AGENT-002, and AGENT-005."""

    def test_windows_and_posix_launchers_enforce_venv_and_paper_only(self) -> None:
        bat_text = (REPO_ROOT / "start_quantpulse.bat").read_text(encoding="utf-8")
        sh_text = (REPO_ROOT / "start_quantpulse.sh").read_text(encoding="utf-8")

        for script_text in (bat_text, sh_text):
            assert ".venv" in script_text
            assert "EXECUTION_MODE" in script_text
            assert "PAPER_ONLY" in script_text
            assert "127.0.0.1" in script_text
            assert "8000" in script_text
            assert "backend.app.main:app" in script_text
            assert "frontend" in script_text

            lowered = script_text.lower()
            assert "pip install" not in lowered
            assert "npm install" not in lowered
            assert "docker" not in lowered

    def test_wait_and_open_browser_handles_timeout_gracefully(self) -> None:
        opened_urls: list[str] = []
        # Unreachable high ephemeral port fails quickly & never opens browser
        ok = wait_and_open_browser(
            host="127.0.0.1",
            port=59999,
            timeout_sec=0.1,
            open_fn=lambda url: bool(opened_urls.append(url) or True),
        )
        assert ok is False
        assert opened_urls == []


class TestPhase10BenchmarkHarness:
    """Verify reproducible hardware benchmark meets ARCH-005 targets."""

    def test_benchmark_runner_and_arch005_targets(self) -> None:
        report: BenchmarkReport = run_benchmark(
            n_symbols=12,
            bars_per_tf=70,
            chart_iterations=10,
            ticks_per_symbol=5,
            mc_runs=1_000,
        )
        assert report.ticks_processed == 60
        assert report.dropped_overflow_ticks == 0
        assert report.duckdb_live_threads == 2
        assert "256" in report.duckdb_live_memory_limit or "244" in report.duckdb_live_memory_limit
        assert report.meets_rss_target_350mb is True
        assert report.meets_chart_p95_target_100ms is True
        assert report.meets_nonblocking_health_100ms is True
