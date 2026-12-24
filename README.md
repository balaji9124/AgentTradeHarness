<div align="center">

# AgentTradeHarness

**Local-first AI agent harness & institutional paper-trading workbench for Indian equities.**  
*Operate a 9-role quant desk, SSRN factor engine, Order Block scanner, and paper portfolio natively from Claude, Gemini, ChatGPT, Grok, Cursor, LM Studio, or the built-in web UI.*

`Python 3.9+` · `MIT License` · `PAPER_ONLY Default` · `MCP + OpenAPI 3.1 (31 Tools)` · `Zero Frontend Deps` · `93 Tests Passing`

[Quick Start](#quick-start) · [Connect AI Agents](#connect-any-ai-agent-in-10-seconds) · [Architecture](#architecture-at-a-glance) · [Core Capabilities](#core-capabilities) · [Safety & SEBI](#sebi-compliance--safety-architecture) · [Privacy](#privacy--data-handling)

</div>

> [!IMPORTANT]
> **Regulatory, SEBI & Paper-Trading Disclosure (Read First)**  
> **AgentTradeHarness** is **free, open-source, self-hosted software** built strictly for **educational use, quantitative research, and simulated paper trading (`PAPER_ONLY` by default)**. Neither this project nor its contributors are SEBI-registered Investment Advisers (IA), Research Analysts (RA), or exchange-empaneled Algo Providers. Nothing produced by this software or connected AI models constitutes investment, financial, or tax advice, and no return or performance claims are made.  
> **Read [DISCLAIMER.md](DISCLAIMER.md) and [PRIVACY.md](PRIVACY.md) before use.**

---

## Why AgentTradeHarness?

Most trading tools trap features behind a UI or force AI agents to scrape source code and run fragile shell commands. **AgentTradeHarness** exposes its entire trading research workbench as a **self-describing, safety-locked AI harness**:

- **Zero-code self-discovery:** Any connected agent calls `describe_app_capabilities` (or reads MCP resource `nse://capabilities`) to immediately learn all **31 tools**, workflows, and safety rules.
- **Universal agent compatibility:** Ships with **dual-transport MCP** (`stdio` + Streamable HTTP `/mcp`) and **OpenAPI 3.1** (`/api/agent/openapi.json` + `POST /api/agent/call/<tool_name>`).
- **Code-enforced guardrails:** Safety rules (`PAPER_ONLY`, LIMIT-only orders, `<= 9 OPS`, 2-step `preview -> confirm`) are enforced in Python — not just prompts — so no AI agent can bypass them.
- **100% local & zero telemetry:** Binds strictly to `127.0.0.1:8585` with zero author servers, zero analytics, and OS-native `0600` secret isolation outside the repository.

---

## Architecture at a Glance

```mermaid
flowchart LR
    A["AI Agents<br/>Claude · Gemini · ChatGPT<br/>Grok · Cursor · LM Studio"] -->|"MCP (/mcp or stdio)<br/>OpenAPI 3.1 (/api/agent/*)"| B["AgentTradeHarness Server<br/>31 Tools + Safety Hard-Locks"]
    U["Human User<br/>Web Dashboard UI"] -->|"Localhost HTTP<br/>(127.0.0.1:8585)"| B
    B --> C["9-Role Institutional Desk<br/>& SSRN Quant Engine"]
    B --> D["Order Blocks, Charts<br/>& Portfolio Tax X-Ray"]
    B --> E["2-Step Paper Ledger<br/>(PAPER_ONLY · LIMIT-Only)"]
    C --> F["Local AI Server /<br/>Optional Cloud LLM APIs"]
```

---

## Quick Start

Requires **Python 3.9+**. On first run, `run.py` automatically creates a local `.venv` and installs `requirements.txt` without modifying your system Python.

```bash
python3 run.py
```

Open the local URL printed in your terminal (default `127.0.0.1:8585`), review the startup regulatory & privacy notice, and click **🤖 Connect Agents** in the top bar for live copy-paste setup snippets.

- **Double-click / OS launchers:** `Start_AgentTradeHarness.command` (macOS), `Start_AgentTradeHarness.bat` (Windows), or `./start.sh` (Linux/macOS CLI).

---

## Connect Any AI Agent in 10 Seconds

Every client gets all **31 tools** and live copy-paste snippets from the **🤖 Connect Agents** modal in the dashboard (backed by `GET /api/agent/connect`):

| AI Client | Transport | Where to Connect |
| :--- | :--- | :--- |
| **Claude Code** | Streamable HTTP *(recommended)* or `stdio` | **🤖 Connect Agents → Claude** (`claude mcp add --transport http -s user agent-trade-harness ...`) |
| **Gemini CLI** | Streamable HTTP *(recommended)* or `stdio` | **🤖 Connect Agents → Gemini CLI** (`gemini mcp add --transport http agent-trade-harness ...`) |
| **Claude Desktop / Cursor / Windsurf / LM Studio** | Streamable HTTP or `stdio` | Copy from [`mcp_config.example.json`](mcp_config.example.json) or **🤖 Connect Agents** |
| **ChatGPT / Grok / Custom REST Agents** | OpenAPI 3.1 REST | Schema: `/api/agent/openapi.json` · Execute: `POST /api/agent/call/<tool_name>` |

### Optional Companion Playbook Skill (`SKILL.md`)
Install the included [`skills/agent-trade-harness/SKILL.md`](skills/agent-trade-harness/SKILL.md) morning-briefing & 2-step execution playbook into Claude Code, Gemini CLI, LM Studio, and universal agent directories in one command:

```bash
bash scripts/install_agent_skill.sh --all
```

---

## Core Capabilities

| Module | What It Does |
| :--- | :--- |
| **9-Role Institutional Paper Desk** | Runs every ticker through 9 specialized roles — Market Scanner, Whale/Volume/Liquidity Analyst, Sentiment Analyst, Fundamental/Earnings Blackout Gate, SSRN Strategy Analyst, Risk Analyst, and 2-Step Execution Planner — with explicit pass/block audit verdicts. |
| **Peer-Reviewed SSRN Quant Engine** | Implements transparent, white-box factor strategies grounded in academic literature (cross-sectional momentum, low-volatility trend, time-series momentum, gross-profitability quality, VIX & market-breadth regime gates, ATR stops, and portfolio heat/correlation caps). |
| **Interactive HTML5 Canvas Charts & Order Blocks** | Zero-dependency candlestick charts (`1D` / `15m` / `5m`) with EMA 20/50, SMA 200, VWAP, Bollinger Bands, RSI 14, Bar Replay, floating OHLCV tooltips, institutional Order Block zones, and Volume-at-Price (POC). |
| **Simulated Paper Ledger (`PAPER_ONLY`)** | Virtual cash ledger, live P&L, Stop-Loss / Target editor, partial-close modal (25%/50%/75%/100%), pending LIMIT order staging, corporate split anomaly guard, and custom price/RSI watchdogs. |
| **Portfolio Analytics & Indian Tax X-Ray** | Local CSV import or optional read-only Tickertape MCP (OAuth 2.1 + PKCE) for sector concentration, correlation clusters, `-10%` stress testing, and estimated STCG/LTCG tax timelines. |
| **Multi-Provider AI Analyst** | Works out of the box with any **Local AI Server** (LM Studio, Ollama, vLLM) or optional user-supplied cloud keys (**OpenAI, Anthropic Claude, xAI Grok, Google Gemini**). |
| **Built-In Learn 101 & Settings Studio** | Interactive market glossary, risk/position-size calculator, searchable Settings UI, and optional Telegram alerts. |

---

## SEBI Compliance & Safety Architecture

AgentTradeHarness is designed as a **transparent ("white-box"), paper-first educational workbench** — never an advisory service or empaneled algo platform:

| Safeguard | Enforcement |
| :--- | :--- |
| **Simulated Default** | Ships in `mode: "PAPER_ONLY"` with `live.dry_run: true`. Optional real broker execution requires explicit manual opt-in (`mode: "LIVE"`, `live.dry_run: false`, and `ALLOW_LIVE_ORDERS=YES`). |
| **AI Agent Hard-Locks** | Agents **cannot** switch to `LIVE` mode, enable market orders, or bypass `<= 9 OPS` via `update_config` or any tool call. |
| **2-Step Order Confirmation** | Every entry/exit requires `preview` (`confirm=false`) → explicit human review → `confirm=true` (short-lived token). |
| **Retail Algo Guardrails** | `allow_market_orders` is hard-locked to `false` (LIMIT orders only) and `max_orders_per_second` is capped at `<= 9 OPS`. |
| **Zero-Consideration Open Source** | No paid tips, no hosted SaaS signals, no broker referral links, and no promotional backtest return claims. |

> **SEBI Circular Notice (`SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/0000013`):** The contributors do not host servers, route orders, or act as a broker-empaneled Algo Provider. Any user who independently enables `LIVE` mode on their own machine is **solely responsible** for SEBI, exchange, and broker compliance (static IP whitelisting, daily 2FA OAuth refresh, exchange Algo-ID registration where applicable, and personal/family account restrictions). Full legal terms are in [DISCLAIMER.md](DISCLAIMER.md).

---

## Privacy & Data Handling

Your data stays on your device — **zero telemetry, zero analytics, zero author servers**.

- **Localhost-Only Single-User Server:** Binds strictly to `127.0.0.1` with DNS-rebinding checks, same-origin CSRF enforcement on `POST` routes, and SSRF/path-traversal validation. **Never expose port `8585` to a public network or reverse proxy without authentication.**
- **OS-Native Secret & PII Isolation (`0700` / `0600`):** All optional credentials, OAuth tokens, and cached portfolio files are stored **outside the repository**:
  - **macOS:** `~/Library/Application Support/nse-paper-trader/`
  - **Windows:** `%LOCALAPPDATA%\nse-paper-trader\`
  - **Linux:** `${XDG_DATA_HOME:-~/.local/share}/nse-paper-trader/`
  - **Custom path override:** `NSE_ADVISOR_DATA_DIR=/path/to/secure/dir`
- **Local vs. Cloud AI:** Using a Local AI Server keeps all prompts on your machine. If you opt in to a Cloud AI API, submitted prompts are sent directly to that provider under their privacy policy.
- See [PRIVACY.md](PRIVACY.md) for the complete outbound data-flow matrix and one-command data deletion instructions.

---

## Third-Party Data & Optional Integrations

All external feeds and APIs are optional and unaffiliated with this project:
- **Yahoo Finance** (chart/quote endpoints; optional `yfinance`) — personal, non-commercial research subject to rate limits.
- **Screener.in** — fail-open fundamental enrichment subject to Screener.in Terms of Service.
- **Official NSE India MCP & Tickertape MCP** — third-party hosted MCP endpoints governed by their own Terms and OAuth policies.
- **Zerodha Kite Connect, Telegram Bot API & Cloud LLM APIs** — optional user-supplied credentials stored privately (`0600`) outside the repo.

---

<details>
<summary><strong>Advanced Options, CLI Health Check & Tests</strong></summary>

### Run the Full Test Suite (93 Tests)
```bash
python3 -m unittest discover -s tests -q
```

### Preflight Health Check
```bash
python3 -m src.pilot_runner --config config.yaml doctor --offline-demo
```

### Disable Auto-Bootstrap (CI / Offline)
```bash
export NSE_ADVISOR_NO_BOOTSTRAP=1
pip install -r requirements.txt
python3 -m src.pilot_runner dashboard --port 8585
```

### Optional macOS Background Schedulers
`scripts/install_scheduler.sh` installs macOS `launchd` jobs (`scripts/*.plist`), and `src/notifier.py` supports optional macOS desktop alerts via `osascript`. On Linux/Windows, run the CLI via `cron` or Task Scheduler.

</details>

---

## License

MIT License — see [LICENSE](LICENSE). Provided "AS IS" without warranty of any kind; see [DISCLAIMER.md](DISCLAIMER.md).
