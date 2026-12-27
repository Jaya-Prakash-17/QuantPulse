"""Regression & performance tests for QuantPulse V2.8.1."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import pytest

from backend.app.core.config import settings
from backend.app.core.exceptions import StorageCapExceededError
from backend.app.storage import options_store as os_mod
from backend.app.storage import storage_guard as sg


def test_storage_guard_ttl_cache_invalidate_and_dir_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dir_a = tmp_path / "repo_a"
    dir_b = tmp_path / "repo_b"
    (dir_a / "data").mkdir(parents=True)
    (dir_b / "data").mkdir(parents=True)
    (dir_a / "data" / "a.bin").write_bytes(b"x" * 1000)
    (dir_b / "data" / "b.bin").write_bytes(b"y" * 2500)

    monkeypatch.setattr(settings.storage, "data_dir", "data")
    monkeypatch.setattr(sg, "REPO_ROOT", dir_a)
    sg.invalidate_storage_cache()

    scan_calls = 0
    orig_scan = sg._scan_dir_size_bytes

    def counting_scan(p: Path) -> int:
        nonlocal scan_calls
        scan_calls += 1
        return orig_scan(p)

    monkeypatch.setattr(sg, "_scan_dir_size_bytes", counting_scan)

    assert sg.get_data_dir_size_bytes() == 1000
    assert scan_calls == 1

    # Second call within TTL hits cache (no extra directory walk)
    assert sg.get_data_dir_size_bytes() == 1000
    assert scan_calls == 1

    # Swapping REPO_ROOT isolates cache key cleanly
    monkeypatch.setattr(sg, "REPO_ROOT", dir_b)
    assert sg.get_data_dir_size_bytes() == 2500
    assert scan_calls == 2

    # Mutating dir_b inside TTL is picked up after invalidate_storage_cache()
    (dir_b / "data" / "c.bin").write_bytes(b"z" * 500)
    assert sg.get_data_dir_size_bytes() == 2500
    assert scan_calls == 2

    sg.invalidate_storage_cache()
    assert sg.get_data_dir_size_bytes() == 3000
    assert scan_calls == 3


def test_record_written_bytes_near_cap_triggers_fresh_scan_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True)
    # Seed a tiny file first, then set cap to 1 MB
    (data_root / "seed.bin").write_bytes(b"a" * 100_000)

    monkeypatch.setattr(settings.storage, "data_dir", "data")
    monkeypatch.setattr(settings.storage, "data_storage_cap_gb", 0.001)  # ~1.07 MB cap
    monkeypatch.setattr(sg, "REPO_ROOT", tmp_path)
    sg.invalidate_storage_cache()

    scan_calls = 0
    orig_scan = sg._scan_dir_size_bytes

    def counting_scan(p: Path) -> int:
        nonlocal scan_calls
        scan_calls += 1
        return orig_scan(p)

    monkeypatch.setattr(sg, "_scan_dir_size_bytes", counting_scan)

    # Healthy initial check populates cache (1 scan)
    sg.check_storage_budget()
    assert scan_calls == 1

    # Small delta below 95% threshold avoids re-scan
    sg.record_written_bytes(100_000)
    sg.check_storage_budget()
    assert scan_calls == 1

    # Actual file crosses cap while delta pushes >= 95% -> forces fresh scan and raises
    cap_bytes = int(settings.storage.data_storage_cap_gb * 1024 * 1024 * 1024)
    (data_root / "big.bin").write_bytes(b"b" * (cap_bytes + 50_000))
    sg.record_written_bytes(cap_bytes)

    with pytest.raises(StorageCapExceededError, match="storage cap"):
        sg.check_storage_budget()
    assert scan_calls == 2


def test_options_coverage_uses_footer_stats_and_invalidates_on_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opt_root = tmp_path / "options"
    monkeypatch.setattr(os_mod, "_options_dir", lambda: opt_root)
    monkeypatch.setattr(sg, "REPO_ROOT", tmp_path)
    os_mod.clear_options_cache()
    sg.invalidate_storage_cache()

    df1 = pd.DataFrame(
        [
            {
                "snapshot_date": "2026-12-20",
                "symbol": "RELIANCE",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": 1300.0,
                "option_type": "CE",
                "open": 40.0,
                "high": 42.0,
                "low": 38.0,
                "close": 41.0,
                "settle_price": 41.0,
                "oi": 500000,
                "volume": 100000,
                "volume_contracts": 200,
                "lot_size": 500,
            }
        ]
    )
    os_mod.append_options_history("RELIANCE", df1)

    # Ensure ParquetFile.read() is NOT invoked when footer row-group stats are present
    def fail_if_read(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Footer stats should avoid calling ParquetFile.read()")

    monkeypatch.setattr(pq.ParquetFile, "read", fail_if_read)

    cov1 = os_mod.get_options_history_coverage()
    assert cov1["symbols_count"] == 1
    assert cov1["total_rows"] == 1
    assert cov1["min_date"] == "2026-12-20"
    assert cov1["max_date"] == "2026-12-20"
    assert cov1["total_size_mb"] >= 0.0

    # TTL cache returns identical result without re-opening ParquetFile
    def fail_if_open(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Expected TTL cache hit on get_options_history_coverage()")

    orig_pf = pq.ParquetFile
    monkeypatch.setattr(pq, "ParquetFile", fail_if_open)
    cov_cached = os_mod.get_options_history_coverage()
    assert cov_cached == cov1

    # Appending new date invalidates coverage cache and updates bounds cleanly
    monkeypatch.setattr(pq, "ParquetFile", orig_pf)
    df2 = df1.copy()
    df2["snapshot_date"] = "2026-12-24"
    os_mod.append_options_history("RELIANCE", df2)

    cov2 = os_mod.get_options_history_coverage()
    assert cov2["symbols_count"] == 1
    assert cov2["total_rows"] == 2
    assert cov2["min_date"] == "2026-12-20"
    assert cov2["max_date"] == "2026-12-24"
