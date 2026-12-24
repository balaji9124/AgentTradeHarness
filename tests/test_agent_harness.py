"""Unit & HTTP integration tests for the Universal AI Agent Harness (MCP stdio/HTTP + OpenAPI 3.1)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

import yaml

from src.dashboard import make_dashboard_server
from src.mcp_server import (
    NSEMCPServer,
    RESOURCE_DEFINITIONS,
    TOOL_DEFINITIONS,
    build_agent_connection_guides,
    build_openapi_spec,
)


def _write_temp_cfg(base: Path) -> Path:
    cfg = {
        "mode": "PAPER_ONLY",
        "live": {"broker": "kite", "dry_run": True},
        "capital": {"initial_inr": 500_000.0, "product_type": "CNC"},
        "watchlist": ["RELIANCE.NS", "TCS.NS", "SBIN.NS"],
        "sectors": {"RELIANCE.NS": "Energy", "TCS.NS": "IT", "SBIN.NS": "Banking"},
        "strategy": {"active": "dual_factor_ensemble"},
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
            "earnings_blackout": {"enabled": False},
        },
        "llm_brain": {"provider": "local", "base_url": "http://localhost:1234/v1", "model": "local-model"},
        "paths": {
            "state_file": "state/portfolio.json",
            "trades_log": "logs/trades.jsonl",
            "signals_log": "logs/signals.jsonl",
            "lock_file": "state/pilot.lock",
        },
    }
    p = base / "config.yaml"
    p.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return p


class TestUniversalAgentHarness(unittest.TestCase):
    def test_capabilities_manifest_and_31_tools(self):
        self.assertGreaterEqual(len(TOOL_DEFINITIONS), 31)
        uris = {r["uri"] for r in RESOURCE_DEFINITIONS}
        self.assertIn("nse://capabilities", uris)

        with tempfile.TemporaryDirectory() as tmp:
            cfg_p = _write_temp_cfg(Path(tmp))
            srv = NSEMCPServer(cfg_p, offline_demo=True)

            init_resp = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertIn("instructions", init_resp["result"])

            cap = srv.call_tool("describe_app_capabilities", {})
            self.assertTrue(cap["ok"])
            self.assertGreaterEqual(cap["tool_count"], 31)
            self.assertIn("1_institutional_9_agent_trade", cap["workflows"])

            res_cap = srv.read_resource("nse://capabilities")
            self.assertEqual(res_cap["tool_count"], cap["tool_count"])

    def test_agent_config_update_and_sebi_hard_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_p = _write_temp_cfg(Path(tmp))
            srv = NSEMCPServer(cfg_p, offline_demo=True)

            # Safe update works
            upd = srv.call_tool("update_config", {
                "watchlist_add": ["INFY"],
                "max_open_positions": 8,
                "llm_provider": "openai",
            })
            self.assertTrue(upd["ok"])
            self.assertIn("+watchlist:INFY.NS", upd["updated"])

            got = srv.call_tool("get_config", {})
            self.assertIn("INFY.NS", got["watchlist"])
            self.assertEqual(got["risk"]["max_open_positions"], 8)
            self.assertEqual(got["llm_brain"]["provider"], "openai")

            # Unsafe override MUST be rejected
            bad_live = srv.call_tool("update_config", {"mode": "LIVE"})
            self.assertFalse(bad_live["ok"])
            self.assertIn("SAFETY_LOCK", bad_live["error"])

            bad_mkt = srv.call_tool("update_config", {"allow_market_orders": True})
            self.assertFalse(bad_mkt["ok"])
            self.assertIn("SAFETY_LOCK", bad_mkt["error"])

    def test_institutional_desk_and_order_blocks_via_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_p = _write_temp_cfg(Path(tmp))
            srv = NSEMCPServer(cfg_p, offline_demo=True)

            audit = srv.call_tool("institutional_desk_audit", {"symbol": "RELIANCE"})
            self.assertTrue(audit["ok"])
            self.assertEqual(len(audit["roles"]), 9)

            # Preview first (confirm=false)
            prev = srv.call_tool("stage_institutional_paper_order", {"symbol": "RELIANCE", "confirm": False})
            self.assertEqual(prev["status"], "PREVIEW_ONLY")

            ob = srv.call_tool("analyze_order_blocks", {"symbol": "RELIANCE", "interval": "15m"})
            self.assertTrue(ob["ok"])

    def test_http_mcp_openapi_and_universal_tool_call(self):
        spec = build_openapi_spec("http://127.0.0.1:8585")
        self.assertEqual(spec["openapi"], "3.1.0")
        self.assertIn("/mcp", spec["paths"])
        self.assertIn("/api/agent/call/institutional_desk_audit", spec["paths"])

        guides = build_agent_connection_guides("http://127.0.0.1:8585", "/tmp/demo")
        self.assertIn("claude_desktop_and_claude_code", guides["clients"])
        self.assertIn("gemini_cli", guides["clients"])
        self.assertIn("chatgpt_custom_connector_or_gpt_actions", guides["clients"])

        with tempfile.TemporaryDirectory() as tmp:
            cfg_p = _write_temp_cfg(Path(tmp))
            http_srv, _ = make_dashboard_server(config_path=cfg_p, host="127.0.0.1", port=0, offline_demo=True)
            port = http_srv.server_address[1]
            threading.Thread(target=http_srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{port}"
            try:
                # 1. GET /api/agent/openapi.json
                with urllib.request.urlopen(base + "/api/agent/openapi.json", timeout=10) as r:
                    oa = json.loads(r.read().decode())
                    self.assertEqual(oa["openapi"], "3.1.0")

                # 2. GET /api/agent/connect
                with urllib.request.urlopen(base + "/api/agent/connect", timeout=10) as r:
                    cn = json.loads(r.read().decode())
                    self.assertTrue(cn["ok"])

                # 3. POST /mcp (Streamable HTTP MCP JSON-RPC 2.0)
                req = urllib.request.Request(
                    base + "/mcp",
                    data=json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as r:
                    mcp_res = json.loads(r.read().decode())
                    self.assertGreaterEqual(len(mcp_res["result"]["tools"]), 31)

                # 4. POST /api/agent/call/describe_app_capabilities
                req2 = urllib.request.Request(
                    base + "/api/agent/call/describe_app_capabilities",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=10) as r:
                    call_res = json.loads(r.read().decode())
                    self.assertTrue(call_res["ok"])
                    self.assertGreaterEqual(call_res["result"]["tool_count"], 31)

                # 5. GET / serves the Connect AI Agents modal & trigger button
                with urllib.request.urlopen(base + "/", timeout=10) as r:
                    html = r.read().decode()
                    self.assertIn('id="agentConnectBtn"', html)
                    self.assertIn('id="agentConnectModal"', html)
                    self.assertIn("openAgentConnectModal", html)
                    self.assertIn("selectAgentConnectClient(this.dataset.client)", html)
            finally:
                http_srv.shutdown()


if __name__ == "__main__":
    unittest.main()
