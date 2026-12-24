"""SQLAlchemy async engine setup with WAL, FK, write lock, and backup helpers.

ARCH-003: journal_mode=WAL, foreign_keys=ON, busy_timeout=5000ms,
          serialized single-writer policy, and sqlite3.backup hot-snapshots.
Single Responsibility: SQLite connection lifecycle, locking, and backups.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.core.config import REPO_ROOT, settings

logger = logging.getLogger(__name__)

_write_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


def _get_write_lock() -> asyncio.Lock:
    """Return an asyncio.Lock bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    lock = _write_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _write_locks[loop] = lock
    return lock


def _db_file_path() -> Path:
    """Resolve the configured SQLite database file path."""
    db_path = REPO_ROOT / settings.sqlite.db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return db_path


def _db_url() -> str:
    """Build the async SQLite URL from config."""
    return f"sqlite+aiosqlite:///{_db_file_path()}"


def _db_url_sync() -> str:
    """Build the sync SQLite URL for Alembic and testing."""
    return f"sqlite:///{_db_file_path()}"


# ---------------------------------------------------------------------------
# ARCH-003: Enforce SQLite pragmas on every new connection
# ---------------------------------------------------------------------------
@event.listens_for(Engine, "connect")
def _set_sqlite_pragmas(dbapi_conn: Any, connection_record: Any) -> None:
    """Apply WAL, FK, and busy_timeout pragmas on each raw connection."""
    cursor = dbapi_conn.cursor()
    cursor.execute(f"PRAGMA journal_mode={settings.sqlite.journal_mode};")
    fk_val = "ON" if settings.sqlite.foreign_keys else "OFF"
    cursor.execute(f"PRAGMA foreign_keys={fk_val};")
    cursor.execute(f"PRAGMA busy_timeout={settings.sqlite.busy_timeout_ms};")
    cursor.close()
    logger.debug(
        "SQLite pragmas set: journal_mode=%s, foreign_keys=%s, busy_timeout=%d",
        settings.sqlite.journal_mode,
        fk_val,
        settings.sqlite.busy_timeout_ms,
    )


# ---------------------------------------------------------------------------
# Async engine + session factory (single-writer via pool_size=1 + async lock)
# ---------------------------------------------------------------------------
_async_engine: AsyncEngine = create_async_engine(
    _db_url(),
    echo=False,
    pool_size=1,
    max_overflow=0,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    _async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


def get_async_engine() -> AsyncEngine:
    """Return the module-level async engine."""
    return _async_engine


async def get_session() -> AsyncIterator[AsyncSession]:
    """Dependency-injectable read/query async session (for FastAPI Depends)."""
    async with AsyncSessionLocal() as session:
        yield session


@asynccontextmanager
async def write_session(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> AsyncIterator[AsyncSession]:
    """Serialized single-writer async context manager (ARCH-003)."""
    factory = session_factory or AsyncSessionLocal
    lock = _get_write_lock()
    async with lock, factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def backup_sqlite_db(
    *,
    source_db: Path | None = None,
    backup_dir: Path | None = None,
    keep_count: int | None = None,
) -> Path:
    """Create a hot SQLite backup via sqlite3.backup() and prune old snapshots.

    ARCH-003: Retains last ``keep_count`` snapshots (default 7).
    """
    src_path = source_db or _db_file_path()
    if not src_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {src_path}")

    dest_dir = backup_dir or (src_path.parent / "backups")
    dest_dir.mkdir(parents=True, exist_ok=True)
    retain = keep_count if keep_count is not None else settings.sqlite.backup_keep_count

    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    backup_path = dest_dir / f"quantpulse_{stamp}.db"
    tmp_backup = dest_dir / f"quantpulse_{stamp}.db.tmp"

    src_conn = sqlite3.connect(str(src_path))
    dst_conn = sqlite3.connect(str(tmp_backup))
    try:
        src_conn.backup(dst_conn)
    except Exception:
        dst_conn.close()
        src_conn.close()
        tmp_backup.unlink(missing_ok=True)
        raise
    else:
        dst_conn.close()
        src_conn.close()

    try:
        tmp_backup.replace(backup_path)
    except Exception:
        tmp_backup.unlink(missing_ok=True)
        raise

    snapshots = sorted(dest_dir.glob("quantpulse_*.db"))
    if retain >= 0 and len(snapshots) > retain:
        for stale in snapshots[: len(snapshots) - retain]:
            stale.unlink(missing_ok=True)

    logger.info("Created SQLite hot backup at %s", backup_path)
    return backup_path


async def ensure_database_schema(engine: AsyncEngine | None = None) -> None:
    """Create missing SQLite operational tables and columns idempotently on startup."""
    from sqlalchemy import text

    from backend.app.models.tables import Base

    target_engine = engine or _async_engine
    async with target_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        res = await conn.execute(text("PRAGMA table_info(risk_state)"))
        cols = {row[1] for row in res.fetchall()}
        if "react_consecutive_wins" not in cols:
            await conn.execute(
                text(
                    "ALTER TABLE risk_state "
                    "ADD COLUMN react_consecutive_wins INTEGER NOT NULL DEFAULT 0"
                )
            )
