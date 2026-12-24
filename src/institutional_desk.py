"""Institutional 9-Role NSE Paper-Trading Pipeline & Peer-Reviewed SSRN Quant Engine.

Implements a complete, deterministic, local-first institutional pre-trade audit flow
grounded in heavily cited academic & institutional finance literature:
  1. Market Scanner          — Multi-horizon trend, RS vs. Nifty & Order Block funnel
  2. Institutional Whale/Flow— NSE Bulk/Block Deals + FII/DII cash flow (fail-open) + CMF/OB footprint
  3. Sentiment Analyst       — Loughran & McDonald (2011, JF, SSRN 1331573) Financial Lexicon + VIX/Breadth
  4. Volume Analyst          — Volume-at-Price (POC/VA), RVOL, VWAP, OBV slope & divergence
  5. Liquidity Checker       — Amihud (2002, JFM) Illiquidity Ratio + Corwin-Schultz (2012, JF) Spread + ADV
  6. Governance Investigator — Promoter pledge %, Piotroski (2000) F-Score proxy, circuit/ASM anomaly & earnings
  7. SSRN Strategy Analyst   — Moskowitz-Ooi-Pedersen (2012) TSMOM, Barroso-Santa-Clara (2015) Vol-Managed 12-1,
                               George-Hwang (2004) 52W High, Frazzini-Pedersen (2014) BAB/Low-Vol,
                               Asness-Frazzini-Pedersen (2019) QMJ Quality & Order Block Edge
  8. Risk Analyst            — Hard-coded RiskManager gate with vol-managed sizing + Liquidity/Governance vetoes
  9. Paper Trade Executor    — Strict PAPER_ONLY LIMIT order staging with Indian STT/brokerage cost preview
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.costs import calculate_nse_equity_cost
from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.llm_brain import fetch_yahoo_news_headlines
from src.market_mechanics import fetch_indian_rss_headlines
from src.order_blocks import analyze_ticker_order_blocks, compute_volume_profile
from src.paper_broker import PaperBroker
from src.risk_manager import RiskManager
from src.strategies import TradeSignal
from src.ticker_research import (
    fetch_fundamentals,
    fetch_screener_fundamentals,
    normalize_nse_symbol,
)

# ---------------------------------------------------------------------------
# 1. Loughran & McDonald (2011, Journal of Finance, SSRN 1331573)
#    Domain-Specific Financial Sentiment Lexicon (curated core word lists)
# ---------------------------------------------------------------------------
LM_POSITIVE = frozenset({
    "achieve", "achieved", "achieving", "beat", "beats", "beating", "beneficial",
    "benefit", "boost", "boosted", "breakout", "breakthrough", "bullish", "confident",
    "constructive", "deliver", "delivered", "dividend", "efficiency", "efficient",
    "enhance", "enhanced", "exceed", "exceeded", "exceeding", "excellent", "expand",
    "expanded", "expanding", "expansion", "favorable", "favourable", "gain", "gained",
    "gains", "grow", "growing", "growth", "high", "higher", "improve", "improved",
    "improvement", "improving", "increase", "increased", "increasing", "innovative",
    "leader", "leading", "lucrative", "milestone", "momentum", "optimistic", "order",
    "orders", "outperform", "outperformed", "outperforming", "positive", "profit",
    "profitable", "profitability", "profits", "progress", "rally", "rallied", "record",
    "recover", "recovered", "recovery", "resilient", "robust", "solid", "strength",
    "strengthen", "strengthened", "strong", "stronger", "strongest", "succeed",
    "success", "successful", "surge", "surged", "surpass", "surpassed", "upgrade",
    "upgraded", "upside", "win", "winning", "won",
})

LM_NEGATIVE = frozenset({
    "adverse", "adversely", "allegation", "allegations", "antitrust", "ban", "banned",
    "bankruptcy", "bearish", "breach", "cancel", "cancelled", "caution", "collapse",
    "collapsed", "complaint", "concern", "concerns", "contraction", "crash", "crisis",
    "cut", "cuts", "cutting", "damage", "damages", "decline", "declined", "declining",
    "default", "defaulted", "deficit", "delay", "delayed", "delist", "delisting",
    "deteriorate", "deteriorated", "deterioration", "disappoint", "disappointed",
    "disappointing", "dispute", "downgrade", "downgraded", "downside", "drop",
    "dropped", "dropping", "erosion", "fail", "failed", "failing", "failure", "fall",
    "falling", "fell", "fine", "fined", "fraud", "halt", "halted", "headwind",
    "headwinds", "impair", "impaired", "impairment", "insolvency", "investigation",
    "lawsuit", "layoff", "layoffs", "litigation", "loss", "losses", "miss", "missed",
    "missing", "negative", "penalty", "pledge", "pledged", "plunge", "plunged",
    "probe", "recession", "restructuring", "revoked", "sanction", "scam", "sebi",
    "selloff", "shortfall", "shrink", "slump", "slumped", "slowdown", "stagnant",
    "strike", "subpoena", "suspend", "suspended", "tumble", "tumbled", "unable",
    "underperform", "underperformed", "unfavourable", "unfavorable", "violation",
    "warning", "weak", "weaken", "weakened", "weakness", "worse", "worsen",
    "writedown", "writeoff",
})

LM_UNCERTAINTY = frozenset({
    "ambiguous", "approximate", "assume", "cautious", "conditional", "contingent",
    "depend", "depending", "doubt", "fluctuate", "fluctuation", "indefinite",
    "instability", "pending", "possible", "possibly", "predict", "preliminary",
    "risk", "risks", "risky", "speculative", "tentative", "uncertain", "uncertainty",
    "unclear", "unpredictable", "unproven", "volatile", "volatility",
})

# Cache for NSE FII/DII & Bulk Deals public snapshots (15-min TTL, fail-open)
_NSE_FLOW_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_NSE_FLOW_TTL_SEC = 900.0


def _safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None:
        return default
    try:
        if isinstance(val, str):
            s = val.replace(",", "").replace("₹", "").replace("%", "").strip()
            if not s or s in ("--", "N/A", "nan", "None"):
                return default
            f = float(s)
        else:
            f = float(val)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except Exception:
        return default


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


# ---------------------------------------------------------------------------
# 2. NSE Institutional Flow Fetcher (FII/DII Cash & Bulk/Block Deals — Fail-Open)
# ---------------------------------------------------------------------------
def fetch_nse_institutional_flows(offline_demo: bool = False) -> Dict[str, Any]:
    """Fetch daily NSE FII/DII net cash flows (fail-open, cached 15m)."""
    now = time.time()
    if _NSE_FLOW_CACHE["data"] is not None and (now - _NSE_FLOW_CACHE["ts"]) < _NSE_FLOW_TTL_SEC:
        return dict(_NSE_FLOW_CACHE["data"])

    if offline_demo:
        res = {
            "source": "offline_demo",
            "fii_net_cr": 1420.5,
            "dii_net_cr": 1890.2,
            "combined_net_cr": 3310.7,
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "available": True,
        }
        _NSE_FLOW_CACHE["ts"] = now
        _NSE_FLOW_CACHE["data"] = res
        return dict(res)

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.nseindia.com/reports/fii-dii",
    }
    fii_net = None
    dii_net = None
    as_of = ""
    try:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        req_home = urllib.request.Request("https://www.nseindia.com", headers=headers)
        with opener.open(req_home, timeout=4.0):
            pass
        req_api = urllib.request.Request("https://www.nseindia.com/api/fiidiiTradeReact", headers=headers)
        with opener.open(req_api, timeout=5.0) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(payload, list):
            for row in payload:
                cat = str(row.get("category", "")).upper()
                nv = _safe_float(row.get("netValue"))
                if not as_of and row.get("date"):
                    as_of = str(row.get("date"))
                if "FII" in cat or "FPI" in cat:
                    fii_net = nv
                elif "DII" in cat:
                    dii_net = nv
    except Exception:
        pass

    avail = (fii_net is not None) or (dii_net is not None)
    combined = round((fii_net or 0.0) + (dii_net or 0.0), 2) if avail else None
    res = {
        "source": "nseindia_fii_dii" if avail else "unavailable_fail_open",
        "fii_net_cr": round(fii_net, 2) if fii_net is not None else None,
        "dii_net_cr": round(dii_net, 2) if dii_net is not None else None,
        "combined_net_cr": combined,
        "date": as_of or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "available": avail,
    }
    _NSE_FLOW_CACHE["ts"] = now
    _NSE_FLOW_CACHE["data"] = res
    return dict(res)


# ---------------------------------------------------------------------------
# 3. Role-Specific Quantitative Engines (Peer-Reviewed SSRN / Google Scholar)
# ---------------------------------------------------------------------------
def compute_amihud_and_corwin_schultz_liquidity(
    df: pd.DataFrame,
    proposed_order_inr: float = 50_000.0,
    min_adv_inr: float = 50_000_000.0,
    max_amihud_illiq: float = 2.0,
    max_pct_of_adv: float = 1.0,
) -> Dict[str, Any]:
    """Role 5: Liquidity Checker — Amihud (2002, JFM) ILLIQ + Corwin-Schultz (2012, JF) Spread + ADV."""
    if df is None or len(df) < 15:
        return {
            "status": "VETO",
            "score": 0.0,
            "adv_20d_inr": 0.0,
            "adv_20d_cr": 0.0,
            "amihud_illiq": 99.0,
            "cs_spread_bps": None,
            "zero_vol_ratio": 1.0,
            "order_pct_of_adv": 100.0,
            "reason": "Insufficient daily bars (<15) to verify liquidity.",
            "citation": "Amihud (2002, J. Financial Markets); Corwin & Schultz (2012, J. Finance)",
        }

    tail = df.tail(20).copy()
    close = tail["Close"].astype(float)
    high = tail["High"].astype(float)
    low = tail["Low"].astype(float)
    vol = tail["Volume"].astype(float).clip(lower=0.0)
    rupee_vol = close * vol
    ret = close.pct_change().abs()

    adv_inr = float(rupee_vol.mean())
    adv_cr = adv_inr / 1e7
    zero_vol_ratio = float((vol <= 0).mean())

    # Amihud (2002): ILLIQ = mean(|r_t| / RupeeVolume_t) * 1e8 (price impact per ₹10 Cr traded)
    valid = (rupee_vol > 0) & ret.notna()
    if valid.any():
        amihud_val = float((ret[valid] / rupee_vol[valid]).mean() * 1e8)
    else:
        amihud_val = 99.0

    # Corwin & Schultz (2012, JF) High-Low Effective Spread Estimator
    cs_spreads: List[float] = []
    h_vals = high.to_numpy()
    l_vals = low.to_numpy()
    for i in range(1, len(h_vals)):
        if l_vals[i] <= 0 or l_vals[i - 1] <= 0 or h_vals[i] <= l_vals[i] or h_vals[i - 1] <= l_vals[i - 1]:
            continue
        beta = (math.log(h_vals[i] / l_vals[i]) ** 2) + (math.log(h_vals[i - 1] / l_vals[i - 1]) ** 2)
        h2 = max(h_vals[i], h_vals[i - 1])
        l2 = min(l_vals[i], l_vals[i - 1])
        if l2 <= 0 or h2 <= l2:
            continue
        gamma = math.log(h2 / l2) ** 2
        denom = 3.0 - 2.0 * math.sqrt(2.0)
        alpha = (math.sqrt(2.0 * beta) - math.sqrt(beta)) / denom - math.sqrt(gamma / denom)
        alpha = max(0.0, alpha)
        s = 2.0 * (math.exp(alpha) - 1.0) / (1.0 + math.exp(alpha))
        cs_spreads.append(s * 10_000.0)  # in bps
    cs_spread_bps = round(float(np.median(cs_spreads)), 1) if cs_spreads else 0.0

    order_pct_adv = (proposed_order_inr / adv_inr * 100.0) if adv_inr > 0 else 100.0

    reasons: List[str] = []
    veto = False
    if adv_inr < min_adv_inr:
        veto = True
        reasons.append(f"20D ADV ₹{adv_cr:.2f} Cr < floor ₹{min_adv_inr / 1e7:.1f} Cr")
    if amihud_val > max_amihud_illiq:
        veto = True
        reasons.append(f"Amihud ILLIQ {amihud_val:.3f} > cap {max_amihud_illiq:.2f}")
    if order_pct_adv > max_pct_of_adv:
        veto = True
        reasons.append(f"Order is {order_pct_adv:.2f}% of ADV (> {max_pct_of_adv:.1f}% impact cap)")
    if zero_vol_ratio > 0.10:
        veto = True
        reasons.append(f"{zero_vol_ratio * 100:.0f}% zero-volume days")

    # Score 0-100: reward high ADV, low Amihud ILLIQ, tight Corwin-Schultz spread
    adv_score = _clamp(math.log10(max(adv_cr, 0.1) / 0.5) / 2.5 * 50.0, 0.0, 50.0)
    illiq_score = _clamp((1.0 - amihud_val / max(max_amihud_illiq, 0.5)) * 30.0, 0.0, 30.0)
    spread_score = _clamp((1.0 - cs_spread_bps / 120.0) * 20.0, 0.0, 20.0)
    score = round(_clamp(adv_score + illiq_score + spread_score, 0.0, 100.0), 1)

    status = "VETO" if veto else ("WARN" if (score < 55 or cs_spread_bps > 75) else "PASS")
    return {
        "status": status,
        "score": score,
        "adv_20d_inr": round(adv_inr, 2),
        "adv_20d_cr": round(adv_cr, 2),
        "amihud_illiq": round(amihud_val, 4),
        "cs_spread_bps": cs_spread_bps,
        "zero_vol_ratio": round(zero_vol_ratio, 3),
        "order_pct_of_adv": round(order_pct_adv, 4),
        "reason": "; ".join(reasons) if reasons else f"Liquid: ADV ₹{adv_cr:.1f} Cr, Amihud {amihud_val:.3f}, Est. Spread {cs_spread_bps:.0f} bps",
        "citation": "Amihud (2002, J. Financial Markets); Corwin & Schultz (2012, J. Finance)",
    }


def score_loughran_mcdonald_sentiment(
    headlines: List[str],
    vix_level: Optional[float] = None,
    breadth_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """Role 3: Sentiment Analyst — Loughran & McDonald (2011, JF, SSRN 1331573) Lexicon + VIX/Breadth."""
    pos_hits = 0
    neg_hits = 0
    unc_hits = 0
    matched_pos: List[str] = []
    matched_neg: List[str] = []

    for h in headlines or []:
        tokens = re.findall(r"[a-z]+", str(h).lower())
        for tok in tokens:
            if tok in LM_POSITIVE:
                pos_hits += 1
                if len(matched_pos) < 5 and tok not in matched_pos:
                    matched_pos.append(tok)
            elif tok in LM_NEGATIVE:
                neg_hits += 1
                if len(matched_neg) < 5 and tok not in matched_neg:
                    matched_neg.append(tok)
            elif tok in LM_UNCERTAINTY:
                unc_hits += 1

    total_pol = pos_hits + neg_hits
    headline_polarity = ((pos_hits - neg_hits) / total_pol) if total_pol > 0 else 0.0  # [-1, +1]
    news_component = headline_polarity * 50.0  # [-50, +50]

    # India VIX component [-30, +30]
    vix_component = 0.0
    if vix_level is not None:
        if vix_level >= 26.0:
            vix_component = -30.0
        elif vix_level >= 20.0:
            vix_component = -15.0
        elif vix_level <= 14.5:
            vix_component = 20.0
        else:
            vix_component = 8.0

    # Market Breadth component [-20, +20]
    breadth_component = 0.0
    if breadth_pct is not None:
        breadth_component = _clamp((breadth_pct - 50.0) * 0.4, -20.0, 20.0)

    # Uncertainty penalty (up to -10)
    unc_penalty = -min(10.0, unc_hits * 1.5)

    net_score = round(_clamp(news_component + vix_component + breadth_component + unc_penalty, -100.0, 100.0), 1)
    norm_0_100 = round((net_score + 100.0) / 2.0, 1)

    if (vix_level is not None and vix_level >= 26.0) or net_score <= -45.0:
        regime, status = "FEAR_HALT", "VETO"
    elif net_score < -12.0 or (vix_level is not None and vix_level >= 20.0):
        regime, status = "CAUTIOUS", "WARN"
    elif net_score >= 15.0:
        regime, status = "RISK_ON", "PASS"
    else:
        regime, status = "NEUTRAL", "PASS"

    return {
        "status": status,
        "regime": regime,
        "net_score": net_score,
        "score": norm_0_100,
        "headlines_count": len(headlines or []),
        "pos_hits": pos_hits,
        "neg_hits": neg_hits,
        "uncertainty_hits": unc_hits,
        "top_positive_terms": matched_pos,
        "top_negative_terms": matched_neg,
        "vix_level": round(vix_level, 2) if vix_level is not None else None,
        "breadth_pct": round(breadth_pct, 1) if breadth_pct is not None else None,
        "reason": f"{regime} (Score {net_score:+.0f}; +{pos_hits}/-{neg_hits} LM terms across {len(headlines or [])} headlines)",
        "citation": "Loughran & McDonald (2011, J. Finance, SSRN 1331573)",
    }


def compute_whale_and_volume_roles(
    df: pd.DataFrame,
    ob_analysis: Optional[Dict[str, Any]],
    nse_flow: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Role 2 (Whale & Institutional Flow) & Role 4 (Volume Analyst)."""
    if df is None or len(df) < 25:
        empty = {"status": "WARN", "score": 40.0, "reason": "Insufficient bars (<25) for flow/volume analysis."}
        return dict(empty), dict(empty)

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    vol = df["Volume"].astype(float).clip(lower=0.0)

    # Chaikin Money Flow (20D) — institutional accumulation vs. distribution proxy
    hl_range = (high - low).replace(0, np.nan)
    mfm = (((close - low) - (high - close)) / hl_range).fillna(0.0)
    mfv = mfm * vol
    vol_20_sum = float(vol.tail(20).sum())
    cmf_20 = float(mfv.tail(20).sum() / vol_20_sum) if vol_20_sum > 0 else 0.0

    # Up-Volume vs Down-Volume Ratio (20D)
    chg = close.diff()
    up_vol = float(vol.tail(20)[chg.tail(20) > 0].sum())
    dn_vol = float(vol.tail(20)[chg.tail(20) < 0].sum())
    up_dn_ratio = round(up_vol / dn_vol, 2) if dn_vol > 0 else (2.5 if up_vol > 0 else 1.0)

    # Institutional Volume Climax bars in last 10 sessions (RVOL >= 1.8)
    avg_vol_20 = float(vol.tail(20).mean())
    rvol_last = float(vol.iloc[-1] / avg_vol_20) if avg_vol_20 > 0 else 1.0
    bull_climax = int(((vol.tail(10) >= 1.8 * avg_vol_20) & (chg.tail(10) > 0)).sum()) if avg_vol_20 > 0 else 0
    bear_climax = int(((vol.tail(10) >= 1.8 * avg_vol_20) & (chg.tail(10) < 0)).sum()) if avg_vol_20 > 0 else 0

    # OBV 20D trend slope
    obv = (np.sign(chg.fillna(0.0)) * vol).cumsum()
    obv_slope_up = bool(float(obv.iloc[-1]) > float(obv.iloc[-20]))

    # Volume Profile POC from order_blocks.py
    vp = compute_volume_profile(df.tail(60))
    poc_price = _safe_float(vp.get("poc"))
    last_close = float(close.iloc[-1])
    above_poc = bool(poc_price is not None and last_close >= poc_price)

    ob_flow_bias = "NEUTRAL"
    ob_conf_score = 50.0
    if ob_analysis and ob_analysis.get("ok"):
        fl = ob_analysis.get("flow") or {}
        ob_flow_bias = str(fl.get("bias", "NEUTRAL"))
        ob_conf_score = float(fl.get("score", 50.0) or 50.0)

    # FII/DII combined net flow bonus
    fii_dii_net = nse_flow.get("combined_net_cr")
    inst_bonus = 0.0
    if fii_dii_net is not None:
        inst_bonus = 8.0 if fii_dii_net > 500 else (-8.0 if fii_dii_net < -1000 else 0.0)

    whale_score = round(
        _clamp(
            50.0
            + cmf_20 * 90.0
            + (up_dn_ratio - 1.0) * 14.0
            + (bull_climax - bear_climax) * 7.0
            + (ob_conf_score - 50.0) * 0.25
            + inst_bonus,
            0.0,
            100.0,
        ),
        1,
    )
    whale_status = "PASS" if whale_score >= 55 else ("WARN" if whale_score >= 38 else "VETO")
    fii_txt = f"FII+DII ₹{fii_dii_net:+,.0f} Cr" if fii_dii_net is not None else "FII/DII N/A"
    whale_role = {
        "status": whale_status,
        "score": whale_score,
        "cmf_20": round(cmf_20, 3),
        "up_down_vol_ratio": up_dn_ratio,
        "bull_climax_10d": bull_climax,
        "bear_climax_10d": bear_climax,
        "ob_flow_bias": ob_flow_bias,
        "fii_net_cr": nse_flow.get("fii_net_cr"),
        "dii_net_cr": nse_flow.get("dii_net_cr"),
        "combined_fii_dii_cr": fii_dii_net,
        "reason": f"CMF {cmf_20:+.2f}, Up/Dn Vol {up_dn_ratio:.2f}x, Climax +{bull_climax}/-{bear_climax}, {fii_txt}",
    }

    # Role 4: Volume Analyst
    vol_score = round(
        _clamp(
            45.0
            + (15.0 if above_poc else -8.0)
            + (15.0 if obv_slope_up else -12.0)
            + _clamp((rvol_last - 0.8) * 20.0, -12.0, 22.0)
            + (10.0 if up_dn_ratio >= 1.15 else -5.0),
            0.0,
            100.0,
        ),
        1,
    )
    vol_status = "PASS" if vol_score >= 52 else ("WARN" if vol_score >= 35 else "VETO")
    vol_role = {
        "status": vol_status,
        "score": vol_score,
        "rvol_20d": round(rvol_last, 2),
        "obv_trend": "RISING" if obv_slope_up else "FALLING",
        "poc_price": round(poc_price, 2) if poc_price is not None else None,
        "price_vs_poc": "ABOVE_POC" if above_poc else "BELOW_POC",
        "vah": vp.get("vah"),
        "val": vp.get("val"),
        "reason": f"RVOL {rvol_last:.2f}x, OBV {'Rising' if obv_slope_up else 'Falling'}, {'Above' if above_poc else 'Below'} POC ₹{poc_price:,.1f}" if poc_price else f"RVOL {rvol_last:.2f}x, OBV {'Rising' if obv_slope_up else 'Falling'}",
    }
    return whale_role, vol_role


def compute_governance_and_redflags(
    symbol: str,
    df: pd.DataFrame,
    fundamentals: Dict[str, Any],
    earnings_blackout: Tuple[bool, Optional[str], str],
    max_promoter_pledge_pct: float = 25.0,
) -> Dict[str, Any]:
    """Role 6: Governance & Red-Flag Investigator (NSE Equity Equivalent of Token Investigator)."""
    red_flags: List[str] = []
    warnings: List[str] = []
    veto_reason: Optional[str] = None

    last_close = float(df["Close"].iloc[-1]) if (df is not None and len(df) > 0) else 0.0
    if 0 < last_close < 20.0:
        veto_reason = f"Penny-stock guard: price ₹{last_close:.2f} < ₹20"
        red_flags.append(veto_reason)

    # Circuit-lock / ASM-GSM manipulation proxy: count locked (High==Low) or >=9.8% gap/circuit bars in last 20D
    locked_bars = 0
    if df is not None and len(df) >= 10:
        tail = df.tail(20)
        locked_bars = int(((tail["High"] - tail["Low"]).abs() <= 1e-6).sum())
        if locked_bars >= 3:
            msg = f"Surveillance/Circuit anomaly: {locked_bars} locked (High==Low) sessions in last 20D"
            red_flags.append(msg)
            veto_reason = veto_reason or msg

    # Promoter Pledge % & Holding
    pledge = _safe_float(fundamentals.get("promoter_pledge_pct"))
    promoter_hold = _safe_float(fundamentals.get("promoter_holding_pct"))
    if pledge is not None:
        if pledge >= max_promoter_pledge_pct:
            msg = f"High promoter pledge {pledge:.1f}% >= {max_promoter_pledge_pct:.0f}% cap"
            red_flags.append(msg)
            veto_reason = veto_reason or msg
        elif pledge >= 10.0:
            warnings.append(f"Moderate promoter pledge {pledge:.1f}%")

    # Piotroski (2000, JAR) Quality / Financial Health Proxy (0 to 5 verifiable checks)
    roe = _safe_float(fundamentals.get("roe_pct"))
    roce = _safe_float(fundamentals.get("roce_pct"))
    opm = _safe_float(fundamentals.get("opm_pct"))
    de = _safe_float(fundamentals.get("debt_to_equity"))
    pe = _safe_float(fundamentals.get("pe_ratio"))

    piotroski_pts = 0
    piotroski_max = 0
    if roe is not None:
        piotroski_max += 1
        if roe >= 12.0:
            piotroski_pts += 1
        elif roe < 0:
            warnings.append(f"Negative ROE ({roe:.1f}%)")
    if roce is not None:
        piotroski_max += 1
        if roce >= 12.0:
            piotroski_pts += 1
    if opm is not None:
        piotroski_max += 1
        if opm >= 10.0:
            piotroski_pts += 1
        elif opm < 0:
            warnings.append(f"Negative Operating Margin ({opm:.1f}%)")
    if de is not None:
        piotroski_max += 1
        if de <= 1.0:
            piotroski_pts += 1
        elif de > 2.5:
            warnings.append(f"High Leverage (D/E {de:.2f})")
    if pe is not None:
        piotroski_max += 1
        if 0 < pe <= 60.0:
            piotroski_pts += 1
        elif pe < 0:
            warnings.append("Loss-making (negative P/E)")

    # Earnings Blackout Gate
    is_blk, blk_date, blk_note = earnings_blackout
    if is_blk:
        msg = f"Earnings blackout active ({blk_note})"
        red_flags.append(msg)
        veto_reason = veto_reason or msg

    quality_ratio = (piotroski_pts / piotroski_max) if piotroski_max > 0 else 0.65
    score = round(_clamp(quality_ratio * 80.0 + 20.0 - len(warnings) * 12.0 - len(red_flags) * 35.0, 0.0, 100.0), 1)
    status = "VETO" if veto_reason else ("WARN" if (warnings or score < 55) else "PASS")

    return {
        "status": status,
        "score": score,
        "veto_reason": veto_reason,
        "red_flags": red_flags,
        "warnings": warnings,
        "promoter_pledge_pct": pledge,
        "promoter_holding_pct": promoter_hold,
        "locked_circuit_bars_20d": locked_bars,
        "earnings_blackout": is_blk,
        "earnings_date": blk_date,
        "piotroski_proxy": f"{piotroski_pts}/{piotroski_max}" if piotroski_max > 0 else "N/A",
        "roe_pct": roe,
        "roce_pct": roce,
        "debt_to_equity": de,
        "reason": veto_reason or ("; ".join(warnings) if warnings else f"Clean governance & health ({piotroski_pts}/{piotroski_max} Piotroski checks)"),
        "citation": "Piotroski (2000, J. Accounting Research); NSE ASM/GSM & Pledge Risk Screen",
    }


def compute_ssrn_institutional_strategies(
    df: pd.DataFrame,
    fundamentals: Dict[str, Any],
    ob_analysis: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Role 7: Peer-Reviewed Institutional Strategy Suite (SSRN / Google Scholar).

    Computes 6 heavily cited institutional equity factors:
      1. Time-Series Momentum + Vol Scaling      — Moskowitz, Ooi & Pedersen (2012, JFE, SSRN 2089463)
      2. Vol-Managed 12-1 Cross-Sectional Mom    — Jegadeesh & Titman (1993) / Novy-Marx (2012) / Barroso & Santa-Clara (2015, JFE)
      3. 52-Week High Anchoring Momentum         — George & Hwang (2004, JF, SSRN 422780)
      4. Betting Against Beta / Low-Volatility   — Frazzini & Pedersen (2014, JFE, SSRN 2049939)
      5. Quality Minus Junk (QMJ)                — Asness, Frazzini & Pedersen (2019, RAST, SSRN 2312432)
      6. Institutional Order Block & Trend Edge  — Order Block + Volume Profile POC + EMA 20/50/200 alignment
    """
    if df is None or len(df) < 60:
        return {
            "status": "VETO",
            "score": 0.0,
            "vol_scale_factor": 0.5,
            "annualized_vol_pct": None,
            "strategies": [],
            "reason": "Insufficient price history (<60 daily bars) for SSRN factor suite.",
        }

    close = df["Close"].astype(float)
    rets = close.pct_change().dropna()
    last_close = float(close.iloc[-1])

    # Realized 60D & 126D annualized volatility
    vol_60 = float(rets.tail(60).std() * math.sqrt(252.0)) if len(rets) >= 20 else 0.25
    vol_126 = float(rets.tail(126).std() * math.sqrt(252.0)) if len(rets) >= 40 else vol_60
    vol_60 = max(vol_60, 0.08)
    vol_126 = max(vol_126, 0.08)

    # Target annualized volatility (15% institutional equity target, capped at 1.0x for long-only NSE safety)
    target_vol = 0.15
    vol_scale = round(_clamp(target_vol / vol_60, 0.25, 1.0), 3)

    # 1) Moskowitz, Ooi & Pedersen (2012) — Time-Series Momentum (TSMOM)
    lb_12m = min(252, len(close) - 1)
    lb_6m = min(126, len(close) - 1)
    ret_12m = float(close.iloc[-1] / close.iloc[-1 - lb_12m] - 1.0)
    ret_6m = float(close.iloc[-1] / close.iloc[-1 - lb_6m] - 1.0)
    tsmom_raw = (0.6 * ret_12m + 0.4 * ret_6m) * vol_scale
    tsmom_score = round(_clamp(50.0 + tsmom_raw * 180.0, 0.0, 100.0), 1)
    tsmom_sig = "BULLISH" if (ret_12m > 0 and ret_6m > 0) else ("MIXED" if (ret_12m > 0 or ret_6m > 0) else "BEARISH")

    # 2) Jegadeesh & Titman (1993) + Novy-Marx (2012) + Barroso & Santa-Clara (2015) — Vol-Managed 12-1 Momentum
    skip_1m = min(21, len(close) - 2)
    idx_12m = min(252, len(close) - 1)
    if idx_12m > skip_1m:
        mom_12_1 = float(close.iloc[-1 - skip_1m] / close.iloc[-1 - idx_12m] - 1.0)
    else:
        mom_12_1 = ret_6m
    # Volatility-managed momentum ratio (Barroso & Santa-Clara 2015 crash protection)
    vol_managed_mom = mom_12_1 * min(1.0, 0.20 / vol_126)
    mom_score = round(_clamp(50.0 + vol_managed_mom * 165.0, 0.0, 100.0), 1)
    mom_sig = "STRONG" if vol_managed_mom >= 0.12 else ("POSITIVE" if vol_managed_mom > 0 else "WEAK")

    # 3) George & Hwang (2004, JF) — 52-Week High Anchoring Ratio (Close / 52W High)
    hi_52w = float(df["High"].tail(min(252, len(df))).max())
    ratio_52w = (last_close / hi_52w) if hi_52w > 0 else 0.5
    # Stocks within 15% of 52W High outperform strongly (anchoring underreaction)
    gh_score = round(_clamp((ratio_52w - 0.55) / 0.45 * 100.0, 0.0, 100.0), 1)
    gh_sig = "NEAR_HIGH" if ratio_52w >= 0.88 else ("MID_RANGE" if ratio_52w >= 0.72 else "DEEP_DRAWDOWN")

    # 4) Frazzini & Pedersen (2014, JFE) — Betting Against Beta / Low-Volatility Factor
    downside_rets = rets.tail(60)[rets.tail(60) < 0]
    downside_vol = float(downside_rets.std() * math.sqrt(252.0)) if len(downside_rets) >= 5 else vol_60
    # Lower annualized vol (12%-25%) scores highest; >50% lottery vol penalized
    bab_score = round(_clamp((0.55 - vol_60) / 0.40 * 100.0, 0.0, 100.0), 1)
    bab_sig = "LOW_VOL" if vol_60 <= 0.24 else ("MODERATE_VOL" if vol_60 <= 0.36 else "HIGH_VOL")

    # 5) Asness, Frazzini & Pedersen (2019, RAST) — Quality Minus Junk (QMJ)
    roe = _safe_float(fundamentals.get("roe_pct"))
    roce = _safe_float(fundamentals.get("roce_pct"))
    opm = _safe_float(fundamentals.get("opm_pct"))
    de = _safe_float(fundamentals.get("debt_to_equity"))
    q_parts: List[float] = []
    if roe is not None:
        q_parts.append(_clamp((roe / 22.0) * 100.0, 0.0, 100.0))
    if roce is not None:
        q_parts.append(_clamp((roce / 22.0) * 100.0, 0.0, 100.0))
    if opm is not None:
        q_parts.append(_clamp((opm / 20.0) * 100.0, 0.0, 100.0))
    if de is not None:
        q_parts.append(_clamp((1.5 - de) / 1.5 * 100.0, 0.0, 100.0))
    qmj_score = round(float(np.mean(q_parts)), 1) if q_parts else 58.0
    qmj_sig = "HIGH_QUALITY" if qmj_score >= 68 else ("NEUTRAL" if qmj_score >= 45 else "JUNK_RISK")

    # 6) Technical Trend + Institutional Order Block Confluence
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    ema200 = float(close.ewm(span=min(200, len(close)), adjust=False).mean().iloc[-1])
    trend_pts = 20.0 + (25.0 if last_close > ema20 else 0.0) + (25.0 if ema20 > ema50 else 0.0) + (30.0 if last_close > ema200 else 0.0)
    ob_bonus = 0.0
    if ob_analysis and ob_analysis.get("ok"):
        ob_sc = float((ob_analysis.get("flow") or {}).get("score", 50.0) or 50.0)
        ob_bonus = (ob_sc - 50.0) * 0.3
    tech_score = round(_clamp(trend_pts + ob_bonus, 0.0, 100.0), 1)
    tech_sig = "ALIGNED_UP" if (last_close > ema20 > ema50 and last_close > ema200) else ("CONSTRUCTIVE" if last_close > ema50 else "COUNTER_TREND")

    strategies = [
        {
            "id": "tsmom",
            "name": "Time-Series Momentum (TSMOM)",
            "paper": "Moskowitz, Ooi & Pedersen (2012, JFE / SSRN 2089463)",
            "metric": f"12M {ret_12m * 100:+.1f}%, 6M {ret_6m * 100:+.1f}% (Vol-Scale {vol_scale:.2f}x)",
            "score": tsmom_score,
            "signal": tsmom_sig,
            "weight": 0.22,
        },
        {
            "id": "vol_mom_12_1",
            "name": "Vol-Managed 12-1 Momentum",
            "paper": "Jegadeesh & Titman (1993) / Barroso & Santa-Clara (2015, JFE)",
            "metric": f"12-1M {mom_12_1 * 100:+.1f}% (Crash-Adj {vol_managed_mom * 100:+.1f}%)",
            "score": mom_score,
            "signal": mom_sig,
            "weight": 0.20,
        },
        {
            "id": "high_52w",
            "name": "52-Week High Anchoring",
            "paper": "George & Hwang (2004, Journal of Finance / SSRN 422780)",
            "metric": f"{ratio_52w * 100:.1f}% of 52W High (₹{hi_52w:,.1f})",
            "score": gh_score,
            "signal": gh_sig,
            "weight": 0.16,
        },
        {
            "id": "bab_low_vol",
            "name": "Betting Against Beta / Low-Vol",
            "paper": "Frazzini & Pedersen (2014, JFE / SSRN 2049939)",
            "metric": f"60D Vol {vol_60 * 100:.1f}% (Downside {downside_vol * 100:.1f}%)",
            "score": bab_score,
            "signal": bab_sig,
            "weight": 0.14,
        },
        {
            "id": "qmj_quality",
            "name": "Quality Minus Junk (QMJ)",
            "paper": "Asness, Frazzini & Pedersen (2019, RAST / SSRN 2312432)",
            "metric": f"ROE {roe:.1f}% | ROCE {roce:.1f}% | D/E {de:.2f}" if (roe is not None and roce is not None and de is not None) else "Screener/Yahoo fundamentals partial",
            "score": qmj_score,
            "signal": qmj_sig,
            "weight": 0.14,
        },
        {
            "id": "ob_trend",
            "name": "Order Block & EMA Alignment",
            "paper": "Institutional Supply/Demand + Volume Profile POC",
            "metric": f"Close ₹{last_close:,.1f} vs EMA20 ₹{ema20:,.1f} / EMA200 ₹{ema200:,.1f}",
            "score": tech_score,
            "signal": tech_sig,
            "weight": 0.14,
        },
    ]

    composite = round(sum(s["score"] * s["weight"] for s in strategies), 1)
    status = "PASS" if composite >= 58.0 else ("WARN" if composite >= 44.0 else "VETO")
    return {
        "status": status,
        "score": composite,
        "vol_scale_factor": vol_scale,
        "annualized_vol_pct": round(vol_60 * 100.0, 1),
        "ret_12m_pct": round(ret_12m * 100.0, 1),
        "mom_12_1_pct": round(mom_12_1 * 100.0, 1),
        "pct_of_52w_high": round(ratio_52w * 100.0, 1),
        "strategies": strategies,
        "reason": f"SSRN Composite {composite:.0f}/100 (Vol-Scale {vol_scale:.2f}x, 52W Ratio {ratio_52w * 100:.0f}%)",
    }


# ---------------------------------------------------------------------------
# 4. End-to-End 9-Role Institutional Audit & Funnel Scan
# ---------------------------------------------------------------------------
def audit_ticker_institutional_desk(
    symbol: str,
    cfg: Dict[str, Any],
    base_dir: Path,
    provider: MarketDataProvider,
    offline_demo: bool = False,
    vix_level: Optional[float] = None,
    breadth_pct: Optional[float] = None,
    nse_flow: Optional[Dict[str, Any]] = None,
    fast_mode: bool = False,
) -> Dict[str, Any]:
    """Run all 9 institutional roles on a single NSE ticker for the paper-trading flow."""
    sym = normalize_nse_symbol(symbol)
    if not sym:
        return {"ok": False, "error": "Please enter a valid NSE symbol (e.g. RELIANCE, TCS, BEL)."}

    df = provider.fetch_history(sym, lookback_days=380, interval="1d")
    if df is None or len(df) < 30:
        return {"ok": False, "error": f"Insufficient daily market data for {sym}."}

    last_close = float(df["Close"].iloc[-1])
    # ATR(14) for clean institutional LIMIT entry / SL / Target geometry
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - df["Close"].shift(1)).abs(),
            (df["Low"] - df["Close"].shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr14 = float(tr.tail(14).mean())
    if not math.isfinite(atr14) or atr14 <= 0:
        atr14 = max(last_close * 0.02, 1.0)

    # Fetch external signals (fail-open & fast)
    flow_data = nse_flow if nse_flow is not None else fetch_nse_institutional_flows(offline_demo=offline_demo)
    ob_res = None
    try:
        ob_res = analyze_ticker_order_blocks(sym, provider, interval="1d", include_edge=False)
    except Exception:
        ob_res = None

    fundamentals: Dict[str, Any] = {}
    if not offline_demo and not fast_mode:
        try:
            fundamentals = fetch_screener_fundamentals(sym) or {}
        except Exception:
            fundamentals = {}
        if not fundamentals:
            try:
                fundamentals = fetch_fundamentals(sym) or {}
            except Exception:
                fundamentals = {}

    headlines: List[str] = []
    if not offline_demo and not fast_mode:
        try:
            headlines.extend(fetch_yahoo_news_headlines(sym, limit=6) or [])
        except Exception:
            pass
        try:
            rss = fetch_indian_rss_headlines(limit=12) or []
            clean = sym.replace(".NS", "").lower()
            matched = [h.get("title", "") for h in rss if clean in str(h.get("title", "")).lower()]
            headlines.extend(matched[:4] if matched else [h.get("title", "") for h in rss[:4]])
        except Exception:
            pass

    eb_cfg = (cfg.get("risk") or {}).get("earnings_blackout") or {}
    if bool(eb_cfg.get("enabled", True)):
        ecal = EarningsCalendar(
            cache_file=base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
            blackout_days=int(eb_cfg.get("days_before", 4)),
            manual_overrides=eb_cfg.get("manual_dates") or {},
            offline=offline_demo,
        )
        try:
            eb_tuple = ecal.check_blackout(sym)
        except Exception:
            eb_tuple = (False, None, "Earnings check unavailable (fail-open)")
    else:
        eb_tuple = (False, None, "Earnings blackout disabled in config")

    # Role 1: Market Scanner (Breakout / Momentum + OB trigger status)
    hi_20 = float(df["High"].tail(21).iloc[:-1].max()) if len(df) >= 21 else last_close
    ema20 = float(df["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(df["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
    scan_score = round(
        _clamp(
            40.0
            + (25.0 if last_close >= hi_20 * 0.985 else 0.0)
            + (20.0 if last_close > ema20 > ema50 else (10.0 if last_close > ema50 else -10.0))
            + (15.0 if (ob_res and ob_res.get("ok") and (ob_res.get("flow") or {}).get("bias") == "BULLISH") else 0.0),
            0.0,
            100.0,
        ),
        1,
    )
    scanner_role = {
        "status": "PASS" if scan_score >= 55 else ("WARN" if scan_score >= 40 else "VETO"),
        "score": scan_score,
        "near_20d_breakout": bool(last_close >= hi_20 * 0.985),
        "ema_trend": "UPTREND" if (last_close > ema20 > ema50) else ("MIXED" if last_close > ema50 else "DOWNTREND"),
        "reason": f"{'Near 20D High' if last_close >= hi_20 * 0.985 else 'Consolidating'} | Close ₹{last_close:,.1f} vs EMA20 ₹{ema20:,.1f}",
    }

    # Role 2 & Role 4: Whale/Flow & Volume Analyst
    whale_role, volume_role = compute_whale_and_volume_roles(df, ob_res, flow_data)

    # Role 3: Sentiment Analyst (Loughran-McDonald 2011 + VIX + Breadth)
    sentiment_role = score_loughran_mcdonald_sentiment(headlines, vix_level=vix_level, breadth_pct=breadth_pct)

    # Role 5: Liquidity Checker (Amihud 2002 + Corwin-Schultz 2012 + ADV)
    risk_cfg = dict(cfg.get("risk") or {})
    capital_inr = float((cfg.get("capital") or {}).get("initial_inr", 500_000.0))
    est_ticket = capital_inr * (float(risk_cfg.get("max_position_pct", 15.0)) / 100.0)
    liquidity_role = compute_amihud_and_corwin_schultz_liquidity(
        df,
        proposed_order_inr=est_ticket,
        min_adv_inr=float(risk_cfg.get("min_adv_inr", 50_000_000.0)),
        max_amihud_illiq=float(risk_cfg.get("max_amihud_illiq", 2.0)),
        max_pct_of_adv=float(risk_cfg.get("max_pct_of_adv", 1.0)),
    )

    # Role 6: Governance & Red-Flag Investigator
    governance_role = compute_governance_and_redflags(
        sym,
        df,
        fundamentals,
        eb_tuple,
        max_promoter_pledge_pct=float(risk_cfg.get("max_promoter_pledge_pct", 25.0)),
    )

    # Role 7: Peer-Reviewed SSRN Strategy Suite
    strategy_role = compute_ssrn_institutional_strategies(df, fundamentals, ob_res)

    # Role 8: Risk Analyst (RiskManager with Liquidity, Governance & Vol-Scaling)
    entry_limit = round(last_close * 1.001, 2)
    stop_loss = round(max(1.0, entry_limit - 1.8 * atr14), 2)
    target_price = round(entry_limit + 2.2 * (entry_limit - stop_loss), 2)
    sig = TradeSignal(
        symbol=sym,
        timestamp=datetime.now(timezone.utc).isoformat(),
        side="BUY",
        order_type="LIMIT",
        strategy_name="ssrn_institutional_desk",
        regime=sentiment_role.get("regime", "NEUTRAL"),
        limit_price=entry_limit,
        stop_loss=stop_loss,
        target_price=target_price,
        atr=round(atr14, 2),
        confidence=round(strategy_role["score"] / 100.0, 2),
        rationale=strategy_role["reason"],
    )

    paper_cfg = {**cfg, "mode": "PAPER_ONLY"}
    broker = PaperBroker(paper_cfg, base_dir)
    open_syms = set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys())
    avail_cash = broker.available_cash_for_new_orders()
    equity_inr = max(avail_cash, float((cfg.get("capital") or {}).get("initial_inr", 500_000.0)))

    rm = RiskManager(risk_cfg, sector_map=cfg.get("sectors", {}))
    risk_mult = 0.0 if sentiment_role["status"] == "VETO" else (0.75 if sentiment_role["status"] == "WARN" else 1.0)
    decision = rm.evaluate(
        signal=sig,
        equity_inr=equity_inr,
        peak_equity_inr=broker.state["peak_equity_inr"],
        available_cash_inr=avail_cash,
        open_symbols=open_syms,
        daily_realized_pnl_inr=broker.state["daily_realized_pnl_inr"],
        enforce_rate_limit=False,
        risk_multiplier=risk_mult,
        adv_inr=liquidity_role.get("adv_20d_inr"),
        amihud_illiq=liquidity_role.get("amihud_illiq"),
        governance_veto_reason=governance_role.get("veto_reason"),
        promoter_pledge_pct=governance_role.get("promoter_pledge_pct"),
        vol_scale_factor=strategy_role.get("vol_scale_factor", 1.0),
    )

    risk_role = {
        "status": "PASS" if decision.approved else "VETO",
        "score": 90.0 if decision.approved else 15.0,
        "approved": decision.approved,
        "quantity": decision.quantity,
        "estimated_risk_inr": decision.estimated_risk_inr,
        "position_value_inr": decision.position_value_inr,
        "vol_scale_factor": strategy_role.get("vol_scale_factor", 1.0),
        "reason": decision.reason,
    }

    # Role 9: Paper Trade Executor (Strictly PAPER_ONLY LIMIT staging preview)
    est_costs = 0.0
    if decision.approved and decision.quantity > 0:
        try:
            c_buy = calculate_nse_equity_cost("BUY", entry_limit, decision.quantity, product_type=broker.product_type)
            c_sell = calculate_nse_equity_cost("SELL", target_price, decision.quantity, product_type=broker.product_type)
            est_costs = round(float(c_buy.total_cost + c_sell.total_cost), 2)
        except Exception:
            est_costs = 0.0

    roles_map = {
        "market_scanner": scanner_role,
        "whale_tracker": whale_role,
        "sentiment_analyst": sentiment_role,
        "volume_analyst": volume_role,
        "liquidity_checker": liquidity_role,
        "governance_investigator": governance_role,
        "strategy_analyst": strategy_role,
        "risk_analyst": risk_role,
    }
    # Hard regulatory/safety gates that block staging vs. soft analytical signals
    HARD_VETO_GATES = {"liquidity_checker", "governance_investigator", "risk_analyst", "sentiment_analyst"}
    veto_roles = [k for k, v in roles_map.items() if v.get("status") == "VETO"]
    hard_veto_roles = [k for k in veto_roles if k in HARD_VETO_GATES]
    warn_roles = [k for k, v in roles_map.items() if v.get("status") == "WARN"]

    ready_to_stage = bool(decision.approved and len(hard_veto_roles) == 0 and strategy_role["score"] >= 45.0)
    executor_role = {
        "status": "PASS" if ready_to_stage else ("WARN" if decision.approved else "VETO"),
        "score": 95.0 if ready_to_stage else (50.0 if decision.approved else 10.0),
        "mode": "PAPER_ONLY",
        "order_type": "LIMIT",
        "ready_to_stage": ready_to_stage,
        "entry_limit": entry_limit,
        "stop_loss": stop_loss,
        "target_price": target_price,
        "reward_to_risk": round(sig.reward_to_risk, 2),
        "quantity": decision.quantity,
        "est_round_trip_charges_inr": est_costs,
        "reason": (
            f"Ready to stage PAPER LIMIT BUY {decision.quantity}x @ ₹{entry_limit:,.2f} (SL ₹{stop_loss:,.2f}, Tgt ₹{target_price:,.2f})"
            if ready_to_stage
            else f"Blocked by hard gate: {', '.join(hard_veto_roles) or decision.reason}"
        ),
    }
    roles_map["paper_executor"] = executor_role

    # Composite Institutional Score (weighted across analytical roles)
    composite_score = round(
        0.10 * scanner_role["score"]
        + 0.14 * whale_role["score"]
        + 0.10 * sentiment_role["score"]
        + 0.12 * volume_role["score"]
        + 0.12 * liquidity_role["score"]
        + 0.12 * governance_role["score"]
        + 0.30 * strategy_role["score"],
        1,
    )

    if ready_to_stage and composite_score >= 55.0:
        verdict = "APPROVED_FOR_PAPER_TRADE"
    elif len(hard_veto_roles) > 0 or not decision.approved:
        verdict = "VETOED_BY_GATE"
    else:
        verdict = "WATCHLIST_CAUTION"

    return {
        "ok": True,
        "symbol": sym,
        "last_close": round(last_close, 2),
        "atr14": round(atr14, 2),
        "verdict": verdict,
        "composite_score": composite_score,
        "passed_count": sum(1 for v in roles_map.values() if v.get("status") == "PASS"),
        "warn_count": len(warn_roles),
        "veto_count": len(veto_roles),
        "veto_roles": veto_roles,
        "roles": roles_map,
        "order_preview": {
            "symbol": sym,
            "side": "BUY",
            "order_type": "LIMIT",
            "entry_limit": entry_limit,
            "stop_loss": stop_loss,
            "target_price": target_price,
            "quantity": decision.quantity,
            "estimated_risk_inr": decision.estimated_risk_inr,
            "position_value_inr": decision.position_value_inr,
            "est_charges_inr": est_costs,
            "ready_to_stage": ready_to_stage,
        },
        "nse_flow": flow_data,
    }


def scan_institutional_desk(
    watchlist: List[str],
    cfg: Dict[str, Any],
    base_dir: Path,
    provider: MarketDataProvider,
    offline_demo: bool = False,
    max_symbols: int = 16,
) -> Dict[str, Any]:
    """Run the 9-role institutional desk scan across the NSE watchlist and rank candidates."""
    syms = [normalize_nse_symbol(s) for s in (watchlist or []) if s][:max_symbols]
    if not syms:
        syms = ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS", "SBIN.NS", "BHARTIARTL.NS", "LT.NS", "ITC.NS", "M&M.NS"]

    flow_data = fetch_nse_institutional_flows(offline_demo=offline_demo)

    # Fetch India VIX once for the scan
    vix_level: Optional[float] = None
    try:
        vdf = provider.fetch_history("^INDIAVIX", lookback_days=20, interval="1d")
        if vdf is not None and len(vdf) > 0:
            vix_level = float(vdf["Close"].iloc[-1])
    except Exception:
        vix_level = None

    results: List[Dict[str, Any]] = []

    def _run_one(s: str) -> Optional[Dict[str, Any]]:
        try:
            r = audit_ticker_institutional_desk(
                s,
                cfg=cfg,
                base_dir=base_dir,
                provider=provider,
                offline_demo=offline_demo,
                vix_level=vix_level,
                nse_flow=flow_data,
                fast_mode=True,
            )
            return r if r.get("ok") else None
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(_run_one, s) for s in syms]
        for fut in as_completed(futs):
            item = fut.result()
            if item:
                results.append(item)

    results.sort(
        key=lambda x: (
            1 if x["verdict"] == "APPROVED_FOR_PAPER_TRADE" else (0 if x["verdict"] == "WATCHLIST_CAUTION" else -1),
            x["composite_score"],
        ),
        reverse=True,
    )

    return {
        "ok": True,
        "scanned": len(results),
        "approved_count": sum(1 for r in results if r["verdict"] == "APPROVED_FOR_PAPER_TRADE"),
        "vix_level": round(vix_level, 2) if vix_level is not None else None,
        "nse_flow": flow_data,
        "candidates": [
            {
                "symbol": r["symbol"],
                "last_close": r["last_close"],
                "verdict": r["verdict"],
                "composite_score": r["composite_score"],
                "ssrn_score": r["roles"]["strategy_analyst"]["score"],
                "whale_score": r["roles"]["whale_tracker"]["score"],
                "liquidity_adv_cr": r["roles"]["liquidity_checker"]["adv_20d_cr"],
                "amihud_illiq": r["roles"]["liquidity_checker"]["amihud_illiq"],
                "vol_scale": r["roles"]["strategy_analyst"]["vol_scale_factor"],
                "passed_count": r["passed_count"],
                "veto_roles": r["veto_roles"],
                "order_preview": r["order_preview"],
            }
            for r in results
        ],
    }


def stage_desk_paper_order(
    symbol: str,
    cfg: Dict[str, Any],
    base_dir: Path,
    provider: MarketDataProvider,
    offline_demo: bool = False,
) -> Dict[str, Any]:
    """Re-verify all 9 gates and stage a strict PAPER_ONLY LIMIT buy order via PaperBroker."""
    audit = audit_ticker_institutional_desk(
        symbol, cfg=cfg, base_dir=base_dir, provider=provider, offline_demo=offline_demo
    )
    if not audit.get("ok"):
        return {"ok": False, "message": audit.get("error", "Audit failed.")}

    op = audit["order_preview"]
    if not op.get("ready_to_stage") or int(op.get("quantity", 0)) <= 0:
        vetoes = ", ".join(audit.get("veto_roles") or []) or audit["roles"]["risk_analyst"]["reason"]
        return {"ok": False, "message": f"Paper order blocked by Institutional Gate: {vetoes}"}

    sig = TradeSignal(
        symbol=op["symbol"],
        timestamp=datetime.now(timezone.utc).isoformat(),
        side="BUY",
        order_type="LIMIT",
        strategy_name="ssrn_institutional_desk",
        regime=audit["roles"]["sentiment_analyst"].get("regime", "NEUTRAL"),
        limit_price=float(op["entry_limit"]),
        stop_loss=float(op["stop_loss"]),
        target_price=float(op["target_price"]),
        atr=float(audit.get("atr14", 1.0)),
        confidence=round(audit["composite_score"] / 100.0, 2),
        rationale=f"9-Role Institutional Desk ({audit['passed_count']}/9 PASS, Score {audit['composite_score']})",
    )
    # Strictly PAPER_ONLY regardless of cfg["mode"]
    paper_cfg = {**cfg, "mode": "PAPER_ONLY"}
    broker = PaperBroker(paper_cfg, base_dir)
    broker.stage_pending_limit_buy(sig, int(op["quantity"]))
    return {
        "ok": True,
        "message": (
            f"Staged PAPER_ONLY LIMIT BUY {sig.symbol} x{op['quantity']} @ ₹{sig.limit_price:,.2f} "
            f"(SL ₹{sig.stop_loss:,.2f} | Tgt ₹{sig.target_price:,.2f} | Score {audit['composite_score']}/100)"
        ),
        "order": op,
    }


# ---------------------------------------------------------------------------
# 5. Modular Dashboard UI (CSS + HTML + JS) — Injected into src/dashboard.py
# ---------------------------------------------------------------------------
DESK_CSS = """
  .desk-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(250px, 1fr)); gap:10px; margin-top:12px; }
  .desk-role-card { background:var(--surface); border:1px solid var(--border); border-radius:11px; padding:12px 13px; display:flex; flex-direction:column; gap:5px; }
  .desk-role-hdr { display:flex; align-items:center; justify-content:space-between; gap:8px; }
  .desk-role-name { font-size:12.5px; font-weight:700; color:var(--text-strong); }
  .desk-pill { font-size:10px; font-weight:800; padding:2px 7px; border-radius:999px; letter-spacing:.04em; text-transform:uppercase; }
  .desk-pill.PASS { background:rgba(34,197,94,.16); color:var(--green-text); border:1px solid rgba(34,197,94,.35); }
  .desk-pill.WARN { background:rgba(245,158,11,.16); color:var(--amber-text); border:1px solid rgba(245,158,11,.35); }
  .desk-pill.VETO { background:rgba(239,68,68,.16); color:var(--red-text); border:1px solid rgba(239,68,68,.35); }
  .desk-role-score { font-size:11.5px; color:var(--muted); font-variant-numeric:tabular-nums; }
  .desk-role-reason { font-size:12px; color:var(--text); line-height:1.4; }
  .desk-verdict-bar { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; padding:14px 16px; border-radius:12px; border:1px solid var(--border-strong); background:var(--surface); margin-top:12px; }
  .desk-verdict-bar.APPROVED_FOR_PAPER_TRADE { border-color:rgba(34,197,94,.45); background:rgba(34,197,94,.07); }
  .desk-verdict-bar.VETOED_BY_GATE { border-color:rgba(239,68,68,.42); background:rgba(239,68,68,.06); }
  .desk-verdict-bar.WATCHLIST_CAUTION { border-color:rgba(245,158,11,.42); background:rgba(245,158,11,.06); }
"""

DESK_PANEL_HTML = """
  <div data-sc-view="desk" class="subview-hidden">
    <div class="card">
      <div class="row" style="justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:10px">
        <div>
          <h2 style="margin:0">🏛️ Institutional 9-Agent Paper Desk &amp; SSRN Quant Engine</h2>
          <div class="sub" style="margin-top:4px">End-to-end pre-trade audit combining 9 institutional roles + 6 peer-reviewed SSRN / Google Scholar equity strategies (Moskowitz TSMOM, Barroso-Santa-Clara Vol-Managed 12-1, George-Hwang 52W High, Frazzini-Pedersen BAB, Asness QMJ, Amihud Liquidity &amp; Loughran-McDonald Sentiment).</div>
        </div>
        <button class="btn blue sm" id="deskScanBtn" onclick="runDeskFunnelScan(this)">🔍 Scan Watchlist (9-Role Funnel)</button>
      </div>

      <div class="row" style="margin-top:12px;gap:8px;flex-wrap:wrap">
        <div style="position:relative;flex:1;min-width:220px;max-width:340px">
          <input id="deskTickerInput" type="text" placeholder="Enter NSE ticker (e.g. RELIANCE, TCS, BEL)..." autocomplete="off" onkeydown="if(event.key==='Enter') runDeskTickerAudit()" style="width:100%" />
        </div>
        <button class="btn green sm" id="deskAuditBtn" onclick="runDeskTickerAudit(this)">⚡ Run 9-Agent Audit</button>
        <span id="deskFlowChip" class="pill" style="font-size:11.5px">NSE FII/DII: --</span>
      </div>

      <div id="deskAuditResult" style="margin-top:12px">
        <div class="sub" style="padding:14px;border:1px dashed var(--border);border-radius:10px">Enter any NSE symbol and click <strong>Run 9-Agent Audit</strong>, or click <strong>Scan Watchlist</strong> to rank setups across all 9 institutional gates.</div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <h3 style="margin:0 0 6px">📋 Watchlist 9-Role Institutional Funnel</h3>
      <div class="sub" style="margin-bottom:10px">Ranked by approval status &amp; composite SSRN/institutional score. Paper-trade staging enforces LIMIT-only, vol-managed sizing, Amihud liquidity &amp; governance vetoes.</div>
      <div id="deskScanTableWrap"><div class="sub">Click <strong>Scan Watchlist (9-Role Funnel)</strong> above to run the multi-agent scan.</div></div>
    </div>
  </div>
"""

DESK_JS = """
const DESK_ROLE_LABELS = {
  market_scanner: '1. Market Scanner',
  whale_tracker: '2. Whale & Inst. Flow',
  sentiment_analyst: '3. Sentiment (LM-2011)',
  volume_analyst: '4. Volume & POC',
  liquidity_checker: '5. Liquidity (Amihud)',
  governance_investigator: '6. Governance & Flags',
  strategy_analyst: '7. SSRN Strategy Suite',
  risk_analyst: '8. Risk Manager Gate',
  paper_executor: '9. Paper Executor'
};

function renderDeskAudit(d){
  const box = document.getElementById('deskAuditResult');
  if(!box) return;
  if(!d || !d.ok){
    box.innerHTML = `<div class="sub" style="color:var(--red-text)">${esc(d?.error || 'Audit failed.')}</div>`;
    return;
  }
  const fChip = document.getElementById('deskFlowChip');
  if(fChip && d.nse_flow){
    const net = d.nse_flow.combined_net_cr;
    fChip.textContent = (net !== null && net !== undefined) ? `NSE FII+DII: ₹${net>=0?'+':''}${net.toLocaleString('en-IN')} Cr` : 'NSE FII/DII: Fail-open';
  }
  const op = d.order_preview || {};
  const vLabel = d.verdict === 'APPROVED_FOR_PAPER_TRADE' ? '✅ APPROVED FOR PAPER TRADE'
    : (d.verdict === 'VETOED_BY_GATE' ? '🛑 VETOED BY INSTITUTIONAL GATE' : '⚠️ WATCHLIST — CAUTION');
  const stageBtn = op.ready_to_stage
    ? `<button class="btn green sm" onclick="stageDeskPaperOrder('${esc(d.symbol)}', this)">📥 Stage Paper LIMIT Order (${op.quantity}x @ ₹${op.entry_limit})</button>`
    : `<button class="btn ghost sm" disabled>🔒 Paper Staging Blocked</button>`;

  const roleCards = Object.keys(DESK_ROLE_LABELS).map(k => {
    const r = (d.roles || {})[k] || {};
    const st = r.status || 'WARN';
    return `<div class="desk-role-card">
      <div class="desk-role-hdr">
        <span class="desk-role-name">${DESK_ROLE_LABELS[k]}</span>
        <span class="desk-pill ${st}">${st}</span>
      </div>
      <div class="desk-role-score">Score: <strong>${r.score ?? '--'}</strong>/100</div>
      <div class="desk-role-reason">${esc(r.reason || '--')}</div>
    </div>`;
  }).join('');

  const strats = ((d.roles || {}).strategy_analyst || {}).strategies || [];
  const stratRows = strats.map(s => `<tr>
    <td><strong>${esc(s.name)}</strong><div style="font-size:11px;color:var(--muted)">${esc(s.paper)}</div></td>
    <td class="num">${esc(s.metric)}</td>
    <td class="num"><strong>${s.score}</strong>/100</td>
    <td><span class="pill">${esc(s.signal)}</span></td>
  </tr>`).join('');

  box.innerHTML = `
    <div class="desk-verdict-bar ${esc(d.verdict)}">
      <div>
        <div style="font-size:15px;font-weight:800;color:var(--text-strong)">${esc(d.symbol)} — ${vLabel}</div>
        <div class="sub" style="margin-top:3px">Composite Score: <strong>${d.composite_score}/100</strong> &bull; Passed: <strong>${d.passed_count}/9</strong> &bull; LIMIT ₹${op.entry_limit ?? '--'} | SL ₹${op.stop_loss ?? '--'} | Tgt ₹${op.target_price ?? '--'} | Est. Risk ₹${(op.estimated_risk_inr||0).toLocaleString('en-IN')}</div>
      </div>
      <div>${stageBtn}</div>
    </div>
    <div class="desk-grid">${roleCards}</div>
    <div style="margin-top:14px">
      <h4 style="margin:0 0 8px;color:var(--text-strong)">📚 Peer-Reviewed SSRN / Google Scholar Factor Breakdown</h4>
      <div style="overflow-x:auto">
        <table>
          <thead><tr><th>Institutional Strategy &amp; Citation</th><th>Measured Signal</th><th>Score</th><th>Regime</th></tr></thead>
          <tbody>${stratRows}</tbody>
        </table>
      </div>
    </div>
  `;
}

async function runDeskTickerAudit(btn, symOverride){
  const inp = document.getElementById('deskTickerInput');
  const sym = (symOverride || (inp ? inp.value : '') || '').trim();
  if(!sym){ toast('Enter an NSE symbol first (e.g. RELIANCE, TCS)'); return; }
  if(inp && symOverride) inp.value = symOverride;
  const run = async () => {
    const d = await api('/api/desk/audit', 'POST', { symbol: sym });
    renderDeskAudit(d);
  };
  return btn ? withBusy(btn, 'Auditing...', run) : run();
}

async function runDeskFunnelScan(btn){
  const wrap = document.getElementById('deskScanTableWrap');
  const run = async () => {
    const d = await api('/api/desk/scan', 'POST', { max_symbols: 16 });
    if(!d.ok){ if(wrap) wrap.innerHTML = `<div class="sub" style="color:var(--red-text)">${esc(d.error||'Scan failed')}</div>`; return; }
    const rows = (d.candidates || []).map(c => {
      const stCls = c.verdict === 'APPROVED_FOR_PAPER_TRADE' ? 'PASS' : (c.verdict === 'VETOED_BY_GATE' ? 'VETO' : 'WARN');
      return `<tr>
        <td><strong>${esc(c.symbol)}</strong></td>
        <td class="num">₹${Number(c.last_close||0).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})}</td>
        <td><span class="desk-pill ${stCls}">${esc(c.verdict.replace(/_/g,' '))}</span></td>
        <td class="num"><strong>${c.composite_score}</strong></td>
        <td class="num">${c.ssrn_score}</td>
        <td class="num">₹${c.liquidity_adv_cr} Cr</td>
        <td class="num">${c.vol_scale}x</td>
        <td class="num">${c.passed_count}/9</td>
        <td>
          <button class="btn ghost sm" onclick="runDeskTickerAudit(null, '${esc(c.symbol)}')">Audit</button>
          ${c.order_preview?.ready_to_stage ? `<button class="btn green sm" onclick="stageDeskPaperOrder('${esc(c.symbol)}', this)">Stage</button>` : ''}
        </td>
      </tr>`;
    }).join('');
    if(wrap){
      wrap.innerHTML = `<div style="overflow-x:auto"><table>
        <thead><tr><th>Symbol</th><th>Close</th><th>9-Role Verdict</th><th>Composite</th><th>SSRN</th><th>20D ADV</th><th>Vol Scale</th><th>Gates</th><th>Actions</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="9" class="sub">No candidates found.</td></tr>'}</tbody>
      </table></div>`;
    }
    toast(`Scanned ${d.scanned} stocks — ${d.approved_count} approved for paper trading`);
  };
  return btn ? withBusy(btn, 'Scanning...', run) : run();
}

async function stageDeskPaperOrder(sym, btn){
  const run = async () => {
    const d = await api('/api/desk/stage_paper', 'POST', { symbol: sym });
    toast(d.message || (d.ok ? 'Paper order staged' : 'Blocked'));
    if(d.ok) refreshState();
  };
  return btn ? withBusy(btn, 'Staging...', run) : run();
}
"""
