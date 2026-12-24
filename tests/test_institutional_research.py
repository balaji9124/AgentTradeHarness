"""Unit tests covering all 9 Wall Street Institutional Research Playbooks & Dashboard API wiring."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from src.dashboard import ControlCenterController
from src.institutional_research import PLAYBOOK_CATALOG


class TestInstitutionalResearchPlaybooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="nse_pb_test_"))
        repo_root = Path(__file__).resolve().parent.parent
        shutil.copy2(repo_root / "config.yaml", cls.tmp_dir / "config.yaml")
        cls.ctrl = ControlCenterController(cls.tmp_dir / "config.yaml", offline_demo=True)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_catalog_contains_all_nine_playbooks(self) -> None:
        res = self.ctrl.get_playbook_catalog()
        self.assertTrue(res["ok"])
        ids = [p["id"] for p in res["playbooks"]]
        self.assertEqual(
            ids,
            [
                "goldman_screener",
                "morgan_dcf",
                "bridgewater_risk",
                "jpmorgan_earnings",
                "blackrock_portfolio",
                "citadel_technical",
                "harvard_dividend",
                "bain_competitive",
                "renaissance_patterns",
            ],
        )

    def _assert_playbook_contract(self, res: dict, expected_id: str, min_tables: int = 1) -> None:
        self.assertTrue(res.get("ok"), f"{expected_id} failed: {res}")
        self.assertEqual(res.get("playbook_id"), expected_id)
        self.assertGreaterEqual(len(res.get("headline_kpis", [])), 3)
        self.assertGreaterEqual(len(res.get("tables", [])), min_tables)
        self.assertGreater(len(res.get("report_markdown", "")), 80)
        self.assertGreaterEqual(len(res.get("follow_up_prompts", [])), 2)

    def test_01_goldman_screener(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "goldman_screener",
            {"risk_tolerance": "Moderate", "amount_inr": 500000, "time_horizon": "3-5 Years", "preferred_sectors": "IT, Banking"},
        )
        self._assert_playbook_contract(res, "goldman_screener", min_tables=1)
        self.assertGreaterEqual(len(res["tables"][0]["rows"]), 5)

    def test_02_morgan_dcf(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "morgan_dcf",
            {"symbol": "INFY", "discount_rate_override": "", "terminal_growth_pct": 5.0},
        )
        self._assert_playbook_contract(res, "morgan_dcf", min_tables=2)
        self.assertEqual(len(res["tables"][0]["rows"]), 5)  # 5-year FCF projection
        self.assertEqual(len(res["tables"][1]["rows"]), 5)  # 5x5 WACC sensitivity matrix

    def test_03_bridgewater_risk(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "bridgewater_risk",
            {"holdings_text": "RELIANCE:25, HDFCBANK:25, INFY:25, TCS:25", "total_value_inr": 1000000},
        )
        self._assert_playbook_contract(res, "bridgewater_risk", min_tables=2)

    def test_04_jpmorgan_earnings(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "jpmorgan_earnings",
            {"symbol": "TCS", "earnings_date": "2027-01-12"},
        )
        self._assert_playbook_contract(res, "jpmorgan_earnings", min_tables=1)

    def test_05_blackrock_portfolio(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "blackrock_portfolio",
            {
                "age": 34,
                "annual_income_inr": 3000000,
                "savings_inr": 1500000,
                "monthly_sip_inr": 75000,
                "goals": "Financial independence in 12 years",
                "risk_tolerance": "Aggressive",
                "account_type": "Individual — New Tax Regime (India)",
            },
        )
        self._assert_playbook_contract(res, "blackrock_portfolio", min_tables=1)
        self.assertIn("NIFTYBEES.NS", str(res["tables"][0]["rows"]))

    def test_06_citadel_technical(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "citadel_technical",
            {"symbol": "RELIANCE", "current_position": "Long 20 @ ₹1300"},
        )
        self._assert_playbook_contract(res, "citadel_technical", min_tables=2)
        self.assertEqual(len(res["tables"][1]["rows"]), 7)  # 7 Fibonacci levels

    def test_07_harvard_dividend(self) -> None:
        res = self.ctrl.run_playbook_ui(
            "harvard_dividend",
            {"amount_inr": 2500000, "monthly_income_goal_inr": 10000, "account_type": "Individual Demat (India)", "tax_bracket_pct": "30"},
        )
        self._assert_playbook_contract(res, "harvard_dividend", min_tables=2)
        self.assertGreaterEqual(len(res["tables"][0]["rows"]), 15)  # 15-20 dividend stocks

    def test_08_bain_competitive(self) -> None:
        res = self.ctrl.run_playbook_ui("bain_competitive", {"sector": "IT"})
        self._assert_playbook_contract(res, "bain_competitive", min_tables=1)
        self.assertGreaterEqual(len(res["tables"][0]["rows"]), 5)

    def test_09_renaissance_patterns(self) -> None:
        res = self.ctrl.run_playbook_ui("renaissance_patterns", {"symbol": "HDFCBANK", "period": "3Y"})
        self._assert_playbook_contract(res, "renaissance_patterns", min_tables=2)

    def test_playbook_followup_session(self) -> None:
        self.ctrl.run_playbook_ui("blackrock_portfolio", {"age": 30, "savings_inr": 500000})
        fu = self.ctrl.run_playbook_followup_ui("blackrock_portfolio", "How should I rebalance?")
        self.assertTrue(fu["ok"])
        self.assertTrue(len(fu["reply"]) > 20)

    def test_unknown_playbook_returns_error(self) -> None:
        res = self.ctrl.run_playbook_ui("unknown_pb", {})
        self.assertFalse(res["ok"])


    def test_10_auto_stock_intelligence_all_lenses(self) -> None:
        from src.institutional_research import compute_auto_stock_intelligence
        from src.ticker_research import fetch_fundamentals
        cfg = self.ctrl.load_cfg()
        data = self.ctrl._fetch_data(cfg)
        sym = "TCS.NS" if "TCS.NS" in data else next(k for k in data if k.endswith(".NS"))
        fund = fetch_fundamentals(sym, offline=True)
        res = compute_auto_stock_intelligence(
            sym, data[sym], fund, nifty_df=data.get("^NSEI"),
            earnings_info={"blackout": False, "note": "Clear"}, open_positions={}
        )
        self.assertGreaterEqual(res["conviction_score"], 1.0)
        self.assertLessEqual(res["conviction_score"], 10.0)
        for lens in ("goldman", "dcf", "citadel", "jpmorgan", "renaissance"):
            self.assertIn(lens, res)
        self.assertIn("verdict", res["dcf"])
        self.assertIn("rating", res["citadel"])
        self.assertIn("moat", res["goldman"])

    def test_11_auto_deepdive_compare_xray_scan_enriched(self) -> None:
        from unittest.mock import patch
        # Mock _build_brain to None so offline unit tests don't wait on local LLM
        from types import SimpleNamespace
        with patch.object(self.ctrl, "_build_brain", return_value=SimpleNamespace(enabled=False)):
            dd = self.ctrl.run_deepdive("TCS.NS")
            self.assertTrue(dd["ok"])
            self.assertIn("institutional", dd["packet"])
            self.assertIn("conviction_score", dd["packet"]["institutional"])

            cmp_res = self.ctrl.run_compare("TCS, INFY, RELIANCE")
            self.assertTrue(cmp_res["ok"])
            self.assertGreaterEqual(len(cmp_res["rows"]), 2)
            for row in cmp_res["rows"]:
                for key in ("dcf_verdict", "moat", "citadel_rating", "risk_score", "conviction_score"):
                    self.assertIn(key, row)

        xr = self.ctrl.run_portfolio_xray()
        self.assertIn("institutional_risk", xr)
        self.assertIn("bridgewater", xr["institutional_risk"])
        self.assertIn("blackrock", xr["institutional_risk"])
        self.assertIn("recession_stress_dd_pct", xr["institutional_risk"]["bridgewater"])
        self.assertIn("rebalance_rule", xr["institutional_risk"]["blackrock"])

        sc = self.ctrl.run_visual_scan()
        self.assertTrue(sc["ok"])
        for sig in sc.get("buy_signals", []):
            self.assertIn("institutional", sig)
            self.assertIn("conviction_score", sig["institutional"])


if __name__ == "__main__":
    unittest.main()
