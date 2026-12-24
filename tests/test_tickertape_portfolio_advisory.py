"""Unit tests for Tickertape MCP OAuth 2.1 + PKCE client, portfolio normalization, and daily portfolio advisory."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.dashboard import ControlCenterController
from src.portfolio_advisory import (
    classify_headlines,
    format_telegram_daily_brief,
)
from src.tickertape_mcp import (
    TickertapeMCPClient,
    generate_pkce_pair,
    parse_holdings_csv_text,
)


class TestTickertapePortfolioAdvisory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="nse_tt_test_"))
        repo_root = Path(__file__).resolve().parent.parent
        shutil.copy2(repo_root / "config.yaml", self.tmp_dir / "config.yaml")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_pkce_and_oauth_flow_with_mock_http(self) -> None:
        v, ch = generate_pkce_pair()
        self.assertGreater(len(v), 40)
        self.assertGreater(len(ch), 30)

        def fake_http(url, method="GET", headers=None, body=None):
            if url.endswith("/oauth/register"):
                return 201, {}, json.dumps({"client_id": "tt_client_123"})
            if url.endswith("/oauth/token"):
                return 200, {}, json.dumps(
                    {
                        "access_token": "tok_abc",
                        "refresh_token": "ref_xyz",
                        "expires_in": 3600,
                        "scope": "market_data portfolio",
                    }
                )
            if url.endswith("/mcp"):
                req_obj = json.loads(body.decode("utf-8"))
                m = req_obj.get("method")
                if m == "initialize":
                    return 200, {"mcp-session-id": "sess-1"}, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})
                if m == "notifications/initialized":
                    return 202, {}, ""
                if m == "tools/list":
                    tools = [
                        {"name": "get_portfolio_holdings", "description": "Get user portfolio holdings", "inputSchema": {"type": "object", "properties": {}}},
                        {"name": "place_us_order", "description": "Place order", "inputSchema": {"type": "object", "properties": {}}},
                    ]
                    sse = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': {'tools': tools}})}\n\n"
                    return 200, {"content-type": "text/event-stream"}, sse
                if m == "tools/call":
                    tname = req_obj["params"]["name"]
                    self.assertEqual(tname, "get_portfolio_holdings")
                    payload = {
                        "indian_equities": [
                            {"symbol": "TCS", "name": "Tata Consultancy Services", "qty": 10, "avg_price": 3200, "ltp": 3500, "sector": "IT"},
                            {"symbol": "HDFCBANK", "name": "HDFC Bank", "qty": 20, "avg_price": 1500, "ltp": 1650, "sector": "Banking"},
                        ],
                        "mutual_funds": [
                            {"scheme_name": "Parag Parikh Flexi Cap Direct Growth", "asset_class": "mutual_fund", "invested_value": 100000, "current_value": 125000}
                        ],
                        "gold": [
                            {"name": "Sovereign Gold Bond 2028", "asset_class": "gold", "invested_value": 50000, "current_value": 62000}
                        ],
                    }
                    return 200, {}, json.dumps({"jsonrpc": "2.0", "id": 3, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}})
            return 404, {}, "{}"

        client = TickertapeMCPClient(self.tmp_dir, http_fn=fake_http)
        redir = "http" + "://127.0.0.1:8597/api/tickertape/oauth/callback"
        start = client.start_oauth_flow(redir)
        self.assertTrue(start["ok"])
        self.assertIn("code_challenge=", start["auth_url"])
        self.assertIn("scope=market_data+portfolio", start["auth_url"])

        cb = client.complete_oauth_callback("auth_code_999", start["state"])
        self.assertTrue(cb["ok"])
        self.assertTrue(client.is_connected())

        snap = client.fetch_complete_portfolio()
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["totals"]["indian_equity_count"], 2)
        self.assertEqual(len(snap["mutual_funds"]), 1)
        self.assertEqual(len(snap["gold_other"]), 1)
        self.assertGreater(snap["totals"]["total_current_inr"], 200000)
        self.assertNotIn("place_us_order", snap["called_tools"])

        client.disconnect()
        self.assertFalse(client.is_connected())

    def test_headline_classifier_and_csv_advisory_end_to_end(self) -> None:
        pos = classify_headlines(["TCS bags mega $1.5B cloud transformation contract, profit jumps 14%"])
        self.assertEqual(pos["sentiment"], "POSITIVE")
        self.assertTrue(pos["has_catalyst"])

        neg = classify_headlines(["Company faces SEBI penalty and earnings miss; brokerage downgrades stock"])
        self.assertEqual(neg["sentiment"], "NEGATIVE")

        csv_text = (
            "Symbol,Qty,Avg Price,LTP,Sector\n"
            "TCS,10,3300,3500,IT\n"
            "INFY,20,1450,1520,IT\n"
            "HDFCBANK,25,1520,1640,Banking\n"
        )
        snap = parse_holdings_csv_text(csv_text)
        self.assertEqual(snap["totals"]["indian_equity_count"], 3)

        ctrl = ControlCenterController(self.tmp_dir / "config.yaml", offline_demo=True)
        imp = ctrl.import_portfolio_holdings_csv(csv_text)
        self.assertTrue(imp["ok"])

        with patch.object(ctrl, "_build_brain", return_value=SimpleNamespace(enabled=False)):
            rep = ctrl.run_daily_portfolio_advisory(cached_only=False)
        self.assertTrue(rep["ok"])
        self.assertEqual(len(rep["indian_equities"]), 3)
        self.assertIn("institutional_risk", rep)
        self.assertIn("bridgewater", rep["institutional_risk"])
        self.assertGreaterEqual(rep["health_score"], 1.0)
        self.assertLessEqual(rep["health_score"], 10.0)
        for row in rep["indian_equities"]:
            self.assertIn("action_label", row)
            self.assertIn("conviction_score", row)
            self.assertIn("dcf_verdict", row)

        tg_txt = format_telegram_daily_brief(rep)
        self.assertIn("Daily Portfolio Advisory", tg_txt)
        self.assertIn("Macro Stress -25% Stress DD", tg_txt)


    def test_daemon_tickertape_advisory_command_and_premarket_briefing(self) -> None:
        from datetime import datetime, timezone, timedelta
        from src.advisor_daemon import AdvisorDaemon
        from src.telegram_client import TelegramIncoming
        import yaml

        # Save a Tickertape portfolio snapshot into tmp_dir
        csv_text = "Symbol,Qty,Avg Price,LTP,Sector\nTCS,10,3300,3500,IT\nHDFCBANK,20,1500,1640,Banking\n"
        snap = parse_holdings_csv_text(csv_text)
        TickertapeMCPClient(self.tmp_dir).save_portfolio_snapshot(snap)

        cfg = yaml.safe_load((self.tmp_dir / "config.yaml").read_text(encoding="utf-8"))
        sent_msgs = []
        def fake_tg_transport(method, payload):
            if method == "sendMessage":
                sent_msgs.append(payload.get("text", ""))
                return {"ok": True, "result": {"message_id": len(sent_msgs)}}
            return {"ok": True, "result": []}

        daemon = AdvisorDaemon(
            cfg=cfg,
            base_dir=self.tmp_dir,
            offline_demo=True,
        )
        daemon.tg._transport = fake_tg_transport
        daemon.tg.bot_token = "tok"
        daemon.tg.allowed_chat_id = "12345"
        daemon.brain.enabled = False

        # 1. Verify Tickertape holdings are discovered by daemon
        self.assertEqual(set(daemon._load_tickertape_equity_symbols()), {"TCS.NS", "HDFCBANK.NS"})

        # 2. Verify /advisory Telegram command replies with Daily Portfolio Advisory
        ev = TelegramIncoming(update_id=1, chat_id="12345", kind="message", text="/advisory")
        reply = daemon.handle_incoming_event(ev)
        self.assertIn("Daily Portfolio Advisory", reply)

        # 3. Verify 09:05 IST PRE_MARKET slot auto-sends Tickertape Daily Portfolio Advisory
        ist = timezone(timedelta(hours=5, minutes=30))
        dt_pre = datetime(2026, 12, 22, 9, 6, 0, tzinfo=ist)
        sent_msgs.clear()
        summary = daemon.run_once(now_ist=dt_pre)
        self.assertIn("PRE_MARKET", summary["briefings_sent"])
        self.assertTrue(any("Daily Portfolio Advisory" in m for m in sent_msgs))



    def test_official_pf_tools_whitelist_and_merge_no_inflation(self) -> None:
        from src.tickertape_mcp import normalize_tickertape_payloads

        raw = {
            "pf_stocks_holdings_read": {
                "brokerCount": 1,
                "securities": [
                    {
                        "sid": "INFY",
                        "ticker": "INFY",
                        "name": "Infosys Ltd",
                        "sector": "IT",
                        "quantity": 10,
                        "averagePrice": 1500.0,
                    },
                    {
                        "sid": "TCS",
                        "ticker": "TCS",
                        "name": "Tata Consultancy Services",
                        "sector": "IT",
                        "quantity": 5,
                        "averagePrice": 3500.0,
                    },
                ],
            },
            "pf_stocks_performance_detail_read": {
                "securities": [
                    {
                        "sid": "INFY",
                        "ticker": "INFY",
                        "name": "Infosys Ltd",
                        "investedValue": 15000.0,
                        "currentValue": 16500.0,
                        "pnl": 1500.0,
                        "returnPct": 10.0,
                    },
                    {
                        "sid": "TCS",
                        "ticker": "TCS",
                        "name": "Tata Consultancy Services",
                        "investedValue": 17500.0,
                        "currentValue": 18500.0,
                        "pnl": 1000.0,
                        "returnPct": 5.71,
                    },
                ],
                "totalInvested": 32500.0,
                "totalCurrent": 35000.0,
            },
            "pf_portfolio_value_summary_read": {
                "breakdown": [{"assetClass": "Stocks", "investedValue": 32500.0, "currentValue": 35000.0}],
                "totalInvested": 32500.0,
                "totalCurrent": 35000.0,
                "totalPnl": 2500.0,
                "totalReturnPct": 7.69,
            },
            "pf_gold_holdings_read": {
                "available": False,
                "gramsHeld": 0,
                "investedValue": 0,
                "currentValue": 0,
            },
            "pf_mf_performance_detail_read": 'GET /portfolio/mutualfunds/holdings failed (404)',
        }
        snap = normalize_tickertape_payloads(raw)
        self.assertEqual(snap["totals"]["indian_equity_count"], 2)
        self.assertEqual(snap["totals"]["holdings_count"], 2)
        self.assertAlmostEqual(snap["totals"]["total_invested_inr"], 32500.0, places=2)
        self.assertAlmostEqual(snap["totals"]["total_current_inr"], 35000.0, places=2)
        self.assertEqual(snap["official_summary"]["total_current_inr"], 35000.0)
        by_sym = {x["symbol"]: x for x in snap["indian_equities"]}
        self.assertEqual(by_sym["INFY"]["qty"], 10.0)
        self.assertAlmostEqual(by_sym["INFY"]["ltp"], 1650.0, places=2)
        self.assertEqual(by_sym["INFY"]["sector"], "IT")


if __name__ == "__main__":
    unittest.main()
