"""Unit tests for the Interactive Help & Learn Center (Stock Market 101, FAQs, Glossary & AI Help)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.dashboard import ControlCenterController, HTML_UI
from src.help_center import (
    APP_FEATURES_MAP,
    FAQ_CATEGORIES,
    FAQ_ITEMS,
    GLOSSARY_ITEMS,
    answer_help_question,
    search_help_knowledge,
)


class HelpCenterTests(unittest.TestCase):
    def test_knowledge_base_integrity(self):
        valid_cats = {c["id"] for c in FAQ_CATEGORIES if c["id"] != "all"}
        seen_ids = set()
        self.assertGreaterEqual(len(FAQ_ITEMS), 25)
        for item in FAQ_ITEMS:
            self.assertNotIn(item["id"], seen_ids)
            seen_ids.add(item["id"])
            self.assertIn(item["category"], valid_cats)
            self.assertTrue(item["q"].strip())
            self.assertTrue(item["a"].strip())
        self.assertGreaterEqual(len(GLOSSARY_ITEMS), 20)
        for g in GLOSSARY_ITEMS:
            self.assertTrue(g["term"].strip())
            self.assertTrue(g["short"].strip())
            self.assertTrue(g["example"].strip())
        self.assertGreaterEqual(len(APP_FEATURES_MAP), 6)

    def test_search_help_knowledge_beginner_and_app_queries(self):
        res_stock = search_help_knowledge("What is a stock and how do people make money?")
        self.assertTrue(res_stock["faqs"])
        self.assertEqual(res_stock["faqs"][0]["id"], "faq-what-is-stock")

        res_tax = search_help_knowledge("STCG and LTCG tax in India")
        self.assertTrue(res_tax["faqs"])
        self.assertIn("tax", res_tax["faqs"][0]["q"].lower())
        self.assertTrue(any("STCG" in g["term"] or "LTCG" in g["term"] for g in res_tax["glossary"]))

        res_915 = search_help_knowledge("Why is 9:15 to 9:30 AM blocked?")
        self.assertTrue(res_915["faqs"])
        self.assertEqual(res_915["faqs"][0]["id"], "faq-why-915-blocked")

    def test_answer_help_question_offline_fallback_and_validation(self):
        empty = answer_help_question("   ", use_llm=False)
        self.assertFalse(empty["ok"])

        ans = answer_help_question("Will this app spend my real money?", use_llm=False)
        self.assertTrue(ans["ok"])
        self.assertEqual(ans["source"], "built_in_guide")
        self.assertIn("PAPER_ONLY", ans["answer"])

        unmatched = answer_help_question("zxqvbnm12345", use_llm=False)
        self.assertTrue(unmatched["ok"])
        self.assertIn("offline guide", unmatched["answer"].lower())

    def test_dashboard_html_contains_help_center(self):
        for marker in (
            'id="tab-help"',
            'data-tab="help"',
            'id="helpQuickBtn"',
            'id="helpSearchInput"',
            'id="helpCalcCard"',
            'id="helpFaqList"',
            'id="helpGlossGrid"',
            "function initHelpCenterUI()",
            "function updateHelpCalc()",
            "async function askHelpAssistant()",
            "/api/help/ask",
        ):
            self.assertIn(marker, HTML_UI, f"Missing expected marker in HTML_UI: {marker}")

    def test_controller_ask_help_works_without_llm(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = base / "config.yaml"
            cfg_path.write_text("execution:\n  mode: PAPER_ONLY\nllm_brain:\n  enabled: false\n", encoding="utf-8")
            ctrl = ControlCenterController(cfg_path, base)
            res = ctrl.ask_help("What is stop loss and R:R ratio?")
            self.assertTrue(res["ok"])
            self.assertIn("Stop-Loss", res["answer"])


if __name__ == "__main__":
    unittest.main()
