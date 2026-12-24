"""Interactive Help & Learn Center — Stock Market 101, App Guide, Interactive Calculator, FAQs, Glossary & AI Help."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.llm_brain import LocalLLMBrain

FAQ_CATEGORIES: List[Dict[str, str]] = [
    {"id": "all", "label": "All Topics"},
    {"id": "basics", "label": "Stock Market Basics"},
    {"id": "safety", "label": "Safety & Paper Trading"},
    {"id": "trading", "label": "Active Trading & Charts"},
    {"id": "investing", "label": "Long-Term Investing & Playbooks"},
    {"id": "integrations", "label": "AI, Telegram & Brokers"},
    {"id": "setup", "label": "Setup & Troubleshooting"},
]

FAQ_ITEMS: List[Dict[str, Any]] = [
    # --- Stock Market Basics ---
    {
        "id": "faq-what-is-stock",
        "category": "basics",
        "q": "What is a stock (share), and how do people actually make or lose money?",
        "a": (
            "A stock is a tiny ownership slice of a real company (like TCS, Reliance, or HDFC Bank). "
            "If you buy 10 shares of a company at ₹1,000 each (₹10,000 total) and the business grows so other investors are willing to pay ₹1,200 per share, "
            "your holding is worth ₹12,000 — a ₹2,000 profit when you sell. Some companies also share part of their profits in cash as dividends. "
            "If the company disappoints or the overall market falls to ₹850, your shares are worth ₹8,500 — a ₹1,500 loss if you sell. "
            "Prices move every second based on supply and demand on exchanges like the NSE (National Stock Exchange of India)."
        ),
        "tags": ["stock", "share", "nse", "beginner", "dividend", "profit", "loss", "market"],
    },
    {
        "id": "faq-trading-vs-investing",
        "category": "basics",
        "q": "What is the difference between Trading and Investing, and which should a beginner start with?",
        "a": (
            "Investing means buying strong businesses or index ETFs (like NIFTYBEES) and holding them for years so compounding does the heavy lifting. "
            "Trading means buying and selling over hours, days, or weeks (intraday or swing trading) to capture shorter-term price moves using charts and strict stop-losses. "
            "Most beginners do best starting with Long-Term Investing (and using Paper Trading in this app to learn how trading works risk-free) before risking real money on short-term trades."
        ),
        "tags": ["trading", "investing", "beginner", "swing", "intraday", "long term", "compounder"],
    },
    {
        "id": "faq-what-is-nifty",
        "category": "basics",
        "q": "What are NSE, Nifty 50, and India VIX?",
        "a": (
            "NSE (National Stock Exchange) is India's largest stock exchange where shares are bought and sold. "
            "Nifty 50 is a basket (index) of 50 of India's largest, most liquid companies — when people say 'the market is up 1%', they usually mean Nifty 50 is up 1%. "
            "India VIX is the 'fear gauge' that measures expected market volatility over the next 30 days: below 15 is calm, 15–20 is normal, 20–26 is elevated caution (this app automatically cuts trade sizes in half), and above 26 is panic (this app halts new trades)."
        ),
        "tags": ["nse", "nifty", "vix", "index", "volatility", "fear"],
    },
    {
        "id": "faq-demat-broker",
        "category": "basics",
        "q": "Do I need a broker or Demat account to use this app?",
        "a": (
            "No! You can use almost every feature of NSE Advisor Pro — live charts, ticker research, scanners, paper trading, backtests, and research playbooks — without connecting any broker. "
            "A SEBI-registered broker (like Zerodha, Groww, Upstox, etc.) and Demat account are only needed if you want to place real-money orders in the stock market."
        ),
        "tags": ["demat", "broker", "zerodha", "kite", "account", "beginner"],
    },
    {
        "id": "faq-stoploss-rr",
        "category": "basics",
        "q": "What are Stop-Loss, Target, and Reward-to-Risk (R:R) Ratio?",
        "a": (
            "A Stop-Loss is your pre-decided 'eject button' price where you exit a trade if you are wrong, capping your loss before it snowballs. "
            "A Target is the price where you plan to take profits. "
            "Reward-to-Risk (R:R) compares potential gain to potential loss: if you buy at ₹1,000 with a stop-loss at ₹960 (₹40 risk) and target at ₹1,100 (₹100 reward), your R:R is 2.5:1. "
            "With a 2.5:1 R:R, you can be right even 40% of the time and still make money over many trades!"
        ),
        "tags": ["stop loss", "target", "rr", "reward", "risk", "ratio"],
    },
    {
        "id": "faq-position-sizing",
        "category": "basics",
        "q": "How many shares should I buy in a single trade? (Position Sizing)",
        "a": (
            "Never guess share quantity or put your entire account into one stock. "
            "Professional traders decide how much of their total capital they are willing to lose if the stop-loss hits — typically 0.5% to 1.0% for beginners. "
            "Formula: Safe Quantity = (Account Capital × Risk %) ÷ (Entry Price − Stop-Loss Price). "
            "Try the interactive Risk & Position-Size Calculator right on this Help page to see exact numbers for your capital."
        ),
        "tags": ["position sizing", "quantity", "shares", "capital", "risk", "calculator"],
    },
    {
        "id": "faq-indian-taxes",
        "category": "basics",
        "q": "How do Indian stock market taxes (STCG, LTCG) and charges work?",
        "a": (
            "In India, equity profits are taxed based on how long you hold the shares: "
            "• Short-Term Capital Gains (STCG, held ≤ 12 months): taxed at 20% (plus applicable surcharge/cess). "
            "• Long-Term Capital Gains (LTCG, held > 12 months): gains up to ₹1.25 lakh per financial year are tax-free; gains above ₹1.25 lakh are taxed at 12.5%. "
            "Intraday trading profits are treated as speculative business income and taxed at your income-tax slab rate. "
            "Every trade also incurs small statutory charges (STT, exchange transaction fee, SEBI fee, stamp duty, and GST). This app's Portfolio Advisory tab tracks your STCG vs LTCG exposure automatically."
        ),
        "tags": ["tax", "stcg", "ltcg", "stt", "charges", "india", "exemption", "capital gains"],
    },
    {
        "id": "faq-cnc-vs-mis",
        "category": "basics",
        "q": "What is the difference between CNC (Delivery) and MIS (Intraday)?",
        "a": (
            "CNC (Cash and Carry / Delivery) means you pay the full value of the shares and they are deposited into your Demat account — you can hold them for days, months, or years. "
            "MIS (Margin Intraday Square-off) is for same-day trading only: brokers give leverage, but any open MIS position is automatically force-closed before market close (~3:20 PM IST) whether you are in profit or loss. "
            "Beginners should stick to CNC."
        ),
        "tags": ["cnc", "mis", "delivery", "intraday", "margin", "leverage"],
    },
    # --- Safety & Paper Trading ---
    {
        "id": "faq-real-money",
        "category": "safety",
        "q": "Will this app ever spend my real money or place real orders by accident?",
        "a": (
            "No — out of the box, NSE Advisor Pro is locked to PAPER_ONLY mode. Every trade, stop-loss, and portfolio balance is 100% simulated using virtual money. "
            "Even if you later connect a broker in Settings, live execution requires explicitly switching out of PAPER_ONLY, completing broker authentication, and passing SEBI LIMIT-only and risk checks."
        ),
        "tags": ["paper", "real money", "safe", "simulated", "paper_only", "accident"],
    },
    {
        "id": "faq-paper-trading",
        "category": "safety",
        "q": "What is Paper Trading and why should I practice with it first?",
        "a": (
            "Paper trading is a flight simulator for the stock market: it uses real live NSE prices, realistic slippage, brokerage, and taxes, but virtual rupees. "
            "Practicing for 4–8 weeks in Paper Mode lets you learn order mechanics, test your emotional discipline when prices dip, and verify a strategy's win rate before risking a single real rupee."
        ),
        "tags": ["paper trading", "simulator", "virtual", "practice", "beginner"],
    },
    {
        "id": "faq-sebi-guardrails",
        "category": "safety",
        "q": "What safety guardrails and SEBI retail algo rules are built into this app?",
        "a": (
            "NSE Advisor Pro enforces several hard-coded safety layers that even the AI cannot override: "
            "1) LIMIT orders only — never blind MARKET orders that suffer bad fills. "
            "2) Strict ≤ 9 orders/second rate limiter aligned with SEBI retail algo norms. "
            "3) Opening 15-minute volatility block (9:15–9:30 AM IST). "
            "4) Asymmetric AI safety — the local LLM can only APPROVE, REDUCE size by 50%, or VETO a trade; it can never increase risk or widen a stop-loss. "
            "5) Daily loss limit, max open positions cap, and India VIX auto-throttling."
        ),
        "tags": ["sebi", "guardrails", "safety", "limit", "ops", "vix", "protection"],
    },
    {
        "id": "faq-privacy-secrets",
        "category": "safety",
        "q": "Where are my API keys, Telegram tokens, and portfolio data stored? Are they safe?",
        "a": (
            "All sensitive credentials (Kite/broker sessions, Telegram bot token, Local LLM API token, Tickertape OAuth session, and synced portfolio snapshots) are stored OUTSIDE the code repository in an OS-native private folder with owner-only permissions (0700 directory / 0600 files): "
            "• macOS: ~/Library/Application Support/nse-advisor-pro/ "
            "• Windows: %LOCALAPPDATA%\\nse-advisor-pro\\ "
            "• Linux: ~/.local/share/nse-advisor-pro/ "
            "Nothing is uploaded to any external cloud server by this app, and committing or sharing the codebase will never leak your secrets."
        ),
        "tags": ["privacy", "secrets", "security", "tokens", "api key", "storage", "pii"],
    },
    {
        "id": "faq-not-sebi-advisor",
        "category": "safety",
        "q": "Is this app a SEBI-registered investment advisor?",
        "a": (
            "No. NSE Advisor Pro is an open-source educational, research, and paper-trading software tool. "
            "Its signals, scores, and AI commentary are for learning and structured decision support only — not personalized investment advice. "
            "Always do your own due diligence or consult a SEBI-registered Investment Adviser (RIA) before investing real capital."
        ),
        "tags": ["sebi", "disclaimer", "advisor", "legal", "advice"],
    },
    # --- Active Trading & Charts ---
    {
        "id": "faq-why-915-blocked",
        "category": "trading",
        "q": "Why does the app block new entries between 9:15 AM and 9:30 AM IST?",
        "a": (
            "The first 15 minutes after the NSE opens at 9:15 AM IST absorb all overnight news and pending orders. "
            "Spreads are wide, prices whip wildly in both directions, and false breakouts frequently trigger stop-losses within minutes. "
            "Waiting until 9:30 AM lets opening noise settle so signals reflect real institutional direction."
        ),
        "tags": ["9:15", "9:30", "market hours", "open", "volatility", "blocked"],
    },
    {
        "id": "faq-read-candlestick",
        "category": "trading",
        "q": "How do I read the Candlestick Chart in the Chart & Ticker Decision Room?",
        "a": (
            "Each candle represents one time period (e.g., 1 day or 15 minutes): "
            "• A green candle means the price closed HIGHER than it opened; a red candle means it closed LOWER. "
            "• The thick body shows Open to Close; the thin wicks show the highest and lowest prices touched. "
            "• Hover anywhere in the chart plot area to see an interactive tooltip with exact Date, Open, High, Low, Close, Volume, and EMA overlays. "
            "• Blue/amber lines are Moving Averages (EMA 20 / 50 / 200) showing the trend direction."
        ),
        "tags": ["candlestick", "chart", "tooltip", "ohlcv", "ema", "decision room"],
    },
    {
        "id": "faq-scanner-tabs",
        "category": "trading",
        "q": "What is the difference between Intraday & Swing Opportunities, Backtest, and Long-Term Compounders?",
        "a": (
            "• Intraday & Swing Opportunities scans NSE stocks right now for technical setups (breakouts, pullbacks, relative strength) with ready-made Entry, Stop-Loss, and Target levels. "
            "• Strategy Rebalance & Backtest simulates how the rules would have performed on historical NSE data (including Indian taxes and slippage) before you trust them. "
            "• Long-Term Compounders filters for high-quality businesses with strong ROCE/ROE, healthy growth, and reasonable valuations suited for multi-year holding."
        ),
        "tags": ["scanner", "opportunities", "backtest", "compounders", "rebalance"],
    },
    {
        "id": "faq-watchdogs",
        "category": "trading",
        "q": "What are Price Watchdogs and the Background Market Advisor (Daemon)?",
        "a": (
            "Price Watchdogs are personal price alerts you set on any NSE stock (e.g., 'Alert me if HDFCBANK drops below ₹1,650'). "
            "The Background Market Advisor (green button in the bottom-left sidebar) periodically checks market breadth, your open paper positions, stop-losses, and watchdogs, and sends instant alerts to your Telegram if connected."
        ),
        "tags": ["watchdog", "alert", "daemon", "background", "advisor"],
    },
    {
        "id": "faq-backtest-caveat",
        "category": "trading",
        "q": "If a Backtest looks profitable, does that guarantee future profits?",
        "a": (
            "Never! Backtesting only tells you whether a rule set survived past market cycles and helps eliminate bad ideas. "
            "Markets change regimes (bull, bear, sideways). Always check Max Drawdown (worst peak-to-trough drop) and Win Rate, and forward-test in Paper Mode before committing real money."
        ),
        "tags": ["backtest", "drawdown", "win rate", "guarantee", "historical"],
    },
    # --- Long-Term Investing & Playbooks ---
    {
        "id": "faq-portfolio-advisory",
        "category": "investing",
        "q": "How does Portfolio Advisory & Tax X-Ray work? How do I import my holdings?",
        "a": (
            "Portfolio Advisory analyzes all your existing equity holdings in one place — flagging over-concentration in a single stock or sector, estimating unrealized P&L, and breaking down STCG vs LTCG tax status. "
            "You can either connect your Tickertape account via OAuth in one click OR upload a simple Holdings CSV exported from Zerodha/Groww/Upstox. No broker password is ever needed."
        ),
        "tags": ["portfolio", "advisory", "tickertape", "csv", "xray", "holdings", "tax"],
    },
    {
        "id": "faq-playbooks",
        "category": "investing",
        "q": "What are the Institutional Research Playbooks and when should I use them?",
        "a": (
            "Research Playbooks are structured, multi-step analysis frameworks inspired by institutional investing styles — such as Deep Fundamental & Moat Analysis, DCF Valuation, Macro Stress-Testing (which automatically reads your synced portfolio!), Technical Structure, and Earnings Catalyst prep. "
            "Use them whenever you want a thorough written memo before investing meaningful money, or to stress-test your existing portfolio against interest-rate or oil shocks."
        ),
        "tags": ["playbooks", "research", "macro", "stress", "dcf", "moat", "institutional"],
    },
    {
        "id": "faq-compare-stocks",
        "category": "investing",
        "q": "How do I decide between two stocks using Head-to-Head Compare?",
        "a": (
            "Open Head-to-Head Stock Compare from the sidebar, enter any two NSE tickers (e.g., TCS vs INFY, or HDFCBANK vs ICICIBANK), and click Compare. "
            "You'll get a side-by-side scorecard of valuation (P/E), profitability (ROCE/ROE), price momentum, volatility, and a structured verdict showing which stock fits conservative vs aggressive profiles."
        ),
        "tags": ["compare", "showdown", "tcs", "infy", "head to head"],
    },
    {
        "id": "faq-screener-fundamentals",
        "category": "investing",
        "q": "Where do fundamental metrics like P/E, ROCE, ROE, and Promoter Holding come from?",
        "a": (
            "NSE Advisor Pro combines live NSE / Yahoo Finance OHLCV price data with public fundamental data (such as Screener.in ratios and NSE corporate filings) when available. "
            "If a fundamental field is temporarily unavailable for a niche ticker, the app clearly displays '--' rather than fabricating a number."
        ),
        "tags": ["fundamentals", "pe", "roce", "roe", "screener", "data"],
    },
    # --- AI, Telegram & Brokers ---
    {
        "id": "faq-local-llm",
        "category": "integrations",
        "q": "Do I need an AI model (Local AI Server or Cloud API) to use this app?",
        "a": (
            "No — all charts, scanners, risk rules, paper trading, backtests, and deterministic summaries work 100% without an LLM. "
            "Connecting an AI Analyst provider in Settings (Local AI Server, OpenAI, Anthropic Claude, xAI Grok, Google Gemini, or any custom OpenAI-compatible API) unlocks richer natural-language stock deep dives, news-catalyst veto checks, interactive playbook follow-up chats, and AI-synthesized answers right here on the Help page."
        ),
        "tags": ["llm", "ai", "openai", "claude", "grok", "gemini", "local", "offline"],
    },
    {
        "id": "faq-llm-switch",
        "category": "integrations",
        "q": "How do I switch AI models, providers, or speed (Reasoning Effort)?",
        "a": (
            "Click the 'AI Analyst' pill in the top-right header bar. A quick popover opens where you can switch models and pick Reasoning Effort (Off/Low for fast replies, Medium/High for deeper research), or open Settings to switch between Local AI Server, OpenAI, Anthropic Claude, xAI Grok, Google Gemini, and custom endpoints."
        ),
        "tags": ["llm", "model", "speed", "reasoning", "popover", "switch", "provider"],
    },
    {
        "id": "faq-telegram",
        "category": "integrations",
        "q": "How do I set up the Telegram Mobile Copilot?",
        "a": (
            "1) In Telegram, message @BotFather, send /newbot, and copy the Bot Token. "
            "2) Open Settings & Connections → Telegram, AI & Watchlist in this app, paste your Bot Token, and send a message to your new bot so the app can auto-detect your Chat ID. "
            "3) Click Save & Test. You'll now receive morning briefs, watchdog alerts, and can reply with commands like /pulse, /portfolio, or /ask RELIANCE from your phone."
        ),
        "tags": ["telegram", "bot", "botfather", "mobile", "alerts", "chat id"],
    },
    {
        "id": "faq-tickertape-values",
        "category": "integrations",
        "q": "Why might my synced Tickertape portfolio values differ slightly from my broker app?",
        "a": (
            "Tickertape aggregates holdings across linked brokers and updates periodically. Small differences can happen due to intraday price lag, corporate actions (splits/bonuses), or T+1 settlement of recently bought/sold shares. "
            "Click 'Sync Portfolio' in Portfolio Advisory to pull the latest snapshot, or upload a fresh Holdings CSV directly from your broker."
        ),
        "tags": ["tickertape", "portfolio", "sync", "mismatch", "broker", "csv"],
    },
    # --- Setup & Troubleshooting ---
    {
        "id": "faq-how-to-start",
        "category": "setup",
        "q": "How do I start the app on macOS, Windows, or Linux without fixing Python dependencies manually?",
        "a": (
            "Simply run `python3 run.py` (or double-click `Start_AgentTradeHarness.command` on macOS, `Start_AgentTradeHarness.bat` on Windows, or `./start.sh` on Linux). "
            "The built-in bootstrapper automatically creates an isolated `.venv` virtual environment, installs all required packages from `requirements.txt`, and opens the dashboard at http://127.0.0.1:8585."
        ),
        "tags": ["start", "install", "bootstrap", "venv", "python", "mac", "windows", "linux"],
    },
    {
        "id": "faq-module-not-found",
        "category": "setup",
        "q": "Why did I see `ModuleNotFoundError: No module named 'src'` or missing pandas/yaml?",
        "a": (
            "That happens if Python is launched from a different folder or using the bare system Python instead of the project's `.venv`. "
            "Always launch using `python3 run.py` (which works from any directory and auto-installs dependencies into `.venv`), or run `.venv/bin/python3 -m src.pilot_runner` from the repository root."
        ),
        "tags": ["error", "modulenotfounderror", "src", "pandas", "yaml", "venv", "troubleshoot"],
    },
    {
        "id": "faq-theme-dark-light",
        "category": "setup",
        "q": "Can I switch between Light Mode and Dark Mode?",
        "a": (
            "Yes! Click the theme button (`🌗 Auto`, `☀️ Light`, or `🌙 Dark`) in the top-right header bar. "
            "By default it follows your operating system's appearance automatically, and your choice is remembered in your browser."
        ),
        "tags": ["theme", "dark mode", "light mode", "auto", "appearance"],
    },
    {
        "id": "faq-reset-defaults",
        "category": "setup",
        "q": "What if I accidentally mess up a setting in Settings & Connections?",
        "a": (
            "Every time you save settings, the app creates an automatic backup at `config.yaml.bak`. "
            "You can also click '🛡️ Reset Safe Defaults' at the bottom of the Settings page to immediately restore conservative PAPER_ONLY settings."
        ),
        "tags": ["reset", "settings", "backup", "config", "defaults"],
    },
    {
        "id": "faq-connection-banner",
        "category": "setup",
        "q": "I see a red 'Lost connection to local NSE Advisor server' banner. What do I do?",
        "a": (
            "That means the local Python server stopped or your computer just woke from sleep. "
            "Restart it by running `python3 run.py` (or double-clicking the Start script) and click '↻ Reconnect Now'. Your settings, watchdogs, and paper trades are safely preserved on disk."
        ),
        "tags": ["connection", "lost", "server", "offline", "reconnect", "banner"],
    },
    {
        "id": "faq-export-data",
        "category": "setup",
        "q": "Where can I inspect my trade history, logs, and configuration?",
        "a": (
            "Your non-sensitive configuration lives in `config.yaml` and your paper-trading ledger and logs live in the `state/` and `logs/` folders inside the project directory. "
            "Sensitive tokens and synced portfolio snapshots stay safely isolated in your OS application-support directory."
        ),
        "tags": ["logs", "history", "config", "state", "export", "files"],
    },
]

GLOSSARY_ITEMS: List[Dict[str, str]] = [
    {
        "term": "ATR (Average True Range)",
        "short": "Measures how much a stock normally moves in rupees per day.",
        "example": "If TCS has an ATR of ₹60, a ₹40 daily swing is normal noise — so setting a stop-loss only ₹20 away will get triggered prematurely.",
    },
    {
        "term": "Bollinger Bands",
        "short": "Upper and lower price envelopes around a moving average that widen during high volatility and squeeze before big moves.",
        "example": "A tight Bollinger 'squeeze' on a strong stock often precedes a sharp breakout.",
    },
    {
        "term": "CNC (Cash & Carry / Delivery)",
        "short": "Buying shares with full cash so they are delivered to your Demat account for multi-day or multi-year holding.",
        "example": "Buying 10 shares of Infosys in CNC lets you hold them for 5 years with no forced same-day exit.",
    },
    {
        "term": "DCF (Discounted Cash Flow)",
        "short": "A valuation method that estimates what a business is worth today based on all the future cash it is expected to generate.",
        "example": "If DCF estimates fair value at ₹1,500 and the stock trades at ₹1,150, it may have a margin of safety.",
    },
    {
        "term": "Drawdown",
        "short": "The percentage drop from your portfolio's highest peak to its lowest trough before recovering.",
        "example": "If your account grew from ₹1,00,000 to ₹1,20,000 and then dipped to ₹1,08,000, that is a 10% drawdown.",
    },
    {
        "term": "EMA / SMA (Moving Averages)",
        "short": "Smoothed average price over the last N days (e.g., 20, 50, or 200 days) used to spot trend direction. EMA reacts faster to recent prices than SMA.",
        "example": "Price staying above its rising 50-EMA and 200-EMA generally signals a healthy uptrend.",
    },
    {
        "term": "GTT (Good Till Triggered)",
        "short": "An order instruction that stays active at your broker for up to a year until a specific trigger price is reached.",
        "example": "Placing a GTT stop-loss at ₹950 protects a swing trade even when your laptop is off.",
    },
    {
        "term": "India VIX",
        "short": "NSE's volatility index ('fear gauge') reflecting expected 30-day market swings.",
        "example": "At VIX 13 markets are calm; above VIX 20 this app automatically halves trade sizes for safety.",
    },
    {
        "term": "LIMIT Order",
        "short": "An order that executes ONLY at your chosen price or better — never at a surprise worse price.",
        "example": "A BUY LIMIT at ₹500 ensures you pay ₹500 or less, even if the stock suddenly spikes to ₹525.",
    },
    {
        "term": "LTCG (Long-Term Capital Gains)",
        "short": "Profit from selling Indian equity shares held for MORE than 12 months. Taxed at 12.5% above ₹1.25 lakh/year exemption.",
        "example": "Holding a winning stock for 13 months instead of 11 months can cut your tax rate significantly.",
    },
    {
        "term": "Market Breadth",
        "short": "The percentage of stocks participating in an uptrend (e.g., trading above their 50-day average).",
        "example": "If Nifty is flat but breadth is 70%, the broader market is healthy; if breadth drops below 30%, caution is warranted.",
    },
    {
        "term": "MIS (Margin Intraday Square-off)",
        "short": "Same-day leveraged trading where positions are automatically closed before market close (~3:20 PM IST).",
        "example": "High risk for beginners — small adverse moves magnify losses and you cannot hold overnight.",
    },
    {
        "term": "Moat (Economic Moat)",
        "short": "A durable competitive advantage (brand, switching cost, network effect, cost scale) that protects a company's profits from rivals.",
        "example": "A dominant consumer brand or mission-critical enterprise software vendor that customers rarely leave.",
    },
    {
        "term": "OHLCV",
        "short": "The 5 numbers inside every price candle: Open, High, Low, Close, and Volume (number of shares traded).",
        "example": "High volume on a green breakout candle shows strong institutional conviction.",
    },
    {
        "term": "P/E Ratio (Price-to-Earnings)",
        "short": "Share price divided by annual earnings per share — shows how many rupees investors pay for ₹1 of company profit.",
        "example": "A stock at ₹500 earning ₹25/share has a P/E of 20. Compare P/E against peers in the same sector.",
    },
    {
        "term": "Paper Trading",
        "short": "Simulated trading using real live market prices and virtual money to practice risk-free.",
        "example": "NSE Advisor Pro starts in PAPER_ONLY mode with virtual capital so you can learn safely.",
    },
    {
        "term": "Position Sizing",
        "short": "Calculating the exact number of shares to buy so a stop-loss hit only costs a small fixed % (e.g., 1%) of your account.",
        "example": "With ₹1,00,000 capital and 1% risk (₹1,000) and a ₹40 stop distance, you buy 25 shares — not 100.",
    },
    {
        "term": "R:R Ratio (Reward-to-Risk)",
        "short": "Potential profit to Target divided by potential loss to Stop-Loss.",
        "example": "Risking ₹50 to make ₹125 is a 2.5:1 R:R ratio. Healthy swing setups usually aim for ≥ 2:1.",
    },
    {
        "term": "ROCE / ROE",
        "short": "Return on Capital Employed / Return on Equity — measures how efficiently a business turns invested money into profit.",
        "example": "Quality Indian compounders often sustain ROCE > 15–20% over 5+ years.",
    },
    {
        "term": "RSI (Relative Strength Index)",
        "short": "A 0–100 momentum gauge showing whether recent buying or selling has been stretched.",
        "example": "RSI 50–70 indicates healthy upward momentum; above 75 can be short-term overbought, below 30 oversold.",
    },
    {
        "term": "SEBI",
        "short": "Securities and Exchange Board of India — India's stock market regulator that protects retail investors.",
        "example": "This app follows SEBI retail algo principles: LIMIT-only orders and ≤ 9 orders/second cap.",
    },
    {
        "term": "STCG (Short-Term Capital Gains)",
        "short": "Profit from selling Indian equity shares held for 12 months or less. Taxed at 20%.",
        "example": "Frequent short-term profit-taking triggers STCG on every winning trade.",
    },
    {
        "term": "Stop-Loss",
        "short": "A pre-set exit price that automatically caps your loss if a trade moves against you.",
        "example": "Buying at ₹1,000 with a ₹960 stop-loss means you accept at most a 4% loss per share instead of hoping through a 30% crash.",
    },
    {
        "term": "VWAP (Volume-Weighted Average Price)",
        "short": "The average price a stock has traded at during the day, weighted by volume — watched closely by institutions.",
        "example": "Intraday buyers often prefer stocks holding above VWAP rather than chasing far below it.",
    },
]

APP_FEATURES_MAP: List[Dict[str, str]] = [
    {
        "icon": "🧭",
        "title": "Trading Desk (Positions & Watchdogs)",
        "badge": "Active Trading",
        "badge_cls": "trade",
        "when": "Your daily home screen. Check market posture, virtual/live P&L, open positions, stop-losses, and custom price alerts.",
        "action_js": "openSubView('overview','positions')",
        "action_label": "Open Trading Desk →",
    },
    {
        "icon": "📊",
        "title": "Chart & Ticker Decision Room",
        "badge": "Start Here",
        "badge_cls": "trade",
        "when": "Type any NSE stock (e.g. RELIANCE, TCS) to inspect interactive candlestick charts, EMA trends, fundamentals, news, and ask follow-up questions.",
        "action_js": "openTab('decision')",
        "action_label": "Open Chart & Dive →",
    },
    {
        "icon": "⚡",
        "title": "Trade Opportunities & Backtest",
        "badge": "Active Trading",
        "badge_cls": "trade",
        "when": "Scan the market for rule-based swing/intraday setups with pre-calculated Entry, Stop-Loss & Target, or test strategies on historical data.",
        "action_js": "openSubView('scanner','opportunities')",
        "action_label": "Open Opportunities →",
    },
    {
        "icon": "🌱",
        "title": "Long-Term Compounders Scanner",
        "badge": "Long-Term Investing",
        "badge_cls": "invest",
        "when": "Prefer calm, multi-year wealth building? Discover fundamentally strong Indian businesses with high ROCE and steady compounding.",
        "action_js": "openSubView('scanner','longterm')",
        "action_label": "Open Compounders →",
    },
    {
        "icon": "💼",
        "title": "Portfolio Advisory & Tax X-Ray",
        "badge": "Long-Term Investing",
        "badge_cls": "invest",
        "when": "Sync your real portfolio via Tickertape or CSV to spot concentration risks, sector overlap, and STCG vs LTCG tax impact.",
        "action_js": "openTab('portfolio')",
        "action_label": "Open Portfolio X-Ray →",
    },
    {
        "icon": "⚖️",
        "title": "Head-to-Head Stock Compare",
        "badge": "Long-Term Investing",
        "badge_cls": "invest",
        "when": "Torn between two stocks (like TCS vs INFY)? Compare valuation, quality, trend, and risk side-by-side in seconds.",
        "action_js": "openTab('compare')",
        "action_label": "Open Compare →",
    },
    {
        "icon": "🏛️",
        "title": "Institutional Research Playbooks",
        "badge": "Long-Term Investing",
        "badge_cls": "invest",
        "when": "Run structured Wall-Street-style research memos — including Macro Stress Testing grounded in your actual portfolio holdings.",
        "action_js": "openTab('playbooks')",
        "action_label": "Open Playbooks →",
    },
    {
        "icon": "⚙️",
        "title": "Settings & Connections",
        "badge": "System & Setup",
        "badge_cls": "sys",
        "when": "Configure virtual capital, risk limits, Telegram alerts, Local AI models, watchlists, and optional broker connections.",
        "action_js": "openSubView('settings','st-broker')",
        "action_label": "Open Settings →",
    },
]

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from",
    "how", "i", "if", "in", "is", "it", "me", "my", "of", "on", "or", "should", "that",
    "the", "this", "to", "use", "what", "when", "where", "which", "who", "why", "will", "with",
}


def _tokenize(text: str) -> List[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]


def search_help_knowledge(query: str, max_faqs: int = 4, max_glossary: int = 3) -> Dict[str, Any]:
    """Deterministically rank built-in FAQs, Glossary terms, and Feature Guides for any query."""
    q_clean = (query or "").strip()
    q_low = q_clean.lower()
    tokens = _tokenize(q_clean)

    scored_faqs: List[tuple[float, Dict[str, Any]]] = []
    for item in FAQ_ITEMS:
        score = 0.0
        q_txt = item["q"].lower()
        a_txt = item["a"].lower()
        tags = [t.lower() for t in item.get("tags", [])]
        if q_low and q_low in q_txt:
            score += 12.0
        elif q_low and q_low in a_txt:
            score += 6.0
        for tok in tokens:
            if any(tok == tg or tok in tg for tg in tags):
                score += 4.0
            if tok in q_txt:
                score += 3.0
            if tok in a_txt:
                score += 1.2
        if score > 0:
            scored_faqs.append((score, item))
    scored_faqs.sort(key=lambda x: x[0], reverse=True)

    scored_glossary: List[tuple[float, Dict[str, str]]] = []
    for item in GLOSSARY_ITEMS:
        score = 0.0
        term_low = item["term"].lower()
        short_low = item["short"].lower()
        ex_low = item["example"].lower()
        if q_low and (q_low in term_low or term_low.split(" ")[0] == q_low):
            score += 12.0
        for tok in tokens:
            if tok in term_low:
                score += 5.0
            if tok in short_low:
                score += 2.0
            if tok in ex_low:
                score += 0.8
        if score > 0:
            scored_glossary.append((score, item))
    scored_glossary.sort(key=lambda x: x[0], reverse=True)

    scored_features: List[tuple[float, Dict[str, str]]] = []
    for feat in APP_FEATURES_MAP:
        score = 0.0
        blob = f"{feat['title']} {feat['when']} {feat['badge']}".lower()
        for tok in tokens:
            if tok in feat["title"].lower():
                score += 3.5
            elif tok in blob:
                score += 1.5
        if score > 0:
            scored_features.append((score, feat))
    scored_features.sort(key=lambda x: x[0], reverse=True)

    return {
        "faqs": [item for _, item in scored_faqs[:max_faqs]],
        "glossary": [item for _, item in scored_glossary[:max_glossary]],
        "features": [feat for _, feat in scored_features[:2]],
    }


def answer_help_question(
    query: str,
    cfg: Optional[Dict[str, Any]] = None,
    base_dir: Optional[Path] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Answer any question about NSE Advisor Pro or stock market basics.

    Uses the Local LLM (when enabled & reachable) grounded in the curated Help knowledge base,
    and falls back cleanly to a deterministic plain-English response when offline.
    """
    q = (query or "").strip()
    if not q:
        return {
            "ok": False,
            "error": "Type a question about the stock market or any feature in NSE Advisor Pro.",
        }

    matches = search_help_knowledge(q, max_faqs=4, max_glossary=3)
    matched_faqs = matches["faqs"]
    matched_glossary = matches["glossary"]
    matched_features = matches["features"]

    # Try Local LLM if enabled & reachable
    llm_cfg = (cfg or {}).get("llm_brain", {}) if isinstance(cfg, dict) else {}
    if use_llm and isinstance(llm_cfg, dict) and bool(llm_cfg.get("enabled", False)):
        try:
            brain = LocalLLMBrain(llm_cfg, base_dir=base_dir)
            probe = brain.probe_connection(timeout=1.5)
            if probe.get("ok"):
                context_payload = {
                    "app_name": "NSE Advisor Pro",
                    "safety_facts": [
                        "Starts in PAPER_ONLY mode with simulated money — zero real orders placed by default.",
                        "SEBI retail algo guardrails: LIMIT orders only, <= 9 orders/second cap, 9:15-9:30 AM IST opening block.",
                        "Secrets & tokens are stored outside the repo in OS-native private storage (0700/0600).",
                        "Educational software only — not a SEBI-registered investment advisor.",
                    ],
                    "matched_faqs": [{"q": f["q"], "a": f["a"]} for f in matched_faqs],
                    "matched_glossary": matched_glossary,
                    "matched_app_pages": [{"title": p["title"], "when": p["when"]} for p in matched_features],
                    "user_question": q,
                }
                raw = brain._chat(
                    [
                        {
                            "role": "system",
                            "content": (
                                "You are a warm, crystal-clear Help & Stock Market 101 tutor inside NSE Advisor Pro (an Indian NSE stock research and paper-trading app). "
                                "Explain concepts in plain English with Indian rupee (₹) examples so a total beginner understands immediately. "
                                "Stay strictly accurate to the provided app facts — never invent app features, never promise returns, and keep answers concise (4-6 sentences or short bullets)."
                            ),
                        },
                        {"role": "user", "content": json.dumps(context_payload, ensure_ascii=False)},
                    ]
                )
                if raw and raw.strip():
                    return {
                        "ok": True,
                        "source": "local_llm",
                        "model": probe.get("active_model", "local-llm"),
                        "answer": raw.strip(),
                        "matched_faqs": [{"id": f["id"], "q": f["q"], "category": f["category"]} for f in matched_faqs[:3]],
                        "matched_glossary": [g["term"] for g in matched_glossary[:3]],
                    }
        except Exception:
            pass

    # Deterministic offline response (always works, instant, zero dependencies)
    parts: List[str] = []
    if matched_faqs:
        top = matched_faqs[0]
        parts.append(f"**{top['q']}**\n\n{top['a']}")
        if len(matched_faqs) > 1:
            parts.append("\n**Related Answers:**")
            for extra in matched_faqs[1:3]:
                parts.append(f"- **{extra['q']}** — {extra['a']}")
    if matched_glossary:
        parts.append("\n**Key Terms Explained:**")
        for g in matched_glossary[:3]:
            parts.append(f"- **{g['term']}:** {g['short']} *Example:* {g['example']}")
    if matched_features and not matched_faqs:
        parts.append("\n**Where to Go in NSE Advisor Pro:**")
        for feat in matched_features:
            parts.append(f"- **{feat['title']}:** {feat['when']}")

    if not parts:
        parts.append(
            "I couldn't find an exact keyword match in the built-in offline guide for that phrasing. "
            "Try searching with simpler keywords (for example: *stop-loss*, *paper trading*, *STCG*, *candlestick*, *Tickertape*, *Telegram*, or *position size*), "
            "or enable your **AI Analyst** (Local AI Server, OpenAI, Claude, Grok, or Gemini) in Settings for open-ended conversational help."
        )

    return {
        "ok": True,
        "source": "built_in_guide",
        "model": "Built-in Help Knowledge Base",
        "answer": "\n".join(parts),
        "matched_faqs": [{"id": f["id"], "q": f["q"], "category": f["category"]} for f in matched_faqs[:3]],
        "matched_glossary": [g["term"] for g in matched_glossary[:3]],
    }


HELP_CSS = """
  /* Interactive Help & Learn Center */
  .help-hero {
    background: linear-gradient(135deg, rgba(16,185,129,.10), rgba(59,130,246,.08));
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 18px 20px;
    margin-bottom: 14px;
  }
  .help-hero h2 { margin: 0 0 6px 0; font-size: 19px; color: var(--text-strong); }
  .help-hero p { margin: 0 0 12px 0; font-size: 13px; color: var(--muted); line-height: 1.5; }
  .help-ask-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .help-ask-row input {
    flex: 1; min-width: 240px; padding: 10px 14px; font-size: 13.5px;
    border-radius: 10px; border: 1px solid var(--border);
    background: var(--card); color: var(--text-strong);
  }
  .help-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
  .help-chip {
    background: var(--card); border: 1px solid var(--border); color: var(--text);
    border-radius: 999px; padding: 5px 11px; font-size: 11.5px; cursor: pointer;
    transition: all .14s ease;
  }
  .help-chip:hover { border-color: var(--blue); color: var(--text-strong); background: var(--surface); }
  .help-ai-box {
    margin-top: 12px; padding: 14px 16px; border-radius: 11px;
    background: var(--card); border: 1px solid var(--border);
    font-size: 13px; line-height: 1.6; display: none;
  }
  .help-ai-box.show { display: block; }
  .help-ai-meta {
    display: flex; justify-content: space-between; align-items: center;
    font-size: 11px; color: var(--muted); margin-bottom: 8px;
    padding-bottom: 6px; border-bottom: 1px solid var(--border);
  }
  .help-checklist { display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 8px; margin-top: 10px; }
  .help-step {
    display: flex; align-items: flex-start; gap: 10px;
    padding: 10px 12px; border-radius: 10px;
    background: var(--card2); border: 1px solid var(--border);
  }
  .help-step.done { opacity: .72; border-color: rgba(16,185,129,.45); }
  .help-step input[type="checkbox"] { margin-top: 3px; width: 16px; height: 16px; accent-color: var(--green); cursor: pointer; }
  .help-step-body { flex: 1; font-size: 12.5px; line-height: 1.45; }
  .help-step-body strong { display: block; color: var(--text-strong); margin-bottom: 2px; }
  .help-prog-bar {
    height: 7px; border-radius: 99px; background: var(--surface);
    overflow: hidden; margin-top: 6px; border: 1px solid var(--border);
  }
  .help-prog-fill { height: 100%; background: var(--green); width: 0%; transition: width .22s ease; }

  .help-primer-tabs { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
  .help-ptab {
    padding: 7px 13px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--card2); color: var(--text); font-size: 12.5px; font-weight: 600;
    cursor: pointer; transition: all .14s ease;
  }
  .help-ptab.active { background: var(--blue); color: #fff; border-color: var(--blue); }
  .help-ppanel { display: none; font-size: 13px; line-height: 1.6; }
  .help-ppanel.active { display: block; }

  .help-anatomy {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; margin: 10px 0;
  }
  .help-anat-box {
    padding: 12px; border-radius: 10px; background: var(--card2); border: 1px solid var(--border);
  }
  .help-anat-box .lbl { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
  .help-anat-box .val { font-size: 17px; font-weight: 700; margin: 4px 0; color: var(--text-strong); }
  .help-anat-box .note { font-size: 11.5px; color: var(--muted); line-height: 1.4; }

  .help-calc-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; margin-bottom: 12px; }
  .help-calc-field label { display: block; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; font-weight: 600; }
  .help-calc-field input {
    width: 100%; padding: 8px 10px; border-radius: 8px;
    border: 1px solid var(--border); background: var(--card2); color: var(--text-strong); font-size: 13px;
  }
  .help-calc-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 10px; }
  .help-calc-kpi {
    padding: 11px 12px; border-radius: 10px; background: var(--card2); border: 1px solid var(--border);
  }
  .help-calc-kpi .k { font-size: 11px; color: var(--muted); }
  .help-calc-kpi .v { font-size: 18px; font-weight: 700; color: var(--text-strong); margin-top: 2px; }
  .help-calc-kpi .s { font-size: 11px; color: var(--muted); margin-top: 2px; }

  .help-feat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 10px; }
  .help-feat-card {
    padding: 13px 14px; border-radius: 11px; background: var(--card2); border: 1px solid var(--border);
    display: flex; flex-direction: column; justify-content: space-between; gap: 10px;
  }
  .help-feat-card p { margin: 6px 0 0 0; font-size: 12.5px; color: var(--muted); line-height: 1.45; }

  .help-cat-pills { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
  .help-cat-pill {
    padding: 5px 11px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--card2); color: var(--text); font-size: 12px; cursor: pointer;
  }
  .help-cat-pill.active { background: var(--green); color: #052e16; border-color: var(--green); font-weight: 700; }

  .help-faq-list { display: flex; flex-direction: column; gap: 8px; }
  details.help-faq {
    border: 1px solid var(--border); border-radius: 10px; background: var(--card2);
    padding: 10px 14px; transition: border-color .15s ease;
  }
  details.help-faq[open] { border-color: var(--blue); background: var(--card); }
  details.help-faq summary {
    cursor: pointer; font-weight: 600; font-size: 13.5px; color: var(--text-strong);
    list-style: none; display: flex; justify-content: space-between; align-items: center; gap: 10px;
  }
  details.help-faq summary::-webkit-details-marker { display: none; }
  details.help-faq summary::after { content: "▸"; color: var(--muted); font-size: 13px; transition: transform .15s ease; }
  details.help-faq[open] summary::after { transform: rotate(90deg); color: var(--blue); }
  .help-faq-ans { margin-top: 9px; padding-top: 8px; border-top: 1px solid var(--border); font-size: 13px; color: var(--text); line-height: 1.6; }

  .help-gloss-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 9px; }
  .help-gloss-card {
    padding: 11px 13px; border-radius: 10px; background: var(--card2); border: 1px solid var(--border);
  }
  .help-gloss-card .t { font-weight: 700; font-size: 13px; color: var(--text-strong); }
  .help-gloss-card .d { font-size: 12.5px; color: var(--text); margin-top: 4px; line-height: 1.45; }
  .help-gloss-card .e { font-size: 11.5px; color: var(--muted); margin-top: 5px; line-height: 1.4; }

  .help-mistakes-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  .help-mistakes-table th, .help-mistakes-table td {
    padding: 9px 10px; text-align: left; border-bottom: 1px solid var(--border); vertical-align: top;
  }
  .help-mistakes-table th { color: var(--muted); font-size: 11.5px; text-transform: uppercase; letter-spacing: .03em; }
"""


def _build_help_tab_html() -> str:
    cat_buttons = "\n".join(
        f'<button class="help-cat-pill{" active" if c["id"] == "all" else ""}" data-cat="{c["id"]}" onclick="filterHelpFaqCat(\'{c["id"]}\', this)">{c["label"]}</button>'
        for c in FAQ_CATEGORIES
    )
    feature_cards = "\n".join(
        f"""<div class="help-feat-card" data-help-search="{(f['title'] + ' ' + f['when'] + ' ' + f['badge']).lower()}">
          <div>
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
              <strong style="font-size:13.5px;color:var(--text-strong)">{f['icon']} {f['title']}</strong>
              <span class="nav-cat-badge {f['badge_cls']}">{f['badge']}</span>
            </div>
            <p>{f['when']}</p>
          </div>
          <div><button class="btn ghost sm" onclick="{f['action_js']}">{f['action_label']}</button></div>
        </div>"""
        for f in APP_FEATURES_MAP
    )

    return f"""
  <section id="tab-help" class="tab">
    <div class="help-hero">
      <h2>❓ Help &amp; Learn Center — Stock Market 101 &amp; App Guide</h2>
      <p>Brand new to the stock market, or looking for how a specific feature works? Search below, ask the Help Assistant in plain English, or walk through the beginner guide at your own pace. Everything starts in <strong>PAPER_ONLY</strong> mode — zero real money is ever at risk.</p>
      <div class="help-ask-row">
        <input id="helpSearchInput" type="text" placeholder="Ask anything or filter FAQs &amp; Glossary... e.g. 'What is a stop-loss?', 'STCG tax', 'Tickertape', 'position size'" oninput="filterHelpContent()" onkeydown="if(event.key==='Enter') askHelpAssistant()" />
        <button class="btn green" id="helpAskBtn" onclick="askHelpAssistant()">🤖 Ask Help Assistant</button>
        <button class="btn ghost sm" onclick="clearHelpSearch()">✕ Clear</button>
      </div>
      <div class="help-chips">
        <button class="help-chip" onclick="quickAskHelp('What is a stock and how do people make money?')">What is a stock?</button>
        <button class="help-chip" onclick="quickAskHelp('What is the difference between trading and investing?')">Trading vs Investing</button>
        <button class="help-chip" onclick="quickAskHelp('Will this app ever spend my real money?')">Is my real money safe?</button>
        <button class="help-chip" onclick="quickAskHelp('What are Stop-Loss, Target, and R:R Ratio?')">Stop-Loss &amp; R:R Ratio</button>
        <button class="help-chip" onclick="quickAskHelp('How do Indian stock market taxes STCG and LTCG work?')">Indian Taxes (STCG/LTCG)</button>
        <button class="help-chip" onclick="quickAskHelp('Why is 9:15 to 9:30 AM blocked on NSE?')">Why 9:15–9:30 AM blocked?</button>
        <button class="help-chip" onclick="quickAskHelp('How do I set up Telegram alerts or Local AI?')">Setup Telegram / Local AI</button>
      </div>
      <div class="help-ai-box" id="helpAiBox">
        <div class="help-ai-meta">
          <span id="helpAiSource">Built-in Help Assistant</span>
          <button class="btn ghost sm" style="padding:2px 8px" onclick="document.getElementById('helpAiBox').classList.remove('show')">Hide</button>
        </div>
        <div id="helpAiAnswer"></div>
      </div>
    </div>

    <!-- 1. First 5 Minutes Guided Checklist -->
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
        <div>
          <h3 style="margin:0">🚀 Your First 5 Minutes (Interactive Starter Checklist)</h3>
          <div class="sub">Check off each step as you explore — your progress is saved locally in your browser.</div>
        </div>
        <div style="display:flex;align-items:center;gap:10px">
          <span class="pill" id="helpCheckCount">0 / 6 completed</span>
          <button class="btn ghost sm" onclick="resetHelpChecklist()">↺ Reset</button>
        </div>
      </div>
      <div class="help-prog-bar"><div class="help-prog-fill" id="helpProgFill"></div></div>
      <div class="help-checklist" id="helpChecklist">
        <div class="help-step" data-step="s1">
          <input type="checkbox" onchange="toggleHelpStep('s1', this.checked)" />
          <div class="help-step-body">
            <strong>1. Confirm Safe Paper Mode</strong>
            Verify the top badge shows <code>PAPER_ONLY</code> (virtual money) and review your virtual capital.
            <div style="margin-top:6px"><button class="btn ghost sm" onclick="openSubView('settings','st-broker')">Open Mode &amp; Capital →</button></div>
          </div>
        </div>
        <div class="help-step" data-step="s2">
          <input type="checkbox" onchange="toggleHelpStep('s2', this.checked)" />
          <div class="help-step-body">
            <strong>2. Inspect Your First Stock Chart</strong>
            Open a well-known company (like RELIANCE or TCS), hover over candlesticks, and read the verdict.
            <div style="margin-top:6px"><button class="btn ghost sm" onclick="jumpToDeepDive('RELIANCE')">Explore RELIANCE →</button></div>
          </div>
        </div>
        <div class="help-step" data-step="s3">
          <input type="checkbox" onchange="toggleHelpStep('s3', this.checked)" />
          <div class="help-step-body">
            <strong>3. Practice Safe Position Sizing</strong>
            Use the calculator below to see how risking 1% per trade automatically chooses your safe share count.
            <div style="margin-top:6px"><button class="btn ghost sm" onclick="document.getElementById('helpCalcCard').scrollIntoView({{behavior:'smooth'}})">Jump to Calculator ↓</button></div>
          </div>
        </div>
        <div class="help-step" data-step="s4">
          <input type="checkbox" onchange="toggleHelpStep('s4', this.checked)" />
          <div class="help-step-body">
            <strong>4. Scan for Ideas (Swing or Long-Term)</strong>
            Browse rule-filtered setups with built-in Stop-Loss &amp; Target levels, or explore Long-Term Compounders.
            <div style="margin-top:6px"><button class="btn ghost sm" onclick="openSubView('scanner','opportunities')">Open Scanner →</button></div>
          </div>
        </div>
        <div class="help-step" data-step="s5">
          <input type="checkbox" onchange="toggleHelpStep('s5', this.checked)" />
          <div class="help-step-body">
            <strong>5. X-Ray Your Existing Portfolio (Optional)</strong>
            Connect Tickertape or upload a broker CSV to check concentration risk and STCG vs LTCG taxes.
            <div style="margin-top:6px"><button class="btn ghost sm" onclick="openTab('portfolio')">Open Portfolio X-Ray →</button></div>
          </div>
        </div>
        <div class="help-step" data-step="s6">
          <input type="checkbox" onchange="toggleHelpStep('s6', this.checked)" />
          <div class="help-step-body">
            <strong>6. Run a Deep Research Playbook</strong>
            Stress-test your portfolio against macro shocks or analyze a stock's moat like an institutional analyst.
            <div style="margin-top:6px"><button class="btn ghost sm" onclick="openTab('playbooks')">Open Playbooks →</button></div>
          </div>
        </div>
      </div>
    </div>

    <!-- 2. Stock Market 101 Plain-English Primer -->
    <div class="card">
      <h3 style="margin:0 0 4px 0">🎓 Stock Market 101 — Zero-Jargon Beginner Guide</h3>
      <div class="sub" style="margin-bottom:12px">Never bought a share before? Read these 4 short tabs in order — no finance degree required.</div>
      <div class="help-primer-tabs">
        <button class="help-ptab active" onclick="openHelpPrimer('p-what', this)">🏛️ 1. What Is the Stock Market?</button>
        <button class="help-ptab" onclick="openHelpPrimer('p-vs', this)">⚖️ 2. Trading vs. Investing</button>
        <button class="help-ptab" onclick="openHelpPrimer('p-anatomy', this)">🎯 3. Anatomy of a Safe Trade</button>
        <button class="help-ptab" onclick="openHelpPrimer('p-india', this)">🇮🇳 4. Indian Market Rules &amp; Taxes</button>
      </div>

      <div id="p-what" class="help-ppanel active">
        <p><strong>Think of a company like a giant pizza cut into millions of slices.</strong> Each slice is a <strong>share (stock)</strong>. When you buy 10 shares of TCS or HDFC Bank on the <strong>NSE (National Stock Exchange of India)</strong>, you legally own a tiny piece of that real business.</p>
        <ul style="margin:8px 0;padding-left:20px;line-height:1.65">
          <li><strong>How you make money:</strong> (1) <em>Capital appreciation</em> — the company grows its profits, more people want to own it, and the share price rises above what you paid; (2) <em>Dividends</em> — profitable companies periodically send cash directly to shareholders' bank accounts.</li>
          <li><strong>How you lose money:</strong> If the company's earnings shrink, a scandal hits, or the economy slows down, the share price can fall below what you paid. You only lock in a profit or loss when you sell — unless a company goes bankrupt.</li>
          <li><strong>What is Nifty 50?</strong> A single scoreboard tracking 50 of India's biggest companies together. If you don't want to pick individual stocks, buying a Nifty 50 index ETF (like <code>NIFTYBEES</code>) owns all 50 in one click.</li>
          <li><strong>Why prices move every second:</strong> Buyers post the highest price they're willing to pay (<em>Bid</em>) and sellers post the lowest price they'll accept (<em>Ask</em>). Every time they agree, a trade prints on the chart.</li>
        </ul>
      </div>

      <div id="p-vs" class="help-ppanel">
        <p>Many beginners lose money because they mix up <strong>Trading</strong> and <strong>Investing</strong> — buying a stock as a "quick trade", watching it drop, and suddenly calling it a "long-term investment". Pick your lane before clicking Buy:</p>
        <div style="overflow-x:auto">
          <table class="help-mistakes-table">
            <thead>
              <tr><th>Dimension</th><th>🌱 Long-Term Investing</th><th>⚡ Active Trading (Swing / Intraday)</th></tr>
            </thead>
            <tbody>
              <tr><td><strong>Goal</strong></td><td>Build wealth slowly by owning great businesses for years</td><td>Capture shorter-term price swings over hours to weeks</td></tr>
              <tr><td><strong>Time Horizon</strong></td><td>1 to 10+ years</td><td>Same day (Intraday) or 2 days – 6 weeks (Swing)</td></tr>
              <tr><td><strong>Order Type</strong></td><td><code>CNC</code> (Delivery — shares sit in your Demat)</td><td><code>CNC</code> for swing; <code>MIS</code> for intraday (auto-closes at ~3:20 PM)</td></tr>
              <tr><td><strong>What Matters Most</strong></td><td>Business quality, earnings growth, ROCE, Moat, fair valuation</td><td>Price trend, volume, strict Stop-Loss, Position Sizing, discipline</td></tr>
              <tr><td><strong>Indian Taxes</strong></td><td><strong>LTCG: 12.5%</strong> above ₹1.25L/yr profit (&gt;12 months)</td><td><strong>STCG: 20%</strong> (swing ≤12m) or Income Slab Rate (intraday)</td></tr>
              <tr><td><strong>Best Tabs Here</strong></td><td>Long-Term Compounders, Portfolio X-Ray, Compare, Playbooks</td><td>Trading Desk, Chart &amp; Ticker Dive, Opportunities, Backtest</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div id="p-anatomy" class="help-ppanel">
        <p>Professionals never ask <em>"How much can I make?"</em> first — they ask <em>"How much can I lose if I'm wrong?"</em> Here is a textbook ₹1,00,000 paper-account swing trade:</p>
        <div class="help-anatomy">
          <div class="help-anat-box">
            <div class="lbl">1. LIMIT Entry</div>
            <div class="val" style="color:var(--blue)">₹1,000</div>
            <div class="note">You set a LIMIT price so you never overpay on a sudden spike.</div>
          </div>
          <div class="help-anat-box">
            <div class="lbl">2. Stop-Loss (Safety Net)</div>
            <div class="val" style="color:var(--red)">₹960 (-₹40)</div>
            <div class="note">Pre-planned exit if the thesis breaks. Max risk = ₹40 per share.</div>
          </div>
          <div class="help-anat-box">
            <div class="lbl">3. Profit Target</div>
            <div class="val" style="color:var(--green)">₹1,100 (+₹100)</div>
            <div class="note">Reward is ₹100 vs ₹40 risk → healthy <strong>2.5 : 1 R:R</strong>.</div>
          </div>
          <div class="help-anat-box">
            <div class="lbl">4. Safe Position Size</div>
            <div class="val">25 Shares</div>
            <div class="note">1% of ₹1,00,000 = ₹1,000 max loss → ₹1,000 ÷ ₹40 = <strong>25 shares</strong> (₹25,000 deployed).</div>
          </div>
        </div>
        <p class="sub">Notice why this works: even if you are wrong 5 times in a row, you only lose ~5% of your account — you live to fight another day. Try your own numbers in the live calculator right below!</p>
      </div>

      <div id="p-india" class="help-ppanel">
        <ul style="margin:4px 0;padding-left:20px;line-height:1.7">
          <li><strong>NSE Market Hours:</strong> Monday–Friday, <strong>9:15 AM – 3:30 PM IST</strong> (excluding NSE exchange holidays). Pre-open runs 9:00–9:08 AM. This app blocks new trade entries from <strong>9:15–9:30 AM</strong> because opening volatility traps beginners with wide spreads.</li>
          <li><strong>Settlement (T+1):</strong> When you buy delivery (<code>CNC</code>) shares, they arrive in your Demat account the next business day (T+1).</li>
          <li><strong>Capital Gains Taxes:</strong> Equity held &gt; 12 months qualifies for <strong>LTCG (12.5%</strong> on annual gains above ₹1.25 lakh). Equity sold within 12 months pays <strong>STCG (20%)</strong>. Intraday gains are taxed at your income-tax slab rate.</li>
          <li><strong>Hidden Transaction Costs:</strong> Every buy/sell incurs STT (Securities Transaction Tax), exchange fee, SEBI turnover fee, stamp duty, and 18% GST on brokerage. Over-trading tiny 0.3% moves lets fees silently eat your profits.</li>
          <li><strong>SEBI Retail Algo Guardrails:</strong> This app enforces <strong>LIMIT orders only</strong> (never blind MARKET orders) and a hard <strong>≤ 9 orders/second</strong> cap.</li>
        </ul>
      </div>
    </div>

    <!-- 3. Interactive Risk & Position-Size Calculator -->
    <div class="card" id="helpCalcCard">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <div>
          <h3 style="margin:0">🧮 Interactive Risk &amp; Position-Size Calculator</h3>
          <div class="sub">Learn how professionals size trades. Change any number below to see safe share quantity, max loss, and R:R ratio live.</div>
        </div>
        <div class="row" style="gap:6px">
          <button class="btn ghost sm" onclick="applyHelpCalcPreset(50000, 0.5, 500, 480, 550)">Beginner (₹50k · 0.5%)</button>
          <button class="btn ghost sm" onclick="applyHelpCalcPreset(100000, 1.0, 1000, 960, 1100)">Standard Swing (₹1L · 1%)</button>
          <button class="btn ghost sm" onclick="applyHelpCalcPreset(500000, 1.0, 2400, 2310, 2625)">Large Cap (₹5L · 1%)</button>
        </div>
      </div>
      <div class="help-calc-grid">
        <div class="help-calc-field"><label>Account Capital (₹)</label><input id="hcCap" type="number" value="100000" min="1000" step="5000" oninput="updateHelpCalc()" /></div>
        <div class="help-calc-field"><label>Max Risk per Trade (%)</label><input id="hcRisk" type="number" value="1.0" min="0.1" max="10" step="0.1" oninput="updateHelpCalc()" /></div>
        <div class="help-calc-field"><label>Entry Price (₹)</label><input id="hcEntry" type="number" value="1000" min="1" step="5" oninput="updateHelpCalc()" /></div>
        <div class="help-calc-field"><label>Stop-Loss Price (₹)</label><input id="hcStop" type="number" value="960" min="1" step="5" oninput="updateHelpCalc()" /></div>
        <div class="help-calc-field"><label>Target Price (₹)</label><input id="hcTarget" type="number" value="1100" min="1" step="5" oninput="updateHelpCalc()" /></div>
      </div>
      <div class="help-calc-kpis" id="hcOutput"></div>
      <div id="hcVerdict" style="margin-top:10px;font-size:12.5px;color:var(--muted);line-height:1.5"></div>
    </div>

    <!-- 4. Feature Map -->
    <div class="card">
      <h3 style="margin:0 0 4px 0">🗺️ What Every Page in NSE Advisor Pro Does</h3>
      <div class="sub" style="margin-bottom:12px">Click any card to jump directly into that tool.</div>
      <div class="help-feat-grid" id="helpFeatGrid">
        {feature_cards}
      </div>
    </div>

    <!-- 5. Common Beginner Mistakes & App Protections -->
    <div class="card">
      <h3 style="margin:0 0 4px 0">🛡️ 7 Common Beginner Mistakes &amp; How This App Protects You</h3>
      <div class="sub" style="margin-bottom:10px">Most early losses come from avoidable habits — here is how NSE Advisor Pro guards against each one.</div>
      <div style="overflow-x:auto">
        <table class="help-mistakes-table">
          <thead>
            <tr><th>Common Beginner Mistake</th><th>Why It Hurts</th><th>Built-In Protection in NSE Advisor Pro</th></tr>
          </thead>
          <tbody>
            <tr><td><strong>1. Putting all money in 1 stock</strong></td><td>One bad earnings report can wipe 20–30% of your savings.</td><td>Automatic <strong>Position Sizing</strong>, max open positions cap, and <strong>Portfolio Concentration X-Ray</strong>.</td></tr>
            <tr><td><strong>2. Trading without a Stop-Loss</strong></td><td>Small 4% dips quietly turn into 40% "bag-holding" traps.</td><td>Every generated setup includes a mathematically sized <strong>ATR Stop-Loss</strong> and trailing exit rules.</td></tr>
            <tr><td><strong>3. Using MARKET orders at 9:15 AM</strong></td><td>Opening spreads and wild wicks fill you at terrible prices.</td><td>Hard-coded <strong>LIMIT-only orders</strong> and automatic <strong>9:15–9:30 AM IST</strong> entry blackout.</td></tr>
            <tr><td><strong>4. Buying blindly before earnings</strong></td><td>Quarterly results can gap a stock ±12% overnight past stops.</td><td><strong>Earnings Calendar</strong> &amp; AI pre-trade veto flag imminent results blackouts.</td></tr>
            <tr><td><strong>5. Revenge-trading on red days</strong></td><td>Trying to win losses back fast compounds mistakes.</td><td><strong>Daily Loss Limit</strong> &amp; <strong>India VIX ≥ 26 halt</strong> freeze new risk automatically.</td></tr>
            <tr><td><strong>6. Ignoring taxes &amp; charges</strong></td><td>Short-term churn triggers 20% STCG + STT/brokerage drag.</td><td><strong>Backtest</strong> models Indian fees/slippage; <strong>Portfolio Advisory</strong> tracks STCG vs LTCG.</td></tr>
            <tr><td><strong>7. Blindly trusting AI hype</strong></td><td>An LLM can sound confident while misjudging risk.</td><td><strong>Asymmetric AI Safety:</strong> Local LLM can only APPROVE, REDUCE 50%, or VETO — never increase risk.</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 6. Searchable & Categorized FAQs -->
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <div>
          <h3 style="margin:0">💬 Frequently Asked Questions (<span id="helpFaqCount">{len(FAQ_ITEMS)}</span>)</h3>
          <div class="sub">Filter by topic or type in the search bar at the top of the page.</div>
        </div>
        <div class="row" style="gap:6px">
          <button class="btn ghost sm" onclick="toggleAllHelpFaqs(true)">Expand All</button>
          <button class="btn ghost sm" onclick="toggleAllHelpFaqs(false)">Collapse All</button>
        </div>
      </div>
      <div class="help-cat-pills" id="helpCatPills">
        {cat_buttons}
      </div>
      <div class="help-faq-list" id="helpFaqList"></div>
    </div>

    <!-- 7. Plain-English Glossary -->
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <div>
          <h3 style="margin:0">📖 Plain-English Stock Market Glossary (<span id="helpGlossCount">{len(GLOSSARY_ITEMS)}</span> terms)</h3>
          <div class="sub">Every finance acronym you'll see in this app, translated into plain English with Indian rupee examples.</div>
        </div>
        <input id="helpGlossFilter" type="text" placeholder="Filter glossary (e.g. RSI, LTCG, ATR)..." style="max-width:260px;padding:7px 11px;border-radius:8px;border:1px solid var(--border);background:var(--card2);color:var(--text-strong);font-size:12.5px" oninput="renderHelpGlossary()" />
      </div>
      <div class="help-gloss-grid" id="helpGlossGrid"></div>
    </div>

    <!-- 8. Quick Tips & Educational Disclaimer -->
    <div class="card" style="border-left:3px solid var(--amber)">
      <h3 style="margin:0 0 6px 0">⚠️ Important Educational Disclaimer &amp; Quick Tips</h3>
      <p style="font-size:12.5px;color:var(--muted);line-height:1.6;margin:0 0 8px 0">
        <strong>Not Investment Advice:</strong> NSE Advisor Pro is an open-source educational, research, and paper-trading tool. It is <strong>not</strong> a SEBI-registered Investment Adviser (RIA) or Research Analyst. Stock market investments are subject to market risks, including potential loss of principal. Always verify data independently and consider consulting a qualified SEBI-registered advisor before investing real money.
      </p>
      <div style="font-size:12px;color:var(--muted);display:flex;flex-wrap:wrap;gap:14px">
        <span>💡 <strong>Chart Tip:</strong> Hover over any candlestick plot area for exact OHLCV &amp; EMA tooltips.</span>
        <span>🌗 <strong>Theme Tip:</strong> Click Auto/Light/Dark in the top-right bar anytime.</span>
        <span>🔒 <strong>Privacy Tip:</strong> Your API tokens &amp; portfolio snapshots stay outside the repo in private OS storage.</span>
      </div>
    </div>
  </section>
"""


HELP_TAB_HTML = _build_help_tab_html()


def _build_help_js() -> str:
    faqs_json = json.dumps(FAQ_ITEMS, ensure_ascii=False)
    gloss_json = json.dumps(GLOSSARY_ITEMS, ensure_ascii=False)
    return f"""
/* ===== Interactive Help & Learn Center ===== */
const HELP_FAQS = {faqs_json};
const HELP_GLOSSARY = {gloss_json};
let HELP_ACTIVE_CAT = 'all';
let HELP_INIT_DONE = false;
const HELP_CHECK_KEY = 'nse_advisor_help_checklist_v1';

function initHelpCenterUI(){{
  if(!HELP_INIT_DONE){{
    HELP_INIT_DONE = true;
    loadHelpChecklist();
    updateHelpCalc();
  }}
  renderHelpFaqs();
  renderHelpGlossary();
}}

function openHelpPrimer(panelId, btn){{
  document.querySelectorAll('#tab-help .help-ptab').forEach(b=>b.classList.remove('active'));
  document.querySelectorAll('#tab-help .help-ppanel').forEach(p=>p.classList.remove('active'));
  if(btn) btn.classList.add('active');
  const el = document.getElementById(panelId);
  if(el) el.classList.add('active');
}}

function loadHelpChecklist(){{
  let saved = {{}};
  try {{ saved = JSON.parse(localStorage.getItem(HELP_CHECK_KEY) || '{{}}') || {{}}; }} catch(e){{ saved = {{}}; }}
  const steps = document.querySelectorAll('#helpChecklist .help-step');
  let done = 0;
  steps.forEach(st=>{{
    const id = st.dataset.step;
    const cb = st.querySelector('input[type="checkbox"]');
    const isDone = !!saved[id];
    if(cb) cb.checked = isDone;
    st.classList.toggle('done', isDone);
    if(isDone) done++;
  }});
  const total = steps.length || 6;
  const cnt = document.getElementById('helpCheckCount');
  const fill = document.getElementById('helpProgFill');
  if(cnt) cnt.textContent = done + ' / ' + total + ' completed';
  if(fill) fill.style.width = Math.round((done / total) * 100) + '%';
}}

function toggleHelpStep(stepId, checked){{
  let saved = {{}};
  try {{ saved = JSON.parse(localStorage.getItem(HELP_CHECK_KEY) || '{{}}') || {{}}; }} catch(e){{ saved = {{}}; }}
  saved[stepId] = !!checked;
  try {{ localStorage.setItem(HELP_CHECK_KEY, JSON.stringify(saved)); }} catch(e){{}}
  loadHelpChecklist();
}}

function resetHelpChecklist(){{
  try {{ localStorage.removeItem(HELP_CHECK_KEY); }} catch(e){{}}
  loadHelpChecklist();
}}

function applyHelpCalcPreset(cap, risk, entry, stop, target){{
  document.getElementById('hcCap').value = cap;
  document.getElementById('hcRisk').value = risk;
  document.getElementById('hcEntry').value = entry;
  document.getElementById('hcStop').value = stop;
  document.getElementById('hcTarget').value = target;
  updateHelpCalc();
}}

function updateHelpCalc(){{
  const cap = Math.max(0, Number(document.getElementById('hcCap')?.value || 0));
  const riskPct = Math.max(0, Number(document.getElementById('hcRisk')?.value || 0));
  const entry = Math.max(0, Number(document.getElementById('hcEntry')?.value || 0));
  const stop = Math.max(0, Number(document.getElementById('hcStop')?.value || 0));
  const target = Math.max(0, Number(document.getElementById('hcTarget')?.value || 0));
  const out = document.getElementById('hcOutput');
  const verd = document.getElementById('hcVerdict');
  if(!out || !verd) return;

  if(entry <= 0 || stop <= 0 || stop >= entry){{
    out.innerHTML = '<div class="help-calc-kpi" style="grid-column:1/-1"><div class="k">Check Inputs</div><div class="v" style="color:var(--red);font-size:14px">Stop-Loss must be lower than Entry Price for a long (buy) trade.</div></div>';
    verd.textContent = '';
    return;
  }}

  const riskPerShare = entry - stop;
  const maxRiskBudget = cap * (riskPct / 100);
  const rawQty = Math.floor(maxRiskBudget / riskPerShare);
  const maxAffordable = Math.floor(cap / entry);
  const qty = Math.max(0, Math.min(rawQty, maxAffordable));
  const deployed = qty * entry;
  const deployPct = cap > 0 ? (deployed / cap) * 100 : 0;
  const actualLoss = qty * riskPerShare;
  const rewardPerShare = Math.max(0, target - entry);
  const potentialProfit = qty * rewardPerShare;
  const rr = riskPerShare > 0 ? (rewardPerShare / riskPerShare) : 0;

  const fmtInr = (n) => '₹' + Math.round(n).toLocaleString('en-IN');
  const rrColor = rr >= 2.0 ? 'var(--green)' : (rr >= 1.5 ? 'var(--amber)' : 'var(--red)');

  out.innerHTML = `
    <div class="help-calc-kpi">
      <div class="k">Safe Share Quantity</div>
      <div class="v" style="color:var(--blue)">${{qty}} shares</div>
      <div class="s">Risk/share: ₹${{riskPerShare.toFixed(1)}} (${{((riskPerShare/entry)*100).toFixed(1)}}%)</div>
    </div>
    <div class="help-calc-kpi">
      <div class="k">Capital Deployed</div>
      <div class="v">${{fmtInr(deployed)}}</div>
      <div class="s">${{deployPct.toFixed(1)}}% of ${{fmtInr(cap)}}</div>
    </div>
    <div class="help-calc-kpi">
      <div class="k">Max Loss (if Stop hits)</div>
      <div class="v" style="color:var(--red)">-${{fmtInr(actualLoss)}}</div>
      <div class="s">${{cap > 0 ? ((actualLoss/cap)*100).toFixed(2) : '0.00'}}% of account</div>
    </div>
    <div class="help-calc-kpi">
      <div class="k">Potential Profit (Target)</div>
      <div class="v" style="color:var(--green)">+${{fmtInr(potentialProfit)}}</div>
      <div class="s">${{target > entry ? ('+' + (((target-entry)/entry)*100).toFixed(1) + '% move') : 'Set Target > Entry'}}</div>
    </div>
    <div class="help-calc-kpi">
      <div class="k">Reward : Risk Ratio</div>
      <div class="v" style="color:${{rrColor}}">${{rr.toFixed(2)}} : 1</div>
      <div class="s">${{rr >= 2 ? 'Healthy asymmetry' : (rr >= 1.5 ? 'Acceptable' : 'Weak R:R (<1.5)')}}</div>
    </div>
  `;

  let msg = '';
  if(qty === 0){{
    msg = '⚠️ Your risk budget (' + fmtInr(maxRiskBudget) + ') is smaller than 1 share risk (₹' + riskPerShare.toFixed(1) + ') or 1 share costs more than your capital. Pick a lower-priced stock or increase capital.';
  }} else if(rawQty > maxAffordable){{
    msg = 'ℹ️ Position capped at ' + qty + ' shares to fit 100% of your cash capital without leverage (no margin debt).';
  }} else if(riskPct > 2.0){{
    msg = '⚠️ Risking ' + riskPct + '% per trade is aggressive for beginners. Most disciplined traders stay at 0.5%–1.0% so a losing streak never hurts badly.';
  }} else if(rr < 1.5){{
    msg = '⚠️ Target is close relative to your stop-loss (R:R ' + rr.toFixed(2) + ':1). Aim for setups offering at least 2:1 reward-to-risk.';
  }} else {{
    msg = '✅ Well-sized setup: buying ' + qty + ' shares caps your worst-case loss at ' + fmtInr(actualLoss) + ' while aiming for +' + fmtInr(potentialProfit) + ' (' + rr.toFixed(2) + ':1 R:R).';
  }}
  verd.textContent = msg;
}}

function filterHelpFaqCat(cat, btn){{
  HELP_ACTIVE_CAT = cat;
  document.querySelectorAll('#helpCatPills .help-cat-pill').forEach(b=>b.classList.remove('active'));
  if(btn) btn.classList.add('active');
  renderHelpFaqs();
}}

function renderHelpFaqs(){{
  const list = document.getElementById('helpFaqList');
  const cnt = document.getElementById('helpFaqCount');
  if(!list) return;
  const q = (document.getElementById('helpSearchInput')?.value || '').trim().toLowerCase();
  const matched = HELP_FAQS.filter(item=>{{
    if(HELP_ACTIVE_CAT !== 'all' && item.category !== HELP_ACTIVE_CAT) return false;
    if(!q) return true;
    const hay = (item.q + ' ' + item.a + ' ' + (item.tags || []).join(' ')).toLowerCase();
    return q.split(/\\s+/).every(tok => !tok || hay.includes(tok));
  }});
  if(cnt) cnt.textContent = matched.length;
  if(!matched.length){{
    list.innerHTML = '<div class="sub" style="padding:10px">No FAQs matched that filter. Click <strong>🤖 Ask Help Assistant</strong> above for a tailored answer!</div>';
    return;
  }}
  list.innerHTML = matched.map(item=>`
    <details class="help-faq" id="${{escHtml(item.id)}}">
      <summary>${{escHtml(item.q)}}</summary>
      <div class="help-faq-ans">${{escHtml(item.a).replace(/\\n/g,'<br>')}}</div>
    </details>
  `).join('');
}}

function toggleAllHelpFaqs(open){{
  document.querySelectorAll('#helpFaqList details.help-faq').forEach(d=>{{ d.open = !!open; }});
}}

function renderHelpGlossary(){{
  const grid = document.getElementById('helpGlossGrid');
  const cnt = document.getElementById('helpGlossCount');
  if(!grid) return;
  const q1 = (document.getElementById('helpGlossFilter')?.value || '').trim().toLowerCase();
  const q2 = (document.getElementById('helpSearchInput')?.value || '').trim().toLowerCase();
  const q = q1 || q2;
  const matched = HELP_GLOSSARY.filter(g=>{{
    if(!q) return true;
    const hay = (g.term + ' ' + g.short + ' ' + g.example).toLowerCase();
    return q.split(/\\s+/).every(tok => !tok || hay.includes(tok));
  }});
  if(cnt) cnt.textContent = matched.length;
  if(!matched.length){{
    grid.innerHTML = '<div class="sub" style="padding:8px">No glossary terms matched.</div>';
    return;
  }}
  grid.innerHTML = matched.map(g=>`
    <div class="help-gloss-card">
      <div class="t">${{escHtml(g.term)}}</div>
      <div class="d">${{escHtml(g.short)}}</div>
      <div class="e"><em>Example:</em> ${{escHtml(g.example)}}</div>
    </div>
  `).join('');
}}

function filterHelpContent(){{
  renderHelpFaqs();
  renderHelpGlossary();
  const q = (document.getElementById('helpSearchInput')?.value || '').trim().toLowerCase();
  document.querySelectorAll('#helpFeatGrid .help-feat-card').forEach(card=>{{
    if(!q){{ card.style.display = ''; return; }}
    const hay = card.dataset.helpSearch || '';
    const ok = q.split(/\\s+/).every(tok => !tok || hay.includes(tok));
    card.style.display = ok ? '' : 'none';
  }});
}}

function clearHelpSearch(){{
  const inp = document.getElementById('helpSearchInput');
  const gf = document.getElementById('helpGlossFilter');
  if(inp) inp.value = '';
  if(gf) gf.value = '';
  const box = document.getElementById('helpAiBox');
  if(box) box.classList.remove('show');
  filterHelpContent();
}}

function quickAskHelp(question){{
  const inp = document.getElementById('helpSearchInput');
  if(inp) inp.value = question;
  filterHelpContent();
  askHelpAssistant();
}}

async function askHelpAssistant(){{
  const inp = document.getElementById('helpSearchInput');
  const q = (inp?.value || '').trim();
  if(!q){{ showToast('Type a question first (e.g. "What is a stop-loss?")', 'err'); return; }}
  const box = document.getElementById('helpAiBox');
  const ansEl = document.getElementById('helpAiAnswer');
  const srcEl = document.getElementById('helpAiSource');
  const btn = document.getElementById('helpAskBtn');
  await withBusy(btn, 'Thinking...', async ()=>{{
    const res = await apiFetch('/api/help/ask', {{
      method: 'POST',
      headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{query: q}})
    }});
    if(!res || !res.ok){{
      showToast((res && res.error) || 'Could not answer right now.', 'err');
      return;
    }}
    if(srcEl){{
      srcEl.textContent = res.source === 'local_llm'
        ? ('🤖 Local AI Help (' + (res.model || 'LLM') + ') · Grounded in NSE Advisor Pro Guide')
        : '📚 Instant Built-in Help Guide (Works 100% Offline)';
    }}
    if(ansEl) ansEl.innerHTML = renderMarkdown(res.answer || '');
    if(box) box.classList.add('show');
  }});
}}
"""


HELP_JS = _build_help_js()
