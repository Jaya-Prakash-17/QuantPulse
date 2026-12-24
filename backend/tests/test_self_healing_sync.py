"""Part 4 tests: Synthetic 5:1 Split Drift Auto-Heal, 50% Cliff Canary & Screener Block."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import settings
from backend.app.main import create_app
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.parquet_store import read_candles, write_candles
from backend.data.corporate_actions import (
    CorporateActionRecord,
    get_corporate_actions,
    get_split_suspect_symbols,
    load_overrides_csv,
    upsert_corporate_actions,
)
from backend.data.heal_engine import _repair_yahoo_calendar_cutoff_glitches
from scripts.audit_db_consistency import run_db_audit
from scripts.daily_sync import sync_single_symbol


def _build_bars(
    n: int,
    *,
    start_dt: date = date(2026, 9, 1),
    start_price: float = 500.0,
    step: float = 1.0,
    divisor: float = 1.0,
    corrupt_last_divisor: float = 1.0,
    source: str = "NSE_BHAVCOPY_EOD",
) -> pd.DataFrame:
    rows = []
    px = start_price
    cur_dt = start_dt
    count = 0
    while count < n:
        if cur_dt.weekday() < 5:
            o = px / divisor
            c = (px + step) / divisor
            h = max(o, c) + (2.0 / divisor)
            lo = min(o, c) - (1.5 / divisor)
            vol = int(100_000 * divisor)
            if count == n - 1 and corrupt_last_divisor != 1.0:
                o /= corrupt_last_divisor
                h /= corrupt_last_divisor
                lo /= corrupt_last_divisor
                c /= corrupt_last_divisor
                vol = int(vol * corrupt_last_divisor)
            t_open = datetime.combine(cur_dt, datetime.min.time(), tzinfo=UTC) + timedelta(
                hours=3, minutes=45
            )
            rows.append(
                {
                    "bar_open_time": t_open,
                    "bar_close_time": t_open + timedelta(hours=6, minutes=15),
                    "open": round(o, 4),
                    "high": round(h, 4),
                    "low": round(lo, 4),
                    "close": round(c, 4),
                    "volume": vol,
                    "oi": pd.NA,
                    "is_closed": True,
                    "source": source,
                }
            )
            px += step
            count += 1
        cur_dt += timedelta(days=1)
    return pd.DataFrame(rows)


class _FakeFetcher:
    def __init__(
        self, frames_by_iv: dict[str, pd.DataFrame], provider_name: str = "YFINANCE_HIST"
    ) -> None:
        self._frames = frames_by_iv
        self.provider_name = provider_name

    def fetch_history(
        self,
        *,
        symbol: str,
        interval: str,
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        df = self._frames.get(interval, pd.DataFrame()).copy()
        if df.empty:
            return df
        dates = pd.to_datetime(df["bar_open_time"], utc=True).dt.date
        return df[(dates >= start_date) & (dates <= end_date)].reset_index(drop=True)


class TestSelfHealingSyncAndCanary:
    def test_synthetic_5_to_1_split_triggers_overlap_drift_and_auto_heals(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        db_file = tmp_path / "data" / "quantpulse.db"
        monkeypatch.setattr(settings.sqlite, "db_path", str(db_file))

        # 60 bars pre-split (~500 -> ~559), with the last bar corrupted by an unadjusted 5:1 split
        corrupt_df = _build_bars(60, start_price=500.0, step=1.0, corrupt_last_divisor=5.0)
        for seg in ("FNO", "CASH"):
            write_candles(corrupt_df, "NSE", seg, "1D", "CANBK")

        # Provider now returns clean split-adjusted history (divided by 5 across all 61 days)
        adjusted_1d = _build_bars(
            61, start_price=500.0, step=1.0, divisor=5.0, source="YFINANCE_HIST"
        )
        split_ex_dt = pd.to_datetime(corrupt_df["bar_open_time"].iloc[-1], utc=True).date()
        end_dt = pd.to_datetime(adjusted_1d["bar_open_time"].iloc[-1], utc=True).date()

        fake_fetcher = _FakeFetcher({"1D": adjusted_1d, "1H": pd.DataFrame()})
        fake_splits = pd.Series([5.0], index=pd.to_datetime([split_ex_dt.isoformat()]))

        def _ticker_factory(_yf_sym: str) -> object:
            return SimpleNamespace(splits=fake_splits)

        result = sync_single_symbol(
            "CANBK",
            fetcher=fake_fetcher,
            ticker_factory=_ticker_factory,
            end_date=end_dt,
            backfill_start_date=date(2026, 9, 1),
            include_1h=False,
            db_path=db_file,
        )

        assert result["outcome"] == "AUTO_HEALED_SPLIT"
        assert float(result["pct_shift"]) > 2.0

        # Verify SQLite corporate_actions ledger recorded and marked applied
        cas = get_corporate_actions(symbol="CANBK", db_path=db_file)
        assert len(cas) == 1
        assert cas[0].ex_date == split_ex_dt
        assert cas[0].factor == pytest.approx(5.0)
        assert cas[0].applied_to_db is True

        # Verify SQLite sync_events logged AUTO_HEALED_SPLIT
        with sqlite3.connect(str(db_file)) as conn:
            ev = conn.execute(
                "SELECT symbol, event_type FROM sync_events ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert ev == ("CANBK", "AUTO_HEALED_SPLIT")

        # Verify zero cliffs in healed FNO & CASH 1D/1W/1M partitions + FNO==CASH parity
        healed_fno = read_candles("NSE", "FNO", "1D", "CANBK")
        healed_cash = read_candles("NSE", "CASH", "1D", "CANBK")
        assert len(healed_fno) == 61
        assert len(healed_cash) == 61
        assert float(healed_fno["close"].iloc[-1]) == pytest.approx(
            float(healed_cash["close"].iloc[-1])
        )
        assert not read_candles("NSE", "FNO", "1W", "CANBK").empty
        assert not read_candles("NSE", "FNO", "1M", "CANBK").empty

        audit = run_db_audit(
            symbols=["CANBK"],
            db_path=db_file,
            report_dir=tmp_path / "data" / "reports",
        )
        assert audit["failed_symbols"] == 0

    def test_cliff_canary_marks_split_suspect_and_blocks_mtf_screener(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        db_file = tmp_path / "data" / "quantpulse.db"
        monkeypatch.setattr(settings.sqlite, "db_path", str(db_file))

        # 60 existing clean bars (last bar close ~560)
        base_df = _build_bars(60, start_price=500.0, step=1.0)
        for seg in ("FNO", "CASH"):
            write_candles(base_df, "NSE", seg, "1D", "BOSCHLTD")
            write_candles(resample_1d_to_htf(base_df, "1W"), "NSE", seg, "1W", "BOSCHLTD")
            write_candles(resample_1d_to_htf(base_df, "1M"), "NSE", seg, "1M", "BOSCHLTD")

        # Provider lags: overlap bars match 100%, but TODAY opens 50% lower (~280)
        lagged_df = _build_bars(61, start_price=500.0, step=1.0, corrupt_last_divisor=2.0)
        end_dt = pd.to_datetime(lagged_df["bar_open_time"].iloc[-1], utc=True).date()

        res = sync_single_symbol(
            "BOSCHLTD",
            fetcher=_FakeFetcher({"1D": lagged_df}),
            end_date=end_dt,
            include_1h=False,
            db_path=db_file,
        )
        assert res["outcome"] == "CORP_ACTION_PENDING"
        assert "BOSCHLTD" in get_split_suspect_symbols(db_path=db_file)

        # Verify FastAPI /screener/scan blocks BOSCHLTD & /system/health surfaces quarantine
        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]
        headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

        scan = client.post(
            "/api/v1/screener/scan",
            json={
                "symbols": ["BOSCHLTD"],
                "segment": "FNO",
                "strategy_key": "sahil_5param",
                "style_profile": "positional",
                "directions": ["LONG", "SHORT"],
                "persist": True,
            },
            headers=headers,
        )
        assert scan.status_code == 200
        payload = scan.json()
        assert payload["persisted_count"] == 0
        assert len(payload["signals"]) == 2
        for row in payload["signals"]:
            assert row["status"] == "REJECTED"
            assert row["rejection_reason"] == "SPLIT_SUSPECT_QUARANTINED"
            assert row["is_confirmed_entry"] is False
            assert row["entry_price"] is None

        health = client.get("/api/v1/system/health").json()
        assert "BOSCHLTD" in health["split_suspect_symbols"]
        assert any(
            ev["event_type"] == "CORP_ACTION_PENDING" for ev in health["recent_sync_events"]
        )

    def test_manual_override_csv_preserved_over_automated_fetch(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "overrides.csv"
        csv_path.write_text(
            "symbol,ex_date,action_type,factor,notes\n"
            "BOSCHLTD,2026-12-22,MANUAL_OVERRIDE,20.0,1:5 split + 3:1 bonus\n",
            encoding="utf-8",
        )
        db_file = tmp_path / "quantpulse.db"
        loaded = load_overrides_csv(csv_path)
        assert len(loaded) == 1
        assert loaded[0].action_type == "MANUAL_OVERRIDE"
        assert loaded[0].factor == pytest.approx(20.0)
        upsert_corporate_actions(loaded, db_path=db_file)
        cas = get_corporate_actions(symbol="BOSCHLTD", db_path=db_file)
        assert len(cas) == 1
        assert cas[0].source == "MANUAL_OVERRIDE_CSV"

    def test_repair_yahoo_calendar_cutoff_glitches_only_fixes_matching_factor(self) -> None:
        # Simulate Dec 2025 unadjusted (4200) -> Jan 1 2026 / 1.5 (2800), ex_date Jun 2026
        dec_df = _build_bars(3, start_dt=date(2025, 12, 29), start_price=4200.0, step=10.0)
        jan_df = _build_bars(3, start_dt=date(2026, 1, 1), start_price=2820.0, step=5.0)
        combined = pd.concat([dec_df, jan_df], ignore_index=True)
        ca = CorporateActionRecord(
            symbol="TRENT",
            ex_date=date(2026, 6, 4),
            action_type="BONUS",
            factor=1.5,
            source="YFINANCE_SPLITS",
            detected_at=datetime.now(UTC),
        )
        repaired = _repair_yahoo_calendar_cutoff_glitches(combined, [ca], symbol="TRENT")
        prev_c = float(repaired["close"].iloc[2])
        jan_o = float(repaired["open"].iloc[3])
        assert abs(jan_o - prev_c) / prev_c < 0.05
        assert int(repaired["volume"].iloc[0]) == 150_000
