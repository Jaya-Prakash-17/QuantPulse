"""Cross-platform launcher readiness & browser-open helper (ARCH-001)."""

from __future__ import annotations

import socket
import time
import webbrowser
from collections.abc import Callable


def wait_for_port(
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    timeout_sec: float = 15.0,
    poll_interval_sec: float = 0.25,
) -> bool:
    """Poll loopback TCP port until listening or timeout elapses."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(poll_interval_sec)
    return False


def wait_and_open_browser(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    timeout_sec: float = 15.0,
    open_fn: Callable[[str], bool] = webbrowser.open,
) -> bool:
    """Wait until QuantPulse HTTP loopback is reachable, then open local UI URL."""
    if not wait_for_port(host=host, port=port, timeout_sec=timeout_sec):
        return False
    return bool(open_fn(f"http://{host}:{port}"))


if __name__ == "__main__":
    wait_and_open_browser()
