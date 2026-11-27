"""DuckDB client — connection factory with enforced memory/thread pragmas.

ARCH-005: live_limit_mb=256, threads=2 for screening; backtest_limit_mb=512
           for isolated backtest workers only.
Single Responsibility: DuckDB connection lifecycle and pragma enforcement.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Generator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path

import duckdb

from backend.app.core.config import settings

logger = logging.getLogger(__name__)

_SAFE_VIEW_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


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
