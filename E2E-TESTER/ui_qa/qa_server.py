"""Isolated QA FastAPI server for Pillar 4 (port 8017, temp SQLite copy).

NEVER touches live data/quantpulse.db, lockfile, or live broker connections.
Reads real Parquet lake strictly read-only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TEMP_DB = Path(os.environ["QP_QA_TEMP_DB"]).resolve()
QA_PORT = int(os.environ.get("QP_QA_PORT", "8017"))

# Patch settings & SQLAlchemy engine to point strictly at TEMP_DB inside E2E-TESTER/tmp/
from backend.app.core.config import settings  # noqa: E402
from backend.app.models import database as db_mod  # noqa: E402

settings.bind_port = QA_PORT
rel_tmp = str(TEMP_DB.relative_to(REPO_ROOT)).replace("\\", "/")
settings.sqlite.db_path = rel_tmp

qa_engine = create_async_engine(
    f"sqlite+aiosqlite:///{TEMP_DB}",
    echo=False,
    pool_size=1,
    max_overflow=0,
    pool_pre_ping=True,
)
db_mod._async_engine = qa_engine
db_mod.AsyncSessionLocal = async_sessionmaker(
    qa_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Also redirect SQLite sync helpers in routers if they read db_mod._db_file_path
from backend.app.main import create_app  # noqa: E402

app = create_app(
    enable_lockfile=False,
    configure_file_logging=False,
    frontend_dist_dir=REPO_ROOT / "frontend" / "dist",
    auto_connect_broker=False,
    reconcile_paper_on_startup=False,
)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=QA_PORT, workers=1, log_level="warning")
