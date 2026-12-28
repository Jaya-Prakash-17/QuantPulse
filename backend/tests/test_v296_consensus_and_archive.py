"""V2.9.6 tests: 4-primary active lineup, archived catalog flags & Advisor consensus."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.routers import screener as scr_mod
from backend.app.strategy.registry import (
    ACTIVE_PRIMARY_STRATEGY_KEYS,
    ARCHIVED_STRATEGY_KEYS,
)
from backend.app.strategy.setup_advisor import compute_advisor_consensus


def test_catalog_flags_4_primary_active_and_4_secondary_archived() -> None:
    app = create_app(enable_lockfile=False, reconcile_paper_on_startup=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        resp = client.get("/api/catalog/strategies")
        assert resp.status_code == 200
        strategies = resp.json()["strategies"]
        assert len(strategies) == 8
        active_keys = {s["key"] for s in strategies if s["is_archived"] is False}
        archived_keys = {s["key"] for s in strategies if s["is_archived"] is True}
        assert active_keys == set(ACTIVE_PRIMARY_STRATEGY_KEYS) == {
            "master_mtf_custom",
            "sahil_5param",
            "gfs_standard",
            "gfs_advance",
        }
        assert archived_keys == set(ARCHIVED_STRATEGY_KEYS) == {
            "adx_3atr_swing",
            "mod_bb_pullback",
            "range_retest",
            "ema_score_leader",
        }


def _row(
    sk: str, direction: str, verdict: str, tier: str = "TIER_S", rr: float = 2.0
) -> dict[str, Any]:
    return {
        "strategy_key": sk,
        "strategy_label": sk,
        "recommended_direction": direction,
        "verdict": verdict,
        "audit_tier": tier,
        "rr_ratio": rr,
    }


def test_compute_advisor_consensus_all_four_regimes() -> None:
    # 1) MAJORITY LONG (3 LONG vs 1 AVOID)
    c_long = compute_advisor_consensus(
        [
            _row("master_mtf_custom", "LONG", "WAIT_FOR_CONFIRMATION", "TIER_S", 2.0),
            _row("sahil_5param", "LONG", "ENTER_CONFIRMED", "TIER_S", 1.5),
            _row("gfs_standard", "LONG", "ADD_TO_WATCHLIST", "TIER_A", 2.0),
            _row("gfs_advance", "NONE", "IGNORE_AVOID", "TIER_A", 2.0),
        ]
    )
    assert c_long["majority_direction"] == "LONG"
    assert c_long["long_votes"] == 3
    assert c_long["short_votes"] == 0
    assert c_long["neutral_avoid_count"] == 1
    assert c_long["tier_s_conflict"] is False
    assert c_long["lead_strategy_key"] == "sahil_5param"
    assert c_long["long_score"] == round(3.0 * 0.7 + 3.0 * 1.0 + 2.0 * 0.4, 2)

    # 2) MAJORITY SHORT (2 SHORT vs 0 LONG)
    c_short = compute_advisor_consensus(
        [
            _row("master_mtf_custom", "SHORT", "ENTER_CONFIRMED", "TIER_S", 2.0),
            _row("sahil_5param", "SHORT", "WAIT_FOR_CONFIRMATION", "TIER_S", 1.5),
            _row("gfs_standard", "NONE", "IGNORE_AVOID", "TIER_A", 2.0),
            _row("gfs_advance", "NONE", "IGNORE_AVOID", "TIER_A", 2.0),
        ]
    )
    assert c_short["majority_direction"] == "SHORT"
    assert c_short["short_votes"] == 2
    assert c_short["lead_strategy_key"] == "master_mtf_custom"

    # 3) CONFLICTED (Tier-S disagreement: master LONG vs sahil SHORT)
    c_conf = compute_advisor_consensus(
        [
            _row("master_mtf_custom", "LONG", "ENTER_CONFIRMED", "TIER_S", 2.0),
            _row("sahil_5param", "SHORT", "ENTER_CONFIRMED", "TIER_S", 1.5),
            _row("gfs_standard", "LONG", "ADD_TO_WATCHLIST", "TIER_A", 2.0),
            _row("gfs_advance", "NONE", "IGNORE_AVOID", "TIER_A", 2.0),
        ]
    )
    assert c_conf["majority_direction"] == "CONFLICTED"
    assert c_conf["tier_s_conflict"] is True

    # 4) NEUTRAL (0 actionable votes)
    c_neut = compute_advisor_consensus(
        [
            _row("master_mtf_custom", "NONE", "IGNORE_AVOID", "TIER_S", 2.0),
            _row("sahil_5param", "NONE", "IGNORE_AVOID", "TIER_S", 1.5),
            _row("gfs_standard", "NONE", "IGNORE_AVOID", "TIER_A", 2.0),
            _row("gfs_advance", "NONE", "IGNORE_AVOID", "TIER_A", 2.0),
        ]
    )
    assert c_neut["majority_direction"] == "NEUTRAL"
    assert c_neut["long_votes"] == 0
    assert c_neut["short_votes"] == 0
    assert c_neut["neutral_avoid_count"] == 4


def test_evaluate_endpoint_all_strategies_dispatches_and_keeps_single_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fake_eval_advisor(**kwargs: Any) -> dict[str, Any]:
        sk = kwargs["strategy_key"]
        verdict = "ENTER_CONFIRMED" if sk == "master_mtf_custom" else "WAIT_FOR_CONFIRMATION"
        rec_dir = "NONE" if sk == "gfs_advance" else "LONG"
        if sk == "gfs_advance":
            verdict = "IGNORE_AVOID"
        ep = {"master_mtf_custom": 1500.0, "sahil_5param": 1510.0}.get(sk, 1505.0)
        sl = ep - 60.0
        tgt = ep + 120.0
        return {
            "symbol": kwargs["symbol"],
            "segment": kwargs["segment"],
            "strategy_key": sk,
            "strategy_label": sk,
            "style_profile": kwargs["style_profile"].value,
            "evaluated_at_bar_close_iso": "2026-12-24T10:00:00+00:00",
            "last_close_price": 1498.0,
            "lot_size": 250,
            "data_mode": "MTF_1D_EXEC",
            "recommended_direction": rec_dir,
            "evaluations": [
                {
                    "direction": "LONG",
                    "verdict": verdict,
                    "verdict_label": verdict.replace("_", " "),
                    "verdict_summary": f"Summary {sk}",
                    "tf_score": 3,
                    "action_plan": {
                        "entry_price": ep,
                        "confirm_level": None,
                        "confirm_status": "CONFIRMED",
                        "stop_loss": sl,
                        "sl_pct": 4.0,
                        "lot1_target": tgt,
                        "lot1_rr": 2.0,
                        "lot2_trail_rule": "Daily Swing Low",
                        "risk_per_share": 60.0,
                        "one_r_inr": 19230.0,
                        "recommended_qty": 250,
                        "recommended_lots": 1,
                        "position_notional_inr": ep * 250,
                        "sizing_note": "1 lot",
                    },
                    "divergence": {
                        "htf_label": "1W",
                        "ltf_label": "1D",
                        "htf_div": "NONE",
                        "ltf_div": "NONE",
                        "primary_tag": "NONE",
                        "divergence_priority": 0,
                        "divergence_suggestion": "NEUTRAL",
                        "divergence_note": "No div",
                        "is_opposing": False,
                    },
                    "regime_status": "REGIME_OK",
                    "rule_checks": [],
                    "next_trigger_watch": None,
                }
            ],
        }

    async def _fake_suggester(**_kw: Any) -> dict[str, Any]:
        return {"recommended_vehicle": "CASH_EQUITY", "price_source": "CASH_ONLY"}

    import backend.app.strategy.setup_advisor as sa_mod

    monkeypatch.setattr(sa_mod, "evaluate_setup_advisor", _fake_eval_advisor)
    monkeypatch.setattr(scr_mod, "evaluate_setup_advisor", _fake_eval_advisor)
    monkeypatch.setattr(scr_mod, "build_trade_suggester", _fake_suggester)

    app = create_app(enable_lockfile=False, reconcile_paper_on_startup=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]
        headers = {"X-QuantPulse-Token": csrf}

        # ALL_STRATEGIES consensus mode
        r_all = client.post(
            "/api/v1/screener/evaluate",
            headers=headers,
            json={"symbol": "INFY", "strategy_key": "ALL_STRATEGIES", "direction": "BOTH"},
        )
        assert r_all.status_code == 200, r_all.text
        d_all = r_all.json()
        assert d_all["mode"] == "ALL_STRATEGIES"
        assert d_all["consensus"]["majority_direction"] == "LONG"
        assert d_all["consensus"]["lead_strategy_key"] == "master_mtf_custom"
        assert len(d_all["all_strategy_results"]) == 4
        assert [r["strategy_key"] for r in d_all["all_strategy_results"]] == [
            "master_mtf_custom",
            "sahil_5param",
            "gfs_standard",
            "gfs_advance",
        ]
        # Top-level response mirrors lead strategy (no averaged levels)
        assert d_all["strategy_key"] == "master_mtf_custom"
        assert d_all["evaluations"][0]["action_plan"]["entry_price"] == 1500.0
        assert d_all["trade_suggester"] is not None

        # Single-strategy parity untouched
        r_one = client.post(
            "/api/v1/screener/evaluate",
            headers=headers,
            json={"symbol": "INFY", "strategy_key": "sahil_5param", "direction": "LONG"},
        )
        assert r_one.status_code == 200
        d_one = r_one.json()
        assert "consensus" not in d_one
        assert d_one["strategy_key"] == "sahil_5param"
        assert d_one["evaluations"][0]["action_plan"]["entry_price"] == 1510.0
