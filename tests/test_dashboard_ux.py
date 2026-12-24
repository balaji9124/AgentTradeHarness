"""Unit tests for the intuitive Open Positions, Pending Orders, Theme & Tooltip UX."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from src.dashboard import ControlCenterController, HTML_UI
from src.paper_broker import PaperBroker
from src.strategies import TradeSignal


def _make_minimal_config(base_dir: Path, mode: str = "PAPER_ONLY", live_dry_run: bool = True) -> Path:
    cfg = {
        "mode": mode,
        "live": {"dry_run": live_dry_run},
        "capital": {
            "initial_inr": 100000.0,
            "product_type": "CNC",
        },
        "data": {
            "cache_dir": "data/cache",
            "interval": "1d",
        },
        "paths": {
            "state_file": "state/portfolio.json",
            "trades_log": "state/trades.jsonl",
            "signals_log": "state/signals.jsonl",
            "equity_log": "state/equity.jsonl",
            "lock_file": "state/pilot.lock",
        },
        "execution": {
            "order_validity_bars": 2,
            "slippage_bps": 5.0,
            "brokerage_pct": 0.0,
            "stt_pct": 0.1,
            "exchange_txn_pct": 0.00325,
            "sebi_pct": 0.0001,
            "gst_pct": 18.0,
            "stamp_duty_pct": 0.015,
            "dp_charge_inr": 15.93,
        },
        "risk": {
            "max_open_positions": 5,
            "max_position_pct": 25.0,
            "max_daily_loss_pct": 3.0,
            "max_drawdown_pct": 12.0,
            "risk_per_trade_pct": 1.0,
            "allow_market_orders": False,
        },
        "strategy": {"active": "dual_factor_ensemble"},
        "watchlist": ["INFY.NS", "TCS.NS"],
        "sectors": {"INFY.NS": "IT", "TCS.NS": "IT"},
        "session": {"holidays": []},
        "llm_brain": {"enabled": False},
        "telegram": {"enabled": False},
    }
    cfg_path = base_dir / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return cfg_path


class DashboardUXTests(unittest.TestCase):
    def test_snapshot_enriches_positions_with_cached_price_and_pending_orders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = _make_minimal_config(base)
            cache_dir = base / "data" / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "INFY_NS_1d.csv").write_text(
                "Date,Open,High,Low,Close,Volume\n"
                "2026-12-20,1480.0,1520.0,1475.0,1500.0,100000\n"
                "2026-12-21,1505.0,1560.0,1500.0,1550.0,120000\n",
                encoding="utf-8",
            )

            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            cfg = ctrl.load_cfg()
            broker = PaperBroker(cfg, base)
            broker.state["positions"]["INFY.NS"] = {
                "symbol": "INFY.NS",
                "quantity": 10,
                "entry_price": 1500.0,
                "initial_stop_loss": 1440.0,
                "stop_loss": 1500.0,
                "stop_stage": "BREAKEVEN",
                "target_price": 1650.0,
                "highest_price": 1550.0,
                "atr": 30.0,
                "entry_time": "2026-12-18T09:30:00+05:30",
                "last_bar_ts": "2026-12-21",
                "bars_held": 3,
                "strategy_name": "dual_factor_ensemble",
                "entry_charges_inr": 20.0,
                "split_review_required": False,
            }
            sig = TradeSignal(
                symbol="TCS.NS",
                timestamp="2026-12-21",
                side="BUY",
                order_type="LIMIT",
                strategy_name="dual_factor_ensemble",
                regime="TREND",
                limit_price=3490.0,
                stop_loss=3380.0,
                target_price=3750.0,
                atr=55.0,
                confidence=0.8,
                rationale="Test staged order",
            )
            broker.stage_pending_limit_buy(sig, quantity=5)

            snap = ctrl.get_state_snapshot()
            self.assertEqual(snap["open_positions_count"], 1)
            self.assertEqual(snap["pending_orders_count"], 1)
            self.assertIn("TCS.NS", snap["pending_orders"])
            self.assertIn("INFY.NS", snap["positions_enriched"])

            infy = snap["positions_enriched"]["INFY.NS"]
            self.assertEqual(infy["last_price"], 1550.0)
            self.assertEqual(infy["price_source"], "cache")
            self.assertEqual(infy["unrealized_pnl_inr"], 500.0)
            self.assertAlmostEqual(infy["unrealized_pnl_pct"], 3.33, places=2)
            self.assertEqual(infy["status_label"], "Risk-Free (Breakeven)")
            self.assertEqual(infy["status_tone"], "ok")
            self.assertEqual(snap["total_unrealized_pnl_inr"], 500.0)

    def test_close_paper_position_closes_and_updates_cash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = _make_minimal_config(base)
            cache_dir = base / "data" / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "INFY_NS_1d.csv").write_text(
                "Date,Open,High,Low,Close,Volume\n2026-12-21,1500,1560,1495,1550.0,90000\n",
                encoding="utf-8",
            )

            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            broker = PaperBroker(ctrl.load_cfg(), base)
            broker.state["cash_inr"] = 85000.0
            broker.state["positions"]["INFY.NS"] = {
                "symbol": "INFY.NS",
                "quantity": 10,
                "entry_price": 1500.0,
                "initial_stop_loss": 1440.0,
                "stop_loss": 1440.0,
                "stop_stage": "INITIAL",
                "target_price": 1650.0,
                "highest_price": 1550.0,
                "atr": 30.0,
                "entry_time": "2026-12-18T09:30:00+05:30",
                "last_bar_ts": "2026-12-21",
                "bars_held": 2,
                "strategy_name": "dual_factor_ensemble",
                "entry_charges_inr": 15.0,
                "split_review_required": False,
            }
            broker._save_state()

            res = ctrl.close_paper_position("INFY")
            self.assertTrue(res["ok"])
            self.assertEqual(res["symbol"], "INFY.NS")
            self.assertAlmostEqual(res["exit_price"], 1549.23, places=2)

            snap = ctrl.get_state_snapshot()
            self.assertEqual(snap["open_positions_count"], 0)
            self.assertGreater(snap["available_cash_inr"], 100000.0)

    def test_close_paper_position_blocked_in_live_execution_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = _make_minimal_config(base, mode="LIVE", live_dry_run=False)
            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            res = ctrl.close_paper_position("INFY.NS")
            self.assertFalse(res["ok"])
            self.assertIn("LIVE", res["error"])

    def test_cancel_pending_order_releases_reserved_cash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = _make_minimal_config(base)
            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            broker = PaperBroker(ctrl.load_cfg(), base)
            sig = TradeSignal(
                symbol="TCS.NS",
                timestamp="2026-12-21",
                side="BUY",
                order_type="LIMIT",
                strategy_name="dual_factor_ensemble",
                regime="TREND",
                limit_price=3500.0,
                stop_loss=3380.0,
                target_price=3750.0,
                atr=55.0,
                confidence=0.8,
                rationale="Test pending order",
            )
            broker.stage_pending_limit_buy(sig, quantity=4)
            snap_before = ctrl.get_state_snapshot()
            self.assertEqual(snap_before["pending_orders_count"], 1)
            self.assertLess(snap_before["available_cash_inr"], 86000.0)

            res = ctrl.cancel_pending_order("TCS")
            self.assertTrue(res["ok"])
            snap_after = ctrl.get_state_snapshot()
            self.assertEqual(snap_after["pending_orders_count"], 0)
            self.assertAlmostEqual(snap_after["available_cash_inr"], 100000.0, places=2)

    def test_html_ui_has_theme_tooltips_and_positions_ux(self) -> None:
        required_tokens = [
            "prefers-color-scheme: light",
            'data-theme="light"',
            "cycleTheme()",
            'id="themeToggleBtn"',
            'class="help-tip"',
            'id="globalTip"',
            'id="posKpiCard"',
            "scrollToPositions()",
            'id="positionsCard"',
            'id="pendingOrdersWrap"',
            "openClosePosModal(",
            "openModifyPosModal(",
            "cancelPendingOrderUI(",
            "startHotReloadWatcher()",
            "/api/version",
            "ddChartCard",
            "nseChartCanvas",
            "NSEChart",
            "modifyPosModal",
            "closePosModal",
            "/api/candles",
            "/api/positions/modify",
        ]
        for token in required_tokens:
            self.assertIn(token, HTML_UI, f"Missing UX token in HTML_UI: {token}")

    def test_get_candles_returns_indicators_and_position_overlay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = _make_minimal_config(base)
            cache_dir = base / "data" / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            rows = ["Date,Open,High,Low,Close,Volume"]
            for i in range(60):
                px = 1400.0 + i * 2.5
                m = 9 + (i // 28)
                d = (i % 28) + 1
                rows.append(f"2026-{m:02d}-{d:02d},{px - 5:.2f},{px + 10:.2f},{px - 8:.2f},{px:.2f},{100000 + i * 500}")
            (cache_dir / "INFY_NS_1d.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            broker = PaperBroker(ctrl.load_cfg(), base)
            broker.state["positions"]["INFY.NS"] = {
                "symbol": "INFY.NS",
                "quantity": 10,
                "entry_price": 1480.0,
                "initial_stop_loss": 1420.0,
                "stop_loss": 1420.0,
                "stop_stage": "INITIAL",
                "target_price": 1620.0,
                "highest_price": 1545.0,
                "atr": 25.0,
                "entry_time": "2026-12-18T09:30:00+05:30",
                "last_bar_ts": "2026-12-21",
                "bars_held": 3,
                "strategy_name": "dual_factor_ensemble",
                "entry_charges_inr": 15.0,
                "split_review_required": False,
            }
            broker._save_state()

            res = ctrl.get_candles("INFY", tf="1d", limit=60)
            self.assertTrue(res["ok"])
            self.assertEqual(res["symbol"], "INFY.NS")
            self.assertEqual(res["tf"], "1d")
            self.assertEqual(len(res["candles"]), 60)
            last = res["candles"][-1]
            for key in ("t", "o", "h", "l", "c", "v", "ema20", "ema50", "bb_up", "bb_lo", "rsi"):
                self.assertIn(key, last)
            self.assertIsNotNone(res["position"])
            self.assertEqual(res["position"]["stop_loss"], 1420.0)

    def test_partial_close_and_modify_position_levels(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = _make_minimal_config(base)
            cache_dir = base / "data" / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "INFY_NS_1d.csv").write_text(
                "Date,Open,High,Low,Close,Volume\n2026-12-21,1500,1560,1495,1550.0,90000\n",
                encoding="utf-8",
            )

            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            broker = PaperBroker(ctrl.load_cfg(), base)
            broker.state["cash_inr"] = 85000.0
            broker.state["positions"]["INFY.NS"] = {
                "symbol": "INFY.NS",
                "quantity": 10,
                "entry_price": 1500.0,
                "initial_stop_loss": 1440.0,
                "stop_loss": 1440.0,
                "stop_stage": "INITIAL",
                "target_price": 1650.0,
                "highest_price": 1550.0,
                "atr": 30.0,
                "entry_time": "2026-12-18T09:30:00+05:30",
                "last_bar_ts": "2026-12-21",
                "bars_held": 2,
                "strategy_name": "dual_factor_ensemble",
                "entry_charges_inr": 15.0,
                "split_review_required": False,
            }
            broker._save_state()

            # Modify SL/TP -> rounds to 0.05 tick & upgrades stop_stage to TRAILING
            mod_res = ctrl.modify_paper_position("INFY", stop_loss=1510.03, target_price=1700.02)
            self.assertTrue(mod_res["ok"])
            self.assertAlmostEqual(mod_res["position"]["stop_loss"], 1510.05, places=2)
            self.assertAlmostEqual(mod_res["position"]["target_price"], 1700.00, places=2)
            self.assertEqual(mod_res["position"]["stop_stage"], "TRAILING")

            # Reject SL >= TP
            bad_res = ctrl.modify_paper_position("INFY", stop_loss=1700.0, target_price=1600.0)
            self.assertFalse(bad_res["ok"])

            # Partial close 4 shares -> 6 remain
            close_res = ctrl.close_paper_position("INFY", quantity=4)
            self.assertTrue(close_res["ok"])
            snap = ctrl.get_state_snapshot()
            self.assertEqual(snap["open_positions_count"], 1)
            self.assertEqual(snap["positions"]["INFY.NS"]["quantity"], 6)
            self.assertGreater(snap["available_cash_inr"], 90000.0)

            trades_log = (base / "state" / "trades.jsonl").read_text(encoding="utf-8")
            trade_events = [json.loads(line)["event"] for line in trades_log.strip().splitlines()]
            signals_log = (base / "state" / "signals.jsonl").read_text(encoding="utf-8")
            signal_events = [json.loads(line)["event"] for line in signals_log.strip().splitlines()]
            self.assertIn("MODIFY_POSITION_LEVELS", signal_events)
            self.assertIn("PARTIAL_CLOSE_LONG", trade_events)

            # Block modify in LIVE non-dry-run mode
            live_cfg = _make_minimal_config(base, mode="LIVE", live_dry_run=False)
            live_ctrl = ControlCenterController(live_cfg, offline_demo=True)
            live_res = live_ctrl.modify_paper_position("INFY", stop_loss=1500.0, target_price=1700.0)
            self.assertFalse(live_res["ok"])
            self.assertIn("LIVE", live_res["error"])

    def test_auto_reload_change_detection_and_boot_id(self) -> None:
        from src.dashboard import _detect_changed_files, _snapshot_src_mtimes

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src_dir = base / "src"
            src_dir.mkdir(parents=True, exist_ok=True)
            f1 = src_dir / "dashboard.py"
            f1.write_text("# v1\n", encoding="utf-8")
            snap1 = _snapshot_src_mtimes(src_dir)
            self.assertEqual(_detect_changed_files(snap1, snap1), [])

            snap2 = dict(snap1)
            snap2[str(f1)] = snap1[str(f1)] + 2.0
            self.assertEqual(_detect_changed_files(snap1, snap2), ["dashboard.py"])

            cfg_path = _make_minimal_config(base)
            c1 = ControlCenterController(cfg_path, offline_demo=True)
            c2 = ControlCenterController(cfg_path, offline_demo=True)
            self.assertTrue(c1.boot_id)
            self.assertNotEqual(c1.boot_id, c2.boot_id)
            self.assertEqual(c1.get_state_snapshot()["boot_id"], c1.boot_id)


if __name__ == "__main__":
    unittest.main()
