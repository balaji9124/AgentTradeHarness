"""Unit tests for Order Block Detection, Volume-at-Price (POC/VA70), Flow Confluence & Edge Audit."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.dashboard import HTML_UI
from src.order_blocks import (
    compute_flow_confluence,
    compute_volume_profile,
    detect_order_blocks,
    evaluate_order_block_edge,
)


def _make_bullish_ob_df() -> pd.DataFrame:
    idx = pd.date_range("2026-12-01 09:15", periods=45, freq="15min")
    rows = []
    p = 1000.0
    for i in range(45):
        if i < 15:
            o = p
            c = p + (0.5 if i % 2 == 0 else -0.4)
            h = max(o, c) + 1.5
            l = min(o, c) - 1.5
            v = 10000
        elif i == 15:
            # Bearish (down) candle right before bullish impulse -> Bullish OB
            o = 1002.0
            c = 998.0
            h = 1003.0
            l = 997.0
            v = 25000
        elif i == 16:
            # Strong bullish impulse breaking prior 7-candle high
            o = 998.5
            c = 1018.0
            h = 1020.0
            l = 998.0
            v = 60000
        elif i == 17:
            o = 1018.0
            c = 1025.0
            h = 1027.0
            l = 1016.0
            v = 40000
        elif i == 25:
            # Retest near OB top without closing below OB bottom
            o = 1012.0
            c = 1009.0
            h = 1014.0
            l = 1002.0
            v = 30000
        else:
            drift = 0.6 if i > 25 else -0.3
            o = p
            c = max(1004.0, p + drift)
            h = max(o, c) + 2.0
            l = max(1003.5, min(o, c) - 1.5)
            v = 15000
        p = c
        rows.append((o, h, l, c, v))
    return pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close", "Volume"])


class OrderBlocksTests(unittest.TestCase):
    def test_volume_profile_poc_and_value_area(self):
        df = _make_bullish_ob_df()
        prof = compute_volume_profile(df, bins=16)
        self.assertTrue(prof["ok"])
        self.assertGreater(prof["poc"], 0)
        self.assertLessEqual(prof["val"], prof["poc"])
        self.assertLessEqual(prof["poc"], prof["vah"])
        self.assertEqual(len(prof["levels"]), 16)
        self.assertEqual(sum(1 for lv in prof["levels"] if lv["is_poc"]), 1)

    def test_detect_bullish_order_block_and_confluence(self):
        df = _make_bullish_ob_df()
        prof = compute_volume_profile(df, bins=16)
        blocks = detect_order_blocks(df, vwap=prof["vwap"])
        self.assertTrue(blocks, "Expected at least one Bullish Order Block to be detected")
        bulls = [b for b in blocks if b["side"] == "BULLISH"]
        self.assertTrue(bulls)
        ob = bulls[0]
        self.assertLess(ob["width_atr"], 2.5)
        self.assertLess(ob["ref_stop"], ob["low"])
        self.assertGreaterEqual(ob["quality"], 10)
        self.assertLessEqual(ob["quality"], 100)

        ltp = float(df["Close"].iloc[-1])
        flow = compute_flow_confluence(ltp, 1.5, prof, blocks)
        self.assertIn(flow["bias"], ("BULLISH", "BEARISH"))
        self.assertGreaterEqual(flow["setup_score"], 0.0)
        self.assertLessEqual(flow["setup_score"], 100.0)

    def test_evaluate_order_block_edge_audit(self):
        df = _make_bullish_ob_df()
        edge = evaluate_order_block_edge(df)
        self.assertTrue(edge["ok"])
        self.assertGreaterEqual(edge["trades"], 1)
        self.assertEqual(len(edge["rules"]), 3)

    def test_dashboard_html_contains_order_blocks_ui(self):
        for marker in (
            'data-sub="scanner:orderblocks"',
            'data-sc-view="orderblocks"',
            'id="obFunnelGrid"',
            'id="obInspectorCard"',
            "async function runOrderBlockFunnel",
            "async function runOrderBlockInspect",
            "/api/orderblocks/scan",
            "/api/orderblocks/analyze",
        ):
            self.assertIn(marker, HTML_UI, f"Missing marker in HTML_UI: {marker}")


    def test_controller_order_blocks_end_to_end_offline(self):
        import tempfile
        from pathlib import Path
        from src.dashboard import ControlCenterController

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = base / "config.yaml"
            cfg_path.write_text(
                "data:\n  cache_dir: data/cache\nuniverse:\n  watchlist:\n    - RELIANCE.NS\n    - TCS.NS\n",
                encoding="utf-8",
            )
            ctrl = ControlCenterController(cfg_path, offline_demo=True)
            one = ctrl.analyze_order_blocks("RELIANCE", interval="15m", include_edge=True)
            self.assertTrue(one["ok"])
            self.assertGreater(one["ltp"], 0)
            self.assertTrue(one["profile"]["ok"])

            scan = ctrl.scan_order_blocks(interval="15m")
            self.assertTrue(scan["ok"])
            self.assertEqual(scan["scanned"], 2)


if __name__ == "__main__":
    unittest.main()
