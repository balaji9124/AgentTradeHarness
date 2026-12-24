"""Comprehensive unit, edge-case, session-clock, LLM-brain, and end-to-end CLI tests for the NSE Paper-Trading Pilot."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from src.backtester import run_backtest
from src.costs import calculate_nse_equity_cost
from src.data_provider import _normalize_ohlcv, generate_synthetic_nse_ohlcv
from datetime import date
from src.earnings_calendar import EarningsCalendar
from src.llm_brain import LocalLLMBrain
from src.locking import StateLockError, acquire_state_lock
from src.notifier import Notifier
from src.tax_model import calculate_indian_equity_taxes
from src.paper_broker import PaperBroker
from src.risk_manager import RiskManager
from src.session_clock import IST, get_nse_session_status
from src.strategies import TradeSignal

ROOT_DIR = Path(__file__).resolve().parent.parent


class TestNSEPaperPilot(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = yaml.safe_load((ROOT_DIR / "config.yaml").read_text(encoding="utf-8"))

    def test_zerodha_cnc_and_mis_cost_accuracy(self) -> None:
        buy = calculate_nse_equity_cost("BUY", 1000.0, 50, "CNC")
        sell = calculate_nse_equity_cost("SELL", 1050.0, 50, "CNC")
        self.assertEqual(buy.brokerage, 0.0)
        self.assertEqual(sell.brokerage, 0.0)
        self.assertAlmostEqual(buy.stt, 50.0, places=2)
        self.assertAlmostEqual(sell.dp_charges, 15.93, places=2)
        self.assertGreater(buy.total, 50.0)
        self.assertGreater(sell.total, 65.0)

        mis = calculate_nse_equity_cost("SELL", 1000.0, 500, "MIS")
        self.assertEqual(mis.brokerage, 20.0)  # ₹20 flat cap on ₹5L turnover
        self.assertEqual(mis.dp_charges, 0.0)

    def test_risk_manager_guardrails_heat_corr_multiplier_and_rate_limiter(self) -> None:
        rm = RiskManager(self.cfg["risk"], sector_map=self.cfg["sectors"])
        base_sig = TradeSignal(
            symbol="HDFCBANK.NS",
            timestamp="2026-01-10",
            side="BUY",
            order_type="LIMIT",
            strategy_name="ema_rsi_trend",
            regime="TRENDING",
            limit_price=1600.0,
            stop_loss=1540.0,
            target_price=1756.0,
            atr=30.0,
            confidence=0.75,
            rationale="test",
        )

        # 1. Reject MARKET orders (SEBI NSE/MSD/67753)
        mkt_sig = TradeSignal(**{**base_sig.__dict__, "order_type": "MARKET"})
        self.assertFalse(rm.evaluate(mkt_sig, 500_000, 500_000, 500_000, set(), 0.0).approved)

        # 2. Reject low R:R
        low_rr = TradeSignal(**{**base_sig.__dict__, "target_price": 1620.0})
        self.assertFalse(rm.evaluate(low_rr, 500_000, 500_000, 500_000, set(), 0.0).approved)

        # 3. Sector concentration cap (max 2 Banking positions)
        dec_sector = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, {"ICICIBANK.NS", "SBIN.NS"}, 0.0
        )
        self.assertFalse(dec_sector.approved)
        self.assertIn("Sector cap", dec_sector.reason)

        # 4. Daily loss kill-switch
        dec_daily = rm.evaluate(base_sig, 500_000, 500_000, 500_000, set(), -15_000.0)
        self.assertFalse(dec_daily.approved)

        # 5. Portfolio max drawdown circuit breaker (>10% off peak)
        dec_dd = rm.evaluate(base_sig, 440_000, 500_000, 440_000, set(), 0.0)
        self.assertFalse(dec_dd.approved)
        self.assertIn("drawdown", dec_dd.reason.lower())

        # 6. Portfolio heat cap (>= 4.0% open risk)
        dec_heat = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=False, open_heat_pct=4.1
        )
        self.assertFalse(dec_heat.approved)
        self.assertIn("heat", dec_heat.reason.lower())

        # 7. Correlation cap (>= 0.75)
        dec_corr = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=False, max_corr_with_open=0.82
        )
        self.assertFalse(dec_corr.approved)
        self.assertIn("Correlation", dec_corr.reason)

        # 8. Asymmetric risk_multiplier clamping: >1.0 cannot exceed 1.0, 0.5 halves size, 0.0 blocks
        full_dec = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=False, risk_multiplier=1.0
        )
        clamped_dec = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=False, risk_multiplier=3.5
        )
        half_dec = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=False, risk_multiplier=0.5
        )
        halt_dec = rm.evaluate(
            base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=False, risk_multiplier=0.0
        )
        self.assertEqual(full_dec.quantity, clamped_dec.quantity)
        self.assertLess(half_dec.quantity, full_dec.quantity)
        self.assertFalse(halt_dec.approved)

        # 9. Sliding-window OPS rate limiter (max 5/sec)
        for _ in range(5):
            ok = rm.evaluate(base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=True)
            self.assertTrue(ok.approved)
        blocked = rm.evaluate(base_sig, 500_000, 500_000, 500_000, set(), 0.0, enforce_rate_limit=True)
        self.assertFalse(blocked.approved)
        self.assertIn("Rate limit", blocked.reason)

    def test_paper_broker_safety_lock_idempotency_heat_and_catalyst_helpers(self) -> None:
        bad_cfg = {**self.cfg, "mode": "LIVE"}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                PaperBroker(bad_cfg, Path(tmp))

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            broker = PaperBroker(self.cfg, base)
            sig = TradeSignal(
                symbol="INFY.NS",
                timestamp="2026-02-01",
                side="BUY",
                order_type="LIMIT",
                strategy_name="ema_rsi_trend",
                regime="TRENDING",
                limit_price=1500.0,
                stop_loss=1450.0,
                target_price=1630.0,
                atr=25.0,
                confidence=0.80,
                rationale="unit test",
            )
            broker.stage_pending_limit_buy(sig, quantity=20)
            self.assertGreater(broker.compute_open_heat_pct(500_000.0), 0.0)

            # Zero same-bar lookahead: must NOT fill on staging timestamp
            self.assertIsNone(broker.process_pending_order("INFY.NS", 1495.0, 1490.0, "2026-02-01"))
            self.assertIn("INFY.NS", broker.state["pending_orders"])

            # Next bar fills at min(open, limit) + slippage, capped at limit
            fill = broker.process_pending_order("INFY.NS", 1495.0, 1490.0, "2026-02-02")
            self.assertIsNotNone(fill)
            self.assertLessEqual(fill["fill_price"], 1500.0)
            self.assertIn("INFY.NS", broker.state["positions"])

            # LLM tighten_stop_to_breakeven ratchets stop up and zeroes downside heat
            new_sl = broker.tighten_stop_to_breakeven("INFY.NS", "negative headline")
            self.assertGreater(new_sl, fill["fill_price"])
            self.assertEqual(broker.state["positions"]["INFY.NS"]["stop_stage"], "BREAKEVEN")
            self.assertEqual(broker.compute_open_heat_pct(500_000.0), 0.0)

            # Idempotency: re-running exit check on same entry bar must not increment bars_held
            self.assertIsNone(
                broker.update_and_check_exits("INFY.NS", 1495.0, 1510.0, 1490.0, 1505.0, 1480.0, "2026-02-02")
            )
            self.assertEqual(broker.state["positions"]["INFY.NS"]["bars_held"], 0)

            # New bar rallies > +1.4R -> activates TRAILING stop
            self.assertIsNone(
                broker.update_and_check_exits("INFY.NS", 1508.0, 1585.0, 1505.0, 1580.0, 1485.0, "2026-02-03")
            )
            self.assertEqual(broker.state["positions"]["INFY.NS"]["stop_stage"], "TRAILING")
            self.assertGreater(broker.state["positions"]["INFY.NS"]["stop_loss"], 1500.0)

            # Force-close helper (e.g., LLM_CATALYST_EXIT or MIS_SQUAREOFF)
            reloaded = PaperBroker(self.cfg, base)
            exit_rec = reloaded.force_close_position("INFY.NS", 1560.0, "2026-02-04", reason="LLM_CATALYST_EXIT")
            self.assertIsNotNone(exit_rec)
            self.assertEqual(exit_rec["exit_reason"], "LLM_CATALYST_EXIT")
            self.assertNotIn("INFY.NS", reloaded.state["positions"])

    def test_session_clock_ist_phases(self) -> None:
        # Saturday -> CLOSED_WEEKEND
        wknd = get_nse_session_status(datetime(2026, 12, 19, 11, 0, tzinfo=IST))
        self.assertEqual(wknd.phase, "CLOSED_WEEKEND")
        self.assertTrue(wknd.allow_eod_staging)
        self.assertFalse(wknd.allow_new_entries)

        # Monday 09:20 IST -> OPEN_VOLATILITY (entries blocked, stops monitored)
        open_vol = get_nse_session_status(datetime(2026, 12, 21, 9, 20, tzinfo=IST))
        self.assertEqual(open_vol.phase, "OPEN_VOLATILITY")
        self.assertFalse(open_vol.allow_new_entries)
        self.assertTrue(open_vol.monitor_stops)

        # Monday 11:30 IST -> LIVE_NORMAL
        live = get_nse_session_status(datetime(2026, 12, 21, 11, 30, tzinfo=IST))
        self.assertEqual(live.phase, "LIVE_NORMAL")
        self.assertTrue(live.allow_new_entries)

        # Monday 15:15 IST -> MIS_SQUAREOFF (force square-off for MIS, not CNC)
        mis_sq = get_nse_session_status(datetime(2026, 12, 21, 15, 15, tzinfo=IST), product_type="MIS")
        cnc_sq = get_nse_session_status(datetime(2026, 12, 21, 15, 15, tzinfo=IST), product_type="CNC")
        self.assertEqual(mis_sq.phase, "MIS_SQUAREOFF")
        self.assertTrue(mis_sq.force_mis_squareoff)
        self.assertFalse(cnc_sq.force_mis_squareoff)

        # Monday 16:00 IST -> EOD_STAGING
        eod = get_nse_session_status(datetime(2026, 12, 21, 16, 0, tzinfo=IST))
        self.assertEqual(eod.phase, "EOD_STAGING")
        self.assertTrue(eod.allow_eod_staging)

    def test_llm_brain_asymmetric_safety_and_fallbacks(self) -> None:
        sig = TradeSignal(
            symbol="TCS.NS",
            timestamp="2026-12-18",
            side="BUY",
            order_type="LIMIT",
            strategy_name="ema_rsi_trend",
            regime="TRENDING",
            limit_price=4000.0,
            stop_loss=3880.0,
            target_price=4312.0,
            atr=60.0,
            confidence=0.80,
            rationale="test",
        )

        # 1. Deterministic VIX >= 26 halts even if LLM tries to return 1.0
        brain_high = LocalLLMBrain(
            {"enabled": True, "fetch_live_news": False},
            transport=lambda _m: '{"macro_risk_multiplier": 1.0, "regime_note": "all good"}',
        )
        p_halt = brain_high.assess_macro_posture(27.5, 60.0, True, headlines=[])
        self.assertEqual(p_halt.macro_risk_multiplier, 0.0)

        # 2. VIX 22 caps deterministic ceiling at 0.5 even if LLM asks for 1.0
        p_cap = brain_high.assess_macro_posture(22.0, 60.0, True, headlines=[])
        self.assertEqual(p_cap.macro_risk_multiplier, 0.5)

        # 3. Pre-trade veto & REDUCE_50
        brain_veto = LocalLLMBrain(
            {"enabled": True, "fetch_live_news": False},
            transport=lambda _m: '{"action": "VETO", "event_blackout": true, "rationale": "Q3 earnings tomorrow"}',
        )
        v_veto = brain_veto.vet_candidate(sig, headlines=["TCS Q3 results tomorrow"])
        self.assertEqual(v_veto.action, "VETO")
        self.assertEqual(v_veto.confidence_multiplier, 0.0)
        self.assertTrue(v_veto.event_blackout)

        brain_half = LocalLLMBrain(
            {"enabled": True, "fetch_live_news": False},
            transport=lambda _m: '{"action": "REDUCE_50", "event_blackout": false, "rationale": "US macro caution"}',
        )
        v_half = brain_half.vet_candidate(sig, headlines=["US tech spend cautious"])
        self.assertEqual(v_half.confidence_multiplier, 0.5)

        # 4. Open-position catalyst audit & competing-candidate tie-breaker
        brain_tighten = LocalLLMBrain(
            {"enabled": True, "fetch_live_news": False},
            transport=lambda _m: '{"action": "TIGHTEN_TO_BREAKEVEN", "rationale": "guidance cut rumor"}',
        )
        audit = brain_tighten.audit_open_position("TCS.NS", {"entry_price": 4000.0}, headlines=["Guidance cut"])
        self.assertEqual(audit.action, "TIGHTEN_TO_BREAKEVEN")

        sig2 = TradeSignal(**{**sig.__dict__, "symbol": "BEL.NS"})
        brain_rank = LocalLLMBrain(
            {"enabled": True, "fetch_live_news": False},
            transport=lambda _m: '{"ordered_symbols": ["BEL.NS", "TCS.NS"]}',
        )
        ranked = brain_rank.rank_competing_candidates([sig, sig2], slots_available=1)
        self.assertEqual(ranked[0].symbol, "BEL.NS")

        # 5. Offline LM Studio fallback: fail_open vs fail_closed
        def _boom(_m):
            raise ConnectionRefusedError("LM Studio offline")

        open_brain = LocalLLMBrain({"enabled": True, "fail_open": True, "fetch_live_news": False}, transport=_boom)
        closed_brain = LocalLLMBrain({"enabled": True, "fail_open": False, "fetch_live_news": False}, transport=_boom)
        self.assertEqual(open_brain.vet_candidate(sig, headlines=[]).action, "APPROVE")
        self.assertEqual(closed_brain.vet_candidate(sig, headlines=[]).action, "VETO")

    def test_data_provider_sanitizes_corrupt_rows(self) -> None:
        idx = pd.to_datetime(["2026-01-02", "2026-01-03", "2026-01-03", "2026-01-04", "2026-01-05"])
        raw = pd.DataFrame(
            {
                "Open": [100.0, 102.0, 103.0, np.nan, -5.0],
                "High": [105.0, 101.0, 106.0, 110.0, 10.0],
                "Low": [99.0, 104.0, 100.0, 100.0, -10.0],
                "Close": [104.0, 103.0, 105.0, 108.0, 0.0],
                "Volume": [1000, 2000, 2500, 3000, 1000],
            },
            index=idx,
        )
        clean = _normalize_ohlcv(raw)
        self.assertEqual(len(clean), 2)
        self.assertTrue((clean["Close"] > 0).all())
        self.assertTrue((clean["High"] >= clean["Low"]).all())

    def test_multi_regime_backtest_integrity(self) -> None:
        swing_cfg = {**self.cfg, "strategy": {**self.cfg["strategy"], "active": "auto_regime"}}
        with tempfile.TemporaryDirectory() as tmp:
            bull_data = {s: generate_synthetic_nse_ohlcv(s, 365, "bull") for s in self.cfg["watchlist"]}
            bull_sum = run_backtest(bull_data, swing_cfg, Path(tmp), write_reports=True)
            self.assertGreater(bull_sum.net_return_pct, 5.0)
            self.assertGreater(bull_sum.profit_factor, 1.3)
            self.assertTrue((Path(tmp) / "backtest_latest.json").exists())
            self.assertTrue((Path(tmp) / "backtest_latest.md").exists())

            bear_data = {s: generate_synthetic_nse_ohlcv(s, 365, "bear") for s in self.cfg["watchlist"]}
            bear_sum = run_backtest(bear_data, swing_cfg, Path(tmp), write_reports=False)
            self.assertLess(bear_sum.max_drawdown_pct, 6.0)

    def test_cli_end_to_end_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_copy = dict(self.cfg)
            cfg_copy["paths"] = {
                "state_file": "state/portfolio.json",
                "trades_log": "logs/trades.jsonl",
                "signals_log": "logs/signals.jsonl",
                "reports_dir": "reports",
            }
            cfg_path = Path(tmp) / "config.yaml"
            cfg_path.write_text(yaml.safe_dump(cfg_copy), encoding="utf-8")

            for cmd in [
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "session"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "reset"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "backtest", "--offline-demo", "--regime", "bull"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "scan", "--offline-demo", "--regime", "bull"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "paper-step", "--offline-demo", "--regime", "bull"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "live-paper", "--offline-demo", "--regime", "bull", "--max-cycles", "1"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "status"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "review"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "llm-review", "--no-llm"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "llm-audit"],
                [sys.executable, "-m", "src.pilot_runner", "--config", str(cfg_path), "doctor", "--offline-demo"],
            ]:
                proc = subprocess.run(cmd, cwd=str(ROOT_DIR), capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, msg=f"CLI failed for {cmd}: {proc.stderr}")
                if cmd[-1] in ("status", "review", "--no-llm"):
                    parsed = json.loads(proc.stdout)
                    self.assertEqual(parsed["mode"], "PAPER_ONLY")

    def test_core_satellite_backtest_sleeve(self) -> None:
        cs_cfg = {
            **self.cfg,
            "core_satellite": {**self.cfg["core_satellite"], "enabled": True},
            "strategy": {**self.cfg["strategy"], "active": "auto_regime"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            syms = list(self.cfg["watchlist"][:10]) + [self.cfg["core_satellite"]["core_symbol"]]
            data = {s: generate_synthetic_nse_ohlcv(s, 365, "bull") for s in syms}
            summary = run_backtest(data, cs_cfg, Path(tmp), write_reports=True)
            self.assertEqual(summary.core_allocation_pct, 60.0)
            self.assertEqual(summary.core_symbol, "NIFTYBEES.NS")
            self.assertGreater(summary.net_return_pct, 5.0)
            self.assertGreater(summary.liquid_yield_inr, 0.0)
            self.assertGreater(summary.post_tax_equity_inr, 0.0)
            self.assertTrue((Path(tmp) / "backtest_latest.md").exists())



    def test_indian_tax_model_and_earnings_blackout(self) -> None:
        trades = [
            {"entry_date": "2025-05-01", "exit_date": "2025-06-01", "net_pnl_inr": 50_000.0},   # STCG (+50k)
            {"entry_date": "2025-06-10", "exit_date": "2025-07-01", "net_pnl_inr": -10_000.0},  # STCL (-10k) -> net 40k @ 20% = 8k
            {"entry_date": "2024-04-01", "exit_date": "2025-05-15", "net_pnl_inr": 150_000.0},  # LTCG (150k - 125k exempt = 25k @ 12.5% = 3,125)
        ]
        tax = calculate_indian_equity_taxes(trades, liquid_yield_inr=10_000.0)
        self.assertAlmostEqual(tax.stcg_tax_inr, 8_000.0, places=2)
        self.assertAlmostEqual(tax.ltcg_tax_inr, 3_125.0, places=2)
        self.assertAlmostEqual(tax.liquid_yield_tax_inr, 3_000.0, places=2)
        self.assertAlmostEqual(tax.total_tax_inr, 14_125.0, places=2)

        with tempfile.TemporaryDirectory() as tmp:
            cal = EarningsCalendar(
                cache_file=Path(tmp) / "earn.json",
                blackout_days=4,
                manual_overrides={"INFY.NS": "2026-12-23", "TCS.NS": "2027-01-15"},
                offline=True,
            )
            blocked, days_b, _ = cal.check_blackout("INFY.NS", as_of=date(2026, 12, 20))
            ok, days_ok, _ = cal.check_blackout("TCS.NS", as_of=date(2026, 12, 20))
            self.assertTrue(blocked)
            self.assertEqual(days_b, 3)
            self.assertFalse(ok)
            self.assertEqual(days_ok, 26)


    def test_broker_core_parity_split_guard_lock_equity_curve_and_notifier(self) -> None:
        cs_cfg = {**self.cfg, "core_satellite": {**self.cfg["core_satellite"], "enabled": True}}
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            broker = PaperBroker(cs_cfg, base)

            # 1. Core-Satellite initial split (60% core = 3L, 40% active = 2L)
            self.assertAlmostEqual(broker.state["cash_inr"], 200_000.0, places=2)
            self.assertAlmostEqual(broker.state["core_sleeve"]["cash_inr"], 300_000.0, places=2)

            # 2. Core ETF sync deploys NIFTYBEES.NS
            ev = broker.sync_core_sleeve(250.0, 252.0, 249.0, 240.0, "2026-12-18")
            self.assertIsNotNone(ev)
            self.assertEqual(ev["event"], "CORE_BUY")
            self.assertGreater(broker.state["core_sleeve"]["quantity"], 0)

            # 3. Daily Liquid ETF yield accrues once per new date
            self.assertEqual(broker.accrue_daily_liquid_yield("2026-12-18"), 0.0)
            earned = broker.accrue_daily_liquid_yield("2026-12-19")
            self.assertGreater(earned, 0.0)
            self.assertEqual(broker.accrue_daily_liquid_yield("2026-12-19"), 0.0)

            # 4. Split-anomaly guard prevents false STOP_LOSS_GAP on >40% overnight drop
            sig = TradeSignal(
                symbol="TCS.NS", timestamp="2026-12-17", side="BUY", order_type="LIMIT",
                strategy_name="ema_rsi_trend", regime="TRENDING", limit_price=4000.0,
                stop_loss=3850.0, target_price=4390.0, atr=75.0, confidence=0.8, rationale="split test"
            )
            broker.stage_pending_limit_buy(sig, quantity=10)
            fill = broker.process_pending_order("TCS.NS", 3980.0, 3970.0, "2026-12-18")
            self.assertIsNotNone(fill)
            # Simulate 2-for-1 stock split (open drops 50% to 1990)
            hold = broker.update_and_check_exits("TCS.NS", 1990.0, 2010.0, 1980.0, 2000.0, 1950.0, "2026-12-19")
            self.assertIsNotNone(hold)
            self.assertEqual(hold["event"], "SPLIT_ANOMALY_HOLD")
            self.assertIn("TCS.NS", broker.state["positions"])
            self.assertTrue(broker.state["positions"]["TCS.NS"]["split_review_required"])

            # 4b. apply_corporate_split adjusts qty/prices and clears split flag
            adj = broker.apply_corporate_split("TCS.NS", 2.0)
            self.assertIsNotNone(adj)
            self.assertEqual(broker.state["positions"]["TCS.NS"]["quantity"], 20)
            self.assertFalse(broker.state["positions"]["TCS.NS"]["split_review_required"])

            # 4c. Corrupt state auto-recovery from portfolio.json.bak
            broker.state_file.write_text("{corrupt json", encoding="utf-8")
            recovered = PaperBroker(cs_cfg, base)
            self.assertIn("TCS.NS", recovered.state["positions"])

            # 5. Daily equity_curve.csv idempotent logging
            broker.record_equity_snapshot("2026-12-19", {"TCS.NS": 3990.0, "NIFTYBEES.NS": 255.0}, core_close=255.0)
            broker.record_equity_snapshot("2026-12-19", {"TCS.NS": 3995.0, "NIFTYBEES.NS": 256.0}, core_close=256.0)
            lines = broker.equity_curve_csv.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)  # header + 1 deduplicated date row

            # 6. POSIX StateLock prevents concurrent access
            lock_file = base / "state/pilot.lock"
            with acquire_state_lock(lock_file):
                with self.assertRaises(StateLockError):
                    with acquire_state_lock(lock_file):
                        pass

            # 7. Notifier dry-run records history cleanly without OS side effects
            n = Notifier({"enabled": True}, dry_run=True)
            self.assertFalse(n.send("Test", "Body"))
            self.assertEqual(len(n.history), 1)


    def test_v12_pass3_hardening_regressions(self) -> None:
        # 1. BG-19: 2027 fixed NSE holidays recognized
        rep27 = get_nse_session_status(datetime(2027, 1, 26, 11, 0, tzinfo=IST))
        self.assertEqual(rep27.phase, "CLOSED_HOLIDAY")
        self.assertFalse(rep27.allow_new_entries)

        # 2. BG-18: AppleScript escaping handles backslashes, quotes, newlines
        escaped = Notifier._escape_applescript('Bad "quote"\\slash\nline2')
        self.assertNotIn("\n", escaped)
        self.assertNotIn('"', escaped)
        self.assertIn("\\\\", escaped)

        # 3. BG-13, BG-15, BG-16: Pending cash reserve, core split, upward tick guard, safe .bak
        cs_cfg = {**self.cfg, "core_satellite": {**self.cfg["core_satellite"], "enabled": True}}
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            broker = PaperBroker(cs_cfg, base)
            broker.sync_core_sleeve(250.0, 250.0, 249.0, 240.0, "2026-12-18")
            old_qty = broker.state["core_sleeve"]["quantity"]
            core_adj = broker.apply_corporate_split("NIFTYBEES.NS", 2.0)
            self.assertIsNotNone(core_adj)
            self.assertEqual(broker.state["core_sleeve"]["quantity"], old_qty * 2)

            sig = TradeSignal(
                symbol="RELIANCE.NS", timestamp="2026-12-17", side="BUY", order_type="LIMIT",
                strategy_name="ema_rsi_trend", regime="TRENDING", limit_price=1500.0,
                stop_loss=1440.0, target_price=1660.0, atr=30.0, confidence=0.8, rationale="reserve test"
            )
            broker.stage_pending_limit_buy(sig, quantity=50)
            avail = broker.available_cash_for_new_orders()
            self.assertLess(avail, broker.state["cash_inr"] - 75_000.0)

            # Fill and trigger upward reverse-split / bad tick guard (>2.5x)
            fill = broker.process_pending_order("RELIANCE.NS", 1495.0, 1490.0, "2026-12-18")
            self.assertIsNotNone(fill)
            spike = broker.update_and_check_exits("RELIANCE.NS", 4000.0, 4050.0, 3980.0, 4020.0, 3000.0, "2026-12-19")
            self.assertIsNotNone(spike)
            self.assertEqual(spike["event"], "SPLIT_ANOMALY_HOLD")
            self.assertTrue(broker.state["positions"]["RELIANCE.NS"]["split_review_required"])
            # Already flagged position must be skipped cleanly
            self.assertIsNone(
                broker.update_and_check_exits("RELIANCE.NS", 4000.0, 4050.0, 3980.0, 4020.0, 3000.0, "2026-12-20")
            )

            # Safe .bak must NOT be overwritten by corrupt portfolio.json before _save_state
            bak_path = broker.state_file.with_suffix(".json.bak")
            good_bak = bak_path.read_text(encoding="utf-8")
            broker.state_file.write_text("{corrupt", encoding="utf-8")
            broker._save_state()
            self.assertEqual(bak_path.read_text(encoding="utf-8"), good_bak)

        # 4. BG-23: EarningsCalendar does not poison cache on transient network failure
        with tempfile.TemporaryDirectory() as tmp:
            cal = EarningsCalendar(cache_file=Path(tmp) / "earn.json", blackout_days=4, offline=False)
            cal._fetch_next_earnings_yahoo = lambda _sym: (None, False)
            self.assertIsNone(cal.get_next_earnings_date("TCS.NS", as_of=date(2026, 12, 20)))
            self.assertNotIn("TCS.NS", cal._cache)


    def test_v13_dual_mode_broker_adapter_and_safety_gates(self) -> None:
        import os
        from src.broker_adapter import (
            BrokerPosition,
            LiveExecutionLockedError,
            ZerodhaKiteAdapter,
            assert_live_armed,
            create_broker_adapter,
            make_client_order_id,
            reconcile_position_maps,
        )

        # 1. Idempotent deterministic tag <= 20 chars (Zerodha Kite limit)
        tag1 = make_client_order_id("RELIANCE.NS", "BUY", "2026-12-20", "ema_rsi_trend")
        tag2 = make_client_order_id("RELIANCE.NS", "BUY", "2026-12-20", "ema_rsi_trend")
        tag3 = make_client_order_id("RELIANCE.NS", "SELL", "2026-12-20", "ema_rsi_trend")
        self.assertEqual(tag1, tag2)
        self.assertNotEqual(tag1, tag3)
        self.assertLessEqual(len(tag1), 20)

        # 2. Dual-key safety gate fails closed on every missing condition
        live_cfg = {
            **self.cfg,
            "mode": "LIVE",
            "live": {
                "broker": "kite",
                "dry_run": False,
                "require_env_arming": True,
                "max_single_order_inr": 100_000.0,
            },
        }
        old_env = os.environ.pop("ALLOW_LIVE_ORDERS", None)
        try:
            with self.assertRaises(LiveExecutionLockedError):
                assert_live_armed(live_cfg, 50_000.0)  # Missing env var
            os.environ["ALLOW_LIVE_ORDERS"] = "YES"
            assert_live_armed(live_cfg, 50_000.0)  # Armed!
            with self.assertRaises(LiveExecutionLockedError):
                assert_live_armed(live_cfg, 150_000.0)  # Exceeds ₹1L cap
            with self.assertRaises(LiveExecutionLockedError):
                assert_live_armed({**live_cfg, "live": {**live_cfg["live"], "dry_run": True}}, 50_000.0)
            with self.assertRaises(LiveExecutionLockedError):
                assert_live_armed({**live_cfg, "risk": {**live_cfg["risk"], "allow_market_orders": True}}, 50_000.0)
        finally:
            if old_env is None:
                os.environ.pop("ALLOW_LIVE_ORDERS", None)
            else:
                os.environ["ALLOW_LIVE_ORDERS"] = old_env

        # 3. BrokerFactory routing + DRY_RUN LIMIT & GTT stop-loss orders
        with tempfile.TemporaryDirectory() as tmp:
            p_adapter = create_broker_adapter(self.cfg, Path(tmp))
            self.assertIsInstance(p_adapter, PaperBroker)
            l_adapter = create_broker_adapter({**self.cfg, "mode": "LIVE", "live": {"broker": "kite", "dry_run": True}}, Path(tmp))
            self.assertIsInstance(l_adapter, ZerodhaKiteAdapter)
            ord_res = l_adapter.place_limit_order("TCS.NS", "BUY", 5, 4000.0, tag1)
            self.assertEqual(ord_res.status, "DRY_RUN")
            gtt_res = l_adapter.place_gtt_stop_loss("TCS.NS", 5, 3850.0, 3840.0, tag1)
            self.assertEqual(gtt_res.order_type, "GTT_SL_LIMIT")
            self.assertEqual(len(l_adapter.get_open_orders()), 2)

        # 4. Reconciliation detects matched, missing, untracked, and qty mismatches
        local_pos = {
            "TCS.NS": {"quantity": 5},
            "INFY.NS": {"quantity": 10},
            "SBIN.NS": {"quantity": 20},
        }
        broker_pos = [
            BrokerPosition("TCS.NS", 5, 4000.0),
            BrokerPosition("INFY.NS", 8, 1500.0),
            BrokerPosition("BEL.NS", 15, 300.0),
        ]
        rep = reconcile_position_maps(local_pos, broker_pos)
        self.assertFalse(rep.in_sync)
        self.assertEqual(rep.matched_symbols, ["TCS.NS"])
        self.assertEqual(rep.missing_at_broker, ["SBIN.NS"])
        self.assertEqual(rep.untracked_at_broker, ["BEL.NS"])
        self.assertEqual(rep.quantity_mismatches, {"INFY.NS": {"local_qty": 10, "broker_qty": 8}})


    def test_v14_kite_auth_quote_feed_and_tickertape_import(self) -> None:
        import os
        import stat
        from src.broker_feed import KiteReadOnlyQuoteFeed
        from src.kite_auth import load_cached_kite_token, save_kite_session
        from src.tickertape_import import parse_tickertape_csv, preview_or_apply_tickertape_import

        # 1. Kite daily token saved with 0600 permissions & loaded cleanly
        with tempfile.TemporaryDirectory() as tmp:
            sess_file = Path(tmp) / ".kite_session.json"
            save_kite_session(sess_file, "abcd1234", "tok_secret_xyz", user_id="AB1234")
            mode = stat.S_IMODE(sess_file.stat().st_mode)
            self.assertEqual(mode, 0o600)
            old = os.environ.pop("KITE_ACCESS_TOKEN", None)
            try:
                self.assertEqual(load_cached_kite_token(sess_file), "tok_secret_xyz")
            finally:
                if old is not None:
                    os.environ["KITE_ACCESS_TOKEN"] = old

        # 2. KiteReadOnlyQuoteFeed parses batched NSE quotes + best bid/ask depth
        class _FakeKite:
            def quote(self, keys):
                return {
                    k: {
                        "last_price": 4012.5,
                        "depth": {"buy": [{"price": 4012.0}], "sell": [{"price": 4013.0}]},
                    }
                    for k in keys
                }

        feed = KiteReadOnlyQuoteFeed(kite_client=_FakeKite())
        quotes = feed.get_quotes(["TCS.NS", "INFY.NS"])
        self.assertEqual(len(quotes), 2)
        self.assertEqual(quotes["TCS.NS"].bid, 4012.0)
        self.assertEqual(quotes["TCS.NS"].ask, 4013.0)
        self.assertEqual(quotes["TCS.NS"].source, "kite_connect_readonly")

        # 3. Tickertape CSV parser + dry-run / apply merge with .bak backup
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "tt.csv"
            csv_p.write_text(
                "Name,Ticker,Sub-Sector\nTrent Ltd,TRENT,Retail\nTata Consultancy,NSE:TCS,IT Services\n",
                encoding="utf-8",
            )
            syms, secs = parse_tickertape_csv(csv_p)
            self.assertEqual(syms, ["TRENT.NS", "TCS.NS"])
            self.assertEqual(secs["TRENT.NS"], "Retail")

            cfg_p = Path(tmp) / "config.yaml"
            cfg_p.write_text(yaml.safe_dump(self.cfg, sort_keys=False), encoding="utf-8")
            prev = preview_or_apply_tickertape_import(csv_p, cfg_p, apply=False)
            self.assertFalse(prev["applied"])
            self.assertIn("TRENT.NS", prev["added_symbols"])
            applied = preview_or_apply_tickertape_import(csv_p, cfg_p, apply=True)
            self.assertTrue(applied["applied"])
            self.assertTrue(cfg_p.with_suffix(".yaml.bak").exists())
            reloaded = yaml.safe_load(cfg_p.read_text(encoding="utf-8"))
            self.assertIn("TRENT.NS", reloaded["watchlist"])


    def test_v15_live_gtt_tick_rounding_partial_fills_and_sync(self) -> None:
        from src.broker_adapter import ZerodhaKiteAdapter, round_nse_tick
        from src.pilot_runner import sync_live_fills_and_gtts

        # 1. NSE tick-size rounding (<250 -> 0.01, >=250 -> 0.05)
        self.assertEqual(round_nse_tick(142.37), 142.37)
        self.assertEqual(round_nse_tick(1543.17), 1543.15)
        self.assertEqual(round_nse_tick(1543.18), 1543.20)

        # 2. Partial fill attaches GTT for exact filled_quantity, then ratchets GTT on stop raise
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            broker = PaperBroker(self.cfg, base)
            sig = TradeSignal(
                symbol="INFY.NS", timestamp="2026-12-18", side="BUY", order_type="LIMIT",
                strategy_name="ema_rsi_trend", regime="TRENDING", limit_price=1500.0,
                stop_loss=1450.17, target_price=1630.0, atr=25.0, confidence=0.8, rationale="v15 test"
            )
            broker.stage_pending_limit_buy(sig, quantity=20)
            broker.process_pending_order("INFY.NS", 1495.0, 1490.0, "2026-12-19")

            adapter = ZerodhaKiteAdapter({**self.cfg, "mode": "LIVE", "live": {"broker": "kite", "dry_run": True}})
            adapter.get_filled_orders = lambda: [
                {"order_id": "ORD1", "symbol": "INFY.NS", "side": "BUY", "filled_quantity": 12, "pending_quantity": 8, "average_price": 1495.0, "status": "OPEN"}
            ]
            notifier = Notifier({"enabled": True}, dry_run=True)

            res1 = sync_live_fills_and_gtts(self.cfg, base, adapter, broker, notifier)
            self.assertEqual(len(res1["attached_gtts"]), 1)
            self.assertEqual(res1["attached_gtts"][0]["qty"], 12)
            self.assertEqual(res1["attached_gtts"][0]["trigger"], 1450.15)

            broker.tighten_stop_to_breakeven("INFY.NS", "v15 ratchet test")
            res2 = sync_live_fills_and_gtts(self.cfg, base, adapter, broker, notifier)
            self.assertEqual(len(res2["ratcheted_gtts"]), 1)
            self.assertGreater(res2["ratcheted_gtts"][0]["new_trigger"], 1450.15)


    def test_v16_live_non_stop_exit_gtt_cancel_and_day_prune(self) -> None:
        from src.broker_adapter import ZerodhaKiteAdapter
        from src.pilot_runner import execute_live_exit, sync_live_fills_and_gtts

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            broker = PaperBroker(self.cfg, base)
            sig = TradeSignal(
                symbol="TCS.NS", timestamp="2026-12-18", side="BUY", order_type="LIMIT",
                strategy_name="ema_rsi_trend", regime="TRENDING", limit_price=4000.0,
                stop_loss=3850.0, target_price=4390.0, atr=75.0, confidence=0.8, rationale="v16 test"
            )
            broker.stage_pending_limit_buy(sig, quantity=10)

            adapter = ZerodhaKiteAdapter({**self.cfg, "mode": "LIVE", "live": {"broker": "kite", "dry_run": True}})
            notifier = Notifier({"enabled": True}, dry_run=True)

            # 1. Expired DAY order pruning clears unfilled order not present at broker
            res_prune = sync_live_fills_and_gtts(
                self.cfg, base, adapter, broker, notifier, prune_expired_day_orders=True
            )
            self.assertEqual(res_prune["pruned_expired_orders"], ["TCS.NS"])
            self.assertNotIn("TCS.NS", broker.state["pending_orders"])

            # 2. Live non-stop exit (TIME_STOP / LLM_CATALYST_EXIT) cancels GTT & places marketable SELL LIMIT
            gtt = adapter.place_gtt_stop_loss("TCS.NS", 10, 3850.0, 3830.0, "TAGGTT1")
            pos = {"quantity": 10, "gtt_id": gtt.order_id, "gtt_qty": 10}
            lex = execute_live_exit(adapter, "TCS.NS", pos, ref_price=4100.17, timestamp="2026-12-20", reason="LLM_CATALYST_EXIT")
            self.assertTrue(lex["cancelled_gtt"])
            self.assertEqual(lex["sell_order"]["side"], "SELL")
            self.assertEqual(lex["sell_order"]["order_type"], "LIMIT")
            self.assertEqual(lex["sell_order"]["status"], "DRY_RUN")
            # Price is 4100.17 * 0.997 = 4087.869 -> rounded to ₹0.05 tick = 4087.85
            self.assertEqual(lex["sell_order"]["price"], 4087.85)


    def test_v17_intraday_sync_promotes_pending_order_and_attaches_gtt(self) -> None:
        from src.broker_adapter import ZerodhaKiteAdapter
        from src.pilot_runner import sync_live_fills_and_gtts

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            broker = PaperBroker(self.cfg, base)
            sig = TradeSignal(
                symbol="SBIN.NS", timestamp="2026-12-19", side="BUY", order_type="LIMIT",
                strategy_name="ema_rsi_trend", regime="TRENDING", limit_price=850.0,
                stop_loss=820.13, target_price=928.0, atr=15.0, confidence=0.8, rationale="v17 intraday fill"
            )
            # Only staged in pending_orders (NOT yet in positions) — simulates 09:35 IST fill before 15:40 EOD
            broker.stage_pending_limit_buy(sig, quantity=25)
            self.assertNotIn("SBIN.NS", broker.state["positions"])

            adapter = ZerodhaKiteAdapter({**self.cfg, "mode": "LIVE", "live": {"broker": "kite", "dry_run": True}})
            adapter.get_filled_orders = lambda: [
                {"order_id": "ORD935", "symbol": "SBIN.NS", "side": "BUY", "filled_quantity": 25, "pending_quantity": 0, "average_price": 849.5, "status": "COMPLETE"}
            ]
            notifier = Notifier({"enabled": True}, dry_run=True)

            res = sync_live_fills_and_gtts(self.cfg, base, adapter, broker, notifier)
            self.assertIn("SBIN.NS", broker.state["positions"])
            self.assertNotIn("SBIN.NS", broker.state["pending_orders"])
            self.assertEqual(len(res["attached_gtts"]), 1)
            self.assertEqual(res["attached_gtts"][0]["qty"], 25)
            self.assertEqual(res["attached_gtts"][0]["trigger"], 820.15)


    def test_v18_rotation_strategies_and_dual_factor_ensemble(self) -> None:
        from src.rotation_engine import build_rotation_rebalance_plan

        # 1. Default config is 100% active capital (no passive core ETF) + dual_factor_ensemble
        self.assertFalse(self.cfg["core_satellite"]["enabled"])
        self.assertEqual(self.cfg["strategy"]["active"], "dual_factor_ensemble")

        syms = list(self.cfg["watchlist"][:12]) + [self.cfg["core_satellite"]["core_symbol"]]
        bull_data = {s: generate_synthetic_nse_ohlcv(s, 365, "bull") for s in syms}
        bear_data = {s: generate_synthetic_nse_ohlcv(s, 365, "bear") for s in syms}

        # 2. All 3 rotation strategies run cleanly via run_backtest with 0% passive core
        with tempfile.TemporaryDirectory() as tmp:
            for strat in ("monthly_momentum", "low_vol_trend", "dual_factor_ensemble"):
                c = {**self.cfg, "strategy": {**self.cfg["strategy"], "active": strat}}
                summary = run_backtest(bull_data, c, Path(tmp), write_reports=(strat == "dual_factor_ensemble"))
                self.assertEqual(summary.strategy, strat)
                self.assertEqual(summary.core_allocation_pct, 0.0)
                self.assertGreater(summary.net_return_pct, 5.0)
                self.assertGreater(summary.post_tax_equity_inr, 0.0)

        # 3. Rebalance plan emits BUY LIMIT signals in RISK-ON bull and full defensive sells in RISK-OFF bear
        bull_plan = build_rotation_rebalance_plan(bull_data, self.cfg, open_positions={"LEGACY.NS": {"quantity": 10}})
        self.assertTrue(bull_plan["risk_on"])
        self.assertIn("LEGACY.NS", bull_plan["sell_symbols"])
        self.assertGreater(len(bull_plan["buy_signals"]), 0)
        self.assertAlmostEqual(sum(bull_plan["target_weights"].values()), 1.0, places=2)

        bear_plan = build_rotation_rebalance_plan(bear_data, self.cfg, open_positions={"TCS.NS": {"quantity": 10}})
        self.assertFalse(bear_plan["risk_on"])
        self.assertEqual(bear_plan["sell_symbols"], ["TCS.NS"])
        self.assertEqual(bear_plan["buy_signals"], [])


    def test_v19_telegram_advisor_daemon_mechanics_and_callbacks(self) -> None:
        from src.advisor_daemon import AdvisorDaemon
        from src.market_mechanics import compute_ticker_mechanics, detect_urgent_position_alerts
        from src.telegram_client import TelegramBotClient, TelegramIncoming

        # 1. Market mechanics + P0 urgent alerts (STOP_PROXIMITY & SHARP_DROP)
        df = generate_synthetic_nse_ohlcv("INFY.NS", 160, "bull")
        m = compute_ticker_mechanics("INFY.NS", df, live_quote={"ltp": float(df["Close"].iloc[-2]) * 0.96, "bid": 1499.0, "ask": 1500.0})
        self.assertIsNotNone(m)
        self.assertLessEqual(m.day_change_pct, -3.0)
        self.assertIsNotNone(m.spread_bps)
        p0 = detect_urgent_position_alerts(
            {"INFY.NS": {"quantity": 10, "entry_price": m.prev_close, "stop_loss": m.ltp * 0.99}},
            {"INFY.NS": m},
            stop_proximity_pct=1.5,
            sharp_drop_pct=3.0,
        )
        alert_types = {a["type"] for a in p0}
        self.assertIn("STOP_PROXIMITY", alert_types)
        self.assertIn("SHARP_DROP", alert_types)

        # 2. Telegram owner lock rejects stranger chat_id, accepts owner chat_id
        sent_msgs = []
        fake_updates = [
            {"update_id": 100, "message": {"chat": {"id": 999999}, "text": "/portfolio"}},
            {"update_id": 101, "message": {"chat": {"id": 12345}, "text": "/pulse"}},
        ]

        def _fake_tg(method, payload):
            if method == "getUpdates":
                return {"ok": True, "result": fake_updates}
            if method == "sendMessage":
                sent_msgs.append(payload)
                return {"ok": True, "result": {"message_id": len(sent_msgs)}}
            return {"ok": True, "result": True}

        tg = TelegramBotClient("fake_tok", "12345", transport=_fake_tg)
        updates = tg.get_updates(offset=0)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].chat_id, "12345")

        # 3. AdvisorDaemon end-to-end: /pulse, /ask, P1 Buy Call card + one-tap Stage LIMIT idempotency + P2 briefing
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_brain = LocalLLMBrain(
                {"enabled": True, "fetch_live_news": False},
                transport=lambda _m: '{"action": "APPROVE", "event_blackout": false, "rationale": "Clean momentum setup"}',
            )
            daemon = AdvisorDaemon(
                cfg=self.cfg,
                base_dir=base,
                offline_demo=True,
                offline_regime="bull",
                telegram_client=tg,
                brain=fake_brain,
            )
            # Run once at 09:08 IST Monday -> triggers PRE_MARKET briefing + P1 calls + Telegram /pulse
            res = daemon.run_once(now_ist=datetime(2026, 12, 21, 9, 8, tzinfo=IST))
            self.assertEqual(res["telegram_handled"], 1)
            self.assertIn("PRE_MARKET", res["briefings_sent"])
            self.assertGreater(res["p1_calls"], 0)

            # One-tap Stage LIMIT callback stages pending order once & blocks duplicate tap
            prop_id = next(iter(daemon.state["pending_proposals"].keys()))
            prop_sym = daemon.state["pending_proposals"][prop_id]["signal"]["symbol"]
            cb_ev = TelegramIncoming(200, "12345", "callback_query", f"stage:{prop_id}", callback_id="cb1")
            r1 = daemon.handle_incoming_event(cb_ev)
            self.assertIn("Staged", r1)
            self.assertIn(prop_sym, daemon.broker.state["pending_orders"])
            r2 = daemon.handle_incoming_event(cb_ev)
            self.assertIn("Already STAGED", r2)

            # /ask INFY & /portfolio respond cleanly
            ask_reply = daemon.handle_incoming_event(TelegramIncoming(201, "12345", "message", "/ask INFY"))
            self.assertIn("INFY.NS Advisor Brief", ask_reply)
            port_reply = daemon.handle_incoming_event(TelegramIncoming(202, "12345", "message", "/portfolio"))
            self.assertIn("Portfolio Snapshot", port_reply)


    def test_v20_web_control_center_api(self) -> None:
        import stat
        from src.dashboard import ControlCenterController, HTML_UI

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_p = base / "config.yaml"
            cfg_p.write_text(yaml.safe_dump(self.cfg, sort_keys=False), encoding="utf-8")

            self.assertIn("NSE Advisor Pro", HTML_UI)
            ctrl = ControlCenterController(cfg_p, offline_demo=True)
            st = ctrl.get_state_snapshot()
            self.assertEqual(st["active_strategy"], "dual_factor_ensemble")
            self.assertEqual(st["available_cash_inr"], 500_000.0)
            self.assertFalse(st["daemon_running"])

            res_tg = ctrl.save_telegram("tok123", "55555")
            self.assertTrue(res_tg["ok"])
            sess_f = base / "state/.telegram_session.json"
            self.assertEqual(stat.S_IMODE(sess_f.stat().st_mode), 0o600)

            res_st = ctrl.save_strategy("monthly_momentum", True, False)
            self.assertTrue(res_st["ok"])
            self.assertEqual(yaml.safe_load(cfg_p.read_text(encoding="utf-8"))["strategy"]["active"], "monthly_momentum")

    def test_v21_ticker_decision_room_compare_and_visual_scan(self) -> None:
        from src.advisor_daemon import AdvisorDaemon
        from src.dashboard import ControlCenterController
        from src.telegram_client import TelegramBotClient, TelegramIncoming

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_p = base / "config.yaml"
            cfg_p.write_text(yaml.safe_dump(self.cfg, sort_keys=False), encoding="utf-8")
            ctrl = ControlCenterController(cfg_p, offline_demo=True)

            # 1. Multi-turn Ticker Decision Room (Turn 1 deep dive + Turn 2 follow-up)
            dd1 = ctrl.run_deepdive("INFY", reset=True)
            self.assertTrue(dd1["ok"])
            self.assertEqual(dd1["symbol"], "INFY.NS")
            self.assertIn("fundamentals", dd1["packet"])
            self.assertGreater(len(dd1["packet"]["flags"]["green_flags"]), 0)

            dd2 = ctrl.run_deepdive("INFY", message="What are the top risks?", reset=False)
            self.assertTrue(dd2["ok"])
            self.assertEqual(len(ctrl._dd_sessions["INFY.NS"]["history"]), 4)

            # 2. Head-to-Head Compare
            cmp_res = ctrl.run_compare("INFY, TCS, HCLTECH")
            self.assertTrue(cmp_res["ok"])
            self.assertEqual(len(cmp_res["rows"]), 3)
            self.assertTrue(bool(cmp_res["leader"]))

            # 3. Visual Scanner + 1-click Stage LIMIT + Tickertape CSV upload
            scan_res = ctrl.run_visual_scan()
            self.assertTrue(scan_res["ok"])
            self.assertGreater(len(scan_res["buy_signals"]), 0)
            first_sym = scan_res["buy_signals"][0]["symbol"]
            stg = ctrl.stage_visual_signal(first_sym)
            self.assertTrue(stg["ok"])

            tt_res = ctrl.import_tickertape_csv_text("Name,Ticker,Sub-Sector\nTrent Ltd,TRENT,Retail\n")
            self.assertTrue(tt_res["ok"])
            self.assertIn("TRENT.NS", tt_res["added_symbols"])

            # 4. Telegram /deepdive & /compare commands
            tg = TelegramBotClient("tok", "12345", transport=lambda _m, _p: {"ok": True, "result": {}})
            daemon = AdvisorDaemon(self.cfg, base, offline_demo=True, telegram_client=tg)
            r_dd = daemon.handle_incoming_event(TelegramIncoming(301, "12345", "message", "/deepdive INFY"))
            self.assertIn("DEEP DIVE: INFY.NS", r_dd)
            r_cmp = daemon.handle_incoming_event(TelegramIncoming(302, "12345", "message", "/compare INFY TCS"))
            self.assertIn("HEAD-TO-HEAD COMPARE", r_cmp)



    def test_v22_mcp_server_protocol_and_two_step_order_safety(self) -> None:
        from src.mcp_server import NSEMCPServer

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_p = base / "config.yaml"
            cfg_p.write_text(yaml.safe_dump(self.cfg, sort_keys=False), encoding="utf-8")
            srv = NSEMCPServer(cfg_p, offline_demo=True)

            # 1. MCP initialize & tools/list & resources/read
            init_r = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertEqual(init_r["result"]["serverInfo"]["name"], "agent-trade-harness")

            tools_r = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            tool_names = {t["name"] for t in tools_r["result"]["tools"]}
            self.assertIn("deepdive_ticker", tool_names)
            self.assertIn("preview_limit_order", tool_names)
            self.assertIn("confirm_limit_order", tool_names)

            res_r = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "nse://portfolio"}})
            self.assertIn("cash_inr", res_r["result"]["contents"][0]["text"])

            # 2. Research tool calls (deepdive + compare)
            dd_r = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "deepdive_ticker", "arguments": {"symbol": "INFY"}}})
            dd_obj = json.loads(dd_r["result"]["content"][0]["text"])
            self.assertEqual(dd_obj["symbol"], "INFY.NS")

            # 3. Strict 2-step order safety: preview -> confirm -> reject replay & invalid token
            bad_conf = srv.call_tool("confirm_limit_order", {"confirmation_token": "FAKE-TOKEN"})
            self.assertFalse(bad_conf["ok"])

            prev = srv.call_tool("preview_limit_order", {"symbol": "INFY", "limit_price": 1500.0, "stop_loss": 1380.0, "quantity": 10})
            self.assertTrue(prev["approved"])
            tok = prev["confirmation_token"]

            conf1 = srv.call_tool("confirm_limit_order", {"confirmation_token": tok})
            self.assertTrue(conf1["ok"])
            self.assertEqual(conf1["staged_symbol"], "INFY.NS")

            # Replay with same token must be rejected
            conf2 = srv.call_tool("confirm_limit_order", {"confirmation_token": tok})
            self.assertFalse(conf2["ok"])


    def test_v23_gap_hardening_xray_watchdogs_mcp_exit_and_ttl(self) -> None:
        from src.advisor_daemon import AdvisorDaemon
        from src.dashboard import ControlCenterController
        from src.mcp_server import NSEMCPServer
        from src.portfolio_analytics import WatchdogStore, compute_portfolio_xray
        from src.telegram_client import TelegramBotClient, TelegramIncoming

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_p = base / "config.yaml"
            cfg_p.write_text(yaml.safe_dump(self.cfg, sort_keys=False), encoding="utf-8")

            # 1. WatchdogStore add, evaluate trigger once, and remove
            ws = WatchdogStore(base / "state/watchdogs.json")
            r = ws.add_rule("INFY", "price", "<=", 2000.0, note="Accumulate dip")
            df = generate_synthetic_nse_ohlcv("INFY.NS", 160, "bull")
            from src.market_mechanics import compute_ticker_mechanics
            m = compute_ticker_mechanics("INFY.NS", df, live_quote={"ltp": 1500.0})
            fired1 = ws.evaluate({"INFY.NS": m})
            self.assertEqual(len(fired1), 1)
            self.assertEqual(len(ws.evaluate({"INFY.NS": m})), 0)  # Never double-fires
            self.assertTrue(ws.remove_rule(r["id"]))

            # 2. Portfolio X-Ray & STCG->LTCG tax check
            broker = PaperBroker(self.cfg, base)
            sig = TradeSignal("INFY.NS", "2026-01-10", "BUY", "LIMIT", "dual_factor_ensemble", "RISK_ON", 1500.0, 1300.0, 1900.0, 30.0, 0.8, "xray")
            broker.stage_pending_limit_buy(sig, 20)
            broker.process_pending_order("INFY.NS", 1495.0, 1490.0, "2026-01-12")
            xray = compute_portfolio_xray(
                broker.state["positions"],
                {"INFY.NS": df, "NIFTYBEES.NS": generate_synthetic_nse_ohlcv("NIFTYBEES.NS", 160, "bull")},
                self.cfg["sectors"],
                broker.available_cash_for_new_orders(),
                now_ist=datetime(2026, 12, 20, 12, 0, tzinfo=IST),
            )
            self.assertGreater(xray["invested_inr"], 0.0)
            self.assertIn("IT", xray["sector_exposure"])
            self.assertEqual(xray["holdings"][0]["days_to_ltcg"], 23)  # Near-LTCG window!

            # 3. MCP Server: portfolio_xray, add_watchdog, preview/confirm exit, expired token rejection
            srv = NSEMCPServer(cfg_p, offline_demo=True)
            xr_mcp = srv.call_tool("portfolio_xray", {})
            self.assertIn("portfolio_beta", xr_mcp)
            wd_mcp = srv.call_tool("add_watchdog", {"symbol": "BEL", "metric": "price", "operator": "<=", "threshold": 280.0})
            self.assertTrue(wd_mcp["ok"])

            ex_prev = srv.call_tool("preview_exit_position", {"symbol": "INFY", "reason": "MANUAL_EXIT"})
            self.assertTrue(ex_prev["approved"])
            ex_conf = srv.call_tool("confirm_exit_position", {"confirmation_token": ex_prev["confirmation_token"]})
            self.assertTrue(ex_conf["ok"])
            self.assertEqual(ex_conf["closed"]["exit_reason"], "MANUAL_EXIT")

            # Expired buy confirmation token must be rejected
            buy_prev = srv.call_tool("preview_limit_order", {"symbol": "TCS", "limit_price": 4000.0, "stop_loss": 3600.0, "quantity": 5})
            srv._pending_confirmations[buy_prev["confirmation_token"]]["expires_at"] = 0.0
            exp_res = srv.call_tool("confirm_limit_order", {"confirmation_token": buy_prev["confirmation_token"]})
            self.assertFalse(exp_res["ok"])
            self.assertIn("expired", exp_res["error"].lower())

            # 4. Dashboard hardened stage_visual_signal rejects duplicate staging cleanly
            ctrl = ControlCenterController(cfg_p, offline_demo=True)
            sc = ctrl.run_visual_scan()
            sym0 = sc["buy_signals"][0]["symbol"]
            self.assertTrue(ctrl.stage_visual_signal(sym0)["ok"])
            self.assertFalse(ctrl.stage_visual_signal(sym0)["ok"])  # Duplicate rejected by RiskManager

            # 5. Telegram /xray & /watch commands
            tg = TelegramBotClient("tok", "12345", transport=lambda _m, _p: {"ok": True, "result": {}})
            daemon = AdvisorDaemon(self.cfg, base, offline_demo=True, telegram_client=tg)
            self.assertIn("PORTFOLIO X-RAY", daemon.handle_incoming_event(TelegramIncoming(401, "12345", "message", "/xray")))
            self.assertIn("Watchdog set", daemon.handle_incoming_event(TelegramIncoming(402, "12345", "message", "/watch BEL <= 290")))



    def test_v24_nse_official_mcp_client_sse_json_daemon_and_mcp_tools(self):
        from src.advisor_daemon import AdvisorDaemon
        from src.mcp_server import TOOL_DEFINITIONS
        from src.nse_official_mcp import NSEOfficialMCPClient, StreamableHTTPMCPClient
        from src.telegram_client import TelegramIncoming

        seen_headers = []

        def fake_post_sse(url, body, headers, timeout):
            seen_headers.append(dict(headers))
            req = json.loads(body.decode("utf-8"))
            m = req.get("method")
            rid = req.get("id")
            if m == "initialize":
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}
                return (f"event: message\ndata: {json.dumps(resp)}\n\n").encode("utf-8"), {
                    "content-type": "text/event-stream",
                    "mcp-session-id": "nse-sess-123",
                }
            if m == "notifications/initialized":
                return b"", {}
            if m == "tools/list":
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"tools": [{"name": "get_market_breadth"}, {"name": "cm_get_stock_quote"}]}}
                return json.dumps(resp).encode("utf-8"), {"content-type": "application/json"}
            if m == "tools/call":
                tname = req["params"]["name"]
                if tname == "get_market_breadth":
                    payload = {"advances": 2100, "declines": 1150, "unchanged": 90, "ad_ratio": 1.83}
                elif tname == "cm_get_stock_quote":
                    sym = req["params"]["arguments"]["symbol"]
                    payload = {"symbol": sym, "lastPrice": 2845.5, "previousClose": 2800.0, "pChange": 1.63, "totalTradedVolume": 4500000}
                elif tname == "nse_get_market_movers":
                    payload = {"gainers": [{"symbol": "RELIANCE", "pChange": 3.4}], "losers": []}
                elif tname == "get_bulk_quote":
                    payload = [{"symbol": s, "close": 1000.0} for s in req["params"]["arguments"]["symbols"]]
                else:
                    payload = {"ok": True}
                resp = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}
                return (f"data: {json.dumps(resp)}\n\n").encode("utf-8"), {"content-type": "text/event-stream"}
            return b"{}", {"content-type": "application/json"}

        bhav = StreamableHTTPMCPClient("https://mcp.nseindia.in/bhavcopy/cm/mcp", http_post=fake_post_sse)
        live = StreamableHTTPMCPClient("https://mcp.nseindia.in/cmmkt/mcp", http_post=fake_post_sse)
        client = NSEOfficialMCPClient({"nse_official_mcp": {"enabled": True}}, bhavcopy_client=bhav, live_client=live)

        health = client.probe_health()
        self.assertTrue(health["bhavcopy_ok"])
        self.assertTrue(health["live_ok"])
        self.assertEqual(health["bhavcopy_tools"], 2)

        br = client.get_market_breadth()
        self.assertTrue(br["ok"])
        self.assertEqual(br["data"]["advances"], 2100)
        self.assertTrue(any(h.get("Mcp-Session-Id") == "nse-sess-123" for h in seen_headers))

        q = client.get_live_quote("RELIANCE.NS")
        self.assertIsNotNone(q)
        self.assertEqual(q["ltp"], 2845.5)
        self.assertEqual(q["source"], "NSE_OFFICIAL_MCP")

        bulk = client.get_bulk_eod_quotes(["RELIANCE.NS", "TCS.NS"])
        self.assertTrue(bulk["ok"])
        self.assertEqual(len(bulk["data"]), 2)

        tool_names = {t["name"] for t in TOOL_DEFINITIONS}
        self.assertGreaterEqual(len(TOOL_DEFINITIONS), 18)
        self.assertIn("nse_official_market_breadth", tool_names)
        self.assertIn("nse_official_live_movers", tool_names)

        mcp_ex = json.loads((Path(__file__).resolve().parents[1] / "mcp_config.example.json").read_text(encoding="utf-8"))
        self.assertIn("agent-trade-harness", mcp_ex["mcpServers"])
        self.assertIn("nse-bhavcopy", mcp_ex["mcpServers"])
        self.assertIn("cm-market", mcp_ex["mcpServers"])
        self.assertEqual(mcp_ex["mcpServers"]["nse-bhavcopy"]["url"], "https://mcp.nseindia.in/bhavcopy/cm/mcp")
        self.assertEqual(mcp_ex["mcpServers"]["cm-market"]["url"], "https://mcp.nseindia.in/cmmkt/mcp")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sent = []
            fake_tg = type("FakeTG", (), {"send_message": lambda _s, text, **kw: sent.append(text)})()
            daemon = AdvisorDaemon(self.cfg, base, offline_demo=True, telegram_client=fake_tg)
            daemon.nse_mcp = client
            out = daemon.handle_incoming_event(TelegramIncoming(301, "12345", "message", "/breadth"))
            self.assertIn("NSE OFFICIAL MCP", out)
            self.assertIn("2100", out)


    def test_v25_full_ui_settings_kite_and_watchlist_api(self):
        import os
        from src.dashboard import ControlCenterController, HTML_UI

        # Verify all 4 Configuration Studio sub-tabs and core controls are rendered in HTML_UI
        for marker in ("st-broker", "st-strategy", "st-risk", "st-connect", "saveFullSettingsUI", "saveKiteSessionUI", "saveWatchlistUI", "NSE/MSD/67753"):
            self.assertIn(marker, HTML_UI)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg_path = base / "config.yaml"
            cfg_path.write_text((Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            ctrl = ControlCenterController(cfg_path, offline_demo=True)

            # 1. Full settings read
            full = ctrl.get_full_settings()
            self.assertTrue(full["ok"])
            self.assertEqual(full["config"]["mode"], "PAPER_ONLY")
            self.assertFalse(full["meta"]["kite_session_valid_today"])

            # 2. Validation rejections (SEBI OPS cap, VIX ordering, hold_buffer < top_n)
            bad_ops = ctrl.save_full_settings({"risk": {"max_orders_per_second": 12}})
            self.assertFalse(bad_ops["ok"])
            bad_vix = ctrl.save_full_settings({"strategy": {"vix_guard": {"caution_vix": 28.0, "halt_vix": 25.0}}})
            self.assertFalse(bad_vix["ok"])
            bad_rot = ctrl.save_full_settings({"strategy": {"rotation": {"top_n": 8, "hold_buffer": 5}}})
            self.assertFalse(bad_rot["ok"])

            # 3. Full save + SEBI allow_market_orders permanent lock + backup file
            res = ctrl.save_full_settings({
                "capital": {"initial_inr": 750000.0, "product_type": "CNC"},
                "strategy": {"active": "monthly_momentum", "rotation": {"top_n": 6, "hold_buffer": 12}},
                "risk": {"max_orders_per_second": 7, "allow_market_orders": True},
                "tax": {"stcg_rate_pct": 20.0, "ltcg_rate_pct": 12.5},
                "nse_official_mcp": {"timeout_sec": 12, "use_for_breadth": True},
            })
            self.assertTrue(res["ok"], res)
            self.assertTrue(cfg_path.with_suffix(".yaml.bak").exists())
            reloaded = ctrl.load_cfg()
            self.assertEqual(reloaded["capital"]["initial_inr"], 750000.0)
            self.assertEqual(reloaded["strategy"]["active"], "monthly_momentum")
            self.assertEqual(reloaded["risk"]["max_orders_per_second"], 7)
            self.assertFalse(reloaded["risk"]["allow_market_orders"])
            self.assertEqual(reloaded["nse_official_mcp"]["timeout_sec"], 12)

            # 4. Zerodha Kite daily session saver (0600 permissions)
            kres = ctrl.save_kite_credentials("kite_key_1234", "tok_daily_xyz", "AB1234")
            self.assertTrue(kres["ok"])
            ksess = base / "state" / ".kite_session.json"
            self.assertTrue(ksess.exists())
            self.assertEqual(os.stat(ksess).st_mode & 0o777, 0o600)
            full2 = ctrl.get_full_settings()
            self.assertTrue(full2["meta"]["kite_session_valid_today"])
            self.assertEqual(full2["meta"]["kite_user_id"], "AB1234")

            # 5. Visual Watchlist & Sector editor
            wres = ctrl.save_watchlist([
                {"symbol": "trent", "sector": "Retail"},
                {"symbol": "INFY.NS", "sector": "IT"},
                {"symbol": "TRENT.NS", "sector": "Retail"},
            ])
            self.assertTrue(wres["ok"])
            self.assertEqual(wres["count"], 2)
            wl_cfg = ctrl.load_cfg()
            self.assertEqual(wl_cfg["watchlist"], ["TRENT.NS", "INFY.NS"])
            self.assertEqual(wl_cfg["sectors"]["TRENT.NS"], "Retail")

    def test_v26_ux_resilience_bionic_probe_and_reset_defaults(self):
        from src.dashboard import ControlCenterController, HTML_UI
        from src.llm_brain import LocalLLMBrain

        # Verify v26 UX features: global retry cards, Markdown renderer, settings search, AI probe, reset defaults
        for marker in ("renderErrorCard", "renderMarkdown", "filterSettings", "probeLocalLLM", "resetSafeDefaultsUI", "connBanner", "AI Analyst"):
            self.assertIn(marker, HTML_UI)

        # Verify Bionic 1235 <-> 1234 candidate fallback ordering
        b1 = LocalLLMBrain({"enabled": True, "base_url": "http://localhost:1235/v1", "model": "local-model"})
        self.assertEqual(b1._candidate_base_urls(), ["http://localhost:1235/v1", "http://127.0.0.1:1235/v1", "http://localhost:1234/v1", "http://127.0.0.1:1234/v1"])
        b2 = LocalLLMBrain({"enabled": True, "base_url": "http://localhost:1234/v1", "model": "local-model"})
        self.assertEqual(b2._candidate_base_urls(), ["http://localhost:1234/v1", "http://127.0.0.1:1234/v1", "http://localhost:1235/v1", "http://127.0.0.1:1235/v1"])

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg_path = base / "config.yaml"
            cfg_path.write_text((Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            ctrl = ControlCenterController(cfg_path, offline_demo=True)

            probe = ctrl.probe_local_llm()
            self.assertTrue(probe["ok"])
            self.assertEqual(probe["active_model"], "offline-demo-model")

            # Mutate settings then verify reset_safe_defaults restores safe parameters while keeping watchlist
            ctrl.save_watchlist([{"symbol": "TRENT", "sector": "Retail"}])
            ctrl.save_full_settings({"strategy": {"active": "monthly_momentum"}, "risk": {"max_orders_per_second": 8}})
            r = ctrl.reset_safe_defaults()
            self.assertTrue(r["ok"])
            c = ctrl.load_cfg()
            self.assertEqual(c["mode"], "PAPER_ONLY")
            self.assertEqual(c["strategy"]["active"], "dual_factor_ensemble")
            self.assertEqual(c["risk"]["max_orders_per_second"], 5)
            self.assertFalse(c["risk"]["allow_market_orders"])
            self.assertEqual(c["watchlist"], ["TRENT.NS"])


    def test_v27_in_dashboard_llm_model_and_effort_controls(self):
        from src.dashboard import ControlCenterController, HTML_UI
        from src.llm_brain import LocalLLMBrain

        # Verify reasoning_effort payload mapping
        b_high = LocalLLMBrain({"model": "meta/muse-glimmer-1.5", "reasoning_effort": "high", "context_length": 65536})
        pl_high = b_high._build_chat_payload("meta/muse-glimmer-1.5", [{"role": "user", "content": "hi"}])
        self.assertEqual(pl_high["reasoning_effort"], "high")

        b_off = LocalLLMBrain({"model": "meta/muse-glimmer-1.5", "reasoning_effort": "off"})
        pl_off = b_off._build_chat_payload("meta/muse-glimmer-1.5", [{"role": "user", "content": "hi"}])
        self.assertEqual(pl_off["reasoning_effort"], "none")

        b_def = LocalLLMBrain({"model": "meta/muse-glimmer-1.5", "reasoning_effort": "default"})
        pl_def = b_def._build_chat_payload("meta/muse-glimmer-1.5", [{"role": "user", "content": "hi"}])
        self.assertNotIn("reasoning_effort", pl_def)

        # Verify dashboard controller model listing & selection persistence
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "config.yaml"
            cfg_path.write_text((Path(__file__).resolve().parent.parent / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            listed = ctrl.list_local_llm_models()
            self.assertTrue(listed["ok"])
            self.assertGreaterEqual(len(listed["models"]), 1)

            sel = ctrl.select_local_llm(model="meta/muse-glimmer-1.5", reasoning_effort="medium", context_length=65536, load_now=False)
            self.assertTrue(sel["ok"])
            saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["llm_brain"]["model"], "meta/muse-glimmer-1.5")
            self.assertEqual(saved["llm_brain"]["reasoning_effort"], "medium")
            self.assertEqual(saved["llm_brain"]["context_length"], 65536)

            snap = ctrl.get_state_snapshot()
            self.assertEqual(snap["lm_reasoning_effort"], "medium")
            self.assertEqual(snap["lm_context_length"], 65536)

        # Verify Quick LLM Switcher & Effort UI elements exist in HTML_UI
        for marker in ("llmPopover", "popLlmModel", "popLlmEffort", "popLlmCtx", "cfg_llm_model_sel", "cfg_llm_effort", "cfg_llm_ctx", "/api/llm/select", "/api/llm/models"):
            self.assertIn(marker, HTML_UI)


if __name__ == "__main__":
    unittest.main()
