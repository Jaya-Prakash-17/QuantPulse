"""Phase 1 gate tests: DuckDB/Parquet candle lake + SQLite operational store."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command as alembic_command
from alembic.autogenerate import compare_metadata
from alembic.config import Config as AlembicConfig
from alembic.migration import MigrationContext
from backend.app.core.config import REPO_ROOT, settings
from backend.app.core.exceptions import DiskSpaceLowError, StorageCapExceededError
from backend.app.models.database import backup_sqlite_db, write_session
from backend.app.models.tables import Base
from backend.app.storage.csv_importer import (
    import_15m_csv_to_parquet,
    load_15m_csv_to_candle_df,
    resample_15m_to_htf,
)
from backend.app.storage.duckdb_client import (
    DuckDBMode,
    duckdb_connection,
    get_connection,
    register_parquet_view,
)
from backend.app.storage.parquet_store import (
    CANDLE_SCHEMA,
    append_candles,
    parquet_path,
    read_candles,
    write_candles,
)
from backend.app.storage.storage_guard import (
    check_storage_budget,
    get_data_dir_size_bytes,
    get_free_disk_bytes,
    rollup_1m_to_15m,
)


def _make_candle_df(
    n: int = 5,
    start_price: float = 100.0,
    base_time: datetime | None = None,
    step_minutes: int = 1,
) -> pd.DataFrame:
    """Generate a test candle DataFrame matching CANDLE_SCHEMA."""
    start = base_time or datetime(2026, 1, 1, 9, 15, tzinfo=UTC)
    rows = []
    for i in range(n):
        open_px = start_price + i
        high_px = open_px + 1.5
        low_px = open_px - 0.5
        close_px = open_px + 0.8
        open_ts = pd.Timestamp(start) + pd.Timedelta(minutes=i * step_minutes)
        close_ts = open_ts + pd.Timedelta(minutes=step_minutes)
        rows.append(
            {
                "bar_open_time": open_ts,
                "bar_close_time": close_ts,
                "open": open_px,
                "high": high_px,
                "low": low_px,
                "close": close_px,
                "volume": 1000 * (i + 1),
                "oi": None if i % 2 == 0 else 500 * i,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(rows)


def _parse_duckdb_bytes(setting_str: str) -> int:
    """Convert DuckDB human-readable memory_limit string (e.g. '244.1 MiB') to bytes."""
    match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]+)\s*", setting_str)
    assert match is not None, f"Unexpected DuckDB memory_limit format: {setting_str!r}"
    value = float(match.group(1))
    unit = match.group(2)
    multipliers = {
        "B": 1,
        "KB": 1000,
        "MB": 1000**2,
        "GB": 1000**3,
        "KiB": 1024,
        "MiB": 1024**2,
        "GiB": 1024**3,
    }
    assert unit in multipliers, f"Unexpected unit in DuckDB memory_limit: {unit!r}"
    return int(round(value * multipliers[unit]))


@pytest.fixture()
def tmp_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect data/ to a temp directory for isolated Parquet and guard tests."""
    import backend.app.storage.parquet_store as ps
    import backend.app.storage.storage_guard as sg

    monkeypatch.setattr(ps, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sg, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(settings.storage, "data_dir", "data")
    return tmp_path


class TestDuckDBClient:
    """ARCH-005: DuckDB connection with enforced pragmas."""

    def test_live_mode_memory_limit(self) -> None:
        conn = get_connection(mode=DuckDBMode.LIVE)
        result = conn.execute("SELECT current_setting('memory_limit')").fetchone()
        assert result is not None
        limit_bytes = _parse_duckdb_bytes(str(result[0]))
        expected_bytes = settings.duckdb.live_limit_mb * 1000 * 1000
        assert abs(limit_bytes - expected_bytes) <= 1_000_000
        conn.close()

    def test_backtest_mode_memory_limit(self) -> None:
        conn = get_connection(mode=DuckDBMode.BACKTEST)
        result = conn.execute("SELECT current_setting('memory_limit')").fetchone()
        assert result is not None
        limit_bytes = _parse_duckdb_bytes(str(result[0]))
        expected_bytes = settings.duckdb.backtest_limit_mb * 1000 * 1000
        assert abs(limit_bytes - expected_bytes) <= 1_000_000
        conn.close()

    def test_threads_setting(self) -> None:
        conn = get_connection(mode=DuckDBMode.LIVE)
        result = conn.execute("SELECT current_setting('threads')").fetchone()
        assert result is not None
        assert int(result[0]) == 2
        conn.close()

    def test_context_manager_closes(self) -> None:
        with duckdb_connection(mode=DuckDBMode.LIVE) as conn:
            conn.execute("SELECT 1")
        with pytest.raises(duckdb.ConnectionException):
            conn.execute("SELECT 1")

    def test_query_parquet_via_view(self, tmp_data_dir: Path) -> None:
        """DuckDB can register and query a Parquet file as a view."""
        df = _make_candle_df(3)
        pq_path = tmp_data_dir / "test_candles.parquet"
        table = pa.Table.from_pandas(df, schema=CANDLE_SCHEMA, preserve_index=False)
        pq.write_table(table, pq_path, compression="ZSTD")

        with duckdb_connection() as conn:
            register_parquet_view(conn, "test_view", pq_path)
            result = conn.execute("SELECT COUNT(*) FROM test_view").fetchone()
            assert result is not None
            assert result[0] == 3

    def test_register_parquet_view_rejects_unsafe_name(self, tmp_data_dir: Path) -> None:
        """SEC-004: View names with SQL metacharacters are rejected."""
        with duckdb_connection() as conn, pytest.raises(ValueError, match="Unsafe DuckDB view"):
            register_parquet_view(conn, "bad; DROP TABLE x", tmp_data_dir / "x.parquet")


class TestParquetStore:
    """ARCH-004: Atomic Parquet writes with ZSTD compression."""

    def test_round_trip_write_read(self, tmp_data_dir: Path) -> None:
        """Write candles and read them back — columns and values match."""
        df = _make_candle_df(5)
        path = write_candles(df, "NSE", "CASH", "1m", "RELIANCE")
        assert path.exists()
        assert path.suffix == ".parquet"

        result = read_candles("NSE", "CASH", "1m", "RELIANCE")
        assert len(result) == 5
        assert set(result.columns) == {f.name for f in CANDLE_SCHEMA}
        assert result["open"].iloc[0] == pytest.approx(100.0)
        assert result["close"].iloc[0] == pytest.approx(100.8)

    def test_zstd_compression(self, tmp_data_dir: Path) -> None:
        """Written Parquet files use ZSTD compression."""
        df = _make_candle_df(10)
        path = write_candles(df, "NSE", "FNO", "5m", "NIFTY")
        meta = pq.read_metadata(path)
        col = meta.row_group(0).column(0)
        assert "ZSTD" in str(col.compression).upper()

    def test_atomic_write_no_tmp_left(self, tmp_data_dir: Path) -> None:
        """After write, no .parquet.tmp file remains (ARCH-004 atomic rename)."""
        df = _make_candle_df(3)
        path = write_candles(df, "NSE", "CASH", "15m", "TCS")
        tmp = path.with_suffix(".parquet.tmp")
        assert not tmp.exists()

    def test_crash_during_replace_preserves_existing_file(
        self, tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ARCH-004: Crash during os.replace leaves prior Parquet intact & removes .tmp."""
        original = _make_candle_df(3, start_price=100.0)
        path = write_candles(original, "NSE", "CASH", "1m", "HDFCBANK")

        def _boom(src: Path | str, dst: Path | str) -> None:
            raise OSError("Simulated power loss during replace")

        monkeypatch.setattr(os, "replace", _boom)

        new_df = _make_candle_df(3, start_price=500.0)
        with pytest.raises(OSError, match="Simulated power loss"):
            write_candles(new_df, "NSE", "CASH", "1m", "HDFCBANK")

        assert not path.with_suffix(".parquet.tmp").exists()
        restored = read_candles("NSE", "CASH", "1m", "HDFCBANK")
        assert len(restored) == 3
        assert restored["open"].iloc[0] == pytest.approx(100.0)

    def test_partition_path_structure(self) -> None:
        """Canonical path: data/parquet/{exchange}/{segment}/{interval}/{symbol}.parquet."""
        p = parquet_path("NSE", "CASH", "1m", "INFY")
        assert p.parts[-5:] == ("parquet", "NSE", "CASH", "1m", "INFY.parquet")

    def test_path_traversal_rejected(self) -> None:
        """SEC-003: Reject path components containing '..', slashes, or drive letters."""
        for bad in ("..", "a/b", "C:EVIL"):
            with pytest.raises(ValueError, match="Invalid path"):
                parquet_path("NSE", bad, "1m", "EVIL")

    def test_nullable_volume_oi(self, tmp_data_dir: Path) -> None:
        """§2.2: volume and oi are nullable (NULL on provisional live bars)."""
        df = _make_candle_df(2)
        df["volume"] = None
        df["oi"] = None
        df["is_closed"] = False
        df["source"] = "GROWW_LTP_AGG"
        write_candles(df, "NSE", "FNO", "1m", "BANKNIFTY")
        result = read_candles("NSE", "FNO", "1m", "BANKNIFTY")
        assert result["volume"].isna().all()
        assert result["oi"].isna().all()

    def test_append_deduplicates(self, tmp_data_dir: Path) -> None:
        """append_candles de-duplicates on (bar_open_time, bar_close_time)."""
        df1 = _make_candle_df(3)
        write_candles(df1, "NSE", "CASH", "1m", "SBIN")

        df2 = _make_candle_df(3)
        df2["close"] = 999.0
        append_candles(df2, "NSE", "CASH", "1m", "SBIN")

        result = read_candles("NSE", "CASH", "1m", "SBIN")
        assert len(result) == 3
        assert (result["close"] == 999.0).all()

    def test_read_missing_returns_empty(self, tmp_data_dir: Path) -> None:
        """Reading a non-existent symbol returns empty DataFrame."""
        result = read_candles("NSE", "CASH", "1m", "NONEXISTENT")
        assert result.empty
        assert set(result.columns) == {f.name for f in CANDLE_SCHEMA}


class TestStorageGuard:
    """ARCH-004 / ARCH-005: Disk budget enforcement and 90-day 1m->15m roll-up."""

    def test_check_passes_on_healthy_disk(self, tmp_data_dir: Path) -> None:
        check_storage_budget()

    def test_free_disk_is_positive(self) -> None:
        assert get_free_disk_bytes() > 0

    def test_data_dir_size_zero_when_empty(self, tmp_data_dir: Path) -> None:
        assert get_data_dir_size_bytes() == 0

    def test_low_disk_triggers_disk_space_low_error(
        self, tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ARCH-004: Low-disk condition halts writes with DiskSpaceLowError."""
        import backend.app.storage.storage_guard as sg

        monkeypatch.setattr(sg, "get_free_disk_bytes", lambda: 100 * 1024 * 1024)
        with pytest.raises(DiskSpaceLowError, match="safety margin"):
            write_candles(_make_candle_df(2), "NSE", "CASH", "1m", "ITC")

    def test_storage_cap_triggers_cap_exceeded_error(
        self, tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ARCH-004: Exceeding data/ storage cap halts writes."""
        import backend.app.storage.storage_guard as sg

        monkeypatch.setattr(sg, "get_data_dir_size_bytes", lambda: 3 * 1024**3)
        with pytest.raises(StorageCapExceededError, match="storage cap"):
            check_storage_budget()

    def test_rollup_1m_to_15m_after_90_days(self, tmp_data_dir: Path) -> None:
        """Phase 1: Closed 1m bars older than 90d roll up into 15m; recent 1m stays."""
        now_utc = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
        old_start = now_utc - timedelta(days=95)
        old_start = old_start.replace(hour=3, minute=45, second=0, microsecond=0)
        recent_start = now_utc - timedelta(days=5)
        recent_start = recent_start.replace(hour=3, minute=45, second=0, microsecond=0)

        old_bars = _make_candle_df(15, start_price=100.0, base_time=old_start)
        recent_bars = _make_candle_df(4, start_price=200.0, base_time=recent_start)
        combined = pd.concat([old_bars, recent_bars], ignore_index=True)
        write_candles(combined, "NSE", "CASH", "1m", "LT")

        stats = rollup_1m_to_15m(now_utc=now_utc)
        assert stats.files_scanned == 1
        assert stats.rows_rolled_up == 15
        assert stats.rows_remaining_1m == 4

        rem_1m = read_candles("NSE", "CASH", "1m", "LT")
        assert len(rem_1m) == 4
        assert rem_1m["open"].iloc[0] == pytest.approx(200.0)

        rolled_15m = read_candles("NSE", "CASH", "15m", "LT")
        assert len(rolled_15m) == 1
        assert rolled_15m["open"].iloc[0] == pytest.approx(100.0)
        assert rolled_15m["high"].iloc[0] == pytest.approx(115.5)
        assert rolled_15m["low"].iloc[0] == pytest.approx(99.5)
        assert rolled_15m["close"].iloc[0] == pytest.approx(114.8)
        assert rolled_15m["volume"].iloc[0] == sum(1000 * (i + 1) for i in range(15))


class TestSQLiteOperationalStore:
    """ARCH-003: SQLite WAL, FK enforcement, Alembic migrations, lock & backup."""

    @pytest.fixture()
    def migrated_db(self, tmp_path: Path):
        """Run Alembic upgrade head against an isolated SQLite DB."""
        db_path = tmp_path / "test_alembic.db"
        alembic_cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

        alembic_command.upgrade(alembic_cfg, "head")
        engine = create_engine(f"sqlite:///{db_path}")
        return db_path, engine

    def test_alembic_creates_all_8_tables_with_zero_drift(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """Alembic upgrade head creates all 8 tables matching ORM Base.metadata."""
        _, engine = migrated_db
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        expected = {
            "watchlists",
            "instruments",
            "strategy_configs",
            "screener_signals",
            "paper_trades",
            "risk_state",
            "risk_audit_log",
            "backtest_runs",
        }
        assert expected.issubset(tables), f"Missing tables: {expected - tables}"

        with engine.connect() as conn:
            mc = MigrationContext.configure(conn)
            diff = compare_metadata(mc, Base.metadata)
            assert diff == [], f"Schema drift between Alembic and ORM models: {diff}"

    def test_wal_fk_and_busy_timeout_via_listener(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """ARCH-003: Engine connect event listener applies WAL, FK=ON, busy_timeout=5000."""
        _, engine = migrated_db
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar_one().upper() == "WAL"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            assert conn.execute(text("PRAGMA busy_timeout")).scalar_one() == 5000

    def test_fk_constraint_rejects_orphan(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """ARCH-003: Inserting a paper_trade with invalid signal_id raises IntegrityError."""
        _, engine = migrated_db
        with engine.connect() as conn, pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO paper_trades "
                    "(signal_id, symbol, segment, strategy_key, style_profile, "
                    "direction, order_type, behavior_penalty, status) "
                    "VALUES (99999, 'RELIANCE', 'CASH', 'sahil_5param', 'swing', "
                    "'LONG', 'BUY_STOP', 0, 'PENDING')"
                )
            )
            conn.commit()

    def test_risk_state_composite_pk(self, migrated_db) -> None:  # type: ignore[no-untyped-def]
        """risk_state has composite PK on (strategy_key, style_profile)."""
        _, engine = migrated_db
        pk_cols = inspect(engine).get_pk_constraint("risk_state")
        assert set(pk_cols["constrained_columns"]) == {"strategy_key", "style_profile"}

    def test_instruments_pk_is_groww_symbol(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """instruments PK is groww_symbol."""
        _, engine = migrated_db
        pk_cols = inspect(engine).get_pk_constraint("instruments")
        assert pk_cols["constrained_columns"] == ["groww_symbol"]

    def test_insert_and_read_watchlist_with_server_default(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """SQL INSERT omitting created_at succeeds via server_default."""
        _, engine = migrated_db
        with engine.connect() as conn:
            conn.execute(
                text(
                    "INSERT INTO watchlists (name, segment, symbols_json) "
                    "VALUES ('FNO_Core', 'FNO', '[\"NIFTY\", \"BANKNIFTY\"]')"
                )
            )
            conn.commit()
            result = conn.execute(
                text("SELECT name, segment, created_at FROM watchlists WHERE name='FNO_Core'")
            ).fetchone()
            assert result is not None
            assert result[0] == "FNO_Core"
            assert result[1] == "FNO"
            assert result[2] is not None

    def test_strategy_config_unique_constraint(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """strategy_configs enforces unique (strategy_key, style_profile)."""
        _, engine = migrated_db
        stmt = text(
            "INSERT INTO strategy_configs (strategy_key, style_profile, params_json, is_active) "
            "VALUES ('sahil_5param', 'swing', '{}', 1)"
        )
        with engine.connect() as conn:
            conn.execute(stmt)
            conn.commit()
            with pytest.raises(IntegrityError):
                conn.execute(stmt)
                conn.commit()

    async def test_concurrent_async_writes_with_write_session(
        self, migrated_db
    ) -> None:  # type: ignore[no-untyped-def]
        """ARCH-003: Serialized async write_session prevents database-is-locked errors."""
        db_path, _ = migrated_db
        async_eng = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", pool_size=1, max_overflow=0
        )
        session_factory = async_sessionmaker(
            async_eng, class_=AsyncSession, expire_on_commit=False
        )

        async def _insert_watchlist(idx: int) -> None:
            async with write_session(session_factory) as session:
                await session.execute(
                    text(
                        "INSERT INTO watchlists (name, segment, symbols_json) "
                        "VALUES (:name, 'CASH', '[]')"
                    ),
                    {"name": f"WL_{idx}"},
                )

        try:
            await asyncio.gather(*[_insert_watchlist(i) for i in range(10)])
            async with session_factory() as reader:
                count = (
                    await reader.execute(text("SELECT COUNT(*) FROM watchlists"))
                ).scalar_one()
                assert count == 10
        finally:
            await async_eng.dispose()

    def test_sqlite_hot_backup_and_retention(
        self, migrated_db, tmp_path: Path
    ) -> None:  # type: ignore[no-untyped-def]
        """ARCH-003: sqlite3.backup produces readable snapshot & retains last N copies."""
        db_path, engine = migrated_db
        with engine.connect() as conn:
            conn.execute(
                text(
                    "INSERT INTO watchlists (name, segment, symbols_json) "
                    "VALUES ('BACKUP_TEST', 'CASH', '[]')"
                )
            )
            conn.commit()
        engine.dispose()

        backup_dir = tmp_path / "backups"
        created = [
            backup_sqlite_db(source_db=db_path, backup_dir=backup_dir, keep_count=3)
            for _ in range(5)
        ]
        snapshots = sorted(backup_dir.glob("quantpulse_*.db"))
        assert len(snapshots) == 3
        assert snapshots[-1] == created[-1]

        with sqlite3.connect(str(snapshots[-1])) as conn:
            row = conn.execute(
                "SELECT name FROM watchlists WHERE name='BACKUP_TEST'"
            ).fetchone()
            assert row == ("BACKUP_TEST",)


class TestReadOnlySpotCsvImporter:
    """Verify read-only 15m CSV normalization, session filter, zero-vol NULL, and HTF rollup."""

    def test_import_filters_out_of_hours_nulls_zero_volume_and_resamples_ist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        src_csv = tmp_path / "NIFTY_15m.csv"
        src_csv.write_text(
            "datetime,open,high,low,close,volume\n"
            "2026-01-01 09:00:00,24000,24000,24000,24000,0\n"
            "2026-01-01 09:15:00,24010,24030,24000,24020,0\n"
            "2026-01-01 09:30:00,24020,24040,24015,24035,0\n"
            "2026-01-01 10:15:00,24035,24060,24030,24055,0\n"
            "2026-01-01 15:15:00,24055,24075,24050,24070,0\n"
            "2026-01-01 15:45:00,24070,24070,24070,24070,0\n",
            encoding="utf-8",
        )

        df_15m = load_15m_csv_to_candle_df(src_csv)
        assert len(df_15m) == 4  # excludes 09:00 and 15:45
        assert df_15m["volume"].isna().all()  # all-zero spot volume -> pd.NA
        assert df_15m["oi"].isna().all()
        assert df_15m["is_closed"].all()

        df_1h = resample_15m_to_htf(df_15m, "1H")
        assert len(df_1h) == 3  # 09:15, 10:15, 15:15 IST buckets
        assert df_1h["open"].iloc[0] == 24010.0
        assert df_1h["high"].iloc[0] == 24040.0
        assert df_1h["close"].iloc[0] == 24035.0
        assert df_1h["volume"].isna().all()

        results = import_15m_csv_to_parquet(
            csv_path=src_csv,
            targets=[("NSE", "FNO", "NIFTY"), ("NSE", "CASH", "NIFTY")],
        )
        assert len(results) == 2
        assert results[0].counts_by_interval == {
            "15m": 4,
            "1H": 3,
            "1D": 1,
            "1W": 1,
            "1M": 1,
        }
        assert read_candles("NSE", "FNO", "1D", "NIFTY")["close"].iloc[-1] == 24070.0
        assert read_candles("NSE", "CASH", "1H", "NIFTY")["high"].iloc[0] == 24040.0
