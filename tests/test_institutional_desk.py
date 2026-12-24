"""Unit tests for the 9-Role Institutional NSE Paper Desk & SSRN Quant Engine."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from src.data_provider import MarketDataProvider
from src.institutional_desk import (
    audit_ticker_institutional_desk,
    compute_amihud_and_corwin_schultz_liquidity,
    compute_governance_and_redflags,
    compute_ssrn_institutional_strategies,
    scan_institutional_desk,
    score_loughran_mcdonald_sentiment,
    stage_desk_paper_order,
)
from src.risk_manager import RiskManager
from src.strategies import TradeSignal


def _make_df(n: int = 260, start: float = 1000.0, drift: float = 0.0012, vol: float = 0.012, daily_vol: float = 400_000.0) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    rets = rng.normal(drift, vol, size=n)
    close = start * np.cumprod(1.0 + rets)
    high = close * (1.0 + np.abs(rng.normal(0.006, 0.003, size=n)))
    low = close * (1.0 - np.abs(rng.normal(0.006, 0.003, size=n)))
    open_ = (high + low) / 2.0
    volume = np.full(n, daily_vol, dtype=float)
    idx = pd.date_range("2025-01-01", periods=n, freq="B")
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume}, index=idx)


def _base_cfg() -> dict:
    return {
        "mode": "PAPER_ONLY",
        "capital": {"initial_inr": 500_000.0, "product_type": "CNC"},
        "risk": {
            "max_risk_per_trade_pct": 1.25,
            "max_portfolio_heat_pct": 4.0,
            "max_correlation": 0.75,
            "max_position_pct": 20.0,
            "max_open_positions": 6,
            "max_positions_per_sector": 2,
            "daily_max_loss_pct": 2.5,
            "max_portfolio_drawdown_pct": 10.0,
            "max_orders_per_second": 5,
            "allow_market_orders": False,
            "min_rr_ratio": 1.5,
            "min_adv_inr": 50_000_000.0,
            "max_amihud_illiq": 2.0,
            "max_pct_of_adv": 1.0,
            "max_promoter_pledge_pct": 25.0,
            "earnings_blackout": {"enabled": False},
        },
        "sectors": {"RELIANCE.NS": "Energy", "TCS.NS": "IT", "HDFCBANK.NS": "Banking"},
        "paths": {
            "state_file": "state/portfolio.json",
            "trades_log": "logs/trades.jsonl",
            "signals_log": "logs/signals.jsonl",
            "lock_file": "state/pilot.lock",
        },
    }


class TestInstitutionalDesk(unittest.TestCase):
    def test_amihud_and_corwin_schultz_liquidity_pass_and_veto(self):
        liquid_df = _make_df(n=60, start=1000.0, daily_vol=500_000.0)  # ₹50 Cr ADV
        res_ok = compute_amihud_and_corwin_schultz_liquidity(liquid_df, proposed_order_inr=50_000.0)
        self.assertEqual(res_ok["status"], "PASS")
        self.assertGreater(res_ok["adv_20d_cr"], 40.0)
        self.assertLess(res_ok["amihud_illiq"], 0.5)
        self.assertIsNotNone(res_ok["cs_spread_bps"])

        illiquid_df = _make_df(n=60, start=100.0, daily_vol=500.0)  # ₹50k ADV
        res_bad = compute_amihud_and_corwin_schultz_liquidity(illiquid_df, proposed_order_inr=50_000.0)
        self.assertEqual(res_bad["status"], "VETO")
        self.assertIn("ADV", res_bad["reason"])

    def test_loughran_mcdonald_sentiment_lexicon(self):
        bull = score_loughran_mcdonald_sentiment(
            ["Company beats profit estimates with strong revenue growth and record dividend"],
            vix_level=13.5,
            breadth_pct=72.0,
        )
        self.assertEqual(bull["regime"], "RISK_ON")
        self.assertEqual(bull["status"], "PASS")
        self.assertGreater(bull["pos_hits"], bull["neg_hits"])

        bear = score_loughran_mcdonald_sentiment(
            ["SEBI probe and fraud allegation trigger earnings miss, downgrade and steep loss"],
            vix_level=28.0,
            breadth_pct=20.0,
        )
        self.assertEqual(bear["regime"], "FEAR_HALT")
        self.assertEqual(bear["status"], "VETO")
        self.assertGreater(bear["neg_hits"], bear["pos_hits"])

    def test_governance_red_flags_pledge_and_circuit_lock(self):
        df = _make_df(n=40, start=500.0)
        clean = compute_governance_and_redflags(
            "TCS.NS", df, {"promoter_pledge_pct": 0.0, "roe_pct": 35.0, "roce_pct": 42.0, "opm_pct": 25.0, "debt_to_equity": 0.05, "pe_ratio": 28.0}, (False, None, "")
        )
        self.assertEqual(clean["status"], "PASS")
        self.assertIsNone(clean["veto_reason"])

        pledged = compute_governance_and_redflags(
            "RISKY.NS", df, {"promoter_pledge_pct": 42.0}, (False, None, "")
        )
        self.assertEqual(pledged["status"], "VETO")
        self.assertIn("pledge", pledged["veto_reason"].lower())

        # Circuit-locked bars (High == Low)
        locked_df = df.copy()
        locked_df.iloc[-5:, locked_df.columns.get_loc("High")] = locked_df.iloc[-5:]["Close"]
        locked_df.iloc[-5:, locked_df.columns.get_loc("Low")] = locked_df.iloc[-5:]["Close"]
        locked_res = compute_governance_and_redflags("LOCKED.NS", locked_df, {}, (False, None, ""))
        self.assertEqual(locked_res["status"], "VETO")
        self.assertGreaterEqual(locked_res["locked_circuit_bars_20d"], 3)

    def test_ssrn_institutional_strategies_suite(self):
        df = _make_df(n=260, start=1000.0, drift=0.0018, vol=0.011)
        res = compute_ssrn_institutional_strategies(
            df, {"roe_pct": 24.0, "roce_pct": 28.0, "opm_pct": 22.0, "debt_to_equity": 0.15}
        )
        self.assertEqual(len(res["strategies"]), 6)
        ids = {s["id"] for s in res["strategies"]}
        self.assertEqual(ids, {"tsmom", "vol_mom_12_1", "high_52w", "bab_low_vol", "qmj_quality", "ob_trend"})
        self.assertGreaterEqual(res["score"], 55.0)
        self.assertGreater(res["vol_scale_factor"], 0.0)
        self.assertLessEqual(res["vol_scale_factor"], 1.0)

    def test_risk_manager_liquidity_and_governance_hard_gates(self):
        rm = RiskManager(_base_cfg()["risk"])
        sig = TradeSignal(
            symbol="RELIANCE.NS", timestamp="2026-12-24T10:00:00Z", side="BUY", order_type="LIMIT",
            strategy_name="test", regime="RISK_ON", limit_price=1000.0, stop_loss=950.0,
            target_price=1120.0, atr=25.0, confidence=0.8, rationale="test"
        )
        # Veto on illiquid ADV
        d_adv = rm.evaluate(sig, 500_000, 500_000, 500_000, [], 0.0, enforce_rate_limit=False, adv_inr=5_000_000.0)
        self.assertFalse(d_adv.approved)
        self.assertIn("Illiquid", d_adv.reason)

        # Veto on high promoter pledge
        d_pl = rm.evaluate(sig, 500_000, 500_000, 500_000, [], 0.0, enforce_rate_limit=False, promoter_pledge_pct=35.0)
        self.assertFalse(d_pl.approved)
        self.assertIn("Promoter pledge", d_pl.reason)

        # Vol scaling strictly reduces position size vs unscaled
        d_full = rm.evaluate(sig, 500_000, 500_000, 500_000, [], 0.0, enforce_rate_limit=False, vol_scale_factor=1.0)
        d_half = rm.evaluate(sig, 500_000, 500_000, 500_000, [], 0.0, enforce_rate_limit=False, vol_scale_factor=0.5)
        self.assertTrue(d_full.approved and d_half.approved)
        self.assertLess(d_half.quantity, d_full.quantity)

    def test_end_to_end_9_role_audit_scan_and_paper_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = _base_cfg()
            provider = MarketDataProvider(base / "cache", offline_demo=True, offline_regime="bull")

            audit = audit_ticker_institutional_desk("RELIANCE", cfg=cfg, base_dir=base, provider=provider, offline_demo=True)
            self.assertTrue(audit["ok"])
            self.assertEqual(len(audit["roles"]), 9)
            self.assertIn("composite_score", audit)

            scan = scan_institutional_desk(["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS"], cfg=cfg, base_dir=base, provider=provider, offline_demo=True, max_symbols=3)
            self.assertTrue(scan["ok"])
            self.assertEqual(scan["scanned"], 3)

            # Even if cfg says LIVE, stage_desk_paper_order strictly uses PAPER_ONLY
            live_cfg = {**cfg, "mode": "LIVE"}
            staged = stage_desk_paper_order("RELIANCE.NS", cfg=live_cfg, base_dir=base, provider=provider, offline_demo=True)
            if audit["order_preview"]["ready_to_stage"]:
                self.assertTrue(staged["ok"])
                self.assertIn("PAPER_ONLY", staged["message"])


if __name__ == "__main__":
    unittest.main()
