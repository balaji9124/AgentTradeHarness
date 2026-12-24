---
name: agent-trade-harness
description: Operate the local AgentTradeHarness MCP server for Indian equity paper trading, 9-role institutional desk audits, peer-reviewed SSRN factor scanning, Order Block analysis, portfolio risk X-Ray, and safe 2-step paper execution. Use whenever the user asks for a morning market briefing, watchlist scan, ticker audit, strategy backtest, portfolio review, config change, or paper trade through AgentTradeHarness.
---

# AgentTradeHarness — Companion AI Agent Playbook

This skill pairs with the **`agent-trade-harness`** MCP server (31 tools via Streamable HTTP `/mcp` or local `stdio`). It encodes a disciplined, SEBI-safe research and paper-trading workflow so any AI agent (Claude Code, Gemini CLI, Cursor, Windsurf, or LM Studio) operates the workbench consistently without reading source code.

> **First-Call Rule:** If you ever need exact parameter schemas, active strategy names, or current safety locks, call `describe_app_capabilities` (or read MCP resource `nse://capabilities`) before acting.

## 1. Tool Routing Map (Exact MCP Tool Names)

| Goal | Primary MCP Tools (`agent-trade-harness`) |
| :--- | :--- |
| **Discover all capabilities, workflows & safety locks** | `describe_app_capabilities` (or resource `nse://capabilities`) |
| **Market regime, IST session, breadth & live movers** | `get_market_pulse`, `nse_official_market_breadth`, `nse_official_live_movers` |
| **Portfolio cash, open positions, P&L & broker sync** | `get_portfolio_status`, `portfolio_xray`, `reconcile_broker` |
| **9-role institutional desk audit (single stock or watchlist)** | `institutional_desk_audit`, `institutional_desk_scan` |
| **Smart-money Order Blocks & multi-timeframe funnel** | `analyze_order_blocks`, `scan_order_blocks_funnel` |
| **Deep-dive fundamentals, comparisons & Screener report** | `deepdive_ticker`, `compare_tickers`, `screener_company_report` |
| **SSRN factor scans, multi-horizon opportunities & playbooks** | `scan_factor_signals`, `scan_multi_horizon_opportunities`, `run_research_playbook`, `run_strategy_backtest` |
| **Stage institutional paper trade (2-step safe)** | `stage_institutional_paper_order` (`confirm=false` preview → user approval → `confirm=true`) |
| **Manual LIMIT order entry / exit / cancel (2-step safe)** | `preview_limit_order` → `confirm_limit_order`; `preview_exit_position` → `confirm_exit_position`; `cancel_pending_order` |
| **Modify open position Stop-Loss / Target or add alert** | `modify_position_levels`, `add_watchdog`, `send_telegram_alert` |
| **Inspect or update watchlist, risk limits, strategy or LLM** | `get_config`, `update_config`, `switch_strategy`, `ask_help_center` |

## 2. Standard Playbooks

### A. Morning / Pre-Trade Routine
Run these steps in order when the user asks for a morning briefing, market check, or daily scan:
1. **Regime & Breadth:** Call `get_market_pulse` and `nse_official_market_breadth` to check trend regime, volatility, and advance/decline breadth.
2. **Current Risk & Exposure:** Call `get_portfolio_status` to review available paper cash, open positions, stop-loss proximity, and pending LIMIT orders.
3. **Institutional Desk Scan:** Call `institutional_desk_scan` on the user's watchlist (or requested symbols) to score candidates across all 9 institutional roles (Market Scanner, Whale/Volume/Liquidity, Sentiment, Fundamental/Earnings Gate, SSRN Strategy Analyst, Risk Analyst, Execution Planner).
4. **Rank & Stop for Approval:** Present a concise table of the top 2–3 qualifying setups with **Verdict, Entry Zone, Stop-Loss, Target, R:R, and Risk ₹**. Do **not** stage or confirm any order until the user picks a symbol and approves.

### B. Single-Ticker Institutional Audit ("Audit `<SYMBOL>`")
1. Call `institutional_desk_audit` for the full 9-role institutional check.
2. Call `analyze_order_blocks` (default `15m` or requested timeframe) and `deepdive_ticker` (plus `screener_company_report` if fundamentals are requested).
3. Summarize:
   - **9-Role Consensus & Blockers** (highlight any risk/liquidity/earnings-blackout veto).
   - **Key Technical Levels** (bullish/bearish Order Blocks, ATR stop-loss, R:R).
   - **Portfolio Fit** (sector exposure and correlation with existing positions).
4. Wait for the user's explicit instruction before previewing an order.

### C. Safe 2-Step Paper Trade Execution
1. **Step 1 — Preview Only:** Call `stage_institutional_paper_order` with `confirm=false` (or `preview_limit_order` for a custom manual LIMIT order).
2. **Present Exact Ticket:** Show the user:
   - Mode (`PAPER_ONLY` simulated ledger)
   - Symbol, Side, Quantity, **LIMIT Price**, **Stop-Loss**, **Target**, **Risk ₹ / % of capital**, and **R:R ratio**
3. **Step 2 — Explicit Human Confirmation:** Only after the user explicitly replies to confirm in a subsequent turn, call `stage_institutional_paper_order` with `confirm=true` (or `confirm_limit_order` with the returned token). Never auto-confirm in the same turn as preview.

### D. Portfolio Health, Backtesting & Configuration
- **Risk & Tax Audit:** Call `portfolio_xray` to surface sector concentration, correlation clusters, stress-test drawdown, and STCG/LTCG holding periods.
- **Strategy Validation:** Before switching strategies with `switch_strategy`, run `run_strategy_backtest` to compare CAGR, Sharpe, max drawdown, and win rate.
- **Safe Config Updates:** Call `get_config` before `update_config` so you only change requested fields (watchlist, risk caps, LLM provider, etc.).

## 3. Non-Negotiable Safety & Regulatory Rules

1. **Educational & Paper-Trading Only:** Frame all outputs as quantitative research and simulated paper-trading analysis — never as SEBI-registered investment advice, tips, or guaranteed return claims.
2. **Hard Locks Cannot Be Bypassed:** `AgentTradeHarness` enforces `PAPER_ONLY`, `allow_market_orders=false` (LIMIT orders only), and `<= 9` orders per second in server code. Never attempt to disable these locks.
3. **Always 2-Step Confirmation:** Never execute an entry or exit without a prior preview shown to the user and explicit approval in the next turn.
4. **Localhost Security:** Keep the local HTTP/MCP server bound to `127.0.0.1` only; never recommend exposing it publicly without authentication.

## 4. Installing This Skill in Your Agent Client

- **Claude Code (project-local):** Already available when working inside this repo, or copy to `~/.claude/skills/agent-trade-harness/SKILL.md` for global use.
- **Gemini CLI:** Copy to `~/.gemini/skills/agent-trade-harness/SKILL.md` (paired with `gemini mcp add --transport http agent-trade-harness http://127.0.0.1:8585/mcp`).
- **Cursor / Windsurf / LM Studio:** Point your rules/skills loader at `skills/agent-trade-harness/SKILL.md` alongside the MCP entry from `mcp_config.example.json`.
