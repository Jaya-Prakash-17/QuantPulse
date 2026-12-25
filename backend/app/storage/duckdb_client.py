"""DuckDB client — connection factory with enforced memory/thread pragmas.

ARCH-005: live_limit_mb=256, threads=2 for screening; backtest_limit_mb=512
           for isolated backtest workers only.
Single Responsibility: DuckDB connection lifecycle and pragma enforcement.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
from collections.abc import Generator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path

import duckdb

from backend.app.core.config import settings

logger = logging.getLogger(__name__)

_SAFE_VIEW_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_THREAD_LOCAL_LIVE = threading.local()


class DuckDBMode(str, Enum):
    """Workload mode determines memory cap (ARCH-005)."""

    LIVE = "live"          # 256 MB default — screening, charting, queries
    BACKTEST = "backtest"  # 512 MB burst — isolated backtest/MC worker only


def _apply_pragmas(conn: duckdb.DuckDBPyConnection, mode: DuckDBMode) -> None:
    """Apply mandatory memory and thread pragmas per ARCH-005."""
    limit_mb = (
        settings.duckdb.live_limit_mb
        if mode == DuckDBMode.LIVE
        else settings.duckdb.backtest_limit_mb
    )
    threads = settings.duckdb.threads
    conn.execute(f"SET memory_limit='{limit_mb}MB'")
    conn.execute(f"SET threads={threads}")
    logger.debug("DuckDB pragmas: memory_limit=%dMB, threads=%d", limit_mb, threads)


def get_connection(
    *,
    mode: DuckDBMode = DuckDBMode.LIVE,
    database: str = ":memory:",
) -> duckdb.DuckDBPyConnection:
    """Create a new DuckDB connection with enforced pragmas.

    Parameters
    ----------
    mode:
        LIVE (256 MB) or BACKTEST (512 MB burst). See ARCH-005.
    database:
        Path to a persistent database file or ":memory:" for in-memory.

    Returns
    -------
    A DuckDB connection with memory_limit and threads already set.
    """
    conn = duckdb.connect(database=database)
    _apply_pragmas(conn, mode)
    return conn


@contextmanager
def duckdb_connection(
    *,
    mode: DuckDBMode = DuckDBMode.LIVE,
    database: str = ":memory:",
) -> Generator[duckdb.DuckDBPyConnection, None, None]:
    """Context manager wrapping get_connection with auto-close."""
    conn = get_connection(mode=mode, database=database)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def shared_live_connection() -> Generator[duckdb.DuckDBPyConnection, None, None]:
    """Yield a reusable thread-local LIVE DuckDB connection (ARCH-005).

    Avoids per-request ``duckdb.connect(':memory:')`` startup overhead on hot
    read-only Parquet queries (e.g. Chart Inspector) while guaranteeing zero
    cross-thread sharing and enforcing LIVE memory/thread pragmas.
    """
    desired_cfg = (settings.duckdb.live_limit_mb, settings.duckdb.threads)
    cached: tuple[duckdb.DuckDBPyConnection, tuple[int, int]] | None = getattr(
        _THREAD_LOCAL_LIVE, "entry", None
    )
    if cached is None or cached[1] != desired_cfg:
        if cached is not None:
            with contextlib.suppress(Exception):
                cached[0].close()
        conn = get_connection(mode=DuckDBMode.LIVE, database=":memory:")
        _THREAD_LOCAL_LIVE.entry = (conn, desired_cfg)
    else:
        conn = cached[0]

    try:
        yield conn
    except Exception:
        _THREAD_LOCAL_LIVE.entry = None
        with contextlib.suppress(Exception):
            conn.close()
        raise


def register_parquet_view(
    conn: duckdb.DuckDBPyConnection,
    view_name: str,
    parquet_path: Path | str,
) -> None:
    """Register a Parquet file as a DuckDB view for querying.

    Parameters
    ----------
    conn: Active DuckDB connection.
    view_name: SQL-safe identifier matching ``^[A-Za-z_][A-Za-z0-9_]{0,63}$``.
    parquet_path: Path to a ``.parquet`` file.
    """
    if not _SAFE_VIEW_RE.fullmatch(view_name):
        raise ValueError(f"Unsafe DuckDB view name: {view_name!r}")

    path_str = str(Path(parquet_path).resolve()).replace("'", "''")
    conn.execute(
        f"CREATE OR REPLACE VIEW {view_name} AS "
        f"SELECT * FROM read_parquet('{path_str}')"
    )
