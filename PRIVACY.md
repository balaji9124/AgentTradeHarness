# Privacy & Data Handling Policy

**Effective Date:** December 2026  
**Project:** `AgentTradeHarness` (Local-First Open-Source Software)

This Privacy Policy explains how `AgentTradeHarness` handles your credentials, portfolio data, and network requests when you run it on your own machine.

---

## 1. Local-First Architecture & Zero Author Telemetry

`nse-paper-trader` runs **100% locally** on your computer (`http://127.0.0.1:8585`).

- **No Telemetry or Analytics:** The software contains **no** analytics SDKs, crash reporters, tracking pixels, usage beacons, or phone-home endpoints.
- **No Author Servers:** The project author(s) never receive, see, store, or process your holdings, trades, API keys, OAuth tokens, or prompts.
- **Single-User Localhost Binding:** The built-in HTTP server binds strictly to `127.0.0.1` (loopback) with:
  - DNS-rebinding `Host` header validation;
  - Same-origin CSRF checks on state-mutating `POST` routes;
  - SSRF and path-traversal guards on file and URL inputs.
  - **Important:** Never expose port `8585` to a public network, LAN, or reverse proxy without adding your own authentication layer.

---

## 2. Where Your Data Is Stored (OS-Native Secret Isolation)

To prevent accidental commits to Git or leakage inside the repository folder, all secrets, broker/OAuth tokens, and personal portfolio files are stored **outside the codebase** in an OS-native per-user directory created with restrictive permissions (`0700` on the directory, `0600` atomic writes on files):

| Operating System | Default Secure Data Directory |
| :--- | :--- |
| **macOS** | `~/Library/Application Support/nse-paper-trader/` |
| **Windows** | `%LOCALAPPDATA%\nse-paper-trader\` |
| **Linux** | `${XDG_DATA_HOME:-~/.local/share}/nse-paper-trader/` |
| **Custom Override** | Set `NSE_ADVISOR_DATA_DIR=/path/to/secure/dir` |

### Files Stored in the Secure Directory (`0600`)
- `kite_session.json` — Optional Zerodha Kite Connect API key & daily access token.
- `telegram_session.json` — Optional Telegram Bot token & personal chat ID.
- `llm_token.json` — Optional AI provider API key (Local AI Server or Cloud AI API).
- `tickertape_session.json` — Optional Tickertape MCP OAuth 2.1 + PKCE session token.
- `tickertape_portfolio.json` — Optional locally cached snapshot of your imported portfolio holdings.
- `daily_portfolio_advisory.json` — Optional locally generated daily portfolio analytics brief.

### Files Stored in the Local Workspace (Excluded by `.gitignore`)
- `state/portfolio.json`, `state/advisor_state.json`, `state/watchdogs.json` — Simulated paper-trading positions, pending orders, and watchdogs.
- `logs/`, `data/cache/`, `reports/` — Local runtime logs, market-data caches, and exported reports.

---

## 3. Optional Outbound Third-Party Data Flows

No personal data leaves your machine unless **you explicitly enable or trigger** an optional integration. Below is the exact data sent to each third-party service when used:

| Integration | Enabled By Default? | Data Sent Outbound | Governed By |
| :--- | :--- | :--- | :--- |
| **Yahoo Finance (Chart / Quote v8)** | Yes (market quotes) | Public stock ticker symbols & date ranges only (no personal/portfolio data). | Yahoo Terms of Service |
| **Screener.in (Fundamental Enrichment)** | Optional / Fail-open | Public NSE ticker symbols only. | Screener.in Terms of Service |
| **Official NSE India MCP** | Optional (`config.yaml`) | Public market/bhavcopy queries only. | NSE India Terms |
| **Tickertape MCP (Read-Only OAuth)** | Opt-in (user clicks Connect) | OAuth 2.1 + PKCE authentication to read your holdings into local storage. | Tickertape Privacy Policy |
| **Zerodha Kite Connect** | Opt-in (`LIVE` mode only) | User-supplied API credentials, daily OAuth session, and explicit order requests. | Zerodha Privacy Policy |
| **Telegram Bot API** | Opt-in (user supplies token) | Alert messages and brief summaries sent to your own configured chat ID. | Telegram Privacy Policy |
| **Local AI Server** (`localhost:1234`, Ollama, etc.) | Default AI mode | Prompts stay strictly on your local machine (`127.0.0.1` / `localhost`). | Local only (zero cloud transfer) |
| **Cloud AI Providers** (OpenAI, Anthropic Claude, xAI Grok, Google Gemini) | Opt-in (user supplies API key) | **Prompt text you submit**, which may include ticker data and—if you run AI Portfolio Analytics—aggregated portfolio/holding details. | Respective AI provider's API Privacy Policy |

> **Privacy Recommendation for Portfolio Analytics:** If you do not want your portfolio holdings, quantities, or P&L summaries transmitted to a third-party cloud LLM API, keep the AI Analyst configured to a **Local AI Server** (`http://localhost:1234/v1` or Ollama) or disable AI commentary in Settings. Never paste PAN numbers, bank details, or broker passwords into AI chat prompts.

---

## 4. Data Retention & Instant Deletion

Because all data is stored locally under your control, you can delete everything at any time:

1. **Delete all saved secrets, tokens, and cached portfolio data:**
   - **macOS:** `rm -rf ~/Library/Application\ Support/nse-paper-trader/`
   - **Linux:** `rm -rf ~/.local/share/nse-paper-trader/`
   - **Windows (PowerShell):** `Remove-Item -Recurse -Force "$env:LOCALAPPDATA\nse-paper-trader"`
2. **Delete local paper-trading state and logs:**
   - Delete `state/`, `logs/`, `data/cache/`, and `reports/` inside your local clone.
3. **Revoke external tokens (if used):**
   - Revoke your API keys or OAuth sessions directly in your Zerodha Kite Developer Console, Tickertape account, Telegram BotFather, or Cloud AI provider dashboard.

---

## 5. GitHub & Fork Security Checklist

If you fork or publish modifications of this repository:
- Keep `.gitignore` intact and verify `git status` never stages `.env`, `state/*.json`, `config.yaml.bak`, `logs/`, or `mcp_config.json`.
- Never hardcode API keys, Telegram chat IDs, broker tokens, or personal portfolio CSVs in `config.yaml` or source files.
- Review [DISCLAIMER.md](DISCLAIMER.md) for regulatory and SEBI compliance responsibilities.
