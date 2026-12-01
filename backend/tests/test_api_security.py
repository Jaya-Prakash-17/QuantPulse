"""Phase 7 gate tests: Loopback security, WS auth, redacting logs, lockfile & OpenAPI."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app.brokers.base import InstrumentRecord
from backend.app.brokers.mock_adapter import MockBrokerAdapter
from backend.app.core.config import settings
from backend.app.core.credentials import CredentialService, InMemoryCredentialBackend
from backend.app.core.lockfile import SingleInstanceLock, SingleInstanceLockError
from backend.app.core.logging_setup import configure_logging, redact_secrets
from backend.app.main import create_app
from backend.app.storage.parquet_store import write_candles


class TestLoopbackAndCrossOriginSecurity:
    """SEC-002: Host allowlist, Origin rejection, CSRF session token & /ws/live auth."""

    def test_host_allowlist_and_cross_origin_post_rejection(self) -> None:
        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")

        # Valid same-origin session bootstrap succeeds
        sess = client.get("/api/v1/system/session")
        assert sess.status_code == 200
        csrf = sess.json()["csrf_token"]
        assert sess.json()["execution_mode"] == "PAPER_ONLY"

        # Invalid Host header (DNS rebinding attack) rejected
        bad_host = client.get("/api/v1/system/health", headers={"Host": "evil.attacker.com"})
        assert bad_host.status_code == 403

        # Mutating POST without CSRF/session token rejected
        no_tok = client.post(
            "/api/v1/paper/stage",
            json={"symbol": "RELIANCE"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert no_tok.status_code == 403

        # Mutating POST with wrong CSRF token rejected
        bad_tok = client.post(
            "/api/v1/paper/stage",
            json={"symbol": "RELIANCE"},
            headers={
                "Origin": "http://127.0.0.1:8000",
                "X-QuantPulse-Token": "wrong-token",
            },
        )
        assert bad_tok.status_code == 403

        # Cross-origin POST even WITH valid token rejected
        cross_origin = client.put(
            "/api/v1/system/settings",
            json={"live_quote_polling_enabled": True},
            headers={
                "Origin": "https://evil.com",
                "X-QuantPulse-Token": csrf,
            },
        )
        assert cross_origin.status_code == 403

        # Valid same-origin PUT with session token succeeds (DEC-07 toggle)
        ok_put = client.put(
            "/api/v1/system/settings",
            json={"live_quote_polling_enabled": True},
            headers={
                "Origin": "http://127.0.0.1:8000",
                "X-QuantPulse-Token": csrf,
            },
        )
        assert ok_put.status_code == 200
        assert ok_put.json()["live_quote_polling_enabled"] is True

    def test_websocket_rejects_cross_origin_and_missing_token_and_accepts_valid(
        self,
    ) -> None:
        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]

        # Cross-origin WS rejected (even with valid Host & token)
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(
            f"/ws/live?token={csrf}",
            headers={"Host": "127.0.0.1:8000", "Origin": "https://evil.com"},
        ):
            pass

        # Non-loopback Host WS rejected
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(
            f"/ws/live?token={csrf}",
            headers={"Host": "evil.com", "Origin": "http://127.0.0.1:8000"},
        ):
            pass

        # Missing/wrong token WS rejected
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(
            "/ws/live?token=invalid",
            headers={"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"},
        ):
            pass

        # Valid loopback Host + Origin + valid session token succeeds
        with client.websocket_connect(
            f"/ws/live?token={csrf}",
            headers={"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"},
        ) as ws:
            msg = ws.receive_json()
            assert msg["type"] == "tick_batch"
            assert "server_time_utc" in msg


class TestHealthOpenAPIAndStaticSPA:
    """ARCH-001, ARCH-005, Phase 7 Gate: telemetry, OpenAPI schema & static SPA."""

    def test_system_health_and_clean_openapi_schema(self, tmp_path: Path) -> None:
        dist_dir = tmp_path / "dist"
        dist_dir.mkdir()
        (dist_dir / "index.html").write_text("<html><body>QuantPulse</body></html>")

        app = create_app(frontend_dist_dir=dist_dir)
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            health = client.get("/api/v1/system/health")
            assert health.status_code == 200
            body = health.json()
            assert body["execution_mode"] == "PAPER_ONLY"
            assert body["process_rss_mb"] > 0
            assert body["duckdb_live_limit_mb"] == 256
            assert body["duckdb_backtest_limit_mb"] == 512
            assert "data_dir_used_mb" in body
            assert "dropped_overflow_ticks" in body

            # Lifespan schema initialization ensures UI endpoints respond 200 OK cleanly
            assert client.get("/api/v1/screener/watchlists").status_code == 200
            assert client.get("/api/v1/backtest/runs").status_code == 200
            assert client.get("/api/v1/paper/trades").status_code == 200
            assert client.get("/api/v1/risk/state").status_code == 200

            # OpenAPI schema clean & exposes all core Phase 1-7 routes
            openapi = client.get("/api/openapi.json")
            assert openapi.status_code == 200
            paths = set(openapi.json()["paths"].keys())
            expected_routes = {
                "/api/v1/system/session",
                "/api/v1/system/health",
                "/api/v1/system/settings",
                "/api/v1/screener/watchlists",
                "/api/v1/screener/scan",
                "/api/v1/charts/{exchange}/{segment}/{interval}/{symbol}",
                "/api/v1/risk/state",
                "/api/v1/risk/size-preview",
                "/api/v1/risk/unlock-capa",
                "/api/v1/backtest/run",
                "/api/v1/backtest/runs",
                "/api/v1/paper/trades",
                "/api/v1/paper/stage",
                "/api/v1/paper/export",
                "/api/v1/paper/import-csv",
            }
            assert expected_routes.issubset(paths)

            # Static SPA served with defensive headers
            index_resp = client.get("/")
            assert index_resp.status_code == 200
            assert "QuantPulse" in index_resp.text
            assert index_resp.headers["x-content-type-options"] == "nosniff"
            assert index_resp.headers["x-frame-options"] == "DENY"


class TestLoggingAndLockfile:
    """SEC-005 & SEC-007: Secret redaction in rotating JSON logs & PID lockfile."""

    def test_secret_redacting_rotating_json_log(self, tmp_path: Path) -> None:
        raw = "Authorization: Bearer super_secret_jwt api_key=abc123 bot_token=tg_999"
        redacted = redact_secrets(raw)
        assert "super_secret_jwt" not in redacted
        assert "abc123" not in redacted
        assert "tg_999" not in redacted
        assert "[REDACTED]" in redacted

        handler = configure_logging(log_dir=tmp_path)
        logger = logging.getLogger("quantpulse.security_test")
        try:
            logger.info("Connecting token=my_live_token secret=top_secret")
            handler.flush()
        finally:
            logging.getLogger().removeHandler(handler)
            handler.close()

        log_text = (tmp_path / "quantpulse.log").read_text(encoding="utf-8")
        assert "my_live_token" not in log_text
        assert "top_secret" not in log_text
        record = json.loads(log_text.strip().splitlines()[-1])
        assert "[REDACTED]" in record["message"]

    def test_single_instance_lockfile_blocks_duplicate_and_clears_stale(
        self, tmp_path: Path
    ) -> None:
        lock_file = tmp_path / "quantpulse.lock"
        lock1 = SingleInstanceLock(lock_path=lock_file)
        lock2 = SingleInstanceLock(lock_path=lock_file)

        lock1.acquire()
        try:
            with pytest.raises(SingleInstanceLockError):
                lock2.acquire()
        finally:
            lock1.release()
        assert not lock_file.exists()

        # Stale lockfile with dead PID is cleanly replaced
        lock_file.write_text(json.dumps({"pid": 999_999}), encoding="utf-8")
        lock2.acquire()
        try:
            assert lock_file.is_file()
        finally:
            lock2.release()


class TestGrowwConnectPortAndScreenerMtfFixes:
    """Verify P1/P2 fixes: custom bind_port allowlist, TOTP connect, tf_score & backfill."""

    def test_custom_bind_port_loopback_allowlist(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "bind_port", 9100)
        monkeypatch.setattr(settings.alerts, "desktop_enabled", settings.alerts.desktop_enabled)
        client = TestClient(create_app(), base_url="http://127.0.0.1:9100")
        sess = client.get("/api/v1/system/session", headers={"Host": "127.0.0.1:9100"})
        assert sess.status_code == 200
        csrf = sess.json()["csrf_token"]
        put_ok = client.put(
            "/api/v1/system/settings",
            json={"desktop_alerts_enabled": True},
            headers={
                "Host": "127.0.0.1:9100",
                "Origin": "http://127.0.0.1:9100",
                "X-QuantPulse-Token": csrf,
            },
        )
        assert put_ok.status_code == 200

    def test_credentials_totp_connect_backfill_and_3tf_score(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        app = create_app()
        runtime = app.state.runtime
        runtime.credentials = CredentialService(backend=InMemoryCredentialBackend())

        async def _fake_connect(
            *, force_refresh: bool = False, sync_instruments: bool = True
        ) -> dict[str, object]:
            runtime.broker_mode = "GROWW"
            runtime.broker_connected = True
            runtime.broker_auth_status = "AUTHENTICATED_FRESH"
            runtime.broker_auth_error = None
            runtime.instruments_count = 1
            runtime.adapter = MockBrokerAdapter(
                instruments=[
                    InstrumentRecord("NSE-INFY", "NSE", "CASH", "INFY", "1594")
                ],
            )
            runtime.refresh_credential_status()
            return runtime.get_broker_status()

        monkeypatch.setattr(runtime, "connect_groww", _fake_connect)

        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            csrf = client.get("/api/v1/system/session").json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

            # Save TOTP-only credentials (without api_secret) -> succeeds & connects
            saved = client.post(
                "/api/v1/system/credentials",
                json={"groww_api_key": "k_test", "groww_totp_secret": "JBSWY3DPEHPK3PXP"},
                headers=headers,
            )
            assert saved.status_code == 200
            assert saved.json()["broker_connected"] is True
            health = client.get("/api/v1/system/health").json()
            assert health["credentials_status"]["has_groww_totp_secret"] is True
            assert "k_test" not in json.dumps(health)

            # Backfill stores mocked Groww candles into Parquet
            bf = client.post(
                "/api/v1/screener/backfill",
                json={
                    "symbols": ["INFY"],
                    "exchange": "NSE",
                    "segment": "CASH",
                    "intervals": ["1D"],
                    "lookback_days": 30,
                },
                headers=headers,
            )
            assert bf.status_code == 200
            assert bf.json()["total_bars_saved"] >= 29

            # Populate 1M, 1W, 1D bullish series ending at common end_dt (causal HTF <= exec)
            end_dt = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
            for iv, step in (
                ("1M", timedelta(days=30)),
                ("1W", timedelta(days=7)),
                ("1D", timedelta(days=1)),
            ):
                n = 65
                closes_t = [end_dt - step * (n - 1 - idx) for idx in range(n)]
                opens = [ct - step for ct in closes_t]
                closes = np.linspace(100.0, 220.0, n)
                df = pd.DataFrame(
                    {
                        "bar_open_time": opens,
                        "bar_close_time": closes_t,
                        "open": closes - 1.0,
                        "high": closes + 2.0,
                        "low": closes - 2.0,
                        "close": closes,
                        "volume": [25_000] * n,
                        "oi": [None] * n,
                        "is_closed": [True] * n,
                        "source": ["GROWW_HIST"] * n,
                    }
                )
                write_candles(df, "NSE", "CASH", iv, "TCS")

            scan = client.post(
                "/api/v1/screener/scan",
                json={
                    "symbols": ["TCS"],
                    "exchange": "NSE",
                    "segment": "CASH",
                    "style_profile": "positional",
                    "directions": ["LONG"],
                },
                headers=headers,
            )
            assert scan.status_code == 200
            rows = scan.json()["signals"]
            assert len(rows) == 1
            assert rows[0]["tf_score"] == 3
