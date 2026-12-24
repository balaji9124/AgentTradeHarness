"""Institutional Research Playbooks (01-09) grounded in live NSE data, Screener.in financials & Local Bionic LLM.

Implements all 9 institutional frameworks adapted cleanly for Indian NSE equities & portfolios:
  01. Institutional Equity-level Stock Screener
  02. DCF Valuation-style DCF Valuation
  03. Macro Stress-inspired Portfolio Risk Analysis
  04. Earnings Event-level Earnings Breakdown
  05. Strategic Allocation-style Multi-Asset Portfolio Build (IPS)
  06. Systematic Quant-grade Quantitative Technical Analysis
  07. Endowment Income-style Dividend Income Plan
  08. Competitive Moat-style Sector Competitive Analysis
  09. Statistical Quant-style Statistical Pattern Finder
"""

from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.earnings_calendar import EarningsCalendar
from src.llm_brain import LocalLLMBrain, fetch_yahoo_news_headlines
from src.market_mechanics import compute_ticker_mechanics
from src.ticker_research import (
    NSE_TICKER_DIRECTORY,
    fetch_fundamentals,
    fetch_screener_fundamentals,
    normalize_nse_symbol,
)

IST = timezone(timedelta(hours=5, minutes=30))

# High-dividend NSE universe for Playbook 07 (Endowment Income Dividend Plan)
NSE_DIVIDEND_UNIVERSE: List[Tuple[str, str, int, float]] = [
    ("COALINDIA", "Energy", 10, 6.2),
    ("ITC", "FMCG", 15, 3.3),
    ("POWERGRID", "Energy", 12, 3.8),
    ("NTPC", "Energy", 15, 2.5),
    ("ONGC", "Energy", 12, 4.8),
    ("HCLTECH", "IT", 14, 3.4),
    ("INFY", "IT", 15, 2.6),
    ("TCS", "IT", 15, 1.9),
    ("TECHM", "IT", 10, 2.7),
    ("HINDUNILVR", "FMCG", 15, 1.8),
    ("BPCL", "Energy", 8, 5.1),
    ("IOC", "Energy", 8, 5.4),
    ("GAIL", "Energy", 10, 3.1),
    ("PFC", "Finance", 10, 3.2),
    ("RECLTD", "Finance", 10, 3.5),
    ("BRITANNIA", "FMCG", 12, 1.5),
    ("SBIN", "Banking", 7, 1.7),
    ("HDFCBANK", "Banking", 15, 1.2),
    ("VEDL", "Metals", 6, 7.2),
    ("NMDC", "Metals", 9, 3.6),
]

PLAYBOOK_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "goldman_screener",
        "number": "01",
        "firm": "Institutional Equity",
        "icon": "🏆",
        "title": "Institutional Equity Stock Screener",
        "subtitle": "Top 10 NSE picks with sector-relative P/E, 5Y growth, D/E, moat, bull/bear targets, risk score & entry/stop zones.",
        "fields": [
            {"key": "risk_tolerance", "label": "Risk Tolerance", "type": "select", "options": ["Conservative", "Moderate", "Aggressive"], "default": "Moderate"},
            {"key": "amount_inr", "label": "Amount to Invest (₹ INR)", "type": "number", "default": 500000, "placeholder": "500000"},
            {"key": "time_horizon", "label": "Time Horizon", "type": "select", "options": ["1-3 Years", "3-5 Years", "5+ Years"], "default": "3-5 Years"},
            {"key": "preferred_sectors", "label": "Preferred Sectors (Optional)", "type": "sector_multi", "default": "", "placeholder": "All sectors, or e.g. IT, Banking, Auto, Defence"},
        ],
    },
    {
        "id": "morgan_dcf",
        "number": "02",
        "firm": "DCF Valuation",
        "icon": "💰",
        "title": "Intrinsic DCF Valuation Model",
        "subtitle": "5-year revenue & FCF model, India WACC, exit-multiple & perpetuity terminal value, sensitivity matrix & verdict.",
        "fields": [
            {"key": "symbol", "label": "NSE Ticker / Company", "type": "ticker", "default": "INFY", "placeholder": "Type ticker or company (e.g. INFY, TRENT, TCS)"},
            {"key": "discount_rate_override", "label": "Custom WACC % (Optional)", "type": "number", "default": "", "placeholder": "Auto (10.5%-13.5% India CAPM)"},
            {"key": "terminal_growth_pct", "label": "Perpetuity Growth %", "type": "number", "default": 5.0, "placeholder": "5.0"},
        ],
    },
    {
        "id": "bridgewater_risk",
        "number": "03",
        "firm": "Macro Stress",
        "icon": "🛡️",
        "title": "Portfolio Macro Stress & Risk Analysis",
        "subtitle": "Ray Dalio radical-transparency stress test: correlation matrix, sector/FX/rate exposure, recession drawdown, hedges & rebalance.",
        "fields": [
            {"key": "holdings_text", "label": "Portfolio Holdings (Auto-uses Synced Portfolio if Blank)", "type": "textarea", "default": "", "placeholder": "Leave blank to auto-use your synced Tickertape portfolio (or open positions), or enter e.g. RELIANCE:25, HDFCBANK:20, INFY:20"},
            {"key": "total_value_inr", "label": "Total Portfolio Value (₹ INR)", "type": "number", "default": 500000, "placeholder": "500000"},
        ],
    },
    {
        "id": "jpmorgan_earnings",
        "number": "04",
        "firm": "Earnings Event",
        "icon": "📅",
        "title": "Pre-Earnings Event Breakdown",
        "subtitle": "Pre-earnings institutional brief: last 4 quarters, expectations, historical reaction, implied move, bull/bear & best play.",
        "fields": [
            {"key": "symbol", "label": "NSE Ticker / Company", "type": "ticker", "default": "TCS", "placeholder": "Type ticker or company (e.g. TCS, HDFCBANK)"},
            {"key": "earnings_date", "label": "Next Earnings Date (Optional)", "type": "text", "default": "", "placeholder": "Auto-detected if known (YYYY-MM-DD)"},
        ],
    },
    {
        "id": "blackrock_portfolio",
        "number": "05",
        "firm": "Strategic Allocation",
        "icon": "🏛️",
        "title": "Strategic Asset Allocation & IPS Build",
        "subtitle": "Complete multi-asset Indian IPS: Core vs Satellite NSE ETFs, debt & gold allocation, SIP plan, tax rules & drawdown.",
        "fields": [
            {"key": "age", "label": "Age", "type": "number", "default": 32, "placeholder": "32"},
            {"key": "annual_income_inr", "label": "Annual Income (₹ INR)", "type": "number", "default": 2400000, "placeholder": "2400000"},
            {"key": "savings_inr", "label": "Lump-Sum Corpus to Deploy (₹ INR)", "type": "number", "default": 1000000, "placeholder": "1000000"},
            {"key": "monthly_sip_inr", "label": "Monthly SIP / DCA Amount (₹ INR)", "type": "number", "default": 50000, "placeholder": "50000"},
            {"key": "goals", "label": "Primary Investment Goal", "type": "text", "default": "Long-term wealth compounding & financial independence (10+ years)", "placeholder": "e.g. Wealth creation, retirement, home down payment"},
            {"key": "risk_tolerance", "label": "Risk Tolerance", "type": "select", "options": ["Conservative", "Moderate", "Aggressive"], "default": "Moderate"},
            {"key": "account_type", "label": "Tax Regime / Account Type", "type": "select", "options": ["Individual — New Tax Regime (India)", "Individual — Old Tax Regime (India)", "HUF Account (India)"], "default": "Individual — New Tax Regime (India)"},
        ],
    },
    {
        "id": "citadel_technical",
        "number": "06",
        "firm": "Systematic Quant",
        "icon": "📐",
        "title": "Systematic Multi-Timeframe Technical Analysis",
        "subtitle": "Daily/Weekly/Monthly trends, 50/100/200 DMA, RSI/MACD/Bollinger, Fibonacci bounce zones, R:R & Strong Sell-Strong Buy.",
        "fields": [
            {"key": "symbol", "label": "NSE Ticker / Company", "type": "ticker", "default": "RELIANCE", "placeholder": "Type ticker or company (e.g. RELIANCE, INFY)"},
            {"key": "current_position", "label": "Current Position (Optional)", "type": "text", "default": "", "placeholder": "Auto-filled if held, or e.g. None / Long 50 @ ₹1,320"},
        ],
    },
    {
        "id": "harvard_dividend",
        "number": "07",
        "firm": "Endowment Income",
        "icon": "💎",
        "title": "Endowment Income Dividend Plan",
        "subtitle": "15-20 NSE passive-income stocks with safety scores, payout checks, monthly cashflow, 10Y DRIP compounding & Indian tax.",
        "fields": [
            {"key": "amount_inr", "label": "Amount to Invest (₹ INR)", "type": "number", "default": 2500000, "placeholder": "2500000"},
            {"key": "monthly_income_goal_inr", "label": "Monthly Income Goal (₹ INR)", "type": "number", "default": 10000, "placeholder": "10000"},
            {"key": "account_type", "label": "Account Type", "type": "select", "options": ["Individual Demat (India)", "HUF Demat (India)", "Senior Citizen Demat (India)"], "default": "Individual Demat (India)"},
            {"key": "tax_bracket_pct", "label": "Marginal Tax Slab (%)", "type": "select", "options": ["0", "5", "10", "15", "20", "30"], "default": "30"},
        ],
    },
    {
        "id": "bain_competitive",
        "number": "08",
        "firm": "Competitive Moat",
        "icon": "⚔️",
        "title": "Competitive Moat & Peer Analysis",
        "subtitle": "Top 5-7 NSE sector competitors side-by-side: margins, moats, capital allocation, SWOT of top 2 & single best pick.",
        "fields": [
            {"key": "sector", "label": "NSE Industry / Sector", "type": "sector", "default": "IT", "placeholder": "Type or pick sector (e.g. IT, Banking, Auto, Pharma, Defence)"},
        ],
    },
    {
        "id": "renaissance_patterns",
        "number": "09",
        "firm": "Statistical Quant",
        "icon": "🧬",
        "title": "Statistical Pattern & Seasonality Finder",
        "subtitle": "Quantitative anomaly & seasonality memo: best/worst months, day-of-week edge, FII/DII trends, pre/post-earnings & Sharpe.",
        "fields": [
            {"key": "symbol", "label": "NSE Ticker / Company", "type": "ticker", "default": "HDFCBANK", "placeholder": "Type ticker or company (e.g. HDFCBANK, TCS)"},
            {"key": "period", "label": "Historical Lookback", "type": "select", "options": ["1Y", "3Y", "5Y"], "default": "3Y"},
        ],
    },
]


def _fmt_inr(val: Optional[float], decimals: int = 0) -> str:
    if val is None or not math.isfinite(val):
        return "—"
    sign = "-" if val < 0 else ""
    v = abs(val)
    s = f"{int(round(v)):,}" if decimals == 0 else f"{v:,.{decimals}f}"
    return f"{sign}₹{s}"


def _fmt_pct(val: Optional[float], signed: bool = False, decimals: int = 1) -> str:
    if val is None or not math.isfinite(val):
        return "—"
    return f"{val:+.{decimals}f}%" if signed else f"{val:.{decimals}f}%"


def _fmt_num(val: Optional[float], decimals: int = 2, suffix: str = "") -> str:
    if val is None or not math.isfinite(val):
        return "—"
    return f"{val:.{decimals}f}{suffix}"


def _parse_float(val: Any, default: float) -> float:
    try:
        if val is None or str(val).strip() == "":
            return default
        return float(str(val).replace(",", "").replace("₹", "").strip())
    except Exception:
        return default


def _estimate_moat(fund: Dict[str, Any]) -> str:
    roe = fund.get("roe_pct") or 0.0
    roce = fund.get("roce_pct") or roe
    opm = fund.get("operating_margin_pct") or 0.0
    de = fund.get("debt_to_equity")
    score = 0
    if roe >= 18 or roce >= 20:
        score += 2
    elif roe >= 12 or roce >= 14:
        score += 1
    if opm >= 20:
        score += 2
    elif opm >= 12:
        score += 1
    if de is not None and de <= 0.35:
        score += 1
    elif de is not None and de > 1.2:
        score -= 1
    if score >= 4:
        return "Strong"
    if score >= 2:
        return "Moderate"
    return "Weak"


def _compute_risk_score(fund: Dict[str, Any], mech: Optional[Dict[str, Any]], df: Optional[pd.DataFrame]) -> Tuple[int, str]:
    pts = 4.5
    reasons: List[str] = []
    if df is not None and len(df) >= 30:
        ann_vol = float(df["Close"].pct_change().dropna().tail(126).std() * math.sqrt(252) * 100.0)
        if ann_vol > 38:
            pts += 2.5
            reasons.append(f"high vol {ann_vol:.0f}%")
        elif ann_vol > 26:
            pts += 1.0
            reasons.append(f"moderate vol {ann_vol:.0f}%")
        elif ann_vol < 18:
            pts -= 1.0
            reasons.append(f"low vol {ann_vol:.0f}%")
    de = fund.get("debt_to_equity")
    if de is not None:
        if de > 1.2:
            pts += 1.5
            reasons.append(f"elevated D/E {de:.2f}")
        elif de <= 0.25:
            pts -= 0.7
    pe = fund.get("trailing_pe")
    if pe is not None and pe > 55:
        pts += 1.2
        reasons.append(f"rich P/E {pe:.0f}x")
    mcap = fund.get("market_cap_cr")
    if mcap is not None and mcap >= 100000:
        pts -= 0.8
        reasons.append("mega-cap liquidity")
    if mech and mech["ltp"] < mech["ema100"]:
        pts += 0.8
        reasons.append("below EMA100")
    score = max(1, min(10, int(round(pts))))
    return score, ", ".join(reasons[:3]) or "balanced large-cap risk profile"


def _synthesize_with_llm(
    brain: LocalLLMBrain,
    system_prompt: str,
    user_prompt: str,
    data_packet: Dict[str, Any],
    fallback_md: str,
) -> Tuple[str, str]:
    if not brain.enabled:
        return fallback_md, "deterministic"
    messages = [
        {
            "role": "system",
            "content": (
                system_prompt
                + " Strictly ground EVERY figure, price, ratio, and percentage in the provided JSON data packet. "
                "Never invent prices or financial numbers not present in the packet; if a metric is unavailable, "
                "explicitly state it is unavailable and reason from the verified metrics present. Use crisp Markdown "
                "headings, bullet points, and tables. Use ₹ INR for Indian NSE stocks."
            ),
        },
        {
            "role": "user",
            "content": f"VERIFIED LIVE NSE DATA PACKET:\n```json\n{json.dumps(data_packet, default=str)}\n```\n\nTASK:\n{user_prompt}",
        },
    ]
    try:
        out = brain._chat(messages).strip()
        if len(out) >= 120:
            return out, "bionic_llm"
    except Exception:
        pass
    return fallback_md, "deterministic_fallback"


def _fetch_fundamentals_batch(symbols: List[str], offline: bool = False, include_tables: bool = False) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not symbols:
        return out
    if offline:
        for s in symbols:
            out[s] = fetch_fundamentals(s, offline=True)
        return out

    def _one(sym: str) -> Tuple[str, Dict[str, Any]]:
        if include_tables:
            sc = fetch_screener_fundamentals(sym, include_tables=True)
            if sc:
                return sym, sc
        return sym, fetch_fundamentals(sym, offline=False)

    with ThreadPoolExecutor(max_workers=min(6, len(symbols))) as ex:
        for sym, res in ex.map(_one, symbols):
            out[sym] = res
    return out


# =====================================================================
# 01. INSTITUTIONAL EQUITY STOCK SCREENER
# =====================================================================
def run_goldman_screener(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    risk_tol = str(params.get("risk_tolerance") or "Moderate").strip()
    amount_inr = _parse_float(params.get("amount_inr"), float(cfg.get("capital", {}).get("initial_inr", 500000)))
    horizon = str(params.get("time_horizon") or "3-5 Years").strip()
    pref_raw = str(params.get("preferred_sectors") or "").strip()
    pref_sectors = [x.strip().lower() for x in re.split(r"[,;/]+", pref_raw) if x.strip()]

    wl = list(cfg.get("watchlist", []))
    sec_map = dict(cfg.get("sectors", {}))
    candidates: List[str] = []
    if pref_sectors:
        for clean, (_, sec) in NSE_TICKER_DIRECTORY.items():
            if sec == "ETF":
                continue
            if any(p in sec.lower() for p in pref_sectors):
                candidates.append(f"{clean}.NS")
        for s in wl:
            sec = str(sec_map.get(s, "")).lower()
            if any(p in sec for p in pref_sectors) and s not in candidates:
                candidates.insert(0, s)
        candidates = candidates[:18]
    else:
        candidates = [s for s in wl if not s.startswith("^")][:18]
    if len(candidates) < 10:
        for s in wl:
            if s not in candidates:
                candidates.append(s)
            if len(candidates) >= 15:
                break

    data = fetch_data_fn(candidates, 365)
    funds = _fetch_fundamentals_batch(candidates, offline=offline)

    sec_pes: Dict[str, List[float]] = {}
    for sym in candidates:
        f = funds.get(sym, {})
        clean = sym.replace(".NS", "")
        sec = sec_map.get(sym) or (NSE_TICKER_DIRECTORY.get(clean, (clean, "NSE"))[1])
        pe = f.get("trailing_pe")
        if pe and 0 < pe < 150:
            sec_pes.setdefault(sec, []).append(float(pe))
    sec_avg_pe = {k: round(sum(v) / len(v), 1) for k, v in sec_pes.items() if v}

    scored: List[Dict[str, Any]] = []
    for sym in candidates:
        df = data.get(sym)
        mech_obj = compute_ticker_mechanics(sym, df) if df is not None else None
        mech = mech_obj.to_dict() if mech_obj else None
        f = funds.get(sym, {})
        clean = sym.replace(".NS", "")
        sec = sec_map.get(sym) or (NSE_TICKER_DIRECTORY.get(clean, (clean, "NSE"))[1])
        name = f.get("name") or NSE_TICKER_DIRECTORY.get(clean, (clean, sec))[0]
        ltp = mech["ltp"] if mech else None
        atr = mech["atr14"] if mech else (ltp * 0.02 if ltp else None)
        pe = f.get("trailing_pe")
        s_pe = sec_avg_pe.get(sec)
        rev5 = f.get("sales_cagr_5y_pct") if f.get("sales_cagr_5y_pct") is not None else f.get("revenue_growth_pct")
        de = f.get("debt_to_equity")
        dy = f.get("dividend_yield_pct")
        roe = f.get("roe_pct")
        moat = _estimate_moat(f)
        rscore, rreason = _compute_risk_score(f, mech, df)

        ann_vol = float(df["Close"].pct_change().dropna().tail(126).std() * math.sqrt(252)) if (df is not None and len(df) >= 30) else 0.24
        g_boost = min(0.30, max(0.08, ((rev5 or 12.0) / 100.0) + 0.08))
        bull_t = round(ltp * (1.0 + max(g_boost, ann_vol * 0.85)), 1) if ltp else None
        bear_t = round(ltp * (1.0 - max(0.12, min(0.32, ann_vol * 0.70))), 1) if ltp else None
        entry_lo = round(ltp - 1.0 * atr, 1) if (ltp and atr) else None
        entry_hi = round(ltp + 0.3 * atr, 1) if (ltp and atr) else None
        stop_loss = round(max(ltp * 0.85, ltp - 2.2 * atr), 1) if (ltp and atr) else None

        c_score = 50.0
        if roe is not None:
            c_score += min(18.0, max(-10.0, (roe - 10.0) * 0.9))
        if rev5 is not None:
            c_score += min(15.0, max(-8.0, rev5 * 0.7))
        if pe is not None and s_pe:
            c_score += 8.0 if pe <= s_pe else (-4.0 if pe > s_pe * 1.4 else 0.0)
        if moat == "Strong":
            c_score += 8.0
        elif moat == "Moderate":
            c_score += 3.0
        if mech and mech.get("rs_63d_pct") is not None:
            c_score += max(-8.0, min(10.0, mech["rs_63d_pct"] * 0.4))
        if risk_tol == "Conservative":
            c_score += (6 - rscore) * 3.0 + (dy or 0.0) * 2.0
            if de is not None and de > 0.6:
                c_score -= 8.0
        elif risk_tol == "Aggressive":
            c_score += (rev5 or 0.0) * 0.5 + (mech.get("rs_63d_pct") or 0.0) * 0.35
        else:
            c_score += (6 - abs(rscore - 5)) * 1.5

        div_sust = "High (low debt & cash-generative)" if (dy and dy > 0 and (de is None or de < 0.5) and (roe or 0) >= 14) else ("Moderate" if (dy and dy > 0) else "Reinvesting earnings")
        scored.append({
            "symbol": clean,
            "ns_symbol": sym,
            "name": name,
            "sector": sec,
            "ltp": ltp,
            "pe": pe,
            "sector_avg_pe": s_pe,
            "rev_growth_5y_pct": rev5,
            "debt_to_equity": de,
            "dividend_yield_pct": dy,
            "dividend_sustainability": div_sust,
            "roe_pct": roe,
            "moat": moat,
            "bull_target_12m": bull_t,
            "bear_target_12m": bear_t,
            "risk_score": rscore,
            "risk_reason": rreason,
            "entry_zone": f"₹{entry_lo:,.1f}–₹{entry_hi:,.1f}" if (entry_lo and entry_hi) else "—",
            "stop_loss": stop_loss,
            "rs_63d_pct": mech.get("rs_63d_pct") if mech else None,
            "composite_score": round(c_score, 1),
        })

    scored.sort(key=lambda x: x["composite_score"], reverse=True)
    top10 = scored[:10]
    avg_pe = round(sum(x["pe"] for x in top10 if x["pe"]) / max(1, sum(1 for x in top10 if x["pe"])), 1)
    avg_risk = round(sum(x["risk_score"] for x in top10) / max(1, len(top10)), 1)
    strong_moats = sum(1 for x in top10 if x["moat"] == "Strong")
    per_pick_inr = amount_inr / max(1, len(top10))

    summary_rows = [
        [
            f"{x['symbol']} ({x['sector']})",
            _fmt_inr(x["ltp"], 1),
            f"{_fmt_num(x['pe'], 1, 'x')} vs {_fmt_num(x['sector_avg_pe'], 1, 'x')}",
            _fmt_pct(x["rev_growth_5y_pct"], signed=True),
            _fmt_num(x["debt_to_equity"], 2),
            _fmt_pct(x["dividend_yield_pct"]),
            x["moat"],
            f"{_fmt_inr(x['bull_target_12m'])} / {_fmt_inr(x['bear_target_12m'])}",
            f"{x['risk_score']}/10",
            f"{x['entry_zone']} (SL {_fmt_inr(x['stop_loss'])})",
        ]
        for x in top10
    ]

    fallback_md = (
        f"### Institutional Equity-Level NSE Equity Screening Report\n"
        f"- **Client Profile:** {risk_tol} risk tolerance | Capital: {_fmt_inr(amount_inr)} (~{_fmt_inr(per_pick_inr)} equal-weight sleeve per pick) | Horizon: {horizon} | Sectors: {pref_raw or 'Diversified NSE Core'}\n"
        f"- **Screening Methodology:** Ranked {len(scored)} NSE equities on quality (ROE/ROCE), 5Y revenue compounding, sector-relative P/E, balance-sheet leverage, competitive moat, and 3M relative strength.\n\n"
        f"### Top Conviction Highlights\n"
        + "\n".join(
            f"- **{x['symbol']} ({x['name']})** — Moat: **{x['moat']}** | P/E {_fmt_num(x['pe'], 1, 'x')} (sector avg {_fmt_num(x['sector_avg_pe'], 1, 'x')}) | 5Y Growth {_fmt_pct(x['rev_growth_5y_pct'], True)} | D/E {_fmt_num(x['debt_to_equity'], 2)} | Dividend: {x['dividend_sustainability']} | Risk {x['risk_score']}/10 ({x['risk_reason']}). Entry {x['entry_zone']}, SL {_fmt_inr(x['stop_loss'])}."
            for x in top10[:5]
        )
        + "\n\n### Execution Discipline\n"
        "- Deploy capital in 2-3 staggered LIMIT tranches near the indicated entry zones (never market orders per SEBI guidelines).\n"
        "- Review stop-loss levels weekly and rebalance if any single sector exceeds 25% of portfolio weight."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a senior equity analyst at Institutional Equity with 20 years of experience screening Indian NSE stocks for HNW clients.",
        (
            f"Build a complete equity research screening report for a {risk_tol}-risk investor deploying {_fmt_inr(amount_inr)} "
            f"over {horizon} (preferred sectors: {pref_raw or 'All'}). Cover the top 10 screened stocks in the packet: "
            "sector-relative P/E, 5Y revenue growth, D/E check, dividend yield & sustainability, competitive moat rating, "
            "12M bull/bear price targets, risk score 1-10 reasoning, and exact entry zones & stop-loss levels."
        ),
        {"profile": {"risk_tolerance": risk_tol, "amount_inr": amount_inr, "horizon": horizon, "preferred_sectors": pref_raw or "All"}, "top_10_picks": top10},
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "goldman_screener",
        "title": "01. Institutional Equity-Level Stock Screener",
        "subtitle": f"{risk_tol} Profile • {_fmt_inr(amount_inr)} • {horizon}",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Top Picks Screened", "value": f"{len(top10)} NSE Stocks", "sub": f"From {len(scored)} evaluated", "tone": "ok"},
            {"label": "Portfolio Avg P/E", "value": f"{avg_pe}x", "sub": "Blended trailing P/E", "tone": "neutral"},
            {"label": "Strong Moat Picks", "value": f"{strong_moats} / {len(top10)}", "sub": "High ROE & margins", "tone": "ok"},
            {"label": "Avg Risk Score", "value": f"{avg_risk} / 10", "sub": f"~{_fmt_inr(per_pick_inr)} per pick", "tone": "warn" if avg_risk >= 7 else "ok"},
        ],
        "tables": [
            {
                "title": "Top 10 NSE Screened Picks — Summary Matrix",
                "columns": ["Ticker (Sector)", "LTP", "P/E vs Sector", "5Y Growth", "D/E", "Div Yield", "Moat", "12M Bull / Bear", "Risk", "Entry Zone & SL"],
                "rows": summary_rows,
            }
        ],
        "report_markdown": report_md,
        "context_packet": {"top_10_picks": top10, "profile": params},
        "follow_up_prompts": [
            "Which 3 stocks from this top 10 list offer the best margin of safety right now?",
            "How should I stagger my deployment over the next 3 months?",
            "Which picks carry the highest valuation or earnings risk?",
        ],
    }


# =====================================================================
# 02. INTRINSIC DCF VALUATION MODEL
# =====================================================================
def run_morgan_dcf(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    sym = normalize_nse_symbol(str(params.get("symbol") or "INFY"))
    if not sym:
        return {"ok": False, "error": "Enter a valid NSE ticker symbol."}
    clean = sym.replace(".NS", "")
    data = fetch_data_fn([sym, "NIFTYBEES.NS"], 365)
    df = data.get(sym)
    mech_obj = compute_ticker_mechanics(sym, df) if df is not None else None
    mech = mech_obj.to_dict() if mech_obj else None
    fund = fetch_screener_fundamentals(sym, include_tables=True) if not offline else None
    if not fund:
        fund = fetch_fundamentals(sym, offline=offline)

    ltp = mech["ltp"] if mech else 1000.0
    mcap_cr = fund.get("market_cap_cr") or 150000.0
    shares_cr = (mcap_cr / ltp) if (ltp and ltp > 0) else 100.0
    pe = fund.get("trailing_pe") or 22.0
    net_profit_cr = (mcap_cr / pe) if (pe and pe > 0) else (mcap_cr * 0.045)
    pm_pct = fund.get("profit_margin_pct") or 14.0
    opm_pct = fund.get("operating_margin_pct") or max(pm_pct * 1.35, 18.0)
    base_rev_cr = (net_profit_cr / (pm_pct / 100.0)) if pm_pct > 1.0 else (net_profit_cr * 7.0)
    de = fund.get("debt_to_equity") or 0.2

    beta = fund.get("beta")
    if beta is None and df is not None and "NIFTYBEES.NS" in data and len(df) >= 60:
        r_s = df["Close"].pct_change().dropna().tail(252)
        r_m = data["NIFTYBEES.NS"]["Close"].pct_change().dropna().tail(252)
        al = pd.concat([r_s, r_m], axis=1).dropna()
        if len(al) >= 30 and al.iloc[:, 1].var() > 0:
            beta = round(float(al.iloc[:, 0].cov(al.iloc[:, 1]) / al.iloc[:, 1].var()), 2)
    beta = max(0.55, min(1.85, float(beta or 0.95)))

    rf = 7.0
    erp = 5.5
    ke = rf + beta * erp
    kd_after_tax = 8.5 * (1.0 - 0.2517)
    w_d = de / (1.0 + de) if de > 0 else 0.0
    w_e = 1.0 - w_d
    auto_wacc = round(w_e * ke + w_d * kd_after_tax, 2)
    wacc = _parse_float(params.get("discount_rate_override"), auto_wacc)
    wacc = max(7.5, min(20.0, wacc))
    tg = max(2.0, min(wacc - 1.5, _parse_float(params.get("terminal_growth_pct"), 5.0)))

    hist_g = fund.get("sales_cagr_5y_pct") or fund.get("sales_cagr_3y_pct") or fund.get("revenue_growth_pct") or 11.0
    g1 = max(4.0, min(26.0, float(hist_g)))
    growth_path = [round(g1 - (g1 - max(7.0, tg + 2.5)) * (i / 4.0), 1) for i in range(5)]
    fcf_conversion = 0.72 if opm_pct >= 18 else 0.60

    proj_rows: List[Dict[str, Any]] = []
    rev = base_rev_cr
    pv_fcfs = 0.0
    for yr in range(1, 6):
        g = growth_path[yr - 1]
        rev = rev * (1.0 + g / 100.0)
        ebit = rev * (opm_pct / 100.0)
        nopat = ebit * (1.0 - 0.2517)
        fcf = nopat * fcf_conversion
        pv = fcf / ((1.0 + wacc / 100.0) ** yr)
        pv_fcfs += pv
        proj_rows.append({
            "year": f"FY+{yr}",
            "growth_pct": g,
            "revenue_cr": round(rev, 1),
            "opm_pct": round(opm_pct, 1),
            "ebit_cr": round(ebit, 1),
            "fcf_cr": round(fcf, 1),
            "pv_fcf_cr": round(pv, 1),
        })

    yr5_fcf = proj_rows[-1]["fcf_cr"]
    yr5_ebit = proj_rows[-1]["ebit_cr"]
    net_debt_cr = mcap_cr * min(0.5, max(0.0, de * 0.25))

    tv_perp = yr5_fcf * (1.0 + tg / 100.0) / ((wacc - tg) / 100.0)
    pv_tv_perp = tv_perp / ((1.0 + wacc / 100.0) ** 5)
    ev_perp = pv_fcfs + pv_tv_perp
    eq_perp = max(0.0, ev_perp - net_debt_cr)
    iv_perp = round(eq_perp / shares_cr, 2)

    exit_mult = round(min(22.0, max(10.0, pe * 0.65)), 1)
    tv_mult = yr5_ebit * exit_mult
    pv_tv_mult = tv_mult / ((1.0 + wacc / 100.0) ** 5)
    ev_mult = pv_fcfs + pv_tv_mult
    eq_mult = max(0.0, ev_mult - net_debt_cr)
    iv_mult = round(eq_mult / shares_cr, 2)

    blended_iv = round((iv_perp + iv_mult) / 2.0, 2)
    upside_pct = round(((blended_iv - ltp) / ltp) * 100.0, 1) if ltp > 0 else 0.0
    verdict = "UNDERVALUED" if upside_pct >= 12.0 else ("OVERVALUED" if upside_pct <= -12.0 else "FAIRLY VALUED")

    wacc_grid = [round(wacc + d, 2) for d in (-1.5, -0.75, 0.0, 0.75, 1.5)]
    tg_grid = [3.5, 4.5, 5.0, 5.5, 6.5]
    sens_rows: List[List[str]] = []
    for w_test in wacc_grid:
        row_cells = [f"{w_test:.2f}%{' (Base)' if abs(w_test - wacc) < 0.01 else ''}"]
        for tg_test in tg_grid:
            if w_test <= tg_test + 0.5:
                row_cells.append("N/A")
            else:
                pv_sum = sum(p["fcf_cr"] / ((1.0 + w_test / 100.0) ** (i + 1)) for i, p in enumerate(proj_rows))
                tv = yr5_fcf * (1.0 + tg_test / 100.0) / ((w_test - tg_test) / 100.0)
                iv = max(0.0, (pv_sum + tv / ((1.0 + w_test / 100.0) ** 5) - net_debt_cr) / shares_cr)
                up = ((iv - ltp) / ltp) * 100.0 if ltp else 0.0
                row_cells.append(f"₹{iv:,.0f} ({up:+.0f}%)")
        sens_rows.append(row_cells)

    fallback_md = (
        f"### DCF Valuation-Style Valuation Memo — {clean} ({fund.get('name', clean)})\n"
        f"- **Valuation Verdict:** **{verdict}** — Blended DCF Intrinsic Value **{_fmt_inr(blended_iv, 1)}** vs Current Market Price **{_fmt_inr(ltp, 1)}** (**{_fmt_pct(upside_pct, True)}** implied upside/downside).\n"
        f"- **WACC Breakdown (India CAPM):** Risk-free rate (10Y G-Sec) 7.0% + Beta ({beta:.2f}) × India ERP (5.5%) = Cost of Equity **{ke:.2f}%**; After-tax Cost of Debt {kd_after_tax:.2f}% (D/E {de:.2f}) → **WACC = {wacc:.2f}%**.\n"
        f"- **Terminal Value Cross-Check:** Perpetuity Growth ({tg:.1f}%) yields **{_fmt_inr(iv_perp, 1)}/share**; Exit Multiple ({exit_mult:.1f}x FY+5 EBIT) yields **{_fmt_inr(iv_mult, 1)}/share**.\n\n"
        f"### Key Assumptions That Could Break This Model\n"
        f"- **Revenue Growth Fade:** Model assumes Year-1 growth of {g1:.1f}% fading to {growth_path[-1]:.1f}% by FY+5; a prolonged demand slowdown cuts intrinsic value sharply.\n"
        f"- **Operating Margin Compression:** Modeled OPM of {opm_pct:.1f}% assumes pricing power holds; every 200 bps margin drop lowers fair value by ~10-12%.\n"
        f"- **Discount Rate Sensitivity:** As shown in the sensitivity grid, a +150 bps rise in WACC compresses terminal value materially."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a VP-level investment banker at DCF Valuation writing a formal Indian NSE DCF valuation memo.",
        (
            f"Write an investment banking DCF valuation memo for {clean} ({fund.get('name', clean)}) covering: "
            "1) 5-year revenue & operating margin assumptions, 2) Free cash flow trajectory, 3) India WACC derivation, "
            "4) Exit-multiple vs Perpetuity Growth terminal value comparison, 5) Sensitivity takeaways, "
            "6) Clear Undervalued / Fairly Valued / Overvalued verdict, and 7) Key assumptions that could break the model."
        ),
        {
            "symbol": clean, "name": fund.get("name"), "ltp": ltp, "market_cap_cr": mcap_cr,
            "wacc_pct": wacc, "cost_of_equity_pct": round(ke, 2), "beta": beta, "terminal_growth_pct": tg,
            "exit_ebit_multiple": exit_mult, "iv_perpetuity": iv_perp, "iv_exit_multiple": iv_mult,
            "blended_intrinsic_value": blended_iv, "upside_pct": upside_pct, "verdict": verdict,
            "projections": proj_rows, "fundamentals": fund,
        },
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "morgan_dcf",
        "title": f"02. DCF Valuation-Style DCF — {clean}",
        "subtitle": f"{fund.get('name', clean)} • WACC {wacc:.2f}% • Terminal Growth {tg:.1f}%",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "DCF Intrinsic Value", "value": _fmt_inr(blended_iv, 1), "sub": f"Perp {_fmt_inr(iv_perp, 0)} | Mult {_fmt_inr(iv_mult, 0)}", "tone": "ok" if upside_pct >= 12 else ("off" if upside_pct <= -12 else "warn")},
            {"label": "Current Market Price", "value": _fmt_inr(ltp, 1), "sub": f"Implied {_fmt_pct(upside_pct, True)}", "tone": "neutral"},
            {"label": "Valuation Verdict", "value": verdict, "sub": f"P/E {_fmt_num(pe, 1, 'x')} | Beta {beta:.2f}", "tone": "ok" if verdict == "UNDERVALUED" else ("off" if verdict == "OVERVALUED" else "warn")},
            {"label": "India WACC", "value": f"{wacc:.2f}%", "sub": f"Ke {ke:.1f}% | D/E {de:.2f}", "tone": "neutral"},
        ],
        "tables": [
            {
                "title": "5-Year Revenue, Operating Margin & Free Cash Flow Projection (₹ Crore)",
                "columns": ["Year", "Rev Growth", "Projected Sales (₹ Cr)", "OPM %", "EBIT (₹ Cr)", "Projected FCF (₹ Cr)", "PV of FCF (₹ Cr)"],
                "rows": [[p["year"], f"{p['growth_pct']}%", f"₹{p['revenue_cr']:,.0f}", f"{p['opm_pct']}%", f"₹{p['ebit_cr']:,.0f}", f"₹{p['fcf_cr']:,.0f}", f"₹{p['pv_fcf_cr']:,.0f}"] for p in proj_rows],
            },
            {
                "title": "DCF Sensitivity Matrix — Intrinsic Value per Share (WACC vs Terminal Growth)",
                "columns": ["WACC \\ Terminal g"] + [f"{g:.1f}%" for g in tg_grid],
                "rows": sens_rows,
            },
        ],
        "report_markdown": report_md,
        "context_packet": {"symbol": clean, "ltp": ltp, "blended_iv": blended_iv, "verdict": verdict, "wacc": wacc, "projections": proj_rows, "fundamentals": fund},
        "follow_up_prompts": [
            "What happens to fair value if operating margins compress by 300 bps?",
            "Reverse-DCF: what revenue growth rate is the current market price pricing in?",
            "Is the Perpetuity Growth or Exit Multiple method more reliable for this business?",
        ],
    }


# =====================================================================
# 03. PORTFOLIO MACRO STRESS & RISK ANALYSIS
# =====================================================================
def run_bridgewater_risk(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    open_positions: Dict[str, Dict[str, Any]],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
    synced_portfolio: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    default_cap = float(cfg.get("capital", {}).get("initial_inr", 500000))
    raw_total_param = params.get("total_value_inr")
    total_val = _parse_float(raw_total_param, default_cap)
    total_is_default = (raw_total_param in (None, "", 0, "0")) or (abs(total_val - 500000.0) < 1e-6)
    raw_txt = str(params.get("holdings_text") or "").strip()
    sec_map = dict(cfg.get("sectors", {}))

    holdings: List[Tuple[str, float]] = []
    portfolio_source = "Custom Portfolio Input"
    synced_eq = (synced_portfolio or {}).get("indian_equities") or []

    if raw_txt:
        for chunk in re.split(r"[,;\n]+", raw_txt):
            chunk = chunk.strip()
            if not chunk:
                continue
            m = re.match(r"^([A-Za-z0-9&.\-\^]+)\s*[:=\-\s]+\s*([0-9.]+)%?$", chunk)
            if m:
                ns = normalize_nse_symbol(m.group(1))
                if ns:
                    holdings.append((ns, float(m.group(2))))
            else:
                ns = normalize_nse_symbol(chunk)
                if ns:
                    holdings.append((ns, 0.0))
        if holdings and all(w == 0 for _, w in holdings):
            eq_w = round(100.0 / len(holdings), 1)
            holdings = [(s, eq_w) for s, _ in holdings]
    elif synced_eq:
        portfolio_source = "Synced Tickertape Portfolio"
        eq_vals: Dict[str, float] = {}
        for h in synced_eq:
            ns = normalize_nse_symbol(str(h.get("nse_symbol") or h.get("symbol") or ""))
            if not ns:
                continue
            val = float(h.get("current_value_inr") or h.get("invested_inr") or 0.0)
            if val <= 0:
                val = float(h.get("qty") or 0.0) * float(h.get("ltp") or h.get("avg_price") or 0.0)
            if val > 0:
                eq_vals[ns] = eq_vals.get(ns, 0.0) + val
                if h.get("sector") and str(h.get("sector")) != "Unknown" and ns not in sec_map:
                    sec_map[ns] = str(h["sector"])
        s_tot = sum(eq_vals.values())
        if s_tot > 0:
            holdings = [(s, round((v / s_tot) * 100.0, 2)) for s, v in sorted(eq_vals.items(), key=lambda x: x[1], reverse=True)]
            if total_is_default:
                total_val = round(s_tot, 2)
    elif open_positions:
        portfolio_source = "Paper Trader Open Positions"
        vals = {s: float(p.get("quantity", 0)) * float(p.get("entry_price", 0)) for s, p in open_positions.items()}
        s_tot = sum(vals.values()) or 1.0
        holdings = [(s, round((v / s_tot) * 100.0, 1)) for s, v in vals.items() if v > 0]
        if total_is_default and s_tot > 0:
            total_val = round(s_tot, 2)

    if not holdings:
        portfolio_source = "Sample Watchlist (No Portfolio Synced or Open Positions)"
        wl_top = [s for s in cfg.get("watchlist", []) if not s.startswith("^")][:6]
        eq_w = round(100.0 / max(1, len(wl_top)), 1)
        holdings = [(s, eq_w) for s in wl_top]

    w_sum = sum(w for _, w in holdings) or 100.0
    holdings = [(s, round((w / w_sum) * 100.0, 1)) for s, w in holdings]
    syms = [s for s, _ in holdings]

    data = fetch_data_fn(syms + ["NIFTYBEES.NS"], 365)
    ret_map: Dict[str, pd.Series] = {}
    for s in syms + ["NIFTYBEES.NS"]:
        df = data.get(s)
        if df is not None and len(df) >= 30:
            ret_map[s] = df["Close"].pct_change().dropna().tail(252)

    nifty_ret = ret_map.get("NIFTYBEES.NS")
    sector_weights: Dict[str, float] = {}
    export_weight = 0.0
    rate_sensitive_weight = 0.0
    holding_risk_rows: List[Dict[str, Any]] = []
    port_beta = 0.0

    for s, w in holdings:
        clean = s.replace(".NS", "")
        sec = sec_map.get(s) or NSE_TICKER_DIRECTORY.get(clean, (clean, "NSE"))[1]
        sector_weights[sec] = round(sector_weights.get(sec, 0.0) + w, 1)
        if sec in ("IT", "Pharma"):
            export_weight += w
        if sec in ("Banking", "Finance", "Realty", "Auto", "Infrastructure"):
            rate_sensitive_weight += w

        df = data.get(s)
        ann_vol = float(ret_map[s].std() * math.sqrt(252) * 100.0) if s in ret_map else 24.0
        beta = 1.0
        if s in ret_map and nifty_ret is not None:
            al = pd.concat([ret_map[s], nifty_ret], axis=1).dropna()
            if len(al) >= 30 and al.iloc[:, 1].var() > 0:
                beta = float(al.iloc[:, 0].cov(al.iloc[:, 1]) / al.iloc[:, 1].var())
        port_beta += (w / 100.0) * beta
        adv_cr = None
        if df is not None and len(df) >= 20 and "Volume" in df.columns:
            adv_cr = round(float((df["Close"] * df["Volume"]).tail(20).mean()) / 1e7, 1)
        liq_rating = "Tier-1 Liquid" if (adv_cr is None or adv_cr >= 100) else ("Liquid" if adv_cr >= 25 else "Moderate / Illiquid")
        recession_dd = round(-25.0 * max(0.5, beta), 1)
        max_rec_w = 15.0 if ann_vol > 32 else 20.0
        sizing_flag = "Trim (Overweight)" if w > max_rec_w else "Within Cap"
        holding_risk_rows.append({
            "symbol": clean, "sector": sec, "weight_pct": w, "value_inr": round(total_val * w / 100.0, 0),
            "ann_vol_pct": round(ann_vol, 1), "beta": round(beta, 2), "adv_cr": adv_cr,
            "liquidity": liq_rating, "recession_dd_pct": recession_dd, "sizing_flag": sizing_flag,
        })

    valid_syms = [s for s in syms if s in ret_map]
    corr_df = pd.DataFrame({s.replace(".NS", ""): ret_map[s] for s in valid_syms}).dropna().corr() if len(valid_syms) >= 2 else pd.DataFrame()
    avg_corr = 0.0
    high_corr_pairs: List[str] = []
    if not corr_df.empty:
        vals_c = []
        cols = list(corr_df.columns)
        for i in range(len(cols)):
            for j in range(i + 1, len(cols)):
                c = float(corr_df.iloc[i, j])
                if math.isfinite(c):
                    vals_c.append(c)
                    if c >= 0.65:
                        high_corr_pairs.append(f"{cols[i]}-{cols[j]} ({c:.2f})")
        avg_corr = round(sum(vals_c) / max(1, len(vals_c)), 2)

    est_recession_dd = round(-25.0 * max(0.6, port_beta), 1)
    top_sec = max(sector_weights.items(), key=lambda x: x[1]) if sector_weights else ("N/A", 0.0)

    corr_table_rows = []
    if not corr_df.empty:
        c_cols = list(corr_df.columns)[:8]
        for r_name in c_cols:
            corr_table_rows.append([r_name] + [f"{corr_df.loc[r_name, c_name]:.2f}" for c_name in c_cols])
    else:
        c_cols = []

    tables = [
        {
            "title": "Portfolio Risk Heat Map — Single-Stock Volatility, Beta, Liquidity & Stress Drawdown",
            "columns": ["Ticker", "Sector", "Weight %", "Value (₹)", "Ann. Vol", "Beta", "Avg Daily Vol", "Liquidity", "Recession DD", "Sizing"],
            "rows": [
                [r["symbol"], r["sector"], f"{r['weight_pct']}%", _fmt_inr(r["value_inr"]), f"{r['ann_vol_pct']}%", f"{r['beta']:.2f}", f"₹{r['adv_cr']} Cr" if r["adv_cr"] else "—", r["liquidity"], f"{r['recession_dd_pct']}%", r["sizing_flag"]]
                for r in holding_risk_rows
            ],
        },
        {
            "title": "Sector Concentration & Macro Exposure Breakdown",
            "columns": ["Sector", "Portfolio Weight %", "Rupee Exposure (₹)", "Concentration Flag"],
            "rows": [
                [sec, f"{w:.1f}%", _fmt_inr(total_val * w / 100.0), "HIGH (>30%)" if w > 30 else ("MODERATE (20-30%)" if w >= 20 else "Balanced")]
                for sec, w in sorted(sector_weights.items(), key=lambda x: x[1], reverse=True)
            ],
        },
    ]
    if corr_table_rows:
        tables.append({"title": "Pairwise 1-Year Return Correlation Matrix", "columns": ["Ticker"] + c_cols, "rows": corr_table_rows})

    fallback_md = (
        f"### Macro Stress Radical-Transparency Risk Report ({_fmt_inr(total_val)})\n"
        f"- **Co-Movement & Diversification:** Average pairwise correlation is **{avg_corr:.2f}**"
        + (f" — elevated overlap in {', '.join(high_corr_pairs[:4])}." if high_corr_pairs else " — healthy cross-stock diversification.")
        + f"\n- **Sector & Macro Concentration:** Top sector is **{top_sec[0]} ({top_sec[1]:.1f}%)**. USD/Export earners (IT/Pharma) represent **{export_weight:.1f}%** (natural INR depreciation hedge); RBI rate-sensitive sectors represent **{rate_sensitive_weight:.1f}%**.\n"
        f"- **Recession Stress Test (-25% Nifty Shock):** Portfolio beta of **{port_beta:.2f}** implies an estimated drawdown of **{est_recession_dd:.1f}%** ({_fmt_inr(total_val * est_recession_dd / 100.0)}).\n\n"
        f"### Top 3 Hedges & Rebalancing Actions\n"
        f"1. **Gold / INR Hedge:** Allocate 10-12% into `GOLDBEES.NS` to cushion equity drawdowns and INR weakness.\n"
        f"2. **Dry-Powder Liquidity Buffer:** Hold 10% in `LIQUIDBEES.NS` (~6.5% p.a.) to rebalance during -15% Nifty corrections.\n"
        f"3. **Single-Stock & Sector Cap:** Cap any single equity at ≤20% and any sector at ≤30%; trim flagged overweight holdings."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a senior risk analyst at Macro Risk Parity trained in Ray Dalio's radical transparency.",
        (
            "Deliver a complete institutional portfolio risk report covering: 1) How holdings move together (correlations), "
            "2) Sector concentration, 3) Geographic/INR-USD currency exposure, 4) RBI/Fed interest rate sensitivity, "
            "5) Recession stress test & estimated drawdown, 6) Liquidity rating, 7) Single-stock sizing advice, "
            "8) Worst-case scenarios with probabilities, 9) Top 3 hedges (NSE-accessible), and 10) Rebalancing suggestions with exact percentages."
        ),
        {
            "total_value_inr": total_val, "portfolio_beta": round(port_beta, 2), "avg_correlation": avg_corr,
            "high_corr_pairs": high_corr_pairs, "sector_weights": sector_weights,
            "export_usd_weight_pct": round(export_weight, 1), "rate_sensitive_weight_pct": round(rate_sensitive_weight, 1),
            "recession_drawdown_pct": est_recession_dd, "holdings": holding_risk_rows,
        },
        fallback_md,
    )

    resolved_holdings_text = ", ".join(f"{s.replace('.NS', '')}:{w:.1f}" for s, w in holdings)
    return {
        "ok": True,
        "playbook_id": "bridgewater_risk",
        "title": "03. Portfolio Macro Stress & Risk Analysis",
        "subtitle": f"{portfolio_source} • {len(holdings)} Holdings • Total Value {_fmt_inr(total_val)}",
        "portfolio_source": portfolio_source,
        "resolved_holdings_text": resolved_holdings_text,
        "resolved_total_value_inr": round(total_val, 2),
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Portfolio Beta", "value": f"{port_beta:.2f}x", "sub": "vs NIFTYBEES.NS", "tone": "warn" if port_beta > 1.15 else "ok"},
            {"label": "Recession Stress DD", "value": f"{est_recession_dd:.1f}%", "sub": _fmt_inr(total_val * est_recession_dd / 100.0), "tone": "off" if est_recession_dd < -28 else "warn"},
            {"label": "Avg Correlation", "value": f"{avg_corr:.2f}", "sub": f"{len(high_corr_pairs)} high-corr pairs", "tone": "warn" if avg_corr > 0.55 else "ok"},
            {"label": "Top Sector Weight", "value": f"{top_sec[0]} {top_sec[1]:.0f}%", "sub": f"Rate-sens {rate_sensitive_weight:.0f}% | FX {export_weight:.0f}%", "tone": "warn" if top_sec[1] > 35 else "ok"},
        ],
        "tables": tables,
        "report_markdown": report_md,
        "context_packet": {"holdings": holding_risk_rows, "sector_weights": sector_weights, "port_beta": port_beta, "avg_corr": avg_corr},
        "follow_up_prompts": [
            "Design an All-Weather India allocation using NSE ETFs to cut my stress drawdown in half.",
            "Which single holding contributes the most marginal risk to my portfolio?",
            "How would a +100 bps RBI rate hike impact my current holdings?",
        ],
    }


# =====================================================================
# 04. PRE-EARNINGS EVENT BREAKDOWN
# =====================================================================
def run_jpmorgan_earnings(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    ecal: Optional[EarningsCalendar],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    sym = normalize_nse_symbol(str(params.get("symbol") or "TCS"))
    if not sym:
        return {"ok": False, "error": "Enter a valid NSE ticker symbol."}
    clean = sym.replace(".NS", "")
    data = fetch_data_fn([sym], 400)
    df = data.get(sym)
    mech_obj = compute_ticker_mechanics(sym, df) if df is not None else None
    mech = mech_obj.to_dict() if mech_obj else None
    fund = fetch_screener_fundamentals(sym, include_tables=True) if not offline else None
    if not fund:
        fund = fetch_fundamentals(sym, offline=offline)
    headlines = [] if offline else fetch_yahoo_news_headlines(sym, max_items=6)

    user_edate = str(params.get("earnings_date") or "").strip()
    is_blk, days_e, eb_note = ecal.check_blackout(sym) if ecal else (False, None, "Check NSE corporate announcements")
    edate_display = user_edate or (f"In ~{days_e} days" if days_e is not None else eb_note)

    ltp = mech["ltp"] if mech else None
    atr_pct = round((mech["atr14"] / ltp) * 100.0, 2) if (mech and ltp and ltp > 0) else 2.2
    implied_move_pct = round(atr_pct * 2.1, 1)

    q_reactions: List[List[str]] = []
    if df is not None and len(df) >= 260:
        closes = df["Close"]
        for q_idx in range(4):
            end_i = len(closes) - 1 - q_idx * 63
            start_i = max(0, end_i - 5)
            if end_i > start_i:
                dt_lbl = str(closes.index[end_i])[:10]
                window_ret = (float(closes.iloc[end_i]) / float(closes.iloc[start_i]) - 1.0) * 100.0
                max_1d = float(closes.iloc[max(0, end_i - 10):end_i + 1].pct_change().abs().max() * 100.0)
                q_reactions.append([f"Q-{q_idx+1} (~{dt_lbl})", f"{window_ret:+.1f}%", f"±{max_1d:.1f}%", "Positive Drift" if window_ret > 1 else ("Negative Drift" if window_ret < -1 else "Flat")])

    q_sum = fund.get("quarterly_summary") or {}
    q_table_rows: List[List[str]] = []
    for metric_k, vals in q_sum.items():
        if isinstance(vals, list) and vals:
            q_table_rows.append([metric_k.title()] + [str(v) for v in vals[-4:]])

    bull_px = round(ltp * (1.0 + implied_move_pct / 100.0), 1) if ltp else None
    bear_px = round(ltp * (1.0 - implied_move_pct / 100.0), 1) if ltp else None
    best_play = "WAIT FOR POST-EARNINGS CONFIRMATION" if is_blk or (mech and mech["rsi14"] > 68) else ("STAGGERED BUY BEFORE (HALF SIZE)" if (mech and mech["ltp"] > mech["ema50"] and (fund.get("earnings_growth_pct") or 0) > 10) else "WAIT")

    tables = []
    if q_table_rows:
        n_cols = max(len(r) for r in q_table_rows) - 1
        tables.append({
            "title": f"{clean} — Last {n_cols} Quarters Financial Trajectory (Screener.in)",
            "columns": ["Metric"] + [f"Q-{n_cols - i}" for i in range(n_cols)],
            "rows": [r + ["—"] * (n_cols + 1 - len(r)) for r in q_table_rows],
        })
    if q_reactions:
        tables.append({
            "title": "Historical Volatility & 5-Day Drift Across Last 4 Quarterly Windows",
            "columns": ["Quarter Window", "5D Window Move", "Peak 1D Swing", "Direction"],
            "rows": q_reactions,
        })

    fallback_md = (
        f"### Decision Summary — {clean} ({fund.get('name', clean)})\n"
        f"- **Recommended Play:** **{best_play}**\n"
        f"- **Earnings Timing:** {edate_display} | **Implied / Expected Move:** ±{implied_move_pct}% (Bull: {_fmt_inr(bull_px)} / Bear: {_fmt_inr(bear_px)})\n\n"
        f"### Key Pre-Earnings Metrics & Catalysts\n"
        f"- **Trailing Fundamentals:** P/E {_fmt_num(fund.get('trailing_pe'), 1, 'x')} | OPM {_fmt_pct(fund.get('operating_margin_pct'))} | Revenue Growth {_fmt_pct(fund.get('revenue_growth_pct'), True)} | Profit Growth {_fmt_pct(fund.get('earnings_growth_pct'), True)}.\n"
        f"- **Key Metrics Institutional Desks Watch:** Revenue growth acceleration vs TTM, operating margin (OPM %) defense, order book / deal pipeline commentary, and FY guidance revisions.\n"
        f"- **Recent Headlines:** " + ("; ".join(headlines[:3]) if headlines else "No breaking pre-earnings headlines fetched.")
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a senior equity research analyst at Earnings Strategy writing a pre-earnings institutional research brief for an NSE stock.",
        (
            f"Write a pre-earnings brief for {clean} ({fund.get('name', clean)}, earnings: {edate_display}) with a clear "
            "Decision Summary at the top. Cover: 1) Last 4 quarters trajectory, 2) Baseline expectations for upcoming quarter, "
            "3) Key metrics institutional investors are watching, 4) Segment/revenue trends, 5) Recent guidance/headline context, "
            f"6) Expected move (±{implied_move_pct}%) & historical quarterly reaction, 7) Bull & Bear cases with ₹ price impact, "
            "and 8) Clear best play: Buy Before, Sell Before, or Wait."
        ),
        {"symbol": clean, "earnings_date": edate_display, "ltp": ltp, "implied_move_pct": implied_move_pct, "bull_px": bull_px, "bear_px": bear_px, "best_play": best_play, "fundamentals": fund, "mechanics": mech, "headlines": headlines, "quarterly_reactions": q_reactions},
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "jpmorgan_earnings",
        "title": f"04. Earnings Event-Level Earnings Brief — {clean}",
        "subtitle": f"{fund.get('name', clean)} • Earnings: {edate_display}",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Best Play", "value": "WAIT" if "WAIT" in best_play else "HALF-SIZE BUY", "sub": best_play, "tone": "warn" if "WAIT" in best_play else "ok"},
            {"label": "Expected Move", "value": f"±{implied_move_pct}%", "sub": f"{_fmt_inr(bear_px)} – {_fmt_inr(bull_px)}", "tone": "neutral"},
            {"label": "Current LTP", "value": _fmt_inr(ltp, 1), "sub": f"RSI14: {mech['rsi14'] if mech else '—'}", "tone": "neutral"},
            {"label": "OPM / Profit Gr", "value": f"{_fmt_pct(fund.get('operating_margin_pct'))}", "sub": f"Profit Gr: {_fmt_pct(fund.get('earnings_growth_pct'), True)}", "tone": "ok"},
        ],
        "tables": tables,
        "report_markdown": report_md,
        "context_packet": {"symbol": clean, "ltp": ltp, "implied_move_pct": implied_move_pct, "best_play": best_play, "fundamentals": fund, "headlines": headlines},
        "follow_up_prompts": [
            "What exact revenue/OPM numbers would trigger a post-earnings breakout?",
            "How should I set a stop-loss if I hold through results?",
            "Compare this pre-earnings setup against its closest sector peer.",
        ],
    }


# =====================================================================
# 05. STRATEGIC ASSET ALLOCATION & IPS BUILD
# =====================================================================
def run_blackrock_portfolio(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    brain: LocalLLMBrain,
) -> Dict[str, Any]:
    age = int(_parse_float(params.get("age"), 32))
    income = _parse_float(params.get("annual_income_inr"), 2400000)
    savings = _parse_float(params.get("savings_inr"), 1000000)
    sip = _parse_float(params.get("monthly_sip_inr"), 50000)
    goals = str(params.get("goals") or "Long-term wealth compounding (10+ years)").strip()
    risk_tol = str(params.get("risk_tolerance") or "Moderate").strip()
    account_type = str(params.get("account_type") or "Individual — New Tax Regime (India)").strip()

    if risk_tol == "Conservative":
        eq_pct, debt_pct, alt_pct = 45, 40, 15
        exp_ret_lo, exp_ret_hi, max_dd = 8.5, 10.5, -14.0
    elif risk_tol == "Aggressive":
        eq_pct, debt_pct, alt_pct = 80, 10, 10
        exp_ret_lo, exp_ret_hi, max_dd = 12.0, 15.5, -28.0
    else:
        eq_pct, debt_pct, alt_pct = 65, 22, 13
        exp_ret_lo, exp_ret_hi, max_dd = 10.5, 13.0, -21.0

    if age >= 50 and eq_pct > 50:
        shift = min(10, eq_pct - 50)
        eq_pct -= shift
        debt_pct += shift

    sleeves = [
        ("Core — Indian Large-Cap Equity", "NIFTYBEES.NS", "Core", round(eq_pct * 0.55, 1), "Nifty 50 low-cost index core"),
        ("Core — Nifty Next 50 Growth", "JUNIORBEES.NS", "Core", round(eq_pct * 0.20, 1), "High-growth large/mid compounders"),
        ("Satellite — Global Tech / USD Hedge", "MON100.NS", "Satellite", round(eq_pct * 0.12, 1), "Nasdaq 100 USD diversification"),
        ("Satellite — Active Factor Rotation", "Dual-Factor NSE Sleeve", "Satellite", round(eq_pct * 0.13, 1), "50% Momentum + 50% Low-Vol active sleeve"),
        ("Core — Debt & Sovereign Liquidity", "LIQUIDBEES.NS / G-Sec SDL", "Core", float(debt_pct), "Capital preservation & rebalance dry powder (~6.5-7.2%)"),
        ("Alternatives — Sovereign Gold / Silver", "GOLDBEES.NS / SILVERBEES.NS", "Satellite", float(alt_pct), "Inflation, INR depreciation & equity crash hedge"),
    ]
    diff = round(100.0 - sum(x[3] for x in sleeves), 1)
    sleeves[0] = (sleeves[0][0], sleeves[0][1], sleeves[0][2], round(sleeves[0][3] + diff, 1), sleeves[0][4])

    alloc_rows = [
        [cat, tick, role, f"{w:.1f}%", _fmt_inr(savings * w / 100.0), _fmt_inr(sip * w / 100.0), note]
        for cat, tick, role, w, note in sleeves
    ]

    mid_r = ((exp_ret_lo + exp_ret_hi) / 2.0) / 100.0
    m_r = (1.0 + mid_r) ** (1.0 / 12.0) - 1.0
    proj_10y = savings * ((1.0 + mid_r) ** 10) + sip * (((1.0 + m_r) ** 120 - 1.0) / m_r)

    fallback_md = (
        f"### One-Page Investment Policy Statement (IPS)\n"
        f"- **Investor Profile:** Age {age} | Annual Income {_fmt_inr(income)} | Lump-Sum Corpus {_fmt_inr(savings)} | Monthly SIP {_fmt_inr(sip)} | Risk: **{risk_tol}** | Regime: {account_type}\n"
        f"- **Objective:** {goals}\n"
        f"- **Strategic Asset Mix:** **{eq_pct}% Equities / {debt_pct}% Debt & Liquid / {alt_pct}% Gold & Alternatives** — Expected annual return **{exp_ret_lo:.1f}%–{exp_ret_hi:.1f}%**, estimated bad-year drawdown **{max_dd:.0f}%**.\n"
        f"- **Benchmark:** Blended {eq_pct}% Nifty 50 TRI + {debt_pct}% CRISIL Liquid/Short-Term Debt + {alt_pct}% Domestic Gold.\n\n"
        f"### Rebalancing & Tax-Efficiency Rules (India)\n"
        f"- **Rebalancing Schedule:** Semi-annual calendar check (April & October) OR threshold trigger when any sleeve drifts by **±5%** from target.\n"
        f"- **Tax Harvest Strategy:** Hold core equity ETFs ≥12 months for **12.5% LTCG** (vs 20% STCG) and harvest up to **₹1,25,000/FY** of tax-free LTCG annually; direct new monthly SIP cashflows into underweight sleeves first to rebalance without triggering taxable sales.\n"
        f"- **10-Year Compounding Estimate (at {mid_r*100:.1f}% mid-range):** Projected corpus ≈ **{_fmt_inr(proj_10y)}**."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a senior portfolio strategist at Strategic Allocation managing multi-asset institutional & HNW portfolios in India.",
        (
            "Produce a professional one-page Investment Policy Statement (IPS) covering: 1) Exact Stocks/Bonds/Alternatives "
            "allocation, 2) Specific NSE ETFs & tickers, 3) Core vs Satellite breakdown, 4) Expected annual return range & "
            "bad-year max drawdown, 5) Rebalancing schedule & ±5% drift triggers, 6) Indian tax-efficiency strategy "
            "(LTCG 12.5% / ₹1.25L exemption / STCG 20% / debt slab), 7) Monthly SIP/DCA execution plan, and 8) Performance benchmark."
        ),
        {
            "profile": {"age": age, "income_inr": income, "savings_inr": savings, "monthly_sip_inr": sip, "goals": goals, "risk_tolerance": risk_tol, "account_type": account_type},
            "mix": {"equities_pct": eq_pct, "debt_pct": debt_pct, "alternatives_pct": alt_pct},
            "expected_return_range_pct": [exp_ret_lo, exp_ret_hi],
            "expected_max_drawdown_pct": max_dd,
            "projected_10y_corpus_inr": round(proj_10y, 0),
            "sleeves": [{"category": c, "ticker": t, "role": r, "weight_pct": w, "lumpsum_inr": round(savings * w / 100.0, 0), "monthly_sip_inr": round(sip * w / 100.0, 0)} for c, t, r, w, _ in sleeves],
        },
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "blackrock_portfolio",
        "title": "05. Strategic Allocation-Style Multi-Asset Portfolio Build",
        "subtitle": f"{eq_pct}/{debt_pct}/{alt_pct} Mix • {_fmt_inr(savings)} Corpus + {_fmt_inr(sip)}/mo SIP",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Asset Allocation", "value": f"{eq_pct} / {debt_pct} / {alt_pct}", "sub": "Equity / Debt / Gold", "tone": "ok"},
            {"label": "Expected Annual Return", "value": f"{exp_ret_lo:.1f}%–{exp_ret_hi:.1f}%", "sub": "Historical India blend", "tone": "ok"},
            {"label": "Bad-Year Drawdown", "value": f"{max_dd:.0f}%", "sub": "Stress scenario", "tone": "warn"},
            {"label": "10Y Projected Corpus", "value": _fmt_inr(proj_10y), "sub": f"At {mid_r*100:.1f}% CAGR + SIP", "tone": "ok"},
        ],
        "tables": [
            {
                "title": "Core vs Satellite Multi-Asset Allocation & Monthly SIP Plan",
                "columns": ["Sleeve", "NSE Ticker / Instrument", "Role", "Weight %", "Lump-Sum (₹)", "Monthly SIP (₹)", "Purpose"],
                "rows": alloc_rows,
            }
        ],
        "report_markdown": report_md,
        "context_packet": {"mix": {"eq": eq_pct, "debt": debt_pct, "alt": alt_pct}, "sleeves": alloc_rows, "proj_10y": proj_10y},
        "follow_up_prompts": [
            "How should I deploy the lump sum over 6 months to reduce timing risk?",
            "Adjust this IPS if I need ₹15L liquidity in 3 years for a major goal.",
            "Compare GOLDBEES vs Sovereign Gold Bonds (SGB) for the alternatives sleeve.",
        ],
    }


# =====================================================================
# 06. SYSTEMATIC MULTI-TIMEFRAME TECHNICAL ANALYSIS
# =====================================================================
def run_citadel_technical(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    open_positions: Dict[str, Dict[str, Any]],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
) -> Dict[str, Any]:
    sym = normalize_nse_symbol(str(params.get("symbol") or "RELIANCE"))
    if not sym:
        return {"ok": False, "error": "Enter a valid NSE ticker symbol."}
    clean = sym.replace(".NS", "")
    data = fetch_data_fn([sym], 750)
    df = data.get(sym)
    if df is None or len(df) < 60:
        return {"ok": False, "error": f"Insufficient historical OHLCV data for {sym}."}

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    vol = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(0.0, index=df.index)
    ltp = float(close.iloc[-1])

    sma50 = float(close.rolling(50).mean().iloc[-1])
    sma100 = float(close.rolling(min(100, len(close))).mean().iloc[-1])
    sma200 = float(close.rolling(min(200, len(close))).mean().iloc[-1])
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])

    def _tf_trend(series: pd.Series) -> str:
        if len(series) < 12:
            return "NEUTRAL"
        e_fast = float(series.ewm(span=8, adjust=False).mean().iloc[-1])
        e_slow = float(series.ewm(span=21, adjust=False).mean().iloc[-1])
        px = float(series.iloc[-1])
        if px > e_fast > e_slow:
            return "BULLISH UPTREND"
        if px < e_fast < e_slow:
            return "BEARISH DOWNTREND"
        return "SIDEWAYS / MIXED"

    daily_trend = "BULLISH UPTREND" if ltp > sma50 > sma200 else ("BEARISH DOWNTREND" if ltp < sma50 < sma200 else "CONSOLIDATING / MIXED")
    try:
        wk_close = close.resample("W").last().dropna()
        mo_close = close.resample("ME").last().dropna()
    except Exception:
        wk_close = close.iloc[::5]
        mo_close = close.iloc[::21]
    weekly_trend = _tf_trend(wk_close)
    monthly_trend = _tf_trend(mo_close)

    delta = close.diff()
    gain = delta.clip(lower=0.0).rolling(14).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi14 = float((100.0 - (100.0 / (1.0 + rs))).iloc[-1]) if pd.notna(rs.iloc[-1]) else 50.0

    macd_line = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    macd_sig = macd_line.ewm(span=9, adjust=False).mean()
    macd_hist = macd_line - macd_sig
    m_val, m_s, m_h = float(macd_line.iloc[-1]), float(macd_sig.iloc[-1]), float(macd_hist.iloc[-1])

    bb_mid = float(close.rolling(20).mean().iloc[-1])
    bb_std = float(close.rolling(20).std().iloc[-1])
    bb_up = bb_mid + 2.0 * bb_std
    bb_lo = bb_mid - 2.0 * bb_std
    bb_width_pct = round(((bb_up - bb_lo) / bb_mid) * 100.0, 1) if bb_mid > 0 else 0.0

    tr = pd.concat([(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1).max(axis=1)
    atr14 = float(tr.rolling(14).mean().iloc[-1])
    avg_vol20 = float(vol.tail(20).mean()) if vol.sum() > 0 else 1.0
    rvol = round(float(vol.iloc[-1]) / avg_vol20, 2) if avg_vol20 > 0 else 1.0
    obv = (np.sign(close.diff().fillna(0.0)) * vol).cumsum()
    obv_rising = bool(len(obv) >= 20 and float(obv.iloc[-1]) > float(obv.iloc[-20]))

    win_hi = float(high.tail(126).max())
    win_lo = float(low.tail(126).min())
    rng = max(0.01, win_hi - win_lo)
    fibs = {
        "0.0% (Swing High)": round(win_hi, 2),
        "23.6% Retracement": round(win_hi - 0.236 * rng, 2),
        "38.2% Retracement": round(win_hi - 0.382 * rng, 2),
        "50.0% Midpoint": round(win_hi - 0.500 * rng, 2),
        "61.8% Golden Pocket": round(win_hi - 0.618 * rng, 2),
        "78.6% Deep Support": round(win_hi - 0.786 * rng, 2),
        "100.0% (Swing Low)": round(win_lo, 2),
    }
    sup1 = round(float(low.tail(20).min()), 2)
    sup2 = round(float(low.tail(63).min()), 2)
    res1 = round(float(high.tail(20).max()), 2)
    res2 = round(win_hi, 2)

    if ltp >= res1 * 0.992 and rvol >= 1.2:
        pattern = "20-Day High Breakout on Volume"
    elif bb_width_pct <= 7.5:
        pattern = "Volatility Squeeze / Tight Consolidation (Breakout Imminent)"
    elif ltp > sma50 and abs(ltp - ema20) / ltp <= 0.02:
        pattern = "Orderly Pullback to 20 EMA inside Uptrend"
    elif ltp < sma50 and rsi14 < 35:
        pattern = "Oversold Mean-Reversion Zone near Support"
    else:
        pattern = "Range-Bound Channel Trading"

    entry_px = round(min(ltp, max(sup1, ltp - 0.4 * atr14)), 2)
    stop_px = round(max(win_lo * 0.98, entry_px - 2.0 * atr14), 2)
    target_px = round(max(res2, entry_px + 4.0 * atr14), 2)
    risk_per_sh = max(0.01, entry_px - stop_px)
    rr_ratio = round((target_px - entry_px) / risk_per_sh, 2)

    score = 0
    score += 2 if ltp > sma200 else -2
    score += 1 if ltp > sma50 else -1
    score += 1 if sma50 > sma200 else -1
    score += 1 if m_val > m_s else -1
    score += 1 if 45 <= rsi14 <= 65 else (-1 if rsi14 > 75 or rsi14 < 30 else 0)
    score += 1 if obv_rising else -1
    rating = "STRONG BUY" if score >= 5 else ("BUY" if score >= 2 else ("HOLD / NEUTRAL" if score >= -1 else ("SELL" if score >= -4 else "STRONG SELL")))

    pos_str = str(params.get("current_position") or "").strip()
    if not pos_str and sym in open_positions:
        p = open_positions[sym]
        pos_str = f"Long {p.get('quantity')} @ ₹{p.get('entry_price')} (GTT SL ₹{p.get('stop_loss')})"
    pos_str = pos_str or "Flat (No current position)"

    ind_rows = [
        ["Daily / Weekly / Monthly Trend", f"{daily_trend} | {weekly_trend} | {monthly_trend}", "Multi-timeframe alignment"],
        ["50 / 100 / 200 DMA", f"₹{sma50:,.1f} / ₹{sma100:,.1f} / ₹{sma200:,.1f}", "Golden Cross" if sma50 > sma200 else "Death Cross"],
        ["RSI (14)", f"{rsi14:.1f}", "Overbought (>70)" if rsi14 > 70 else ("Oversold (<30)" if rsi14 < 30 else "Healthy Momentum")],
        ["MACD (12, 26, 9)", f"{m_val:+.2f} (Sig {m_s:+.2f}, Hist {m_h:+.2f})", "Bullish Crossover" if m_val > m_s else "Bearish Momentum"],
        ["Bollinger Bands (20, 2)", f"₹{bb_lo:,.1f} – ₹{bb_up:,.1f} (Width {bb_width_pct}%)", "Squeeze Alert" if bb_width_pct <= 7.5 else "Normal Volatility"],
        ["Volume & OBV", f"RVOL {rvol:.2f}x | OBV {'Rising' if obv_rising else 'Falling'}", "Accumulation" if obv_rising else "Distribution"],
        ["Support / Resistance", f"S1 ₹{sup1:,.1f}, S2 ₹{sup2:,.1f} | R1 ₹{res1:,.1f}, R2 ₹{res2:,.1f}", pattern],
    ]

    fallback_md = (
        f"### Systematic Quant-Grade Technical Report Card — {clean} (**{rating}**)\n"
        f"- **Position Context:** {pos_str}\n"
        f"- **Multi-Timeframe Trend:** Daily: **{daily_trend}** | Weekly: **{weekly_trend}** | Monthly: **{monthly_trend}**.\n"
        f"- **Active Chart Pattern:** {pattern}.\n"
        f"- **Concrete Trade Plan (LIMIT Orders Only):** Ideal Entry **{_fmt_inr(entry_px, 2)}** | Hard GTT Stop-Loss **{_fmt_inr(stop_px, 2)}** (2× ATR14 = ₹{atr14:.1f}) | Profit Target **{_fmt_inr(target_px, 2)}** | **Reward-to-Risk: {rr_ratio:.2f}:1**."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a senior quantitative trader at Systematic Quant combining technical analysis with statistical models to time entries and exits.",
        (
            f"Produce a Systematic Quant-grade technical report card & trade plan for {clean} (current position: {pos_str}). "
            "Cover: Daily/Weekly/Monthly trend, exact support/resistance prices, 50/100/200 DMA signals, RSI/MACD/Bollinger "
            "in plain English, volume/OBV buyer-vs-seller balance, active chart pattern, Fibonacci bounce zones, ideal entry/SL/target, "
            "R:R ratio, and final Strong Sell to Strong Buy rating."
        ),
        {"symbol": clean, "ltp": ltp, "position": pos_str, "trends": {"daily": daily_trend, "weekly": weekly_trend, "monthly": monthly_trend}, "sma50": round(sma50, 2), "sma100": round(sma100, 2), "sma200": round(sma200, 2), "rsi14": round(rsi14, 1), "macd": {"line": round(m_val, 2), "signal": round(m_s, 2), "hist": round(m_h, 2)}, "bollinger": {"low": round(bb_lo, 2), "mid": round(bb_mid, 2), "high": round(bb_up, 2), "width_pct": bb_width_pct}, "rvol": rvol, "obv_rising": obv_rising, "pattern": pattern, "fibs": fibs, "trade_plan": {"entry": entry_px, "stop_loss": stop_px, "target": target_px, "rr_ratio": rr_ratio, "rating": rating}},
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "citadel_technical",
        "title": f"06. Systematic Quant-Grade Technical Analysis — {clean}",
        "subtitle": f"LTP {_fmt_inr(ltp, 2)} • Pattern: {pattern}",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Confidence Rating", "value": rating, "sub": f"Score {score:+d} / +7", "tone": "ok" if "BUY" in rating else ("off" if "SELL" in rating else "warn")},
            {"label": "Ideal Entry / Target", "value": f"{_fmt_inr(entry_px, 1)} → {_fmt_inr(target_px, 1)}", "sub": f"Stop-Loss {_fmt_inr(stop_px, 1)}", "tone": "ok"},
            {"label": "Risk-to-Reward", "value": f"{rr_ratio:.2f} : 1", "sub": f"ATR(14): ₹{atr14:.1f}", "tone": "ok" if rr_ratio >= 2.0 else "warn"},
            {"label": "RSI (14) / RVOL", "value": f"{rsi14:.1f} / {rvol:.2f}x", "sub": "Accumulation" if obv_rising else "Distribution", "tone": "neutral"},
        ],
        "tables": [
            {"title": "Quantitative Technical Indicator Report Card", "columns": ["Indicator", "Live Reading", "Signal"], "rows": ind_rows},
            {"title": "6-Month Swing Fibonacci Retracement & Bounce Zones", "columns": ["Fibonacci Level", "Price (₹)", "Distance from LTP"], "rows": [[k, f"₹{v:,.2f}", f"{((v - ltp) / ltp) * 100.0:+.1f}%"] for k, v in fibs.items()]},
        ],
        "report_markdown": report_md,
        "context_packet": {"symbol": clean, "ltp": ltp, "rating": rating, "entry": entry_px, "stop": stop_px, "target": target_px, "fibs": fibs},
        "follow_up_prompts": [
            "What exact price breakdown invalidates this setup?",
            "How should I trail my stop-loss once it hits 1.5R profit?",
            "Is the volume confirming institutional accumulation or a fakeout?",
        ],
    }


# =====================================================================
# 07. INCOME & DIVIDEND COMPOUNDING PLAN
# =====================================================================
def run_harvard_dividend(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    amount_inr = _parse_float(params.get("amount_inr"), 2500000)
    monthly_goal = _parse_float(params.get("monthly_income_goal_inr"), 10000)
    account_type = str(params.get("account_type") or "Individual Demat (India)").strip()
    tax_slab = _parse_float(params.get("tax_bracket_pct"), 30.0)

    syms = [f"{c}.NS" for c, _, _, _ in NSE_DIVIDEND_UNIVERSE[:18]]
    funds = _fetch_fundamentals_batch(syms, offline=offline)

    picks: List[Dict[str, Any]] = []
    for clean, sec, consec_yrs, fb_yield in NSE_DIVIDEND_UNIVERSE[:18]:
        ns = f"{clean}.NS"
        f = funds.get(ns, {})
        dy = f.get("dividend_yield_pct")
        if dy is None or dy <= 0:
            dy = fb_yield
        de = f.get("debt_to_equity")
        roe = f.get("roe_pct") or 15.0
        pe = f.get("trailing_pe") or 18.0
        est_payout = round(min(115.0, max(15.0, dy * pe)), 1) if pe > 0 else 45.0
        safety = 7.0
        if de is not None and de <= 0.35:
            safety += 1.5
        elif de is not None and de > 1.0:
            safety -= 2.0
        if est_payout > 85.0:
            safety -= 2.0
        elif est_payout <= 55.0:
            safety += 1.0
        if roe >= 16.0:
            safety += 0.8
        if consec_yrs >= 12:
            safety += 0.7
        safety_int = max(1, min(10, int(round(safety))))
        payout_flag = "Unsustainable (>85%)" if est_payout > 85 else ("Watch (70-85%)" if est_payout > 70 else "Sustainable")
        div_g5 = round(min(12.0, max(4.0, (f.get("profit_cagr_5y_pct") or 8.0) * 0.6)), 1)
        picks.append({
            "symbol": clean, "name": f.get("name") or clean, "sector": sec,
            "yield_pct": round(float(dy), 2), "safety_score": safety_int, "consec_years": consec_yrs,
            "est_payout_pct": est_payout, "payout_flag": payout_flag, "div_growth_5y_pct": div_g5,
            "debt_to_equity": de,
        })

    picks.sort(key=lambda x: (-x["safety_score"], -x["yield_pct"]))
    n = len(picks)
    w_each = 100.0 / n
    blended_yield = round(sum(p["yield_pct"] for p in picks) / n, 2)
    avg_div_growth = round(sum(p["div_growth_5y_pct"] for p in picks) / n, 1)
    gross_annual = amount_inr * (blended_yield / 100.0)
    net_annual = gross_annual * (1.0 - tax_slab / 100.0)
    net_monthly = net_annual / 12.0
    required_corpus = (monthly_goal * 12.0) / max(0.005, (blended_yield / 100.0) * (1.0 - tax_slab / 100.0))

    drip_rows: List[List[str]] = []
    corpus = amount_inr
    cur_y = blended_yield / 100.0
    for yr in range(1, 11):
        gross_d = corpus * cur_y
        net_d = gross_d * (1.0 - tax_slab / 100.0)
        corpus = corpus * 1.06 + net_d
        cur_y = cur_y * (1.0 + (avg_div_growth - 6.0) / 100.0)
        if yr in (1, 2, 3, 5, 7, 10):
            drip_rows.append([f"Year {yr}", _fmt_inr(corpus), _fmt_inr(gross_d), _fmt_inr(net_d), _fmt_inr(net_d / 12.0)])

    sec_counts: Dict[str, int] = {}
    for p in picks:
        sec_counts[p["sector"]] = sec_counts.get(p["sector"], 0) + 1
    sec_summary = ", ".join(f"{k} {round(v/n*100)}%" for k, v in sorted(sec_counts.items(), key=lambda x: -x[1]))

    fallback_md = (
        f"### Endowment Income-Style NSE Dividend Blueprint\n"
        f"- **Income Projection ({_fmt_inr(amount_inr)} deployed):** Blended gross yield **{blended_yield:.2f}%** → Gross **{_fmt_inr(gross_annual)}/yr** | Post-tax ({tax_slab:.0f}% slab) **{_fmt_inr(net_annual)}/yr ({_fmt_inr(net_monthly)}/month)**.\n"
        f"- **Goal Gap Check:** To hit **{_fmt_inr(monthly_goal)}/month** post-tax at {blended_yield:.2f}% yield & {tax_slab:.0f}% slab requires ≈ **{_fmt_inr(required_corpus)}**.\n"
        f"- **Sector Diversification:** {sec_summary} (cap Energy/PSUs at ≤35% combined).\n"
        f"- **Indian Dividend Tax Rules ({account_type}):** Dividends are taxed at your marginal slab ({tax_slab:.0f}%); companies deduct **10% TDS** when annual dividend from a single stock exceeds ₹5,000 (claimable in ITR)."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as the chief investment strategist for Endowment's endowment specializing in reliable Indian NSE dividend-income portfolios.",
        (
            f"Build a complete dividend portfolio blueprint for {_fmt_inr(amount_inr)} targeting {_fmt_inr(monthly_goal)}/month "
            f"in {account_type} at the {tax_slab:.0f}% slab. Cover all 18 picks ranked safest-to-aggressive, safety scores, "
            "payout sustainability flags, sector diversification, 5-year dividend growth, 10-year DRIP compounding, and Indian dividend tax/TDS."
        ),
        {"amount_inr": amount_inr, "monthly_goal_inr": monthly_goal, "tax_slab_pct": tax_slab, "blended_yield_pct": blended_yield, "net_monthly_inr": round(net_monthly, 0), "required_corpus_inr": round(required_corpus, 0), "picks": picks, "drip_10y": drip_rows},
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "harvard_dividend",
        "title": "07. Endowment Income Dividend Income Plan",
        "subtitle": f"{n} NSE Income Stocks • {_fmt_inr(amount_inr)} • {tax_slab:.0f}% Tax Slab",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Blended Gross Yield", "value": f"{blended_yield:.2f}%", "sub": f"Gross {_fmt_inr(gross_annual)}/yr", "tone": "ok"},
            {"label": "Est. Post-Tax Monthly", "value": _fmt_inr(net_monthly), "sub": f"Goal: {_fmt_inr(monthly_goal)}/mo", "tone": "ok" if net_monthly >= monthly_goal else "warn"},
            {"label": "5Y Avg Div Growth", "value": f"+{avg_div_growth:.1f}%/yr", "sub": "Compounding income", "tone": "ok"},
            {"label": "Year-10 DRIP Monthly", "value": drip_rows[-1][4] if drip_rows else "—", "sub": f"Corpus {drip_rows[-1][1] if drip_rows else '—'}", "tone": "ok"},
        ],
        "tables": [
            {
                "title": "18 NSE Dividend Picks Ranked Safest → Most Aggressive",
                "columns": ["Rank", "Ticker", "Sector", "Yield %", "Safety (1-10)", "Consec. Yrs", "Est. Payout", "Status", "5Y Div Gr", "Est. Annual (₹)"],
                "rows": [
                    [f"#{i+1}", p["symbol"], p["sector"], f"{p['yield_pct']:.2f}%", f"{p['safety_score']}/10", f"{p['consec_years']}+ yrs", f"{p['est_payout_pct']:.0f}%", p["payout_flag"], f"+{p['div_growth_5y_pct']}%", _fmt_inr((amount_inr * w_each / 100.0) * p["yield_pct"] / 100.0)]
                    for i, p in enumerate(picks)
                ],
            },
            {
                "title": "10-Year DRIP Reinvestment Projection (Post-Tax Dividends Reinvested)",
                "columns": ["Milestone", "Projected Corpus", "Gross Annual Div", "Post-Tax Annual Div", "Post-Tax Monthly"],
                "rows": drip_rows,
            },
        ],
        "report_markdown": report_md,
        "context_packet": {"blended_yield": blended_yield, "net_monthly": net_monthly, "picks": picks[:10]},
        "follow_up_prompts": [
            "Which 2 high-yield stocks here are potential dividend traps I should avoid?",
            "How can I combine REITs (Embassy/Mindspace) to boost yield safely?",
            "Build a quarterly dividend payout calendar from these top picks.",
        ],
    }


# =====================================================================
# 08. BAIN-STYLE COMPETITIVE ANALYSIS
# =====================================================================
def run_bain_competitive(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    sector_q = str(params.get("sector") or "IT").strip()
    q_lo = sector_q.lower()
    peers: List[str] = []
    for clean, (_, sec) in NSE_TICKER_DIRECTORY.items():
        if sec == "ETF":
            continue
        if q_lo in sec.lower() or sec.lower() in q_lo:
            peers.append(f"{clean}.NS")
    if not peers:
        peers = ["TCS.NS", "INFY.NS", "HCLTECH.NS", "WIPRO.NS", "TECHM.NS", "LTIM.NS"]
    peers = peers[:7]

    data = fetch_data_fn(peers, 365)
    funds = _fetch_fundamentals_batch(peers, offline=offline)

    rows_data: List[Dict[str, Any]] = []
    for sym in peers:
        clean = sym.replace(".NS", "")
        f = funds.get(sym, {})
        df = data.get(sym)
        mech = compute_ticker_mechanics(sym, df).to_dict() if df is not None else None
        moat = _estimate_moat(f)
        roe = f.get("roe_pct") or 0.0
        roce = f.get("roce_pct") or roe
        opm = f.get("operating_margin_pct") or 0.0
        g3 = f.get("sales_cagr_3y_pct") if f.get("sales_cagr_3y_pct") is not None else (f.get("revenue_growth_pct") or 0.0)
        de = f.get("debt_to_equity") or 0.0
        score = round(roce * 0.4 + opm * 0.3 + g3 * 0.5 - de * 6.0 + (mech["rs_63d_pct"] * 0.25 if mech else 0.0), 1)
        rows_data.append({
            "symbol": clean, "name": f.get("name") or NSE_TICKER_DIRECTORY.get(clean, (clean, sector_q))[0],
            "mcap_cr": f.get("market_cap_cr"), "ltp": mech["ltp"] if mech else None,
            "pe": f.get("trailing_pe"), "opm_pct": f.get("operating_margin_pct"),
            "pm_pct": f.get("profit_margin_pct"), "roe_pct": f.get("roe_pct"), "roce_pct": f.get("roce_pct"),
            "sales_cagr_3y": g3, "de": f.get("debt_to_equity"), "moat": moat,
            "rs_63d": mech["rs_63d_pct"] if mech else None, "bain_score": score,
        })

    rows_data.sort(key=lambda x: x["bain_score"], reverse=True)
    winner = rows_data[0]
    runner_up = rows_data[1] if len(rows_data) > 1 else winner

    fallback_md = (
        f"### Competitive Moat Competitive Strategy Summary — {sector_q} Sector\n"
        f"- **Single Best Pick:** **{winner['symbol']} ({winner['name']})** — Moat: **{winner['moat']}** | ROCE {_fmt_pct(winner['roce_pct'])} | OPM {_fmt_pct(winner['opm_pct'])} | 3Y Sales CAGR {_fmt_pct(winner['sales_cagr_3y'], True)} | D/E {_fmt_num(winner['de'], 2)}.\n"
        f"- **Runner-Up Challenger:** **{runner_up['symbol']} ({runner_up['name']})** — ROCE {_fmt_pct(runner_up['roce_pct'])} | OPM {_fmt_pct(runner_up['opm_pct'])}.\n\n"
        f"### Top-2 SWOT Snapshot & 12-Month Catalysts\n"
        f"- **{winner['symbol']} Strengths:** Superior capital allocation (ROCE/ROE leadership), margin resilience, and balance-sheet headroom.\n"
        f"- **Sector Threats:** Pricing/margin pressure, regulatory shifts, global macro slowdown, and technological disruption.\n"
        f"- **12-Month Catalysts:** Operating leverage from demand recovery, market-share gains over weaker peers, and earnings upgrades."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a senior partner at Competitive Moat running a competitive strategy analysis for an institutional fund in India.",
        (
            f"Map the NSE {sector_q} sector competitive landscape across these {len(rows_data)} peers. Cover: "
            "1) Top competitors & market cap, 2) Revenue growth & profit margins side-by-side, 3) Moat analysis (brand, cost, "
            "network effects, switching costs), 4) 3-year market share trends, 5) Management capital allocation quality (ROCE/ROE), "
            "6) Innovation/capex pipeline, 7) Biggest sector threats, 8) SWOT for top 2 companies, 9) Single best pick with rationale, "
            "and 10) 12-month catalysts."
        ),
        {"sector": sector_q, "competitors": rows_data, "top_pick": winner["symbol"], "runner_up": runner_up["symbol"]},
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "bain_competitive",
        "title": f"08. Competitive Moat-Style Competitive Analysis — {sector_q}",
        "subtitle": f"Top {len(rows_data)} NSE Peers • Single Best Pick: {winner['symbol']}",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Single Best Pick", "value": winner["symbol"], "sub": f"Moat: {winner['moat']} | Score {winner['bain_score']}", "tone": "ok"},
            {"label": "Winner ROCE / OPM", "value": f"{_fmt_pct(winner['roce_pct'])} / {_fmt_pct(winner['opm_pct'])}", "sub": f"P/E {_fmt_num(winner['pe'], 1, 'x')}", "tone": "ok"},
            {"label": "Runner-Up", "value": runner_up["symbol"], "sub": f"ROCE {_fmt_pct(runner_up['roce_pct'])} | Score {runner_up['bain_score']}", "tone": "neutral"},
            {"label": "Peers Mapped", "value": f"{len(rows_data)} Stocks", "sub": f"NSE {sector_q} leaders", "tone": "neutral"},
        ],
        "tables": [
            {
                "title": f"NSE {sector_q} Competitive Landscape — Side-by-Side Matrix",
                "columns": ["Rank", "Ticker", "Mkt Cap (₹ Cr)", "LTP", "P/E", "OPM %", "Net Margin", "ROCE %", "3Y Growth", "Moat"],
                "rows": [
                    [f"#{i+1}", r["symbol"], f"₹{r['mcap_cr']:,.0f}" if r["mcap_cr"] else "—", _fmt_inr(r["ltp"], 1), _fmt_num(r["pe"], 1, "x"), _fmt_pct(r["opm_pct"]), _fmt_pct(r["pm_pct"]), _fmt_pct(r["roce_pct"]), _fmt_pct(r["sales_cagr_3y"], True), r["moat"]]
                    for i, r in enumerate(rows_data)
                ],
            }
        ],
        "report_markdown": report_md,
        "context_packet": {"sector": sector_q, "competitors": rows_data, "winner": winner},
        "follow_up_prompts": [
            f"Give a deeper bear case against {winner['symbol']} vs {runner_up['symbol']}.",
            f"Which mid-cap disruptor could steal market share in Indian {sector_q}?",
            "Which company has the widest switching-cost moat?",
        ],
    }


# =====================================================================
# 09. RENAISSANCE-STYLE PATTERN FINDER
# =====================================================================
def run_renaissance_patterns(
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    sym = normalize_nse_symbol(str(params.get("symbol") or "HDFCBANK"))
    if not sym:
        return {"ok": False, "error": "Enter a valid NSE ticker symbol."}
    clean = sym.replace(".NS", "")
    period = str(params.get("period") or "3Y").upper()
    lb_days = 1850 if "5" in period else (1120 if "3" in period else 380)

    data = fetch_data_fn([sym, "NIFTYBEES.NS"], lb_days)
    df = data.get(sym)
    if df is None or len(df) < 60:
        return {"ok": False, "error": f"Insufficient historical data for {sym}."}

    close = df["Close"].astype(float)
    vol = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(0.0, index=df.index)
    rets = close.pct_change().dropna()
    fund = fetch_screener_fundamentals(sym, include_tables=True) if not offline else None
    if not fund:
        fund = fetch_fundamentals(sym, offline=offline)

    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    try:
        m_close = close.resample("ME").last().dropna()
        m_rets = m_close.pct_change().dropna() * 100.0
    except Exception:
        m_rets = pd.Series(dtype=float)

    month_stats: List[Dict[str, Any]] = []
    if len(m_rets) >= 6:
        for m_num in range(1, 13):
            sub = m_rets[m_rets.index.month == m_num]
            if len(sub) > 0:
                month_stats.append({
                    "month": month_names[m_num - 1], "samples": int(len(sub)),
                    "avg_ret": round(float(sub.mean()), 2), "win_rate": round(float((sub > 0).mean() * 100.0), 0),
                })
    best_month = max(month_stats, key=lambda x: x["avg_ret"]) if month_stats else {"month": "N/A", "avg_ret": 0.0, "win_rate": 0}
    worst_month = min(month_stats, key=lambda x: x["avg_ret"]) if month_stats else {"month": "N/A", "avg_ret": 0.0, "win_rate": 0}

    dow_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    dow_rows: List[List[str]] = []
    best_dow = ("N/A", 0.0)
    for d_idx, d_name in enumerate(dow_names):
        sub = rets[rets.index.day_of_week == d_idx] * 100.0
        if len(sub) > 0:
            avg_d = round(float(sub.mean()), 3)
            wr_d = round(float((sub > 0).mean() * 100.0), 1)
            dow_rows.append([d_name, str(len(sub)), f"{avg_d:+.3f}%", f"{wr_d:.1f}%", "Positive Edge" if avg_d > 0.05 else ("Drag" if avg_d < -0.05 else "Neutral")])
            if avg_d > best_dow[1]:
                best_dow = (d_name, avg_d)

    ann_ret = float(rets.mean() * 252 * 100.0)
    ann_vol = float(rets.std() * math.sqrt(252) * 100.0)
    sharpe = round((ann_ret - 6.5) / max(0.1, ann_vol), 2)
    max_dd = round(float(((close / close.cummax()) - 1.0).min() * 100.0), 1)
    autocorr_1d = round(float(rets.autocorr(lag=1)), 3) if len(rets) > 20 else 0.0
    regime_edge = "Mean-Reverting (buy dips)" if autocorr_1d < -0.04 else ("Momentum-Persistent (buy breakouts)" if autocorr_1d > 0.04 else "Random-Walk / Event-Driven")
    rvol_series = vol / vol.rolling(20).mean().replace(0, np.nan)
    unusual_vol_days = int((rvol_series.tail(63) >= 2.0).sum()) if vol.sum() > 0 else 0

    sh = fund.get("shareholding_summary") or {}
    sh_rows = [[k.title()] + [str(v) for v in vals[-4:]] for k, vals in sh.items() if isinstance(vals, list) and vals]

    tables = [
        {
            "title": f"{clean} — Calendar Month Seasonality ({period})",
            "columns": ["Month", "Obs", "Avg Return", "Win Rate %", "Bias"],
            "rows": [[m["month"], str(m["samples"]), f"{m['avg_ret']:+.2f}%", f"{m['win_rate']:.0f}%", "Bullish" if m["avg_ret"] > 1.0 else ("Weak" if m["avg_ret"] < -0.5 else "Neutral")] for m in month_stats],
        },
        {
            "title": f"{clean} — Day-of-Week Return & Win-Rate Pattern ({period})",
            "columns": ["Day", "Sessions", "Avg Daily Return", "Win Rate %", "Signal"],
            "rows": dow_rows,
        },
    ]
    if sh_rows:
        nc = max(len(r) for r in sh_rows) - 1
        tables.append({"title": "Institutional & Promoter Shareholding Trend (Screener.in)", "columns": ["Holder"] + [f"Q-{nc-i}" for i in range(nc)], "rows": [r + ["—"] * (nc + 1 - len(r)) for r in sh_rows]})

    fallback_md = (
        f"### Statistical Quant Quantitative Pattern Memo — {clean} ({period}, {len(rets)} trading days)\n"
        f"- **Statistical Edge Profile:** Annualized Return **{ann_ret:+.1f}%** | Vol **{ann_vol:.1f}%** | Sharpe (vs 6.5% Rf) **{sharpe:.2f}** | Max DD **{max_dd:.1f}%**.\n"
        f"- **Microstructure Behavior:** 1-Day Return Autocorrelation = **{autocorr_1d:+.3f}** → **{regime_edge}**.\n"
        f"- **Seasonality Anomaly:** Historically strongest in **{best_month['month']} ({best_month['avg_ret']:+.2f}%, {best_month['win_rate']:.0f}% win rate)** and weakest in **{worst_month['month']} ({worst_month['avg_ret']:+.2f}%)**.\n"
        f"- **Day-of-Week & Activity:** Best weekday is **{best_dow[0]} ({best_dow[1]:+.3f}%/day)**; **{unusual_vol_days}** unusual volume spikes (≥2× 20D avg) in the last quarter.\n"
        f"- **Macro & Flows Note:** Watch FII/DII shareholding shifts above plus RBI MPC / US Fed FOMC & CPI release volatility windows."
    )

    report_md, src = _synthesize_with_llm(
        brain,
        "Act as a quantitative researcher at Statistical Quant finding statistical edges and anomalies in Indian NSE stocks.",
        (
            f"Write a quantitative pattern-finding research memo for {clean} ({period}) covering: "
            "1) Best & worst calendar months, 2) Day-of-week edges, 3) Sensitivity to RBI/Fed & CPI macro releases, "
            "4) Promoter/FII/DII institutional flow trends, 5) Unusual volume/squeeze signals, 6) Pre/post-earnings drift behavior, "
            "7) Sector rotation dynamics, and 8) Summary of the actionable statistical edge."
        ),
        {"symbol": clean, "period": period, "sessions": len(rets), "ann_ret_pct": round(ann_ret, 1), "ann_vol_pct": round(ann_vol, 1), "sharpe": sharpe, "max_dd_pct": max_dd, "autocorr_1d": autocorr_1d, "regime_edge": regime_edge, "best_month": best_month, "worst_month": worst_month, "best_dow": best_dow, "unusual_vol_days_63d": unusual_vol_days, "month_stats": month_stats, "shareholding": sh},
        fallback_md,
    )

    return {
        "ok": True,
        "playbook_id": "renaissance_patterns",
        "title": f"09. Statistical Quant Pattern Finder — {clean} ({period})",
        "subtitle": f"{len(rets)} Trading Days • Behavior: {regime_edge}",
        "source": src,
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "headline_kpis": [
            {"label": "Best / Worst Month", "value": f"{best_month['month']} / {worst_month['month']}", "sub": f"{best_month['avg_ret']:+.1f}% vs {worst_month['avg_ret']:+.1f}%", "tone": "ok"},
            {"label": "Sharpe / Max DD", "value": f"{sharpe:.2f} / {max_dd:.1f}%", "sub": f"Ann. Ret {ann_ret:+.1f}%", "tone": "ok" if sharpe >= 0.6 else "warn"},
            {"label": "1D Autocorrelation", "value": f"{autocorr_1d:+.3f}", "sub": regime_edge, "tone": "neutral"},
            {"label": "Volume Spikes (63D)", "value": f"{unusual_vol_days} Days", "sub": "RVOL ≥ 2.0x sessions", "tone": "warn" if unusual_vol_days >= 5 else "ok"},
        ],
        "tables": tables,
        "report_markdown": report_md,
        "context_packet": {"symbol": clean, "period": period, "sharpe": sharpe, "best_month": best_month, "worst_month": worst_month, "regime_edge": regime_edge},
        "follow_up_prompts": [
            "How can I turn this seasonality & autocorrelation edge into a concrete entry rule?",
            "Are FIIs accumulating or distributing based on the shareholding trend?",
            "Should I trade this stock as a mean-reversion pullback or a breakout?",
        ],
    }


def run_playbook(
    playbook_id: str,
    params: Dict[str, Any],
    cfg: Dict[str, Any],
    open_positions: Dict[str, Dict[str, Any]],
    ecal: Optional[EarningsCalendar],
    fetch_data_fn: Callable[[List[str], int], Dict[str, pd.DataFrame]],
    brain: LocalLLMBrain,
    offline: bool = False,
    synced_portfolio: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Dispatch any of the 9 institutional research playbooks."""
    pid = str(playbook_id or "").strip().lower()
    merged_positions = dict(open_positions or {})
    for h in (synced_portfolio or {}).get("indian_equities") or []:
        ns = normalize_nse_symbol(str(h.get("nse_symbol") or h.get("symbol") or ""))
        if ns and ns not in merged_positions:
            merged_positions[ns] = {
                "quantity": float(h.get("qty") or 0),
                "entry_price": float(h.get("avg_price") or h.get("ltp") or 0),
                "source": "tickertape",
            }
    if pid == "goldman_screener":
        return run_goldman_screener(params, cfg, fetch_data_fn, brain, offline=offline)
    if pid == "morgan_dcf":
        return run_morgan_dcf(params, cfg, fetch_data_fn, brain, offline=offline)
    if pid == "bridgewater_risk":
        return run_bridgewater_risk(
            params, cfg, open_positions, fetch_data_fn, brain, offline=offline, synced_portfolio=synced_portfolio
        )
    if pid == "jpmorgan_earnings":
        return run_jpmorgan_earnings(params, cfg, ecal, fetch_data_fn, brain, offline=offline)
    if pid == "blackrock_portfolio":
        return run_blackrock_portfolio(params, cfg, brain)
    if pid == "citadel_technical":
        return run_citadel_technical(params, cfg, merged_positions, fetch_data_fn, brain)
    if pid == "harvard_dividend":
        return run_harvard_dividend(params, cfg, brain, offline=offline)
    if pid == "bain_competitive":
        return run_bain_competitive(params, cfg, fetch_data_fn, brain, offline=offline)
    if pid == "renaissance_patterns":
        return run_renaissance_patterns(params, cfg, fetch_data_fn, brain, offline=offline)
    return {"ok": False, "error": f"Unknown playbook_id: {playbook_id}"}


def run_playbook_followup(
    session: Dict[str, Any],
    question: str,
    brain: LocalLLMBrain,
) -> str:
    """Multi-turn follow-up discussion grounded in the active playbook's verified data packet and report."""
    q = (question or "").strip()
    if not q:
        return "Please enter a follow-up question."
    if not brain.enabled:
        return (
            f"AI Analyst is currently disabled. Your active report ({session.get('title', 'Playbook')}) "
            f"was generated deterministically. Enable AI Analyst in Settings to debate '{q}' interactively."
        )
    messages: List[Dict[str, str]] = [
        {
            "role": "system",
            "content": (
                f"You are continuing an institutional investment advisory discussion on '{session.get('title', 'Research Memo')}'. "
                "Ground every figure strictly in the verified JSON context packet and prior report. Answer concisely and directly."
            ),
        },
        {
            "role": "user",
            "content": f"CONTEXT PACKET:\n{json.dumps(session.get('context_packet', {}), default=str)}\n\nINITIAL REPORT:\n{session.get('report_markdown', '')[:3500]}",
        },
        {"role": "assistant", "content": "Understood. I have the full quantitative context and report. Ready for your follow-up."},
    ]
    for h in session.get("history", [])[-8:]:
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": q})
    try:
        return brain._chat(messages).strip()
    except Exception as exc:
        return f"AI Analyst unavailable ({exc})."


# =====================================================================
# AUTOMATIC INSTITUTIONAL INTELLIGENCE LAYER (ZERO-CLICK EMBEDDING)
# =====================================================================
def compute_auto_stock_intelligence(
    symbol: str,
    df: Optional[pd.DataFrame],
    fund: Optional[Dict[str, Any]],
    nifty_df: Optional[pd.DataFrame] = None,
    earnings_info: Optional[Dict[str, Any]] = None,
    open_positions: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Fast (~20ms), pure-quant institutional synthesis applied automatically to any NSE ticker.

    Runs core quantitative models from Playbooks 01 (Fundamental Moat/Risk), 02 (Intrinsic DCF),
    04 (Pre-Earnings Catalyst), 06 (Systematic Quant Technicals), and 09 (Statistical Quant Patterns) on already-fetched
    OHLCV and fundamentals data with zero extra network or LLM calls.
    """
    sym = normalize_nse_symbol(symbol)
    clean = sym.replace(".NS", "")
    f = fund or {}
    mech_obj = compute_ticker_mechanics(sym, df) if (df is not None and len(df) >= 20) else None
    mech = mech_obj.to_dict() if mech_obj else None
    ltp = float(mech["ltp"]) if mech else None

    # 1. Institutional Equity Quality, Moat & Risk Score
    moat = _estimate_moat(f)
    risk_score, risk_reason = _compute_risk_score(f, mech, df)
    dy = f.get("dividend_yield_pct")
    de = f.get("debt_to_equity")
    roe = f.get("roe_pct")
    div_sust = (
        "High"
        if (dy and dy > 0 and (de is None or de < 0.5) and (roe or 0) >= 14)
        else ("Moderate" if (dy and dy > 0) else "Reinvesting")
    )

    # 2. Intrinsic DCF Valuation (India CAPM WACC + Blended Perpetuity/Exit-Multiple)
    dcf: Dict[str, Any] = {
        "intrinsic_value": None,
        "upside_pct": None,
        "verdict": "UNAVAILABLE",
        "wacc_pct": None,
    }
    if ltp and ltp > 0:
        mcap_cr = f.get("market_cap_cr") or 150000.0
        shares_cr = mcap_cr / ltp
        pe = f.get("trailing_pe") or 22.0
        net_profit_cr = (mcap_cr / pe) if (pe and pe > 0) else (mcap_cr * 0.045)
        pm_pct = f.get("profit_margin_pct") or 14.0
        opm_pct = f.get("operating_margin_pct") or max(pm_pct * 1.35, 18.0)
        base_rev_cr = (net_profit_cr / (pm_pct / 100.0)) if pm_pct > 1.0 else (net_profit_cr * 7.0)
        de_val = de if de is not None else 0.2

        beta = f.get("beta")
        if beta is None and df is not None and nifty_df is not None and len(df) >= 60 and len(nifty_df) >= 60:
            r_s = df["Close"].pct_change().dropna().tail(252)
            r_m = nifty_df["Close"].pct_change().dropna().tail(252)
            al = pd.concat([r_s, r_m], axis=1).dropna()
            if len(al) >= 30 and al.iloc[:, 1].var() > 0:
                beta = float(al.iloc[:, 0].cov(al.iloc[:, 1]) / al.iloc[:, 1].var())
        beta = max(0.55, min(1.85, float(beta or 0.95)))
        ke = 7.0 + beta * 5.5
        kd_at = 8.5 * (1.0 - 0.2517)
        w_d = de_val / (1.0 + de_val) if de_val > 0 else 0.0
        wacc = round((1.0 - w_d) * ke + w_d * kd_at, 2)
        tg = 5.0
        hist_g = f.get("sales_cagr_5y_pct") or f.get("sales_cagr_3y_pct") or f.get("revenue_growth_pct") or 11.0
        g1 = max(4.0, min(26.0, float(hist_g)))
        growth_path = [g1 - (g1 - 7.5) * (i / 4.0) for i in range(5)]
        fcf_conv = 0.72 if opm_pct >= 18 else 0.60
        rev = base_rev_cr
        pv_fcfs = 0.0
        yr5_fcf = 0.0
        yr5_ebit = 0.0
        for yr in range(1, 6):
            rev *= 1.0 + growth_path[yr - 1] / 100.0
            ebit = rev * (opm_pct / 100.0)
            fcf = ebit * (1.0 - 0.2517) * fcf_conv
            pv_fcfs += fcf / ((1.0 + wacc / 100.0) ** yr)
            yr5_fcf, yr5_ebit = fcf, ebit
        net_debt_cr = mcap_cr * min(0.5, max(0.0, de_val * 0.25))
        tv_perp = yr5_fcf * (1.0 + tg / 100.0) / max(0.015, (wacc - tg) / 100.0)
        iv_perp = max(0.0, (pv_fcfs + tv_perp / ((1.0 + wacc / 100.0) ** 5) - net_debt_cr) / shares_cr)
        exit_mult = min(22.0, max(10.0, pe * 0.65))
        iv_mult = max(0.0, (pv_fcfs + (yr5_ebit * exit_mult) / ((1.0 + wacc / 100.0) ** 5) - net_debt_cr) / shares_cr)
        blended_iv = round((iv_perp + iv_mult) / 2.0, 1)
        upside = round(((blended_iv - ltp) / ltp) * 100.0, 1)
        verdict = "UNDERVALUED" if upside >= 12.0 else ("OVERVALUED" if upside <= -12.0 else "FAIRLY VALUED")
        dcf = {
            "intrinsic_value": blended_iv,
            "upside_pct": upside,
            "verdict": verdict,
            "wacc_pct": wacc,
            "beta": round(beta, 2),
        }

    # 3. Systematic Quant Quantitative Technicals
    tech: Dict[str, Any] = {
        "rating": "NEUTRAL",
        "pattern": "Insufficient data",
        "entry": ltp,
        "stop_loss": None,
        "target": None,
        "rr_ratio": None,
        "daily_trend": "UNKNOWN",
        "weekly_trend": "UNKNOWN",
    }
    if df is not None and len(df) >= 60 and ltp and ltp > 0:
        close = df["Close"].astype(float)
        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        vol = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(0.0, index=df.index)
        sma50 = float(close.rolling(50).mean().iloc[-1])
        sma200 = float(close.rolling(min(200, len(close))).mean().iloc[-1])
        ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
        daily_trend = "BULLISH" if ltp > sma50 > sma200 else ("BEARISH" if ltp < sma50 < sma200 else "MIXED")
        try:
            wk = close.resample("W").last().dropna()
        except Exception:
            wk = close.iloc[::5]
        if len(wk) >= 12:
            w_f = float(wk.ewm(span=8, adjust=False).mean().iloc[-1])
            w_s = float(wk.ewm(span=21, adjust=False).mean().iloc[-1])
            weekly_trend = "BULLISH" if float(wk.iloc[-1]) > w_f > w_s else ("BEARISH" if float(wk.iloc[-1]) < w_f < w_s else "MIXED")
        else:
            weekly_trend = daily_trend

        rsi14 = float(mech["rsi14"]) if mech else 50.0
        macd_series = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
        macd_l = float(macd_series.iloc[-1])
        macd_s = float(macd_series.ewm(span=9, adjust=False).mean().iloc[-1])
        bb_mid = float(close.rolling(20).mean().iloc[-1])
        bb_std = float(close.rolling(20).std().iloc[-1])
        bb_w = ((4.0 * bb_std) / bb_mid * 100.0) if bb_mid > 0 else 10.0
        atr14 = float(mech["atr14"]) if mech else (ltp * 0.02)
        rvol = float(mech["rvol"]) if mech else 1.0
        obv = (np.sign(close.diff().fillna(0.0)) * vol).cumsum()
        obv_rising = bool(len(obv) >= 20 and float(obv.iloc[-1]) > float(obv.iloc[-20]))
        sup1 = float(low.tail(20).min())
        res1 = float(high.tail(20).max())
        win_hi = float(high.tail(126).max())
        win_lo = float(low.tail(126).min())

        if ltp >= res1 * 0.992 and rvol >= 1.2:
            pattern = "20D Breakout on Volume"
        elif bb_w <= 7.5:
            pattern = "Volatility Squeeze"
        elif ltp > sma50 and abs(ltp - ema20) / ltp <= 0.02:
            pattern = "20-EMA Uptrend Pullback"
        elif ltp < sma50 and rsi14 < 35:
            pattern = "Oversold Support Bounce"
        else:
            pattern = "Range Consolidation"

        entry_px = round(min(ltp, max(sup1, ltp - 0.4 * atr14)), 1)
        stop_px = round(max(win_lo * 0.98, entry_px - 2.0 * atr14), 1)
        target_px = round(max(win_hi, entry_px + 4.0 * atr14), 1)
        rr = round((target_px - entry_px) / max(0.01, entry_px - stop_px), 2)

        t_sc = (2 if ltp > sma200 else -2) + (1 if ltp > sma50 else -1) + (1 if sma50 > sma200 else -1)
        t_sc += (1 if macd_l > macd_s else -1) + (1 if 45 <= rsi14 <= 65 else (-1 if rsi14 > 75 or rsi14 < 30 else 0)) + (1 if obv_rising else -1)
        rating = "STRONG BUY" if t_sc >= 5 else ("BUY" if t_sc >= 2 else ("HOLD / NEUTRAL" if t_sc >= -1 else ("SELL" if t_sc >= -4 else "STRONG SELL")))
        tech = {
            "rating": rating,
            "score": t_sc,
            "pattern": pattern,
            "entry": entry_px,
            "stop_loss": stop_px,
            "target": target_px,
            "rr_ratio": rr,
            "daily_trend": daily_trend,
            "weekly_trend": weekly_trend,
            "obv_rising": obv_rising,
        }

    # 4. Pre-Earnings Event Catalyst
    e_info = earnings_info or {}
    is_blk = bool(e_info.get("blackout"))
    e_note = str(e_info.get("note") or "No imminent blackout")
    atr_pct = round((mech["atr14"] / ltp) * 100.0, 2) if (mech and ltp and ltp > 0) else 2.2
    implied_move = round(atr_pct * 2.1, 1)
    if is_blk:
        e_play = "WAIT (BLACKOUT)"
    elif mech and mech["rsi14"] > 70:
        e_play = "WAIT (OVERBOUGHT)"
    elif mech and mech["ltp"] > mech["ema50"] and (f.get("earnings_growth_pct") or 0) > 10:
        e_play = "STAGGERED BUY"
    else:
        e_play = "CLEAR / MONITOR"
    earnings = {
        "blackout": is_blk,
        "note": e_note,
        "implied_move_pct": implied_move,
        "best_play": e_play,
    }

    # 5. Statistical Quant Statistical Patterns
    patterns: Dict[str, Any] = {
        "regime_edge": "Event-Driven",
        "sharpe": None,
        "best_month": None,
        "worst_month": None,
        "unusual_vol_days_63d": 0,
    }
    if df is not None and len(df) >= 60:
        close = df["Close"].astype(float)
        vol = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(0.0, index=df.index)
        rets = close.pct_change().dropna()
        ann_ret = float(rets.mean() * 252 * 100.0)
        ann_vol = float(rets.std() * math.sqrt(252) * 100.0)
        sharpe = round((ann_ret - 6.5) / max(0.1, ann_vol), 2)
        ac1 = round(float(rets.autocorr(lag=1)), 3) if len(rets) > 20 else 0.0
        edge = "Mean-Reverting (buy dips)" if ac1 < -0.04 else ("Momentum-Persistent (breakouts)" if ac1 > 0.04 else "Event-Driven")
        rvol_s = vol / vol.rolling(20).mean().replace(0, np.nan)
        uv_days = int((rvol_s.tail(63) >= 2.0).sum()) if vol.sum() > 0 else 0
        m_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        best_m, worst_m = None, None
        try:
            m_rets = close.resample("ME").last().dropna().pct_change().dropna() * 100.0
            if len(m_rets) >= 6:
                m_avg = {m_names[m - 1]: round(float(m_rets[m_rets.index.month == m].mean()), 1) for m in range(1, 13) if (m_rets.index.month == m).any()}
                if m_avg:
                    bm = max(m_avg.items(), key=lambda kv: kv[1])
                    wm = min(m_avg.items(), key=lambda kv: kv[1])
                    best_m = f"{bm[0]} ({bm[1]:+.1f}%)"
                    worst_m = f"{wm[0]} ({wm[1]:+.1f}%)"
        except Exception:
            pass
        patterns = {
            "regime_edge": edge,
            "autocorr_1d": ac1,
            "sharpe": sharpe,
            "best_month": best_m,
            "worst_month": worst_m,
            "unusual_vol_days_63d": uv_days,
        }

    # Unified Institutional Conviction Score (1.0 - 10.0)
    conv = 5.0
    if dcf["verdict"] == "UNDERVALUED":
        conv += 1.6
    elif dcf["verdict"] == "OVERVALUED":
        conv -= 1.2
    if tech["rating"] == "STRONG BUY":
        conv += 1.6
    elif tech["rating"] == "BUY":
        conv += 0.9
    elif "SELL" in tech["rating"]:
        conv -= 1.3
    if moat == "Strong":
        conv += 0.9
    elif moat == "Weak":
        conv -= 0.7
    if risk_score <= 4:
        conv += 0.5
    elif risk_score >= 8:
        conv -= 0.8
    if is_blk:
        conv -= 0.7
    if patterns["sharpe"] is not None:
        if patterns["sharpe"] >= 1.0:
            conv += 0.5
        elif patterns["sharpe"] < 0:
            conv -= 0.5
    conv = round(max(1.0, min(10.0, conv)), 1)
    conv_label = "High Conviction" if conv >= 7.5 else ("Constructive" if conv >= 6.0 else ("Neutral / Wait" if conv >= 4.5 else "Caution"))

    return {
        "symbol": clean,
        "conviction_score": conv,
        "conviction_label": conv_label,
        "goldman": {"moat": moat, "risk_score": risk_score, "risk_reason": risk_reason, "dividend_yield_pct": dy, "dividend_sustainability": div_sust},
        "dcf": dcf,
        "citadel": tech,
        "jpmorgan": earnings,
        "renaissance": patterns,
    }


def compute_auto_portfolio_intelligence(
    xray: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]],
    sector_map: Dict[str, str],
) -> Dict[str, Any]:
    """Fast (~10ms) Macro Stress + Strategic Allocation automatic portfolio overlay for Portfolio X-Ray."""
    total_eq = float(xray.get("total_equity_inr") or 0.0)
    invested = float(xray.get("invested_inr") or 0.0)
    cash_inr = float(xray.get("cash_inr") or 0.0)
    port_beta = float(xray.get("portfolio_beta") or 0.0)
    sec_exp = xray.get("sector_exposure") or {}

    eq_pct = round((invested / total_eq) * 100.0, 1) if total_eq > 0 else 0.0
    cash_pct = round((cash_inr / total_eq) * 100.0, 1) if total_eq > 0 else 100.0
    recession_dd_pct = round(-25.0 * port_beta, 1) if invested > 0 else 0.0
    recession_dd_inr = round(total_eq * recession_dd_pct / 100.0, 0) if invested > 0 else 0.0

    export_pct = round(sum(info.get("pct_of_equity", 0.0) for s, info in sec_exp.items() if s in ("IT", "Pharma")), 1)
    rate_sens_pct = round(sum(info.get("pct_of_equity", 0.0) for s, info in sec_exp.items() if s in ("Banking", "Finance", "Realty", "Auto", "Infrastructure")), 1)

    hedges: List[str] = []
    if invested <= 0:
        hedges.append("Portfolio is 100% cash — deploy via staggered LIMIT entries or a Core/Satellite ETF split (NIFTYBEES/GOLDBEES/LIQUIDBEES).")
    else:
        if port_beta > 1.05:
            hedges.append(f"Portfolio beta is elevated ({port_beta:.2f}x): allocate ~10% to GOLDBEES.NS to dampen -25% Nifty stress drawdown.")
        if cash_pct < 10.0:
            hedges.append(f"Cash buffer is lean ({cash_pct:.1f}%): keep >=10% in LIQUIDBEES.NS for drawdown rebalancing.")
        for s, info in sec_exp.items():
            if info.get("pct_of_equity", 0.0) > 30.0:
                hedges.append(f"Trim {s} ({info['pct_of_equity']:.1f}%) below 30% sector cap to curb single-theme risk.")
        if export_pct < 10.0:
            hedges.append("Low USD/export hedge (<10% IT/Pharma): consider an IT/Pharma quality leader or GOLDBEES for INR protection.")
        if not hedges:
            hedges.append("Risk balance is healthy — maintain semi-annual +/-5% drift rebalancing.")

    if eq_pct > 80.0:
        br_status = f"Aggressive ({eq_pct:.0f}% Equity / {cash_pct:.0f}% Cash) — above 65% balanced equity target"
    elif eq_pct < 20.0:
        br_status = f"Under-Deployed ({eq_pct:.0f}% Equity / {cash_pct:.0f}% Cash) — dry powder ready for staggered LIMIT entries"
    else:
        br_status = f"Balanced ({eq_pct:.0f}% Equity / {cash_pct:.0f}% Cash)"

    return {
        "bridgewater": {
            "recession_stress_dd_pct": recession_dd_pct,
            "recession_stress_dd_inr": recession_dd_inr,
            "export_usd_hedge_pct": export_pct,
            "rate_sensitive_pct": rate_sens_pct,
            "top_hedges": hedges[:3],
        },
        "blackrock": {
            "equity_pct": eq_pct,
            "cash_pct": cash_pct,
            "allocation_status": br_status,
            "rebalance_rule": "Semi-annual or +/-5% drift trigger; harvest Rs.1.25L/FY tax-free LTCG",
        },
    }
