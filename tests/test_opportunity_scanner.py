"""Unit tests for the Dynamic NSE Multi-Horizon Opportunity Scanner (Intraday, Short, Medium & Long-Term)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
import yaml

from src.dashboard import ControlCenterController
from src.opportunity_scanner import (
    build_dynamic_universe,
    detect_intraday_breakout_or_scalp,
    scan_multi_horizon_opportunities,
)


def _copy_repo_config(root: Path) -> Path:
    src_cfg = Path(__file__).resolve().parents[1] / "config.yaml"
    cfg = yaml.safe_load(src_cfg.read_text(encoding="utf-8"))
    cfg["mode"] = "PAPER_ONLY"
    cfg.setdefault("llm_brain", {})["enabled"] = False
    cfg_path = root / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    (root / "state").mkdir(exist_ok=True)
    return cfg_path


def _make_intraday_orb_breakout_df() -> pd.DataFrame:
    """Build deterministic 5m intraday bars with a clean ORB-15 + VWAP + volume breakout on the final bar."""
    idx = pd.date_range("2026-12-21 09:15:00", periods=35, freq="5min")
    base = np.linspace(1000.0, 1012.0, len(idx))
    opens = base - 0.8
    closes = base + 0.5
    highs = np.maximum(opens, closes) + 1.2
    lows = np.minimum(opens, closes) - 1.0
    vols = np.full(len(idx), 50_000, dtype=int)

    # First 3 bars (09:15-09:25) define ORB High around 1004
    highs[:3] = [1003.0, 1004.0, 1003.5]
    lows[:3] = [998.0, 999.0, 999.5]

    # Final bar breaks out strongly above ORB High & VWAP with 2.6x volume surge
    opens[-1] = 1012.0
    closes[-1] = 1018.5
    highs[-1] = 1019.2
    lows[-1] = 1011.5
    vols[-1] = 130_000

    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols},
        index=idx,
    )


class TestOpportunityScanner(unittest.TestCase):
    def test_dynamic_universe_expands_beyond_fixed_watchlist_and_ingests_live_movers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = _copy_repo_config(root)
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

            fake_mcp = mock.MagicMock()
            fake_mcp.enabled = True
            fake_mcp.get_live_movers.return_value = {
                "ok": True,
                "data": {"top_gainers": [{"symbol": "ZOMATO"}, {"symbol": "KPITTECH"}]},
            }

            uni_dyn = build_dynamic_universe(cfg, root, universe_mode="dynamic", nse_mcp=fake_mcp, offline=False)
            self.assertGreater(uni_dyn["total_count"], 120)
            self.assertIn("ZOMATO.NS", uni_dyn["symbols"])
            self.assertIn("KPITTECH.NS", uni_dyn["symbols"])
            self.assertEqual(uni_dyn["live_movers_count"], 2)

            uni_wl = build_dynamic_universe(cfg, root, universe_mode="watchlist", offline=True)
            self.assertEqual(uni_wl["total_count"], len(cfg["watchlist"]))

    def test_intraday_orb_breakout_detection_and_guardrails(self) -> None:
        df = _make_intraday_orb_breakout_df()
        hit = detect_intraday_breakout_or_scalp("RELIANCE.NS", df, interval="5m", min_rr=1.5)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit["horizon"], "intraday")
        self.assertEqual(hit["product_type"], "MIS")
        self.assertEqual(hit["order_type"], "LIMIT")
        self.assertGreaterEqual(hit["rr_ratio"], 1.5)
        self.assertLess(hit["stop_loss"], hit["limit_price"])
        self.assertGreater(hit["target_price"], hit["limit_price"])
        self.assertEqual(hit["guardrails_passed"], hit["guardrails_total"])

        # Bearish bar should not trigger a long breakout
        df_bad = df.copy()
        df_bad.iloc[-1, df_bad.columns.get_loc("Close")] = 990.0
        df_bad.iloc[-1, df_bad.columns.get_loc("Open")] = 1005.0
        self.assertIsNone(detect_intraday_breakout_or_scalp("RELIANCE.NS", df_bad, interval="5m"))

    def test_multi_horizon_scan_end_to_end_and_dashboard_controller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = _copy_repo_config(root)
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

            res = scan_multi_horizon_opportunities(
                cfg=cfg,
                base_dir=root,
                universe_mode="watchlist",
                horizons=["intraday", "short_term", "medium_term", "long_term"],
                intraday_interval="5m",
                offline=True,
                max_per_horizon=5,
            )
            self.assertTrue(res["ok"])
            self.assertIn("horizons", res)
            for h in ("intraday", "short_term", "medium_term", "long_term"):
                self.assertIn(h, res["horizons"])
            total_found = sum(res["counts"].values())
            self.assertGreater(total_found, 0)

            # Verify controller endpoint method registers stageable signals cleanly
            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            api_res = ctrl.run_multi_horizon_scan(universe_mode="watchlist", intraday_interval="5m")
            self.assertTrue(api_res["ok"])
            self.assertNotIn("stageable_signals", api_res)
            self.assertGreater(len(ctrl._last_scan_signals), 0)

    def test_telegram_opportunities_command_and_interactive_menu(self) -> None:
        from src.advisor_daemon import AdvisorDaemon
        from src.opportunity_scanner import format_telegram_opportunities
        from src.telegram_client import TelegramIncoming

        # Verify HTML escaping in formatter
        fake_res = {
            "universe": {"scanned_daily": 130, "total_symbols": 135, "live_movers_added": 12},
            "market_guard": {"breadth_pct": 64.0, "india_vix": 14.2, "vix_halted": False},
            "horizons": {
                "intraday": [
                    {
                        "symbol": "TCS.NS",
                        "setup_type": "ORB-15 & <VWAP> Breakout",
                        "product_type": "MIS",
                        "limit_price": 3910.0,
                        "stop_loss": 3880.0,
                        "target_price": 3970.0,
                        "rr_ratio": 2.0,
                        "confidence_pct": 88,
                        "guardrails_passed": 7,
                        "guardrails_total": 7,
                    }
                ]
            },
        }
        msg = format_telegram_opportunities(fake_res, horizons=["intraday"])
        self.assertIn("ORB-15 &amp; &lt;VWAP&gt; Breakout", msg)
        self.assertNotIn("<VWAP>", msg)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = _copy_repo_config(root)
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            daemon = AdvisorDaemon(cfg, root, offline_demo=True)
            sent: list[tuple[str, dict | None]] = []
            daemon.tg = mock.MagicMock()
            daemon.tg.send_message.side_effect = lambda text, **kw: sent.append((text, kw.get("reply_markup")))

            # 1. /menu opens interactive main menu keyboard
            ev_menu = TelegramIncoming(update_id=1, chat_id="12345", kind="message", text="/menu")
            daemon.handle_incoming_event(ev_menu)
            self.assertIn("Interactive Menu", sent[-1][0])
            self.assertIn("inline_keyboard", sent[-1][1] or {})

            # 2. Tapping menu:opps opens 4-horizon sub-menu
            ev_opps_menu = TelegramIncoming(
                update_id=2, chat_id="12345", kind="callback_query", text="menu:opps", callback_id="cb1"
            )
            daemon.handle_incoming_event(ev_opps_menu)
            self.assertIn("Choose Horizon", sent[-1][0])
            kb_flat = [b["callback_data"] for row in (sent[-1][1] or {})["inline_keyboard"] for b in row]
            self.assertIn("opps:intraday:5m", kb_flat)
            self.assertIn("opps:long_term", kb_flat)

            # 3. Tapping menu:prompt_watch + plain text reply sets watchdog without slash command
            ev_pw = TelegramIncoming(
                update_id=3, chat_id="12345", kind="callback_query", text="menu:prompt_watch", callback_id="cb2"
            )
            daemon.handle_incoming_event(ev_pw)
            self.assertEqual(daemon.state.get("pending_input"), "watch")

            ev_rule = TelegramIncoming(update_id=4, chat_id="12345", kind="message", text="BEL <= 300")
            reply_rule = daemon.handle_incoming_event(ev_rule)
            self.assertIn("Watchdog set", reply_rule)
            self.assertIsNone(daemon.state.get("pending_input"))

            # 4. /opportunities intraday watchlist executes cleanly
            ev_cmd = TelegramIncoming(
                update_id=5, chat_id="12345", kind="message", text="/opportunities intraday watchlist"
            )
            reply_cmd = daemon.handle_incoming_event(ev_cmd)
            self.assertIn("NSE Dynamic Opportunities", reply_cmd)


if __name__ == "__main__":
    unittest.main()
