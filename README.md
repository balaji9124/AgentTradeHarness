<div align="center">

![AgentTradeHarness — Local-First AI Agent Harness & 9-Role Institutional Paper-Trading Workbench](docs/assets/banner.svg)

<br/>

[**🚀 Quick Start**](#-quick-start) &nbsp;·&nbsp; [**🤖 Connect AI Agents**](#-connect-any-ai-agent-in-10-seconds) &nbsp;·&nbsp; [**🧭 Architecture**](#-architecture-at-a-glance) &nbsp;·&nbsp; [**📊 Capabilities**](#-core-capabilities) &nbsp;·&nbsp; [**🛡️ Safety & SEBI**](#%EF%B8%8F-sebi-compliance--safety-architecture) &nbsp;·&nbsp; [**🔒 Privacy**](#-privacy--data-handling)

</div>

<br/>

> [!IMPORTANT]
> **⚖️ Regulatory, SEBI & Paper-Trading Disclosure (Read First)**  
> **AgentTradeHarness** is **free, open-source, self-hosted software** built strictly for **educational use, quantitative research, and simulated paper trading (`PAPER_ONLY` by default)**.  
> Neither this project nor its contributors are SEBI-registered Investment Advisers (IA), Research Analysts (RA), or exchange-empaneled Algo Providers. Nothing produced by this software or connected AI models constitutes investment, financial, or tax advice, and no return or performance claims are made.  
> **Please read [DISCLAIMER.md](DISCLAIMER.md) and [PRIVACY.md](PRIVACY.md) before use.**

---

## ✨ Why AgentTradeHarness?

Most trading workbenches lock features inside a UI or force AI agents to scrape source code and run fragile terminal commands. **AgentTradeHarness** turns a full institutional paper-trading desk into a **self-describing, safety-locked AI harness**:

<table>
  <tr>
    <td width="50%">
      <h3>🧠 Zero-Code Self-Discovery</h3>
      Any connected agent calls <code>describe_app_capabilities</code> (or reads MCP resource <code>nse://capabilities</code>) to immediately learn all <strong>31 tools</strong>, workflows, and guardrails — without reading a single line of source code.
    </td>
    <td width="50%">
      <h3>🔌 Universal Agent Protocol</h3>
      Ships with <strong>dual-transport MCP</strong> (<code>stdio</code> + Streamable HTTP <code>/mcp</code>) and <strong>OpenAPI 3.1</strong> (<code>/api/agent/openapi.json</code> + <code>POST /api/agent/call/&lt;tool&gt;</code>) so every major AI client works out of the box.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <h3>🛡️ Code-Enforced Guardrails</h3>
      Safety locks (<code>PAPER_ONLY</code>, LIMIT-only orders, <code>&lt;= 9 OPS</code>, and 2-step <code>preview → confirm</code>) are enforced in Python — not just prompts — so no agent can bypass them.
    </td>
    <td width="50%">
      <h3>🔒 100% Local &amp; Zero Telemetry</h3>
      Runs strictly on <code>127.0.0.1:8585</code> with zero author servers, zero analytics, zero frontend build dependencies, and OS-native <code>0600</code> secret isolation outside the repo.
    </td>
  </tr>
</table>

---

## 🧭 Architecture at a Glance

```mermaid
flowchart LR
    classDef agent fill:#312e81,stroke:#818cf8,stroke-width:2px,color:#eef2ff
    classDef human fill:#0c4a6e,stroke:#38bdf8,stroke-width:2px,color:#e0f2fe
    classDef harness fill:#064e3b,stroke:#34d399,stroke-width:2px,color:#ecfdf5
    classDef engine fill:#78350f,stroke:#fbbf24,stroke-width:2px,color:#fffbeb
    classDef ledger fill:#1e293b,stroke:#94a3b8,stroke-width:2px,color:#f8fafc
    classDef llm fill:#4c1d95,stroke:#c084fc,stroke-width:2px,color:#faf5ff

    A["🤖 AI Agents<br/>Claude · Gemini · ChatGPT<br/>Grok · Cursor · LM Studio"]:::agent
    U["👤 Human User<br/>Web Dashboard UI"]:::human
    B["⚡ AgentTradeHarness Server<br/>31 Tools + SEBI Hard-Locks"]:::harness
    C["🏛️ 9-Role Institutional Desk<br/>& SSRN Factor Quant Engine"]:::engine
    D["📈 HTML5 Charts, Order Blocks<br/>& Portfolio Tax X-Ray"]:::engine
    E["💼 2-Step Paper Ledger<br/>PAPER_ONLY · LIMIT-Only"]:::ledger
    F["🧠 Local AI Server /<br/>Optional Cloud LLM APIs"]:::llm

    A -->|"MCP (/mcp or stdio)<br/>OpenAPI 3.1"| B
    U -->|"Localhost<br/>127.0.0.1:8585"| B
    B --> C
    B --> D
    B --> E
    C --> F
```

---

## 🚀 Quick Start

Requires **Python 3.9+**. On first run, `run.py` automatically creates a local `.venv` and installs `requirements.txt` without touching your system Python.

```bash
python3 run.py
```

1. Open the local URL printed in your terminal (default `127.0.0.1:8585`).
2. Review and accept the startup regulatory & privacy notice.
3. Click **🤖 Connect Agents** in the top bar for live copy-paste setup snippets for your AI client.

> [!TIP]
> **One-click OS launchers included:** double-click `Start_AgentTradeHarness.command` on macOS, `Start_AgentTradeHarness.bat` on Windows, or run `./start.sh` on Linux/macOS.

---

## 🤖 Connect Any AI Agent in 10 Seconds

Every client gets all **31 tools** and live copy-paste commands from the **🤖 Connect Agents** modal in the dashboard (backed by `GET /api/agent/connect`):

| Client | Recommended Transport | How to Connect |
| :--- | :--- | :--- |
| 🟣 **Claude Code** | Streamable HTTP *(or `stdio`)* | Open **🤖 Connect Agents → Claude** and copy the `claude mcp add --transport http -s user agent-trade-harness ...` one-liner |
| 🔵 **Gemini CLI** | Streamable HTTP *(or `stdio`)* | Open **🤖 Connect Agents → Gemini CLI** and copy the `gemini mcp add --transport http agent-trade-harness ...` command or `settings.json` snippet |
| 🟢 **Claude Desktop / Cursor / Windsurf / LM Studio** | Streamable HTTP or `stdio` | Copy from [`mcp_config.example.json`](mcp_config.example.json) or **🤖 Connect Agents → Cursor / LM Studio** |
| 🟠 **ChatGPT / Grok / Custom REST Agents** | OpenAPI 3.1 REST | Point actions/tools at `/api/agent/openapi.json` and call `POST /api/agent/call/<tool_name>` |

### 📘 Optional Companion Playbook Skill (`SKILL.md`)
Install [`skills/agent-trade-harness/SKILL.md`](skills/agent-trade-harness/SKILL.md) (morning briefing, single-ticker audit, and 2-step paper-execution workflow) into Claude Code, Gemini CLI, LM Studio, and universal agent folders in one command:

```bash
bash scripts/install_agent_skill.sh --all
```

---

## 📊 Core Capabilities

| Feature | Highlights |
| :--- | :--- |
| 🏛️ **9-Role Institutional Paper Desk** | Evaluates every ticker across **9 dedicated roles** — Market Scanner, Whale/Volume/Liquidity Analyst, Sentiment Analyst, Fundamental/Earnings Blackout Gate, SSRN Strategy Analyst, Risk Analyst, and 2-Step Execution Planner — with transparent pass/veto audit trails. |
| 📐 **Peer-Reviewed SSRN Quant Engine** | White-box factor models grounded in academic research: cross-sectional momentum, low-volatility trend, time-series momentum, gross-profitability quality, VIX & market-breadth regime gates, ATR stops, and portfolio heat/correlation caps. |
| 📈 **Zero-Dependency Charts & Order Blocks** | HTML5 Canvas candlestick charts (`1D` / `15m` / `5m`) with EMA 20/50, SMA 200, VWAP, Bollinger Bands, RSI 14, Bar Replay, crosshair OHLCV tooltips, institutional Order Block zones, and Volume-at-Price (POC). |
| 💼 **Simulated Paper Ledger (`PAPER_ONLY`)** | Virtual cash tracking, live P&L, Stop-Loss / Target editor, partial-close modal (`25% / 50% / 75% / 100%`), pending LIMIT order staging, corporate split anomaly guard, and custom price/RSI watchdogs. |
| 🧾 **Portfolio Analytics & Indian Tax X-Ray** | Local CSV import or optional read-only Tickertape MCP (`OAuth 2.1 + PKCE`) for sector concentration, correlation clusters, `-10%` crash stress tests, and estimated STCG/LTCG timelines. |
| 🧠 **Multi-Provider AI Analyst** | Works out of the box with any **Local AI Server** (LM Studio, Ollama, vLLM) or optional user-supplied cloud keys (**OpenAI, Anthropic Claude, xAI Grok, Google Gemini**). |
| 🎓 **Built-In Learn 101 & Settings Studio** | Beginner-friendly market glossary, risk/position-size calculator, searchable Settings UI, and optional Telegram alerts. |

<details>
<summary><strong>🔍 See the 9 Institutional Desk Roles &amp; Built-In Research Playbooks</strong></summary>

1. **Market Scanner** — Regime filter (index trend, India VIX guard, market breadth).
2. **Whale Tracker** — Abnormal block/institutional volume footprint & accumulation checks.
3. **Sentiment Analyst** — News/catalyst sentiment & headline risk scoring (fail-open).
4. **Volume Analyst** — Relative volume expansion, breakout confirmation & Volume-at-Price POC.
5. **Liquidity Checker** — Minimum daily turnover & impact-cost safety filter.
6. **Fundamental / Earnings Gate** — Quality ratios & automatic earnings-blackout protection.
7. **Strategy Analyst (SSRN)** — Dual-factor ensemble, momentum, low-vol trend, and mean-reversion scoring.
8. **Risk Analyst** — ATR stop-loss sizing, portfolio heat cap, sector cap, and correlation veto.
9. **Trade Executor (2-Step)** — LIMIT-only ticket builder requiring explicit human preview → confirmation.

</details>

---

## 🛡️ SEBI Compliance & Safety Architecture

AgentTradeHarness is engineered as a **transparent ("white-box"), paper-first educational workbench**, not an advisory service or empaneled algo platform:

| Safeguard | How It's Enforced |
| :--- | :--- |
| 🟡 **Simulated Default** | Ships in `mode: "PAPER_ONLY"` with `live.dry_run: true`. Optional real broker execution requires explicit manual opt-in (`mode: "LIVE"`, `live.dry_run: false`, and `ALLOW_LIVE_ORDERS=YES`). |
| 🔐 **Non-Bypassable Agent Locks** | AI agents **cannot** switch to `LIVE` mode, enable market orders, or exceed `9 OPS` via `update_config` or any MCP/REST tool. |
| ✅ **2-Step Human Confirmation** | Every entry or exit requires `preview` (`confirm=false`) → human review → `confirm=true` with a short-lived token. |
| 🚦 **Retail Algo Guardrails** | `allow_market_orders` is hard-locked to `false` (LIMIT orders only) and `max_orders_per_second` is capped at `<= 9 OPS`. |
| 🆓 **Zero-Consideration Open Source** | No paid tips, no hosted SaaS signals, no broker referral links, and no promotional backtest return claims. |

> [!CAUTION]
> **SEBI Circular Notice (`SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/0000013`):** Contributors do not host servers, route orders, or act as a broker-empaneled Algo Provider. Any user who independently enables `LIVE` mode on their own machine is **solely responsible** for SEBI, exchange, and broker compliance (static IP whitelisting, daily 2FA OAuth refresh, exchange Algo-ID registration where applicable, and personal/family account restrictions). See [DISCLAIMER.md](DISCLAIMER.md) for full terms.

---

## 🔒 Privacy & Data Handling

Your data stays on your machine — **zero telemetry, zero analytics, zero author servers**.

- **Localhost-Only Server:** Binds strictly to `127.0.0.1` with DNS-rebinding protection, same-origin CSRF checks on `POST` routes, and SSRF/path-traversal validation. **Never expose port `8585` publicly without authentication.**
- **OS-Native Secret Isolation (`0700` / `0600`):** Optional credentials, OAuth tokens, and cached portfolio files are stored **outside the repository**:
  - **macOS:** `~/Library/Application Support/nse-paper-trader/`
  - **Windows:** `%LOCALAPPDATA%\nse-paper-trader\`
  - **Linux:** `${XDG_DATA_HOME:-~/.local/share}/nse-paper-trader/`
  - **Custom override:** `NSE_ADVISOR_DATA_DIR=/path/to/secure/dir`
- **Local vs. Cloud AI:** Using a Local AI Server keeps all prompts on your device. Opting into a Cloud AI API transmits submitted prompts directly to that provider under their privacy policy.
- Full outbound data-flow matrix and one-command deletion instructions: [PRIVACY.md](PRIVACY.md).

---

## 🌐 Third-Party Data & Optional Integrations

All external feeds and APIs are optional and unaffiliated with this project:
- **Yahoo Finance** (chart/quote endpoints; optional `yfinance`) — personal, non-commercial research subject to rate limits.
- **Screener.in** — fail-open fundamental enrichment subject to Screener.in Terms of Service.
- **Official NSE India MCP & Tickertape MCP** — third-party hosted MCP endpoints governed by their own Terms and OAuth policies.
- **Zerodha Kite Connect, Telegram Bot API & Cloud LLM APIs** — optional user-supplied credentials stored privately (`0600`) outside the repo.

---

<details>
<summary><strong>⚙️ Advanced CLI, Health Check, Schedulers &amp; Test Suite</strong></summary>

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

## 📄 License

MIT License — see [LICENSE](LICENSE). Provided "AS IS" without warranty of any kind; see [DISCLAIMER.md](DISCLAIMER.md).
