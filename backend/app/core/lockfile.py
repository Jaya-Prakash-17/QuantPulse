"""Single-instance PID lockfile guard (SEC-007).

Prevents two QuantPulse instances from corrupting SQLite/Parquet files or
double-minting Groww daily tokens. Cleans up stale lockfiles left by crashed
processes whose PID is no longer alive.
"""

from __future__ import annotations

import contextlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import psutil

from backend.app.core.config import REPO_ROOT, settings


class SingleInstanceLockError(RuntimeError):
    """Raised when an active QuantPulse process already holds the lockfile."""


class SingleInstanceLock:
    """Atomic PID lockfile at ``data/quantpulse.lock`` (SEC-007)."""

    def __init__(self, lock_path: Path | None = None) -> None:
        self._path = lock_path or (
            REPO_ROOT / settings.storage.data_dir / "quantpulse.lock"
        )
        self._acquired = False

    @property
    def path(self) -> Path:
        return self._path

    def acquire(self) -> None:
        """Acquire lockfile exclusively or raise SingleInstanceLockError."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(
                    str(self._path),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
                try:
                    payload = json.dumps(
                        {"pid": os.getpid(), "started_at_utc": datetime.now(UTC).isoformat()}
                    )
                    os.write(fd, payload.encode("utf-8"))
                finally:
                    os.close(fd)
                self._acquired = True
                return
            except FileExistsError as exc:
                if self._is_existing_pid_alive():
                    raise SingleInstanceLockError(
                        f"QuantPulse lockfile already held by active process at {self._path}"
                    ) from exc
                # Stale lock from a crashed process — remove and retry once
                with contextlib.suppress(OSError):
                    self._path.unlink(missing_ok=True)
        raise SingleInstanceLockError(f"Failed to acquire lockfile at {self._path}")

    def _is_existing_pid_alive(self) -> bool:
        try:
            raw = self._path.read_text(encoding="utf-8")
            data = json.loads(raw)
            pid = int(data["pid"])
            return pid > 0 and psutil.pid_exists(pid)
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def release(self) -> None:
        """Remove lockfile only if owned by the current PID."""
        if not self._acquired:
            return
        try:
            if self._path.is_file():
                raw = self._path.read_text(encoding="utf-8")
                data = json.loads(raw)
                if int(data.get("pid", -1)) == os.getpid():
                    self._path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            self._acquired = False
