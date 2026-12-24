"""Zero-dependency Model Context Protocol (MCP) stdio JSON-RPC 2.0 server for NSE Active Trader & Advisor.

Allows ANY MCP-compatible AI agent (LM Studio Bionic, Claude Desktop, Claude Code, Cursor, Gemini CLI) to:
  1. Inspect live portfolio, NSE session status, watchlist, and config via MCP Resources.
  2. Research tickers (deep dive, head-to-head compare, factor scan, backtest, market pulse) via MCP Tools.
  3. Operate the app (switch strategy, reconcile broker, send Telegram alerts).
  4. Stage/execute trades ONLY through a strict two-step Preview -> Confirm Token safety gate
     enforcing RiskManager, SEBI LIMIT-only (NSE/MSD/67753), tick rounding, and dual-key LIVE locks.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from src.backtester import run_backtest
from src.broker_adapter import create_broker_adapter, make_client_order_id, reconcile_position_maps, round_nse_tick
from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.llm_brain import LocalLLMBrain
from src.market_mechanics import compute_ticker_mechanics
from src.locking import acquire_state_lock
from src.nse_official_mcp import NSEOfficialMCPClient
from src.paper_broker import PaperBroker
from src.portfolio_analytics import WatchdogStore, compute_portfolio_xray
from src.risk_manager import RiskManager
from src.rotation_engine import build_rotation_rebalance_plan
from src.session_clock import IST, get_nse_session_status
from src.strategies import TradeSignal
from src.telegram_client import TelegramBotClient, load_telegram_credentials
from src.ticker_research import build_deepdive_packet, compare_tickers, fetch_screener_fundamentals, normalize_nse_symbol

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "agent-trade-harness", "version": "22.0.0"}

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "get_portfolio_status",
        "description": "Read current portfolio cash, open positions, GTT stop-losses, pending LIMIT orders, active strategy, and NSE session status.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_market_pulse",
        "description": "Get live NSE market regime (NIFTYBEES vs EMA100/200), watchlist breadth, top gainers, and top laggards.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "deepdive_ticker",
        "description": "Run a full investment deep dive on any NSE ticker: live price mechanics (LTP, VWAP, RVOL, EMAs, RSI, 3M RS), fundamentals (P/E, ROE, revenue/earnings growth, D/E), automatic green/red flags, earnings blackout, portfolio correlation, and fresh news.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "NSE ticker symbol, e.g. INFY, BEL, or TCS.NS"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "compare_tickers",
        "description": "Compare 2 to 4 NSE tickers head-to-head on momentum, trend, P/E, ROE, revenue growth, debt, quality flags, and composite score.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of 2 to 4 NSE tickers, e.g. ['INFY', 'TCS', 'HCLTECH']",
                }
            },
            "required": ["symbols"],
        },
    },
    {
        "name": "scan_factor_signals",
        "description": "Run the active NSE factor rotation strategy (Dual-Factor Ensemble / Monthly Momentum / Low-Vol Trend) to get today's BUY LIMIT and rebalance SELL calls.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "run_strategy_backtest",
        "description": "Run a zero-lookahead historical backtest (including Zerodha CNC fees and Indian STCG/LTCG/Liquid taxes) for a specified strategy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "strategy": {
                    "type": "string",
                    "enum": ["dual_factor_ensemble", "monthly_momentum", "low_vol_trend", "auto_regime"],
                    "description": "Optional strategy override (defaults to active strategy in config.yaml).",
                }
            },
            "required": [],
        },
    },
    {
        "name": "preview_limit_order",
        "description": "STEP 1 of safe order execution. Validates a BUY LIMIT order against RiskManager, earnings blackout, NSE tick rounding, and capital limits, returning a confirmation_token. NEVER executes immediately.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "NSE ticker e.g. INFY or INFY.NS"},
                "limit_price": {"type": "number", "description": "Exact LIMIT buy price in INR"},
                "stop_loss": {"type": "number", "description": "Catastrophe/initial stop-loss price in INR (must be < limit_price)"},
                "quantity": {"type": "integer", "description": "Optional share quantity; if omitted, RiskManager sizes it automatically"},
                "rationale": {"type": "string", "description": "Short reason for the trade"},
            },
            "required": ["symbol", "limit_price", "stop_loss"],
        },
    },
    {
        "name": "confirm_limit_order",
        "description": "STEP 2 of safe order execution. Stages (in PAPER_ONLY) or dispatches (if LIVE & dual-key armed) a previously previewed order using its one-time confirmation_token. Call ONLY after explicit user approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "confirmation_token": {"type": "string", "description": "One-time token returned by preview_limit_order"}
            },
            "required": ["confirmation_token"],
        },
    },
    {
        "name": "switch_strategy",
        "description": "Switch the app's active strategy in config.yaml (creates a .yaml.bak backup first).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "strategy": {
                    "type": "string",
                    "enum": ["dual_factor_ensemble", "monthly_momentum", "low_vol_trend", "auto_regime"],
                }
            },
            "required": ["strategy"],
        },
    },
    {
        "name": "reconcile_broker",
        "description": "Check dual-key LIVE arming status and reconcile local positions against Zerodha Kite (or PaperBroker).",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "send_telegram_alert",
        "description": "Send a formatted alert or research note directly to the user's private Telegram bot chat.",
        "inputSchema": {
            "type": "object",
            "properties": {"message": {"type": "string", "description": "Message text to send to owner's Telegram"}},
            "required": ["message"],
        },
    },
    {
        "name": "portfolio_xray",
        "description": "Run a full Portfolio X-Ray: sector concentration, 63d correlation clusters, portfolio beta, estimated Nifty -10% crash stress loss, and Indian STCG->LTCG holding-period tax optimizer.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "add_watchdog",
        "description": "Create a custom live price or RSI watchdog alert (monitored every 60s by the Advisor Daemon and pushed to Telegram).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "NSE ticker e.g. BEL or INFY.NS"},
                "metric": {"type": "string", "enum": ["price", "rsi"]},
                "operator": {"type": "string", "enum": ["<=", ">=", "<", ">"]},
                "threshold": {"type": "number"},
                "note": {"type": "string"},
            },
            "required": ["symbol", "metric", "operator", "threshold"],
        },
    },
    {
        "name": "preview_exit_position",
        "description": "STEP 1 of safe position exit. Returns current open position details and a 5-minute confirmation_token before exiting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "confirm_exit_position",
        "description": "STEP 2 of safe position exit. Cancels active GTT and places marketable SELL LIMIT (in LIVE mode) or closes in PAPER ledger using confirmation_token.",
        "inputSchema": {
            "type": "object",
            "properties": {"confirmation_token": {"type": "string"}},
            "required": ["confirmation_token"],
        },
    },
    {
        "name": "cancel_pending_order",
        "description": "Cancel a staged pending LIMIT order from the local ledger.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "nse_official_market_breadth",
        "description": "Query NSE India's official Bhavcopy MCP server for exchange-wide market breadth (advances, declines, unchanged, A/D ratio).",
        "inputSchema": {
            "type": "object",
            "properties": {"date": {"type": "string", "description": "Optional YYYY-MM-DD trading date"}},
        },
    },
    {
        "name": "nse_official_live_movers",
        "description": "Query NSE India's official CM Market Live MCP server for near-live top gainers/losers and feed freshness.",
        "inputSchema": {
            "type": "object",
            "properties": {"top_n": {"type": "integer", "description": "Number of top movers (default 10)"}},
        },
    },
    {
        "name": "screener_company_report",
        "description": "Fetch Indian equity fundamentals directly from Screener.in (no login required): Market Cap, P/E, P/B, ROE, ROCE, OPM, Debt/Equity, 3Y/5Y/TTM sales & profit growth, quarterly results, shareholding trend, and Screener pros/cons.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "NSE ticker symbol e.g. INFY, RELIANCE, HDFCBANK"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "describe_app_capabilities",
        "description": "Return a complete, self-documenting AI Agent Manual of the entire NSE Paper Trader app — all workflows, tools, safety locks, configuration keys, and recommended multi-step recipes — so any AI agent can operate 100% of the app without reading source code.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "institutional_desk_audit",
        "description": "Run the full 9-Role Institutional NSE Paper Desk Audit on a ticker: Market Scanner, Whale/FII-DII Flow, Loughran-McDonald (2011) Sentiment, Volume/POC, Amihud (2002) + Corwin-Schultz (2012) Liquidity, Governance/Red-Flags, 6 Peer-Reviewed SSRN Strategies (TSMOM, Vol-Managed 12-1, 52W High, BAB, QMJ, OB/EMA), RiskManager, and Paper Executor preview.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "NSE ticker symbol e.g. SBIN, RELIANCE, TCS"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "institutional_desk_scan",
        "description": "Run the parallel 9-Role Institutional Funnel Scan across the watchlist and rank NSE paper-trade candidates by approval status and composite SSRN/institutional score.",
        "inputSchema": {
            "type": "object",
            "properties": {"max_symbols": {"type": "integer", "description": "Maximum watchlist symbols to scan (default 12, max 30)"}},
        },
    },
    {
        "name": "stage_institutional_paper_order",
        "description": "Two-step safe PAPER_ONLY LIMIT order staging from the 9-Role Institutional Desk. Call with confirm=false first to preview exact LIMIT price, Stop-Loss, Target, volatility-scaled qty, and gate status; call with confirm=true only after human approval to stage the PAPER_ONLY order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "NSE ticker symbol e.g. SBIN"},
                "confirm": {"type": "boolean", "description": "false = preview only (default); true = stage PAPER_ONLY LIMIT order after human confirmation"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "analyze_order_blocks",
        "description": "Analyze institutional Order Blocks (supply/demand zones), Volume-at-Price Profile (POC, VAH, VAL), VWAP, and historical edge audit for an NSE stock.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "NSE ticker symbol"},
                "interval": {"type": "string", "enum": ["15m", "1d"], "description": "Candle interval (default 15m)"},
                "include_edge": {"type": "boolean", "description": "Include historical edge audit (default true)"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "scan_order_blocks_funnel",
        "description": "Scan the NSE watchlist for high-confluence institutional Order Block & Volume Profile setups.",
        "inputSchema": {
            "type": "object",
            "properties": {"interval": {"type": "string", "enum": ["15m", "1d"], "description": "Candle interval (default 15m)"}},
        },
    },
    {
        "name": "modify_position_levels",
        "description": "Modify Stop-Loss and/or Target Price on an open paper position.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Open NSE ticker symbol"},
                "stop_loss": {"type": "number", "description": "New Stop-Loss price in INR"},
                "target_price": {"type": "number", "description": "New Target price in INR"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "scan_multi_horizon_opportunities",
        "description": "Scan liquid NSE equities across Intraday (5m/15m ORB/VWAP), Short-Term Swing, Medium-Term Positional, or Long-Term Compounder horizons gated by India VIX, breadth, and earnings blackouts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "horizon": {"type": "string", "enum": ["intraday", "swing", "positional", "long_term"], "description": "Target horizon (default swing)"},
                "limit": {"type": "integer", "description": "Max results per horizon (default 8)"},
            },
        },
    },
    {
        "name": "run_research_playbook",
        "description": "Run one of the 9 institutional Wall Street research playbooks (dcf, quality, macro, earnings, allocation, technicals, dividend, moat, quant) on an NSE stock or portfolio topic.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "playbook_id": {"type": "string", "enum": ["dcf", "quality", "macro", "earnings", "allocation", "technicals", "dividend", "moat", "quant"]},
                "symbol": {"type": "string", "description": "NSE ticker symbol e.g. TCS, HDFCBANK"},
            },
            "required": ["playbook_id"],
        },
    },
    {
        "name": "get_config",
        "description": "Read the full sanitized app configuration (mode, capital, risk caps, strategy, watchlist, sectors, AI provider, earnings blackout). Never exposes secret tokens.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "update_config",
        "description": "Safely update app configuration from the agent window (watchlist add/remove, capital, risk caps, liquidity/pledge gates, AI provider/model, earnings blackout). Hard-blocks unsafe overrides: allow_market_orders stays false, max_orders_per_second <= 9, and mode cannot be switched to LIVE by an agent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "watchlist_add": {"type": "array", "items": {"type": "string"}, "description": "NSE symbols to add to watchlist"},
                "watchlist_remove": {"type": "array", "items": {"type": "string"}, "description": "NSE symbols to remove from watchlist"},
                "capital_initial_inr": {"type": "number"},
                "max_risk_per_trade_pct": {"type": "number"},
                "max_portfolio_heat_pct": {"type": "number"},
                "max_open_positions": {"type": "integer"},
                "max_position_pct": {"type": "number"},
                "daily_max_loss_pct": {"type": "number"},
                "max_portfolio_drawdown_pct": {"type": "number"},
                "min_adv_inr": {"type": "number"},
                "max_promoter_pledge_pct": {"type": "number"},
                "earnings_blackout_enabled": {"type": "boolean"},
                "llm_provider": {"type": "string", "enum": ["local", "openai", "anthropic", "grok", "gemini"]},
                "llm_model": {"type": "string"},
                "llm_base_url": {"type": "string"},
            },
        },
    },
    {
        "name": "ask_help_center",
        "description": "Query the built-in Help & Learn 101 knowledge base for trading concepts, SEBI compliance rules, or app workflow guidance.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Question to answer"}},
            "required": ["query"],
        },
    },
]

RESOURCE_DEFINITIONS: List[Dict[str, str]] = [
    {"uri": "nse://capabilities", "name": "Complete AI Agent Capability Manual", "mimeType": "application/json", "description": "Self-describing map of all app features, 31 tools, safety rules, and multi-step workflows."},
    {"uri": "nse://portfolio", "name": "Live Portfolio State", "mimeType": "application/json", "description": "Current cash, open positions, GTT stops, and pending LIMIT orders."},
    {"uri": "nse://config", "name": "Active Trading Configuration", "mimeType": "application/json", "description": "Active strategy, risk caps, watchlist, and live safety locks."},
    {"uri": "nse://session", "name": "NSE IST Session Clock", "mimeType": "application/json", "description": "Current NSE IST market phase, trading-day check, and allowed actions."},
]

PROMPT_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "morning_market_briefing",
        "description": "Generate an owner-level NSE pre-market briefing combining market pulse, open positions, and today's 9-agent institutional funnel scan.",
        "arguments": [],
    },
    {
        "name": "investigate_stock_before_buying",
        "description": "Run a disciplined 9-Role Institutional Audit + Bull vs Bear analysis on an NSE stock before staging a paper trade.",
        "arguments": [{"name": "symbol", "description": "NSE stock ticker e.g. INFY or BEL", "required": True}],
    },
    {
        "name": "operate_paper_desk",
        "description": "Full autonomous-with-approval paper desk workflow: read capabilities, scan watchlist via 9-role desk, audit top candidate, preview LIMIT order, and wait for human approval before confirming.",
        "arguments": [],
    },
]


class NSEMCPServer:
    """Self-contained MCP JSON-RPC 2.0 handler with strict two-step order confirmation."""

    def __init__(self, config_path: Path, offline_demo: bool = False):
        self.config_path = config_path.resolve()
        self.base_dir = self.config_path.parent
        self.offline_demo = offline_demo
        self._pending_confirmations: Dict[str, Dict[str, Any]] = {}

    def _load_cfg(self) -> Dict[str, Any]:
        return yaml.safe_load(self.config_path.read_text(encoding="utf-8"))

    def _get_broker(self, cfg: Dict[str, Any]) -> PaperBroker:
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        return PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)

    def _fetch_data(self, cfg: Dict[str, Any], extra_symbols: Optional[List[str]] = None) -> Dict[str, Any]:
        syms = list(cfg["watchlist"])
        core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
        if core_sym and core_sym not in syms:
            syms.append(core_sym)
        for s in (extra_symbols or []):
            ns = normalize_nse_symbol(s)
            if ns and ns not in syms:
                syms.append(ns)
        provider = MarketDataProvider(
            self.base_dir / cfg["data"]["cache_dir"],
            offline_demo=self.offline_demo,
            offline_regime="bull",
        )
        return provider.fetch_watchlist(
            syms, lookback_days=int(cfg["data"]["lookback_days"]), interval=cfg["data"]["interval"]
        )

    def _get_ecal(self, cfg: Dict[str, Any]) -> EarningsCalendar:
        eb = cfg.get("risk", {}).get("earnings_blackout", {})
        return EarningsCalendar(
            cache_file=self.base_dir / str(eb.get("cache_file", "data/earnings_cache.json")),
            blackout_days=int(eb.get("days_before", 4)),
            manual_overrides=eb.get("manual_dates"),
            offline=self.offline_demo,
        )

    def call_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self._load_cfg()
        broker = self._get_broker(cfg)

        if name == "get_portfolio_status":
            sess = get_nse_session_status(extra_holidays=cfg.get("session", {}).get("holidays"))
            return {
                "mode": cfg.get("mode", "PAPER_ONLY"),
                "live_dry_run": bool(cfg.get("live", {}).get("dry_run", True)),
                "active_strategy": cfg.get("strategy", {}).get("active"),
                "session": sess.to_dict(),
                "available_cash_inr": broker.available_cash_for_new_orders(),
                "positions": broker.state.get("positions", {}),
                "pending_orders": broker.state.get("pending_orders", {}),
            }

        if name == "get_market_pulse":
            data = self._fetch_data(cfg)
            core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
            mech = {s: compute_ticker_mechanics(s, df) for s, df in data.items()}
            stocks = [m for s, m in mech.items() if m is not None and s != core_sym]
            above_50 = sum(1 for m in stocks if m.ltp >= m.ema50)
            core_m = mech.get(core_sym)
            return {
                "core_symbol": core_sym,
                "core_ltp": core_m.ltp if core_m else None,
                "core_risk_on": (core_m.ltp >= core_m.ema100) if core_m else None,
                "breadth_above_ema50_pct": round(above_50 / len(stocks) * 100.0, 1) if stocks else 0.0,
                "top_gainers": [m.to_dict() for m in sorted(stocks, key=lambda x: x.day_change_pct, reverse=True)[:3]],
                "top_losers": [m.to_dict() for m in sorted(stocks, key=lambda x: x.day_change_pct)[:3]],
            }

        if name == "deepdive_ticker":
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            data = self._fetch_data(cfg, extra_symbols=[sym])
            return build_deepdive_packet(sym, data, broker.state.get("positions", {}), ecal=self._get_ecal(cfg), offline=self.offline_demo)

        if name == "compare_tickers":
            raw_syms = [str(s) for s in (args.get("symbols") or [])]
            data = self._fetch_data(cfg, extra_symbols=raw_syms)
            brain = LocalLLMBrain({**cfg.get("llm_brain", {}), "enabled": False})
            return compare_tickers(raw_syms, data, broker.state.get("positions", {}), self._get_ecal(cfg), brain, offline=self.offline_demo)

        if name == "scan_factor_signals":
            data = self._fetch_data(cfg)
            plan = build_rotation_rebalance_plan(data, cfg, broker.state.get("positions", {}))
            return {
                "as_of": plan.get("as_of"),
                "strategy": plan.get("strategy"),
                "risk_on": plan.get("risk_on"),
                "regime_note": plan.get("regime_note"),
                "sell_symbols": plan.get("sell_symbols", []),
                "buy_signals": [s.to_dict() for s in plan.get("buy_signals", [])],
                "target_weights": plan.get("target_weights", {}),
            }

        if name == "run_strategy_backtest":
            c = dict(cfg)
            if args.get("strategy"):
                c["strategy"] = {**cfg.get("strategy", {}), "active": str(args["strategy"])}
            data = self._fetch_data(c)
            summary = run_backtest(data, c, self.base_dir / c["paths"]["reports_dir"], write_reports=False)
            return summary.__dict__

        if name == "preview_limit_order":
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            lim_px = round_nse_tick(float(args["limit_price"]))
            sl_px = round_nse_tick(float(args["stop_loss"]))
            if sl_px >= lim_px:
                return {"approved": False, "error": "stop_loss must be strictly below limit_price for a LONG LIMIT order."}
            is_blk, days_e, eb_note = self._get_ecal(cfg).check_blackout(sym)
            if is_blk:
                return {"approved": False, "error": f"Earnings blackout active ({eb_note}).", "days_to_earnings": days_e}

            tgt_px = round_nse_tick(lim_px + (lim_px - sl_px) * 2.0)
            sig = TradeSignal(
                symbol=sym,
                timestamp=datetime.now(IST).strftime("%Y-%m-%d"),
                side="BUY",
                order_type="LIMIT",
                strategy_name=f"agent_mcp:{cfg.get('strategy', {}).get('active', 'manual')}",
                regime="AGENT_REQUEST",
                limit_price=lim_px,
                stop_loss=sl_px,
                target_price=tgt_px,
                atr=round(lim_px - sl_px, 2),
                confidence=0.80,
                rationale=str(args.get("rationale", "Agent-initiated LIMIT preview")),
            )
            rm = RiskManager(cfg["risk"], sector_map=cfg.get("sectors", {}))
            avail = broker.available_cash_for_new_orders()
            open_syms = set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys())
            dec = rm.evaluate(
                signal=sig,
                equity_inr=max(avail, float(cfg["capital"]["initial_inr"])),
                peak_equity_inr=broker.state["peak_equity_inr"],
                available_cash_inr=avail,
                open_symbols=open_syms,
                daily_realized_pnl_inr=broker.state["daily_realized_pnl_inr"],
                enforce_rate_limit=False,
                target_weight_pct=15.0,
            )
            if not dec.approved:
                return {"approved": False, "reason": dec.reason}

            qty = min(int(args["quantity"]), dec.quantity) if args.get("quantity") else dec.quantity
            if qty <= 0:
                return {"approved": False, "reason": "Quantity must be >= 1."}
            order_val = round(qty * lim_px, 2)
            max_single = float(cfg.get("live", {}).get("max_single_order_inr", 100_000.0))
            if order_val > max_single:
                return {"approved": False, "reason": f"Order value ₹{order_val:,.2f} exceeds max_single_order_inr ₹{max_single:,.2f}."}

            token = f"ORD-{uuid.uuid4().hex[:10].upper()}"
            self._pending_confirmations[token] = {
                "signal": sig.to_dict(),
                "quantity": qty,
                "order_value_inr": order_val,
                "kind": "BUY",
                "expires_at": time.time() + 300.0,
                "used": False,
            }
            return {
                "approved": True,
                "confirmation_token": token,
                "mode": cfg.get("mode", "PAPER_ONLY"),
                "live_dry_run": bool(cfg.get("live", {}).get("dry_run", True)),
                "symbol": sym,
                "order_type": "LIMIT",
                "quantity": qty,
                "limit_price": lim_px,
                "stop_loss": sl_px,
                "target_price": tgt_px,
                "order_value_inr": order_val,
                "next_step": "Ask the user to explicitly confirm, then call confirm_limit_order with this confirmation_token.",
            }

        if name == "confirm_limit_order":
            token = str(args.get("confirmation_token", "")).strip()
            rec = self._pending_confirmations.get(token)
            if not rec:
                return {"ok": False, "error": "Invalid or expired confirmation_token. Call preview_limit_order first."}
            if rec.get("kind") != "BUY":
                return {"ok": False, "error": "Token type mismatch."}
            if rec["used"]:
                return {"ok": False, "error": "This confirmation_token was already executed (idempotency guard)."}
            if time.time() > float(rec.get("expires_at", 0.0)):
                return {"ok": False, "error": "confirmation_token expired (>5 min old). Re-run preview_limit_order."}

            sig = TradeSignal(**{k: v for k, v in rec["signal"].items() if k != "reward_to_risk"})
            qty = int(rec["quantity"])
            mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
            lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
            live_result = None
            with acquire_state_lock(lock_path):
                broker = self._get_broker(cfg)
                if mode == "LIVE":
                    adapter = create_broker_adapter(cfg, self.base_dir)
                    rec_chk = reconcile_position_maps(broker.state.get("positions", {}), adapter.get_positions())
                    if not rec_chk.in_sync and not bool(cfg.get("live", {}).get("dry_run", True)):
                        return {"ok": False, "error": f"LIVE HALT: Broker positions out of sync: {rec_chk.to_dict()}"}
                    tag = make_client_order_id(sig.symbol, "BUY", str(sig.timestamp)[:10], "mcp")
                    ord_res = adapter.place_limit_order(sig.symbol, "BUY", qty, sig.limit_price, tag, broker.product_type)
                    live_result = ord_res.__dict__
                broker.stage_pending_limit_buy(sig, qty)
            rec["used"] = True
            return {
                "ok": True,
                "mode": mode,
                "staged_symbol": sig.symbol,
                "quantity": qty,
                "limit_price": sig.limit_price,
                "stop_loss": sig.stop_loss,
                "live_broker_response": live_result,
            }

        if name == "switch_strategy":
            strat = str(args.get("strategy", ""))
            if strat not in ("dual_factor_ensemble", "monthly_momentum", "low_vol_trend", "auto_regime"):
                return {"ok": False, "error": f"Invalid strategy: {strat}"}
            self.config_path.with_suffix(".yaml.bak").write_text(self.config_path.read_text(encoding="utf-8"), encoding="utf-8")
            cfg.setdefault("strategy", {})["active"] = strat
            self.config_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
            return {"ok": True, "active_strategy": strat}

        if name == "reconcile_broker":
            mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
            if mode == "LIVE":
                adapter = create_broker_adapter(cfg, self.base_dir)
                rep = reconcile_position_maps(broker.state.get("positions", {}), adapter.get_positions()).to_dict()
            else:
                rep = {"in_sync": True, "matched_symbols": sorted(broker.state.get("positions", {}).keys()), "note": "PAPER_ONLY mode"}
            return {"mode": mode, "reconciliation": rep}

        if name == "send_telegram_alert":
            msg = str(args.get("message", "")).strip()
            if self.offline_demo:
                return {"ok": True, "dry_run": True, "message_preview": msg[:120]}
            tok, cid = load_telegram_credentials(cfg, self.base_dir)
            ok = TelegramBotClient(tok, cid).send_message(msg)
            return {"ok": ok}

        if name == "portfolio_xray":
            data = self._fetch_data(cfg)
            return compute_portfolio_xray(
                broker.state.get("positions", {}),
                data,
                cfg.get("sectors", {}),
                broker.available_cash_for_new_orders(),
                core_symbol=str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS")),
            )

        if name == "add_watchdog":
            store = WatchdogStore(self.base_dir / "state/watchdogs.json")
            rule = store.add_rule(
                str(args["symbol"]),
                str(args["metric"]),
                str(args["operator"]),
                float(args["threshold"]),
                str(args.get("note", "")),
            )
            return {"ok": True, "rule": rule}

        if name == "preview_exit_position":
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            pos = broker.state.get("positions", {}).get(sym)
            if not pos:
                return {"approved": False, "error": f"No open position found for {sym}."}
            data = self._fetch_data(cfg, extra_symbols=[sym])
            ref_px = float(data[sym]["Close"].iloc[-1]) if (sym in data and not data[sym].empty) else float(pos["entry_price"])
            token = f"EXIT-{uuid.uuid4().hex[:10].upper()}"
            self._pending_confirmations[token] = {
                "kind": "EXIT",
                "symbol": sym,
                "ref_price": ref_px,
                "reason": str(args.get("reason", "AGENT_EXIT")),
                "expires_at": time.time() + 300.0,
                "used": False,
            }
            return {
                "approved": True,
                "confirmation_token": token,
                "symbol": sym,
                "quantity": int(pos["quantity"]),
                "entry_price": float(pos["entry_price"]),
                "ref_exit_price": round(ref_px, 2),
                "next_step": "Ask the user to confirm exiting this position, then call confirm_exit_position.",
            }

        if name == "confirm_exit_position":
            from src.pilot_runner import execute_live_exit
            token = str(args.get("confirmation_token", "")).strip()
            rec = self._pending_confirmations.get(token)
            if not rec or rec.get("kind") != "EXIT":
                return {"ok": False, "error": "Invalid exit confirmation_token."}
            if rec["used"]:
                return {"ok": False, "error": "Exit confirmation_token already used."}
            if time.time() > float(rec.get("expires_at", 0.0)):
                return {"ok": False, "error": "Exit confirmation_token expired (>5 min)."}
            sym = rec["symbol"]
            lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
            live_ex = None
            with acquire_state_lock(lock_path):
                broker = self._get_broker(cfg)
                pos = broker.state.get("positions", {}).get(sym)
                if not pos:
                    return {"ok": False, "error": f"Position {sym} is no longer open."}
                ts = datetime.now(IST).strftime("%Y-%m-%d")
                if str(cfg.get("mode", "PAPER_ONLY")).upper() == "LIVE":
                    adapter = create_broker_adapter(cfg, self.base_dir)
                    live_ex = execute_live_exit(adapter, sym, dict(pos), float(rec["ref_price"]), ts, rec["reason"], broker.product_type)
                closed = broker.force_close_position(sym, float(rec["ref_price"]), ts, reason=rec["reason"])
            rec["used"] = True
            return {"ok": True, "closed": closed, "live_exit": live_ex}

        if name == "cancel_pending_order":
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
            with acquire_state_lock(lock_path):
                broker = self._get_broker(cfg)
                if sym not in broker.state.get("pending_orders", {}):
                    return {"ok": False, "error": f"No pending LIMIT order for {sym}."}
                del broker.state["pending_orders"][sym]
                broker._save_state()
            return {"ok": True, "cancelled_symbol": sym}

        if name == "nse_official_market_breadth":
            client = NSEOfficialMCPClient(cfg)
            return client.get_market_breadth(date_str=args.get("date"))

        if name == "nse_official_live_movers":
            client = NSEOfficialMCPClient(cfg)
            return {
                "movers": client.get_live_movers(top_n=int(args.get("top_n", 10))),
                "freshness": client.get_data_status(),
            }

        if name == "screener_company_report":
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            if not sym:
                return {"ok": False, "error": "Provide a valid NSE symbol."}
            if self.offline_demo:
                return {"ok": True, "symbol": sym, "source": "offline_demo"}
            rep = fetch_screener_fundamentals(sym, include_tables=True)
            if not rep:
                return {"ok": False, "symbol": sym, "error": "Could not fetch Screener.in report for symbol."}
            return {"ok": True, **rep}

        if name == "describe_app_capabilities":
            return self.build_capabilities_manifest()

        if name == "institutional_desk_audit":
            from src.institutional_desk import audit_ticker_institutional_desk
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
            provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
            return audit_ticker_institutional_desk(sym, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo)

        if name == "institutional_desk_scan":
            from src.institutional_desk import scan_institutional_desk
            cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
            provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
            wl = list(cfg.get("watchlist") or (cfg.get("universe") or {}).get("watchlist") or [])
            max_s = max(3, min(int(args.get("max_symbols", 12) or 12), 30))
            return scan_institutional_desk(wl, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo, max_symbols=max_s)

        if name == "stage_institutional_paper_order":
            from src.institutional_desk import audit_ticker_institutional_desk, stage_desk_paper_order
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            confirm = bool(args.get("confirm", False))
            cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
            provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
            if not confirm:
                audit = audit_ticker_institutional_desk(sym, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo)
                return {
                    "ok": bool(audit.get("ok")),
                    "status": "PREVIEW_ONLY",
                    "next_step": "Show this 9-role audit and order preview to the human, then call stage_institutional_paper_order with confirm=true if approved.",
                    "symbol": sym,
                    "verdict": audit.get("verdict"),
                    "composite_score": audit.get("composite_score"),
                    "passed_count": audit.get("passed_count"),
                    "order_preview": audit.get("order_preview"),
                }
            lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
            with acquire_state_lock(lock_path):
                return stage_desk_paper_order(sym, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo)

        if name == "analyze_order_blocks":
            from src.order_blocks import analyze_ticker_order_blocks
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
            provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
            return analyze_ticker_order_blocks(sym, provider, interval=str(args.get("interval", "15m")), include_edge=bool(args.get("include_edge", True)))

        if name == "scan_order_blocks_funnel":
            from src.order_blocks import scan_order_blocks_funnel
            cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
            provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
            wl = list(cfg.get("watchlist") or (cfg.get("universe") or {}).get("watchlist") or [])
            return scan_order_blocks_funnel(wl, provider, interval=str(args.get("interval", "15m")), max_symbols=16)

        if name == "modify_position_levels":
            sym = normalize_nse_symbol(str(args.get("symbol", "")))
            sl = args.get("stop_loss")
            tgt = args.get("target_price")
            lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
            with acquire_state_lock(lock_path):
                broker = self._get_broker(cfg)
                res = broker.modify_position_levels(sym, stop_loss=float(sl) if sl is not None else None, target_price=float(tgt) if tgt is not None else None)
            return {"ok": True, **res} if isinstance(res, dict) else {"ok": True, "result": res}

        if name == "scan_multi_horizon_opportunities":
            from src.opportunity_scanner import scan_multi_horizon_opportunities
            cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
            provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
            return scan_multi_horizon_opportunities(cfg, provider, base_dir=self.base_dir, max_per_horizon=int(args.get("limit", 8) or 8))

        if name == "run_research_playbook":
            from src.institutional_research import run_playbook
            pb_id = str(args.get("playbook_id", "")).strip().lower()
            params = {"symbol": normalize_nse_symbol(str(args.get("symbol", "")))} if args.get("symbol") else {}
            return run_playbook(pb_id, params=params, cfg=cfg, base_dir=self.base_dir, offline_demo=self.offline_demo)

        if name == "get_config":
            return {
                "ok": True,
                "mode": cfg.get("mode", "PAPER_ONLY"),
                "live_dry_run": (cfg.get("live") or {}).get("dry_run", True),
                "capital": cfg.get("capital"),
                "strategy": {"active": (cfg.get("strategy") or {}).get("active")},
                "risk": cfg.get("risk"),
                "watchlist": cfg.get("watchlist", []),
                "llm_brain": {
                    k: v for k, v in (cfg.get("llm_brain") or {}).items()
                    if "token" not in k.lower() and "key" not in k.lower()
                },
            }

        if name == "update_config":
            # Hard-block any attempt to disable SEBI safety locks or switch to LIVE mode from an agent
            for forbidden in ("mode", "allow_market_orders", "max_orders_per_second", "live"):
                if forbidden in args:
                    return {"ok": False, "error": f"SAFETY_LOCK: AI agents cannot modify '{forbidden}'. Edit config.yaml manually."}
            lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
            updated_fields: List[str] = []
            with acquire_state_lock(lock_path):
                wl = list(cfg.get("watchlist") or [])
                for s in (args.get("watchlist_add") or []):
                    ns = normalize_nse_symbol(str(s))
                    if ns and ns not in wl:
                        wl.append(ns)
                        updated_fields.append(f"+watchlist:{ns}")
                for s in (args.get("watchlist_remove") or []):
                    ns = normalize_nse_symbol(str(s))
                    if ns in wl:
                        wl.remove(ns)
                        updated_fields.append(f"-watchlist:{ns}")
                cfg["watchlist"] = wl
                if "capital_initial_inr" in args and float(args["capital_initial_inr"]) > 0:
                    cfg.setdefault("capital", {})["initial_inr"] = float(args["capital_initial_inr"])
                    updated_fields.append("capital.initial_inr")
                risk_keys = (
                    "max_risk_per_trade_pct", "max_portfolio_heat_pct", "max_open_positions",
                    "max_position_pct", "daily_max_loss_pct", "max_portfolio_drawdown_pct",
                    "min_adv_inr", "max_promoter_pledge_pct",
                )
                for rk in risk_keys:
                    if rk in args:
                        cfg.setdefault("risk", {})[rk] = args[rk]
                        updated_fields.append(f"risk.{rk}")
                if "earnings_blackout_enabled" in args:
                    cfg.setdefault("risk", {}).setdefault("earnings_blackout", {})["enabled"] = bool(args["earnings_blackout_enabled"])
                    updated_fields.append("risk.earnings_blackout.enabled")
                if "llm_provider" in args:
                    cfg.setdefault("llm_brain", {})["provider"] = str(args["llm_provider"])
                    updated_fields.append("llm_brain.provider")
                if "llm_model" in args:
                    cfg.setdefault("llm_brain", {})["model"] = str(args["llm_model"])
                    updated_fields.append("llm_brain.model")
                if "llm_base_url" in args:
                    cfg.setdefault("llm_brain", {})["base_url"] = str(args["llm_base_url"])
                    updated_fields.append("llm_brain.base_url")
                # Always re-assert SEBI hard locks
                cfg.setdefault("risk", {})["allow_market_orders"] = False
                cfg["risk"]["max_orders_per_second"] = min(int(cfg["risk"].get("max_orders_per_second", 5)), 9)
                self.config_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
            return {"ok": True, "updated": updated_fields, "watchlist_count": len(cfg.get("watchlist", []))}

        if name == "ask_help_center":
            from src.help_center import answer_help_question
            return answer_help_question(str(args.get("query", "")), cfg=cfg, base_dir=self.base_dir, use_llm=False)

        raise ValueError(f"Unknown MCP tool: {name}")

    def build_capabilities_manifest(self) -> Dict[str, Any]:
        """Complete self-describing manifest so any AI agent immediately understands the entire app."""
        cfg = self._load_cfg()
        return {
            "ok": True,
            "app": "NSE Paper Trader & Market Research Workbench",
            "protocol": "MCP (stdio + Streamable HTTP /mcp) & OpenAPI 3.1 (/api/agent/openapi.json)",
            "mode": cfg.get("mode", "PAPER_ONLY"),
            "safety_rules": [
                "Educational & simulated paper-trading workbench only — NOT a SEBI-registered IA/RA or empaneled Algo Provider.",
                "Hard-locked to LIMIT orders only (allow_market_orders=false) and <= 9 orders/second.",
                "ALWAYS use 2-step preview -> human approval -> confirm for any trade (preview_limit_order -> confirm_limit_order, stage_institutional_paper_order confirm=false -> confirm=true, preview_exit_position -> confirm_exit_position).",
                "AI agents cannot switch mode to LIVE or bypass RiskManager hard gates (Amihud liquidity, promoter pledge, portfolio heat, drawdown circuit breaker).",
            ],
            "workflows": {
                "1_institutional_9_agent_trade": ["institutional_desk_scan", "institutional_desk_audit", "stage_institutional_paper_order(confirm=false)", "stage_institutional_paper_order(confirm=true)"],
                "2_order_blocks_and_flow": ["scan_order_blocks_funnel", "analyze_order_blocks", "deepdive_ticker"],
                "3_portfolio_and_positions": ["get_portfolio_status", "portfolio_xray", "modify_position_levels", "preview_exit_position", "confirm_exit_position"],
                "4_research_and_playbooks": ["compare_tickers", "screener_company_report", "run_research_playbook", "scan_multi_horizon_opportunities"],
                "5_configure_app": ["get_config", "update_config", "switch_strategy", "add_watchdog"],
            },
            "tool_count": len(TOOL_DEFINITIONS),
            "tools": [{"name": t["name"], "description": t["description"]} for t in TOOL_DEFINITIONS],
            "resources": RESOURCE_DEFINITIONS,
            "prompts": PROMPT_DEFINITIONS,
        }

    def read_resource(self, uri: str) -> Dict[str, Any]:
        cfg = self._load_cfg()
        if uri == "nse://capabilities":
            return self.build_capabilities_manifest()
        if uri == "nse://portfolio":
            return self._get_broker(cfg).state
        if uri == "nse://config":
            return {"mode": cfg.get("mode"), "strategy": cfg.get("strategy"), "risk": cfg.get("risk"), "watchlist": cfg.get("watchlist")}
        if uri == "nse://session":
            return get_nse_session_status(extra_holidays=cfg.get("session", {}).get("holidays")).to_dict()
        raise ValueError(f"Unknown MCP resource URI: {uri}")

    def handle_jsonrpc(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Process a single JSON-RPC 2.0 MCP request and return the response dict (None for notifications)."""
        req_id = req.get("id")
        method = str(req.get("method", ""))
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                    "serverInfo": SERVER_INFO,
                    "instructions": (
                        "You are connected to the NSE Paper Trader & Market Research Workbench Agent Harness. "
                        "Call describe_app_capabilities (or read nse://capabilities) on your first turn to learn all 31 tools and workflows. "
                        "Always use 2-step preview -> human approval -> confirm before staging or exiting any order."
                    ),
                }
            elif method == "tools/list":
                result = {"tools": TOOL_DEFINITIONS}
            elif method == "tools/call":
                out = self.call_tool(str(params.get("name", "")), dict(params.get("arguments") or {}))
                result = {"content": [{"type": "text", "text": json.dumps(out, indent=2, default=str)}]}
            elif method == "resources/list":
                result = {"resources": RESOURCE_DEFINITIONS}
            elif method == "resources/read":
                uri = str(params.get("uri", ""))
                data = self.read_resource(uri)
                result = {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(data, indent=2, default=str)}]}
            elif method == "prompts/list":
                result = {"prompts": PROMPT_DEFINITIONS}
            elif method == "prompts/get":
                pname = str(params.get("name", ""))
                pargs = params.get("arguments") or {}
                if pname == "morning_market_briefing":
                    txt = "Call get_market_pulse, get_portfolio_status, and institutional_desk_scan, then summarize today's NSE posture, open risk, and top actionable setups."
                elif pname == "operate_paper_desk":
                    txt = "Call describe_app_capabilities, then run institutional_desk_scan, audit the top candidate with institutional_desk_audit, call stage_institutional_paper_order(confirm=false) to preview, and ask the user for approval before calling confirm=true."
                else:
                    sym = pargs.get("symbol", "INFY")
                    txt = f"Call institutional_desk_audit and deepdive_ticker for {sym}, plus get_portfolio_status, then deliver a 9-role institutional verdict, Bull vs Bear analysis, and whether it fits the user's capital."
                result = {"messages": [{"role": "user", "content": {"type": "text", "text": txt}}]}
            else:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}

    def serve_stdio(self) -> None:
        """Run line-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except Exception as exc:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}) + "\n")
                sys.stdout.flush()
                continue
            resp = self.handle_jsonrpc(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, default=str) + "\n")
                sys.stdout.flush()


def build_openapi_spec(base_url: str = "http://127.0.0.1:8585") -> dict[str, Any]:
    """Build an OpenAPI 3.1.0 schema exposing all MCP tools over REST + Streamable HTTP MCP."""
    base = base_url.rstrip("/")
    paths: dict[str, Any] = {
        "/mcp": {
            "post": {
                "operationId": "mcp_jsonrpc",
                "summary": "Streamable HTTP MCP JSON-RPC 2.0 endpoint",
                "description": (
                    "Standard Model Context Protocol (MCP) JSON-RPC 2.0 transport supporting "
                    "initialize, tools/list, tools/call, resources/list, resources/read, "
                    "prompts/list, and prompts/get."
                ),
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "jsonrpc": {"type": "string", "default": "2.0"},
                                    "id": {"type": ["integer", "string", "null"]},
                                    "method": {"type": "string"},
                                    "params": {"type": "object"},
                                },
                                "required": ["jsonrpc", "method"],
                            }
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": "JSON-RPC 2.0 response payload",
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    }
                },
            }
        },
        "/api/agent/connect": {
            "get": {
                "operationId": "get_agent_connection_guides",
                "summary": "Get copy-paste setup snippets for Claude, Gemini, ChatGPT, Grok, Cursor, and LM Studio",
                "responses": {
                    "200": {
                        "description": "Connection snippets and transport URLs",
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    }
                },
            }
        },
        "/api/agent/call": {
            "post": {
                "operationId": "call_any_tool",
                "summary": "Universal tool executor for any registered app tool",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "tool": {"type": "string", "description": "Exact tool name from describe_app_capabilities"},
                                    "arguments": {"type": "object", "default": {}},
                                },
                                "required": ["tool"],
                            }
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": "Tool execution result",
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    }
                },
            }
        },
    }

    for tool in TOOL_DEFINITIONS:
        name = tool["name"]
        schema = tool.get("inputSchema", {"type": "object", "properties": {}})
        paths[f"/api/agent/call/{name}"] = {
            "post": {
                "operationId": name,
                "summary": tool.get("description", name)[:120],
                "description": tool.get("description", name),
                "requestBody": {
                    "required": False,
                    "content": {
                        "application/json": {
                            "schema": schema,
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": f"Result from {name}",
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    }
                },
            }
        }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "AgentTradeHarness — Universal AI Agent Harness",
            "version": SERVER_INFO["version"],
            "description": (
                "Local-first paper-trading, 9-role institutional desk, SSRN quant strategy, "
                "order-block, and market research harness. Start by calling describe_app_capabilities. "
                "SEBI-safe: PAPER_ONLY by default, allow_market_orders=false, and all orders "
                "require 2-step preview (confirm=false) -> human approval -> confirm=true."
            ),
        },
        "servers": [{"url": base, "description": "Local AgentTradeHarness server"}],
        "paths": paths,
    }


def build_agent_connection_guides(
    base_url: str = "http://127.0.0.1:8585",
    project_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Return ready-to-paste connection snippets for major AI agent clients."""
    base = base_url.rstrip("/")
    proj = str(Path(project_dir).resolve()) if project_dir else str(Path(__file__).resolve().parent.parent)
    cfg_path = str(Path(proj) / "config.yaml")

    stdio_entry = {
        "command": "python3",
        "args": ["-m", "src.pilot_runner", "--config", cfg_path, "mcp-server"],
        "cwd": proj,
    }
    http_entry = {
        "url": f"{base}/mcp",
        "transport": "streamable-http",
    }

    return {
        "ok": True,
        "server": SERVER_INFO,
        "tool_count": len(TOOL_DEFINITIONS),
        "endpoints": {
            "mcp_streamable_http": f"{base}/mcp",
            "openapi_3_1_schema": f"{base}/api/agent/openapi.json",
            "universal_tool_call": f"{base}/api/agent/call",
            "per_tool_call_template": f"{base}/api/agent/call/<tool_name>",
            "capabilities_manifest_call": f"{base}/api/agent/call/describe_app_capabilities",
        },
        "first_call_for_any_agent": (
            "Call describe_app_capabilities (or read MCP resource nse://capabilities) first "
            "to learn all tools, workflows, and SEBI safety locks without reading source code."
        ),
        "clients": {
            "claude_desktop_and_claude_code": {
                "recommended_transport": "stdio or streamable-http",
                "claude_code_cli_http": f"claude mcp add --transport http agent-trade-harness {base}/mcp",
                "claude_code_cli_stdio": (
                    f"claude mcp add agent-trade-harness -- python3 -m src.pilot_runner --config {cfg_path} mcp-server"
                ),
                "claude_desktop_config_json": {"mcpServers": {"agent-trade-harness": stdio_entry}},
            },
            "gemini_cli": {
                "recommended_transport": "streamable-http or stdio",
                "settings_json_snippet": {
                    "mcpServers": {
                        "agent-trade-harness": {
                            "httpUrl": f"{base}/mcp",
                            "description": "AgentTradeHarness Universal Paper Trading & Research Harness",
                        }
                    }
                },
                "cli_add_command": f"gemini mcp add --transport http agent-trade-harness {base}/mcp",
            },
            "chatgpt_custom_connector_or_gpt_actions": {
                "recommended_transport": "MCP Remote Connector (/mcp) or OpenAPI 3.1 Actions (/api/agent/openapi.json)",
                "mcp_url": f"{base}/mcp",
                "openapi_schema_url": f"{base}/api/agent/openapi.json",
                "note": (
                    "For cloud ChatGPT/Grok access to a local server, expose via a private tunnel "
                    "with authentication — never expose 127.0.0.1:8585 publicly without auth."
                ),
            },
            "grok_and_openai_compatible_function_calling": {
                "recommended_transport": "OpenAPI 3.1 REST (/api/agent/openapi.json + POST /api/agent/call/<tool_name>)",
                "openapi_schema_url": f"{base}/api/agent/openapi.json",
                "universal_call_url": f"{base}/api/agent/call",
            },
            "cursor_windsurf_and_lm_studio": {
                "recommended_transport": "streamable-http or stdio",
                "mcp_json_snippet": {
                    "mcpServers": {
                        "agent-trade-harness-http": http_entry,
                        "agent-trade-harness-stdio": stdio_entry,
                    }
                },
            },
        },
        "safety_guarantees": [
            "Mode is hard-locked to PAPER_ONLY via agent tools (cannot switch to LIVE).",
            "Market orders are hard-locked disabled (allow_market_orders=false).",
            "Order rate is capped at <= 9 orders/second (SEBI retail threshold).",
            "All paper trade executions require 2-step preview (confirm=false) -> human approval -> confirm=true.",
        ],
    }

