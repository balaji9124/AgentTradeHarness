"""Dynamic NSE Multi-Horizon Opportunity Scanner (Intraday Breakouts/Scalps, Short, Medium & Long-Term).

Breaks out of fixed watchlists by combining:
  1) Live NSE Official MCP Market Movers (top gainers / volume shockers across the entire NSE)
  2) Full NSE Liquid Directory (127+ Nifty 50, Nifty Next 50 & high-liquidity Midcaps)
  3) User watchlist & synced Tickertape portfolio holdings

Every opportunity is validated through multi-layer institutional guardrails:
  - Trend / VWAP / Regime alignment
  - Volume confirmation & liquidity checks
  - Strict Reward:Risk >= 1.5x with LIMIT-only entries & ATR/structural stops (SEBI compliant)
  - India VIX halt guard & Pre-Earnings Blackout checks
  - Institutional overlay (Intrinsic DCF, Fundamental Moat/Risk, Systematic Quant Technicals)
"""

from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.institutional_research import compute_auto_stock_intelligence
from src.nse_official_mcp import NSEOfficialMCPClient, strip_ns_suffix
from src.rotation_engine import build_rotation_rebalance_plan
from src.strategies import (
    TradeSignal,
    compute_indicators,
    compute_market_breadth_pct,
    detect_regime,
    evaluate_bb_mean_reversion,
    evaluate_ema_rsi_trend,
)
from src.ticker_research import NSE_TICKER_DIRECTORY, fetch_fundamentals

_SYM_RE = re.compile(r"^[A-Z][A-Z0-9&-]{1,19}$")


def _extract_symbols_from_nse_movers(payload: Any) -> List[str]:
    """Recursively extract valid NSE equity symbols from NSE Official MCP market movers responses."""
    found: List[str] = []
    seen: set[str] = set()

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k in ("symbol", "SYMBOL", "ticker", "tradingsymbol", "name"):
                val = obj.get(k)
                if isinstance(val, str):
                    s = strip_ns_suffix(val)
                    if _SYM_RE.match(s) and s not in ("NIFTY", "BANKNIFTY", "INDIAVIX", "SENSEX") and s not in seen:
                        seen.add(s)
                        found.append(f"{s}.NS")
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    _walk(payload)
    return found


def build_dynamic_universe(
    cfg: Dict[str, Any],
    base_dir: Path,
    universe_mode: str = "dynamic",
    nse_mcp: Optional[NSEOfficialMCPClient] = None,
    offline: bool = False,
) -> Dict[str, Any]:
    """Assemble the scan universe dynamically instead of relying on a static watchlist."""
    mode = (universe_mode or "dynamic").strip().lower()
    watchlist_syms = [
        s if str(s).endswith(".NS") else f"{strip_ns_suffix(str(s))}.NS"
        for s in (cfg.get("watchlist") or [])
        if str(s).strip()
    ]
    directory_syms = [
        f"{sym}.NS"
        for sym, (_, sector) in NSE_TICKER_DIRECTORY.items()
        if sector != "ETF"
    ]

    # Include user's synced Tickertape holdings if available
    portfolio_syms: List[str] = []
    from src.secure_store import TICKERTAPE_PORTFOLIO_NAME, resolve_secret_path, safe_read_json
    tt_path = resolve_secret_path(
        TICKERTAPE_PORTFOLIO_NAME,
        base_dir=Path(base_dir),
        legacy_rel="state/tickertape_portfolio.json",
    )
    snap = safe_read_json(tt_path, default=None)
    if isinstance(snap, dict):
        try:
            for row in snap.get("indian_equities") or []:
                nse_sym = row.get("nse_symbol") or row.get("symbol")
                if nse_sym:
                    clean = nse_sym if str(nse_sym).endswith(".NS") else f"{strip_ns_suffix(str(nse_sym))}.NS"
                    portfolio_syms.append(clean)
        except Exception:
            pass

    live_mover_syms: List[str] = []
    if mode == "dynamic" and not offline:
        try:
            client = nse_mcp or NSEOfficialMCPClient(cfg)
            if client.enabled:
                mv = client.get_live_movers(top_n=25)
                if mv.get("ok"):
                    live_mover_syms = _extract_symbols_from_nse_movers(mv.get("data"))
        except Exception:
            live_mover_syms = []

    if mode == "watchlist":
        combined = list(dict.fromkeys(watchlist_syms))
    elif mode == "nse_broad":
        combined = list(dict.fromkeys(watchlist_syms + directory_syms + portfolio_syms))
    else:
        combined = list(dict.fromkeys(live_mover_syms + watchlist_syms + portfolio_syms + directory_syms))

    return {
        "mode": mode,
        "symbols": combined,
        "total_count": len(combined),
        "live_movers_count": len(live_mover_syms),
        "live_movers": live_mover_syms[:25],
        "directory_count": len(directory_syms),
        "watchlist_count": len(watchlist_syms),
    }


def detect_intraday_breakout_or_scalp(
    symbol: str,
    df_intra: pd.DataFrame,
    interval: str = "5m",
    min_rr: float = 1.5,
) -> Optional[Dict[str, Any]]:
    """Detect institutional-grade Intraday ORB-15 + VWAP Breakouts or VWAP/EMA9 Pullback Scalps."""
    if df_intra is None or df_intra.empty or len(df_intra) < 25:
        return None

    df = df_intra.copy()
    dates = df.index.normalize()
    latest_day = dates[-1]
    session = df[dates == latest_day].copy()
    if len(session) < 6:
        session = df.tail(30).copy()

    close_all = df["Close"]
    high_all = df["High"]
    low_all = df["Low"]
    vol_all = df["Volume"]

    ema9 = close_all.ewm(span=9, adjust=False).mean()
    ema21 = close_all.ewm(span=21, adjust=False).mean()
    vol_sma20 = vol_all.rolling(20, min_periods=5).mean().replace(0.0, np.nan)

    delta = close_all.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / 14.0, min_periods=10, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / 14.0, min_periods=10, adjust=False).mean()
    rsi_s = (100.0 - (100.0 / (1.0 + avg_gain / avg_loss.replace(0.0, np.nan)))).fillna(50.0)

    prev_c = close_all.shift(1)
    tr = pd.concat([high_all - low_all, (high_all - prev_c).abs(), (low_all - prev_c).abs()], axis=1).max(axis=1)
    atr_s = tr.ewm(alpha=1.0 / 14.0, min_periods=10, adjust=False).mean()

    # Session VWAP
    tp = (session["High"] + session["Low"] + session["Close"]) / 3.0
    cum_vol = session["Volume"].cumsum().replace(0.0, np.nan)
    vwap_s = (tp * session["Volume"]).cumsum() / cum_vol

    # Opening Range (first 15 minutes of latest session)
    orb_bars = 3 if interval == "5m" else 1
    orb_slice = session.iloc[: min(orb_bars, len(session) - 1)]
    orb_high = float(orb_slice["High"].max())
    orb_low = float(orb_slice["Low"].min())

    last_idx = df.index[-1]
    prev_idx = df.index[-2]
    c = float(df.loc[last_idx, "Close"])
    o = float(df.loc[last_idx, "Open"])
    lo = float(df.loc[last_idx, "Low"])
    v = float(df.loc[last_idx, "Volume"])
    prev_close = float(df.loc[prev_idx, "Close"])
    prev_low = float(df.loc[prev_idx, "Low"])
    e9 = float(ema9.loc[last_idx])
    e21 = float(ema21.loc[last_idx])
    rsi = float(rsi_s.loc[last_idx])
    atr = float(atr_s.loc[last_idx])
    vsma = float(vol_sma20.loc[last_idx]) if pd.notna(vol_sma20.loc[last_idx]) else 0.0
    vwap = float(vwap_s.iloc[-1]) if pd.notna(vwap_s.iloc[-1]) else c

    if atr <= 0 or c <= 0 or vsma <= 0:
        return None

    vol_ratio = round(v / vsma, 2)
    avg_turnover_inr = float((df["Close"].tail(20) * df["Volume"].tail(20)).median())
    liquid_ok = avg_turnover_inr >= 1_500_000.0  # >= ₹15L median bar turnover for tight intraday spread

    bullish_bar = c > o and c > prev_close
    above_vwap = c > vwap
    trend_aligned = e9 > e21

    setup_type = None
    rationale = ""
    stop_loss = 0.0
    target_price = 0.0

    # Setup 1: ORB-15 + VWAP + Volume Surge Breakout
    if (
        bullish_bar
        and above_vwap
        and trend_aligned
        and c > orb_high
        and vol_ratio >= 1.4
        and 52.0 <= rsi <= 78.0
    ):
        setup_type = "ORB-15 + VWAP Breakout"
        limit_price = round(c * 1.0005, 2)
        stop_loss = round(max(vwap - 0.25 * atr, limit_price - 1.25 * atr, orb_low), 2)
        if stop_loss >= limit_price:
            stop_loss = round(limit_price - 1.15 * atr, 2)
        risk = limit_price - stop_loss
        target_price = round(limit_price + max(1.8, min_rr) * risk, 2)
        rationale = (
            f"Broke above 15m ORB High (₹{orb_high:.2f}) & VWAP (₹{vwap:.2f}) with {vol_ratio:.1f}x volume surge, "
            f"EMA9>EMA21, RSI {rsi:.1f}. MIS auto-square-off by 3:15 PM IST."
        )
    # Setup 2: VWAP / EMA9 Pullback Scalp
    elif (
        bullish_bar
        and above_vwap
        and trend_aligned
        and (min(lo, prev_low) <= max(vwap, e9) + 0.35 * atr)
        and vol_ratio >= 1.15
        and 48.0 <= rsi <= 72.0
    ):
        setup_type = "VWAP / EMA9 Scalp"
        limit_price = round(c * 1.0005, 2)
        stop_loss = round(min(vwap, e9, lo) - 0.30 * atr, 2)
        if stop_loss <= 0 or (limit_price - stop_loss) > 1.5 * atr:
            stop_loss = round(limit_price - 1.15 * atr, 2)
        risk = limit_price - stop_loss
        target_price = round(limit_price + max(1.6, min_rr) * risk, 2)
        rationale = (
            f"Clean bounce off VWAP (₹{vwap:.2f}) / EMA9 (₹{e9:.2f}) with {vol_ratio:.1f}x volume, "
            f"RSI {rsi:.1f}. Tight ATR scalp — MIS auto-square-off by 3:15 PM IST."
        )
    else:
        return None

    risk = limit_price - stop_loss
    reward = target_price - limit_price
    if risk <= 0 or (reward / risk) < min_rr:
        return None

    rr = round(reward / risk, 2)
    guardrails = [
        ("Liquid Intraday Turnover", liquid_ok),
        ("Above Session VWAP", above_vwap),
        ("EMA9 > EMA21 Trend", trend_aligned),
        (f"Volume Surge ({vol_ratio:.1f}x)", vol_ratio >= 1.15),
        (f"R:R >= {min_rr:.1f}x ({rr:.2f}x)", rr >= min_rr),
        ("LIMIT + ATR Stop (SEBI)", True),
    ]
    passed = sum(1 for _, ok in guardrails if ok)
    conf_pct = int(min(95, round(58 + (passed / len(guardrails)) * 28 + min(9.0, (vol_ratio - 1.0) * 6.0))))

    return {
        "symbol": symbol,
        "horizon": "intraday",
        "horizon_label": "Intraday (5m)",
        "setup_type": setup_type,
        "product_type": "MIS",
        "order_type": "LIMIT",
        "side": "BUY",
        "timestamp": str(last_idx),
        "ltp": round(c, 2),
        "limit_price": limit_price,
        "stop_loss": stop_loss,
        "target_price": target_price,
        "rr_ratio": rr,
        "atr": round(atr, 2),
        "vwap": round(vwap, 2),
        "orb_high": round(orb_high, 2),
        "vol_ratio": vol_ratio,
        "rsi": round(rsi, 1),
        "confidence_pct": conf_pct,
        "guardrails": [{"label": lbl, "ok": ok} for lbl, ok in guardrails],
        "guardrails_passed": passed,
        "guardrails_total": len(guardrails),
        "rationale": rationale,
    }


def _evaluate_donchian_breakout(symbol: str, df_ind: pd.DataFrame) -> Optional[TradeSignal]:
    """20-day high volume breakout in structural uptrend for Short-Term Swing."""
    if len(df_ind) < 60:
        return None
    row = df_ind.iloc[-1]
    prev_20_high = float(df_ind["High"].iloc[-21:-1].max())
    c = float(row["Close"])
    o = float(row["Open"])
    e50 = float(row["ema_slow"])
    e100 = float(row.get("ema_long", e50))
    rsi = float(row["rsi"])
    atr = float(row["atr"])
    vsma = float(row["vol_sma20"]) if pd.notna(row["vol_sma20"]) else 0.0
    vol = float(row["Volume"])
    if atr <= 0 or vsma <= 0 or e50 <= 0:
        return None
    vol_ratio = vol / vsma
    if c > prev_20_high and c > o and c > e50 > e100 and vol_ratio >= 1.35 and 52.0 <= rsi <= 74.0:
        limit_px = round(c * 1.001, 2)
        stop_px = round(limit_px - 2.0 * atr, 2)
        if stop_px <= 0 or stop_px >= limit_px:
            return None
        target_px = round(limit_px + 2.4 * (limit_px - stop_px), 2)
        return TradeSignal(
            symbol=symbol,
            timestamp=str(df_ind.index[-1]),
            side="BUY",
            order_type="LIMIT",
            strategy_name="donchian_20d_breakout",
            regime="BREAKOUT",
            limit_price=limit_px,
            stop_loss=stop_px,
            target_price=target_px,
            atr=round(atr, 2),
            confidence=round(min(0.92, 0.65 + min(0.20, (vol_ratio - 1.0) * 0.12)), 2),
            rationale=(
                f"20-day high breakout above ₹{prev_20_high:.2f} with {vol_ratio:.1f}x volume, "
                f"Close > EMA50 > EMA100, RSI {rsi:.1f}."
            ),
        )
    return None


def scan_multi_horizon_opportunities(
    cfg: Dict[str, Any],
    base_dir: Path,
    universe_mode: str = "dynamic",
    horizons: Optional[List[str]] = None,
    intraday_interval: str = "5m",
    offline: bool = False,
    nse_mcp: Optional[NSEOfficialMCPClient] = None,
    max_per_horizon: int = 8,
) -> Dict[str, Any]:
    """Run a unified Dynamic-Universe scan across Intraday, Short-Term, Medium-Term & Long-Term horizons."""
    requested = set(horizons or ["intraday", "short_term", "medium_term", "long_term"])
    uni = build_dynamic_universe(cfg, base_dir, universe_mode=universe_mode, nse_mcp=nse_mcp, offline=offline)
    symbols = uni["symbols"]

    cache_dir = Path(base_dir) / str(cfg.get("data", {}).get("cache_dir", "data/cache"))
    provider = MarketDataProvider(cache_dir, offline_demo=offline, offline_regime="bull")

    strat_cfg = cfg.get("strategy", {})
    core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
    vix_cfg = strat_cfg.get("vix_guard", {})
    vix_sym = str(vix_cfg.get("symbol", "^INDIAVIX"))
    halt_vix = float(vix_cfg.get("halt_vix", 26.0))
    caution_vix = float(vix_cfg.get("caution_vix", 20.0))

    # 1. Fetch daily OHLCV concurrently across the entire dynamic universe + benchmarks
    daily_fetch_list = list(dict.fromkeys(symbols + [core_sym, "^NSEI", vix_sym]))
    daily_data = provider.fetch_watchlist_parallel(daily_fetch_list, lookback_days=260, interval="1d", max_workers=8)

    # Check India VIX guard
    vix_level: Optional[float] = None
    vix_halted = False
    vix_df = daily_data.get(vix_sym)
    if vix_df is not None and not vix_df.empty:
        vix_level = round(float(vix_df["Close"].iloc[-1]), 2)
        if bool(vix_cfg.get("enabled", True)) and vix_level >= halt_vix:
            vix_halted = True

    nifty_df = daily_data.get("^NSEI")
    if nifty_df is None or nifty_df.empty:
        nifty_df = daily_data.get(core_sym)

    # Compute indicators & market breadth across daily universe
    stock_daily = {s: df for s, df in daily_data.items() if s in symbols and len(df) >= 60}
    ind_map: Dict[str, pd.DataFrame] = {}
    for sym, df in stock_daily.items():
        try:
            ind_map[sym] = compute_indicators(df, strat_cfg)
        except Exception:
            continue

    latest_ts = max((df.index[-1] for df in ind_map.values()), default=None)
    breadth_pct = round(compute_market_breadth_pct(ind_map, latest_ts), 1) if latest_ts is not None else 50.0

    eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
    ecal = EarningsCalendar(
        cache_file=Path(base_dir) / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
        blackout_days=int(eb_cfg.get("days_before", 4)),
        manual_overrides=eb_cfg.get("manual_dates"),
        offline=offline,
    )

    out_buckets: Dict[str, List[Dict[str, Any]]] = {
        "intraday": [],
        "short_term": [],
        "medium_term": [],
        "long_term": [],
    }
    stageable_signals: Dict[str, Dict[str, Any]] = {}

    # ── HORIZON 1: INTRADAY BREAKOUTS & SCALPS (5m / 15m) ──
    if "intraday" in requested and not vix_halted:
        # Prioritize live NSE movers + highest daily relative volume / momentum liquid stocks (top 30)
        scored_intra: List[Tuple[float, str]] = []
        mover_set = set(uni.get("live_movers") or [])
        for sym, df_i in ind_map.items():
            last = df_i.iloc[-1]
            vol_sma = float(last["vol_sma20"]) if pd.notna(last["vol_sma20"]) else 1.0
            rel_vol = float(last["Volume"]) / max(1.0, vol_sma)
            rs = float(last.get("rs_score", 0.0) or 0.0)
            bonus = 2.0 if sym in mover_set else 0.0
            scored_intra.append((bonus + rel_vol + max(0.0, rs * 2.0), sym))
        scored_intra.sort(key=lambda x: x[0], reverse=True)
        intra_candidates = [sym for _, sym in scored_intra[:30]]

        intra_data = provider.fetch_watchlist_parallel(
            intra_candidates,
            lookback_days=5,
            interval=intraday_interval,
            max_workers=8,
        )
        for sym, df_m in intra_data.items():
            opp = detect_intraday_breakout_or_scalp(sym, df_m, interval=intraday_interval, min_rr=1.5)
            if not opp:
                continue
            eb_blk, _days, eb_note = ecal.check_blackout(sym)
            opp["earnings_blackout"] = eb_blk
            opp["guardrails"].append({"label": "Earnings Clear", "ok": not eb_blk})
            opp["guardrails"].append({"label": "India VIX OK", "ok": not vix_halted})
            opp["guardrails_total"] = len(opp["guardrails"])
            opp["guardrails_passed"] = sum(1 for g in opp["guardrails"] if g["ok"])
            if not eb_blk:
                out_buckets["intraday"].append(opp)
                stageable_signals[sym] = {
                    "signal": TradeSignal(
                        symbol=sym,
                        timestamp=opp["timestamp"],
                        side="BUY",
                        order_type="LIMIT",
                        strategy_name=f"intraday_{intraday_interval}",
                        regime="INTRADAY",
                        limit_price=opp["limit_price"],
                        stop_loss=opp["stop_loss"],
                        target_price=opp["target_price"],
                        atr=opp["atr"],
                        confidence=round(opp["confidence_pct"] / 100.0, 2),
                        rationale=opp["rationale"],
                    ).to_dict(),
                    "weight": 0.08,
                }
        out_buckets["intraday"].sort(key=lambda x: (x["confidence_pct"], x["vol_ratio"]), reverse=True)
        out_buckets["intraday"] = out_buckets["intraday"][:max_per_horizon]

    # ── HORIZON 2: SHORT-TERM SWING (3 Days – 4 Weeks) ──
    if "short_term" in requested and not vix_halted:
        swing_hits: List[Tuple[TradeSignal, str]] = []
        for sym, df_ind in ind_map.items():
            regime = detect_regime(df_ind.iloc[-1], strat_cfg)
            sig = evaluate_ema_rsi_trend(sym, df_ind, strat_cfg, regime)
            label = "EMA/RSI Pullback Trend"
            if sig is None:
                sig = _evaluate_donchian_breakout(sym, df_ind)
                label = "20-Day Volume Breakout"
            if sig is None:
                sig = evaluate_bb_mean_reversion(sym, df_ind, strat_cfg, regime)
                label = "Bollinger Oversold Bounce"
            if sig is not None:
                swing_hits.append((sig, label))

        swing_hits.sort(key=lambda x: (x[0].confidence, x[0].reward_to_risk), reverse=True)
        for sig, setup_lbl in swing_hits[: max_per_horizon * 2]:
            eb_blk, _days, eb_note = ecal.check_blackout(sig.symbol)
            if eb_blk:
                continue
            df_ind = ind_map.get(sig.symbol)
            last_vol = float(df_ind["Volume"].iloc[-1]) if df_ind is not None else 0.0
            vsma = float(df_ind["vol_sma20"].iloc[-1]) if (df_ind is not None and pd.notna(df_ind["vol_sma20"].iloc[-1])) else 1.0
            vol_ratio = round(last_vol / max(1.0, vsma), 2)
            guardrails = [
                {"label": f"Breadth OK ({breadth_pct:.0f}%)", "ok": breadth_pct >= float(strat_cfg.get("min_breadth_pct", 40.0))},
                {"label": "India VIX Clear", "ok": not vix_halted},
                {"label": f"R:R >= 1.5x ({sig.reward_to_risk:.2f}x)", "ok": sig.reward_to_risk >= 1.5},
                {"label": "Earnings Clear", "ok": not eb_blk},
                {"label": "LIMIT + ATR Stop (SEBI)", "ok": True},
            ]
            passed = sum(1 for g in guardrails if g["ok"])
            conf_pct = int(min(96, round(sig.confidence * 100)))
            out_buckets["short_term"].append({
                "symbol": sig.symbol,
                "horizon": "short_term",
                "horizon_label": "Short-Term Swing (3d–4w)",
                "setup_type": setup_lbl,
                "product_type": "CNC",
                "order_type": "LIMIT",
                "side": "BUY",
                "timestamp": sig.timestamp,
                "ltp": round(float(df_ind["Close"].iloc[-1]), 2) if df_ind is not None else sig.limit_price,
                "limit_price": sig.limit_price,
                "stop_loss": sig.stop_loss,
                "target_price": sig.target_price,
                "rr_ratio": sig.reward_to_risk,
                "atr": sig.atr,
                "vol_ratio": vol_ratio,
                "confidence_pct": conf_pct,
                "guardrails": guardrails,
                "guardrails_passed": passed,
                "guardrails_total": len(guardrails),
                "rationale": sig.rationale,
            })
            stageable_signals.setdefault(sig.symbol, {"signal": sig.to_dict(), "weight": 0.12})
            if len(out_buckets["short_term"]) >= max_per_horizon:
                break

    # ── HORIZON 3: MEDIUM-TERM POSITIONAL (1 – 6 Months, Full Dynamic Rotation) ──
    regime_note = "Nifty regime evaluated"
    risk_on = True
    if "medium_term" in requested:
        rot_cfg = {**cfg, "strategy": {**strat_cfg, "active": "dual_factor_ensemble"}}
        plan = build_rotation_rebalance_plan(daily_data, rot_cfg, open_positions={})
        risk_on = bool(plan.get("risk_on", True))
        regime_note = str(plan.get("regime_note", ""))
        for sig in (plan.get("buy_signals") or [])[:max_per_horizon]:
            eb_blk, _days, _eb_note = ecal.check_blackout(sig.symbol)
            guardrails = [
                {"label": "Nifty > 200-EMA Risk-On", "ok": risk_on},
                {"label": "Top Vol-Adj RS Leader", "ok": True},
                {"label": "India VIX Clear", "ok": not vix_halted},
                {"label": "Earnings Clear", "ok": not eb_blk},
                {"label": "LIMIT + Catastrophe Stop", "ok": True},
            ]
            passed = sum(1 for g in guardrails if g["ok"])
            out_buckets["medium_term"].append({
                "symbol": sig.symbol,
                "horizon": "medium_term",
                "horizon_label": "Medium-Term Positional (1–6m)",
                "setup_type": "Dual-Factor Momentum & Low-Vol Leader",
                "product_type": "CNC",
                "order_type": "LIMIT",
                "side": "BUY",
                "timestamp": sig.timestamp,
                "ltp": round(sig.limit_price / 1.002, 2),
                "limit_price": sig.limit_price,
                "stop_loss": sig.stop_loss,
                "target_price": sig.target_price,
                "rr_ratio": sig.reward_to_risk,
                "atr": sig.atr,
                "confidence_pct": int(min(96, round(sig.confidence * 100))),
                "guardrails": guardrails,
                "guardrails_passed": passed,
                "guardrails_total": len(guardrails),
                "rationale": sig.rationale,
            })
            stageable_signals.setdefault(
                sig.symbol,
                {"signal": sig.to_dict(), "weight": (plan.get("target_weights") or {}).get(sig.symbol, 0.15)},
            )

    # ── HORIZON 4: LONG-TERM COMPOUNDERS & VALUE (1 – 5+ Years, Institutional DCF + Moat) ──
    if "long_term" in requested:
        # Pre-select top 14 structurally strong low-vol leaders (Close > EMA100) from the dynamic universe
        lt_candidates: List[Tuple[float, str]] = []
        for sym, df_ind in ind_map.items():
            if len(df_ind) < 120:
                continue
            c = float(df_ind["Close"].iloc[-1])
            e100 = float(df_ind["ema_long"].iloc[-1])
            rs_v = float(df_ind.get("rs_vol_adj", pd.Series([0.0])).iloc[-1] or 0.0)
            vol_ann = float(df_ind["Close"].pct_change().tail(63).std() * np.sqrt(252.0))
            if c >= e100 * 0.96 and vol_ann <= 0.42:
                lt_candidates.append((rs_v - vol_ann * 0.5, sym))
        lt_candidates.sort(key=lambda x: x[0], reverse=True)
        shortlist = [sym for _, sym in lt_candidates[:14]]

        def _eval_lt(sym: str) -> Optional[Dict[str, Any]]:
            df_raw = stock_daily.get(sym)
            if df_raw is None or df_raw.empty:
                return None
            fund = fetch_fundamentals(sym, offline=offline)
            eb_blk, _days, eb_note = ecal.check_blackout(sym)
            inst = compute_auto_stock_intelligence(
                sym,
                df_raw,
                fund,
                nifty_df=nifty_df,
                earnings_info={"blackout": eb_blk, "note": eb_note},
                open_positions={},
            )
            conv = float(inst.get("conviction_score", 5.0) or 5.0)
            dcf = inst.get("dcf") or {}
            gs = inst.get("goldman") or {}
            cit = inst.get("citadel") or {}
            risk_sc = int(gs.get("risk_score", 5) or 5)
            verdict = str(dcf.get("verdict") or "N/A")
            upside = dcf.get("upside_pct")
            moat = str(gs.get("moat") or "Moderate")

            if conv < 5.8 or risk_sc > 6:
                return None
            c = round(float(df_raw["Close"].iloc[-1]), 2)
            atr = float(ind_map[sym]["atr"].iloc[-1]) if sym in ind_map else c * 0.02
            limit_px = round(cit.get("entry") or c, 2)
            stop_px = round(cit.get("stop_loss") or (limit_px * 0.85), 2)
            if stop_px >= limit_px:
                stop_px = round(limit_px * 0.85, 2)
            target_px = round(
                dcf.get("intrinsic_value")
                if (dcf.get("intrinsic_value") and float(dcf["intrinsic_value"]) > limit_px * 1.15)
                else limit_px * 1.30,
                2,
            )
            rr = round((target_px - limit_px) / max(0.01, limit_px - stop_px), 2)
            guardrails = [
                {"label": f"Institutional Conviction {conv:.1f}/10", "ok": conv >= 6.5},
                {"label": f"DCF {verdict}" + (f" ({upside:+.0f}%)" if upside is not None else ""), "ok": verdict in ("UNDERVALUED", "FAIR")},
                {"label": f"{moat} Moat • Risk {risk_sc}/10", "ok": risk_sc <= 5},
                {"label": "Earnings Clear", "ok": not eb_blk},
                {"label": "Staggered LIMIT Zone", "ok": True},
            ]
            passed = sum(1 for g in guardrails if g["ok"])
            up_str = f"DCF {upside:+.1f}% ({verdict})" if upside is not None else f"DCF {verdict}"
            return {
                "symbol": sym,
                "horizon": "long_term",
                "horizon_label": "Long-Term Compounder (1–5y)",
                "setup_type": "DCF Value + Moat Compounder" if verdict == "UNDERVALUED" else "Quality Structural Compounder",
                "product_type": "CNC",
                "order_type": "LIMIT",
                "side": "BUY",
                "timestamp": str(df_raw.index[-1]),
                "ltp": c,
                "limit_price": limit_px,
                "stop_loss": stop_px,
                "target_price": target_px,
                "rr_ratio": rr,
                "atr": round(atr, 2),
                "conviction_score": conv,
                "dcf_verdict": verdict,
                "dcf_upside_pct": upside,
                "moat": moat,
                "risk_score": risk_sc,
                "confidence_pct": int(min(96, round(conv * 9.5))),
                "guardrails": guardrails,
                "guardrails_passed": passed,
                "guardrails_total": len(guardrails),
                "institutional": inst,
                "rationale": f"{up_str}, {moat} moat, Risk {risk_sc}/10, Systematic Quant {cit.get('rating', 'HOLD')}. Accumulate in staggered CNC LIMIT tranches.",
            }

        with ThreadPoolExecutor(max_workers=4) as pool:
            lt_results = [r for r in pool.map(_eval_lt, shortlist) if r is not None]
        lt_results.sort(key=lambda x: (x["conviction_score"], x.get("dcf_upside_pct") or 0.0), reverse=True)
        out_buckets["long_term"] = lt_results[:max_per_horizon]
        for r in out_buckets["long_term"]:
            stageable_signals.setdefault(
                r["symbol"],
                {
                    "signal": TradeSignal(
                        symbol=r["symbol"],
                        timestamp=r["timestamp"],
                        side="BUY",
                        order_type="LIMIT",
                        strategy_name="long_term_compounder",
                        regime="LONG_TERM",
                        limit_price=r["limit_price"],
                        stop_loss=r["stop_loss"],
                        target_price=r["target_price"],
                        atr=r["atr"],
                        confidence=round(r["confidence_pct"] / 100.0, 2),
                        rationale=r["rationale"],
                    ).to_dict(),
                    "weight": 0.15,
                },
            )

    return {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "universe": {
            "mode": uni["mode"],
            "total_symbols": uni["total_count"],
            "scanned_daily": len(ind_map),
            "live_movers_added": uni["live_movers_count"],
        },
        "market_guard": {
            "risk_on": risk_on,
            "regime_note": regime_note,
            "breadth_pct": breadth_pct,
            "india_vix": vix_level,
            "vix_caution": bool(vix_level is not None and vix_level >= caution_vix),
            "vix_halted": vix_halted,
        },
        "counts": {k: len(v) for k, v in out_buckets.items()},
        "horizons": out_buckets,
        "stageable_signals": stageable_signals,
    }


def format_telegram_opportunities(
    scan_res: Dict[str, Any],
    horizons: Optional[List[str]] = None,
    max_per_section: int = 3,
) -> str:
    """Format multi-horizon dynamic NSE opportunities into a concise, strictly HTML-escaped Telegram message."""
    uni = scan_res.get("universe") or {}
    mg = scan_res.get("market_guard") or {}
    buckets = scan_res.get("horizons") or {}

    vix = mg.get("india_vix")
    vix_str = f"VIX {vix}" + (" (HALTED)" if mg.get("vix_halted") else "") if vix is not None else "VIX N/A"
    lines = [
        "🚀 <b>NSE Dynamic Opportunities</b>",
        (
            f"Scanned <b>{uni.get('scanned_daily', 0)}/{uni.get('total_symbols', 0)}</b> NSE stocks "
            f"(+{uni.get('live_movers_added', 0)} movers) | Breadth <b>{mg.get('breadth_pct', 0)}%</b> | {html.escape(vix_str)}"
        ),
    ]
    if mg.get("vix_halted"):
        lines.append("⚠️ <b>India VIX Guard Active:</b> New intraday/swing entries are paused.")

    section_meta = [
        ("intraday", "⚡ Intraday Breakouts &amp; Scalps"),
        ("short_term", "📈 Short-Term Swing (3d–4w)"),
        ("medium_term", "🚀 Medium-Term Positional (1–6m)"),
        ("long_term", "🏛️ Long-Term Compounders (1–5y)"),
    ]
    wanted = set(horizons or [k for k, _ in section_meta])
    any_hit = False
    for key, title in section_meta:
        if key not in wanted:
            continue
        rows = buckets.get(key) or []
        if not rows:
            continue
        any_hit = True
        lines.append(f"\n<b>{title}</b>")
        for x in rows[:max_per_section]:
            sym = html.escape(str(x.get("symbol", "")))
            setup = html.escape(str(x.get("setup_type", "")))
            prod = html.escape(str(x.get("product_type", "CNC")))
            gp = int(x.get("guardrails_passed", 0))
            gt = int(x.get("guardrails_total", 0))
            lines.append(
                f"• <b>{sym}</b> ({prod} LIMIT ₹{float(x.get('limit_price', 0)):,.1f}) | "
                f"SL ₹{float(x.get('stop_loss', 0)):,.1f} | Tgt ₹{float(x.get('target_price', 0)):,.1f} "
                f"(R:R {float(x.get('rr_ratio', 0)):.1f}x) | {int(x.get('confidence_pct', 0))}% [{gp}/{gt}] — {setup}"
            )
    if not any_hit:
        lines.append("\nNo setups passed all institutional guardrails right now. Try <code>/opportunities long</code> or check back during market hours.")
    lines.append("\n<i>Tip: /opportunities intraday | short | medium | long</i>")
    return "\n".join(lines)
