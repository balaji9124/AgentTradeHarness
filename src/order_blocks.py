"""Order Block Detection, Volume-at-Price (POC / 70% Value Area), 5-Signal Flow Confluence & Retest Edge Audit.

Brings intraday & swing Order Block microstructure analysis into NSE Advisor Pro using live NSE OHLCV data.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


def _compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    close = df["Close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low).abs(), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.rolling(window=max(2, period), min_periods=1).mean()


def _compute_vwap(df: pd.DataFrame) -> float:
    if df.empty:
        return 0.0
    tp = (df["High"].astype(float) + df["Low"].astype(float) + df["Close"].astype(float)) / 3.0
    vol = df["Volume"].astype(float).clip(lower=0.0)
    tot_vol = float(vol.sum())
    if tot_vol <= 0:
        return float(df["Close"].astype(float).iloc[-1])
    return float((tp * vol).sum() / tot_vol)


def compute_volume_profile(df: pd.DataFrame, bins: int = 18) -> Dict[str, Any]:
    """Compute a Volume-at-Price ladder with POC, 70% Value Area, VWAP, Buy%, and bar-derived CVD."""
    if df is None or df.empty or len(df) < 3:
        return {
            "ok": False,
            "poc": 0.0,
            "vah": 0.0,
            "val": 0.0,
            "vwap": 0.0,
            "buy_pct": 50.0,
            "cvd": 0.0,
            "levels": [],
        }

    window = df.tail(min(len(df), 120)).copy()
    hi = float(window["High"].astype(float).max())
    lo = float(window["Low"].astype(float).min())
    if hi <= lo or not math.isfinite(hi) or not math.isfinite(lo):
        last_c = float(window["Close"].astype(float).iloc[-1])
        return {
            "ok": True,
            "poc": round(last_c, 2),
            "vah": round(last_c, 2),
            "val": round(last_c, 2),
            "vwap": round(last_c, 2),
            "buy_pct": 50.0,
            "cvd": 0.0,
            "levels": [],
        }

    n_bins = max(8, min(32, int(bins)))
    step = (hi - lo) / n_bins
    buy_vols = np.zeros(n_bins, dtype=float)
    sell_vols = np.zeros(n_bins, dtype=float)

    total_buy = 0.0
    total_sell = 0.0
    for _, row in window.iterrows():
        r_hi = float(row["High"])
        r_lo = float(row["Low"])
        r_cl = float(row["Close"])
        r_vol = max(0.0, float(row.get("Volume", 0.0) or 0.0))
        if r_vol <= 0:
            continue
        rng = r_hi - r_lo
        buy_ratio = ((r_cl - r_lo) / rng) if rng > 1e-9 else 0.5
        buy_ratio = max(0.05, min(0.95, buy_ratio))
        b_v = r_vol * buy_ratio
        s_v = r_vol * (1.0 - buy_ratio)
        total_buy += b_v
        total_sell += s_v

        idx_lo = max(0, min(n_bins - 1, int((r_lo - lo) / step)))
        idx_hi = max(0, min(n_bins - 1, int((r_hi - lo) / step)))
        span = max(1, idx_hi - idx_lo + 1)
        buy_vols[idx_lo : idx_hi + 1] += b_v / span
        sell_vols[idx_lo : idx_hi + 1] += s_v / span

    tot_vols = buy_vols + sell_vols
    grand_vol = float(tot_vols.sum())
    avg_bin_vol = (grand_vol / n_bins) if n_bins > 0 else 1.0
    poc_idx = int(np.argmax(tot_vols)) if grand_vol > 0 else n_bins // 2
    poc_price = lo + (poc_idx + 0.5) * step

    # 70% Value Area expanding outward from POC
    va_set = {poc_idx}
    va_vol = float(tot_vols[poc_idx])
    left = poc_idx - 1
    right = poc_idx + 1
    target_va = grand_vol * 0.70
    while va_vol < target_va and (left >= 0 or right < n_bins):
        lv = float(tot_vols[left]) if left >= 0 else -1.0
        rv = float(tot_vols[right]) if right < n_bins else -1.0
        if rv >= lv and right < n_bins:
            va_set.add(right)
            va_vol += rv
            right += 1
        elif left >= 0:
            va_set.add(left)
            va_vol += lv
            left -= 1
        else:
            break

    val_price = lo + min(va_set) * step
    vah_price = lo + (max(va_set) + 1) * step
    vwap = _compute_vwap(window)
    buy_pct = (total_buy / (total_buy + total_sell) * 100.0) if (total_buy + total_sell) > 0 else 50.0
    cvd = total_buy - total_sell

    levels: List[Dict[str, Any]] = []
    for i in range(n_bins - 1, -1, -1):  # highest price at top
        p_bot = lo + i * step
        p_top = p_bot + step
        p_mid = (p_bot + p_top) / 2.0
        tv = float(tot_vols[i])
        bv = float(buy_vols[i])
        sv = float(sell_vols[i])
        rel = (tv / avg_bin_vol) if avg_bin_vol > 0 else 0.0
        levels.append(
            {
                "low": round(p_bot, 2),
                "high": round(p_top, 2),
                "mid": round(p_mid, 2),
                "volume": round(tv, 0),
                "buy_vol": round(bv, 0),
                "sell_vol": round(sv, 0),
                "buy_pct": round((bv / tv * 100.0) if tv > 0 else 50.0, 1),
                "rel_vol": round(rel, 2),
                "width_pct": round(min(100.0, (rel / 4.0) * 100.0), 1),
                "is_poc": i == poc_idx,
                "in_va": i in va_set,
            }
        )

    return {
        "ok": True,
        "poc": round(poc_price, 2),
        "vah": round(vah_price, 2),
        "val": round(val_price, 2),
        "vwap": round(vwap, 2),
        "buy_pct": round(buy_pct, 1),
        "cvd": round(cvd, 0),
        "levels": levels,
    }


def detect_order_blocks(
    df: pd.DataFrame,
    vwap: Optional[float] = None,
    max_blocks: int = 8,
    lookback_swing: int = 7,
    impulse_mult: float = 1.8,
) -> List[Dict[str, Any]]:
    """Detect active & recent Bullish/Bearish Order Blocks on closed OHLCV bars with quality scoring."""
    if df is None or df.empty or len(df) < lookback_swing + 6:
        return []

    work = df.tail(min(len(df), 200)).copy()
    opens = work["Open"].astype(float).to_numpy()
    highs = work["High"].astype(float).to_numpy()
    lows = work["Low"].astype(float).to_numpy()
    closes = work["Close"].astype(float).to_numpy()
    ranges = np.maximum(highs - lows, 1e-6)
    atr_series = _compute_atr(work, period=14).to_numpy()
    n = len(work)
    ltp = float(closes[-1])
    eff_vwap = float(vwap) if vwap is not None and vwap > 0 else _compute_vwap(work)
    idx_labels = [str(ts)[:16] for ts in work.index]

    raw_blocks: List[Dict[str, Any]] = []
    for i in range(lookback_swing, n - 2):
        avg_rng = float(np.mean(ranges[max(0, i - 14) : i])) if i > 0 else float(ranges[i])
        atr_here = float(atr_series[i]) if atr_series[i] > 0 else avg_rng
        prior_hi = float(np.max(highs[i - lookback_swing : i]))
        prior_lo = float(np.min(lows[i - lookback_swing : i]))

        # Check 1-3 bar impulse following candle i
        imp_end = min(n - 1, i + 3)
        fwd_high = float(np.max(highs[i + 1 : imp_end + 1]))
        fwd_low = float(np.min(lows[i + 1 : imp_end + 1]))
        bull_imp = fwd_high - lows[i]
        bear_imp = highs[i] - fwd_low

        side: Optional[str] = None
        impulse_ratio = 0.0
        if closes[i] < opens[i] and bull_imp >= impulse_mult * avg_rng and fwd_high > prior_hi:
            side = "BULLISH"
            impulse_ratio = bull_imp / max(avg_rng, 1e-6)
        elif closes[i] > opens[i] and bear_imp >= impulse_mult * avg_rng and fwd_low < prior_lo:
            side = "BEARISH"
            impulse_ratio = bear_imp / max(avg_rng, 1e-6)

        if not side:
            continue

        z_bot = float(lows[i])
        z_top = float(highs[i])
        z_width = max(z_top - z_bot, 1e-6)
        width_atr = z_width / max(atr_here, 1e-6)
        if width_atr >= 2.5:
            continue  # hard filter: too wide (> 2.5 ATR)

        # Evaluate mitigation & retests after impulse completes
        mitigated = False
        retested = False
        for j in range(min(n - 1, i + 2), n):
            if side == "BULLISH":
                if closes[j] < z_bot:
                    mitigated = True
                    break
                if lows[j] <= z_top and closes[j] >= z_bot:
                    retested = True
            else:
                if closes[j] > z_top:
                    mitigated = True
                    break
                if highs[j] >= z_bot and closes[j] <= z_top:
                    retested = True

        if mitigated:
            continue

        in_zone = (z_bot <= ltp <= z_top)
        if in_zone:
            status = "IN_ZONE"
            dist_pct = 0.0
        else:
            nearest_edge = z_top if ltp > z_top else z_bot
            dist_pct = abs(ltp - nearest_edge) / max(ltp, 1e-6) * 100.0
            if retested:
                status = "RETESTED_HELD"
            elif dist_pct <= 0.75:
                status = "APPROACHING"
            else:
                status = "UNTESTED"

        age_bars = (n - 1) - i
        quality = 100
        notes: List[str] = []
        if width_atr < 0.5:
            quality -= 10
            notes.append("thin (<0.5 ATR)")
        elif width_atr >= 1.5:
            quality -= 10
            notes.append("wide (>=1.5 ATR)")
        if age_bars >= 60:
            quality -= 25
            notes.append(f"stale ({age_bars} bars)")
        elif age_bars >= 30:
            quality -= 10
            notes.append(f"aging ({age_bars} bars)")
        if impulse_ratio >= 8.0:
            quality -= 25
            notes.append("exhaustion impulse")
        elif impulse_ratio >= 5.0:
            quality -= 12
            notes.append("extended impulse")
        if side == "BULLISH" and ltp < eff_vwap:
            quality -= 15
            notes.append("below VWAP")
        elif side == "BEARISH" and ltp > eff_vwap:
            quality -= 15
            notes.append("above VWAP")
        quality = max(10, min(100, quality))

        ref_stop = (z_bot - 0.5 * atr_here) if side == "BULLISH" else (z_top + 0.5 * atr_here)
        ref_entry = z_top if side == "BULLISH" else z_bot
        risk = max(abs(ref_entry - ref_stop), 0.05)
        ref_target = (ref_entry + 1.5 * risk) if side == "BULLISH" else (ref_entry - 1.5 * risk)

        raw_blocks.append(
            {
                "side": side,
                "low": round(z_bot, 2),
                "high": round(z_top, 2),
                "mid": round((z_bot + z_top) / 2.0, 2),
                "status": status,
                "distance_pct": round(dist_pct, 2),
                "width_atr": round(width_atr, 2),
                "impulse_mult": round(impulse_ratio, 2),
                "age_bars": int(age_bars),
                "quality": int(quality),
                "quality_notes": notes,
                "ref_entry": round(ref_entry, 2),
                "ref_stop": round(ref_stop, 2),
                "ref_target_15r": round(ref_target, 2),
                "formed_at": idx_labels[i],
            }
        )

    status_rank = {"IN_ZONE": 0, "APPROACHING": 1, "RETESTED_HELD": 2, "UNTESTED": 3}
    raw_blocks.sort(key=lambda b: (status_rank.get(b["status"], 9), -b["quality"], b["distance_pct"]))
    return raw_blocks[:max_blocks]


def compute_flow_confluence(
    ltp: float,
    chg_pct: float,
    profile: Dict[str, Any],
    blocks: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute 5-Signal Flow Confluence, Flow Strength (0-100), and Flow+OB Setup Score (0-100)."""
    vwap = float(profile.get("vwap", ltp) or ltp)
    poc = float(profile.get("poc", ltp) or ltp)
    buy_pct = float(profile.get("buy_pct", 50.0) or 50.0)
    cvd = float(profile.get("cvd", 0.0) or 0.0)

    bull_signals = {
        "above_vwap": ltp >= vwap,
        "above_poc": ltp >= poc,
        "buy_dom": buy_pct >= 50.0,
        "cvd_pos": cvd >= 0.0,
        "aligned_ob": any(b["side"] == "BULLISH" and b["distance_pct"] <= 2.5 for b in blocks),
    }
    bear_signals = {
        "below_vwap": ltp < vwap,
        "below_poc": ltp < poc,
        "sell_dom": buy_pct < 50.0,
        "cvd_neg": cvd < 0.0,
        "aligned_ob": any(b["side"] == "BEARISH" and b["distance_pct"] <= 2.5 for b in blocks),
    }
    bull_count = sum(1 for v in bull_signals.values() if v)
    bear_count = sum(1 for v in bear_signals.values() if v)
    bias = "BULLISH" if bull_count >= bear_count else "BEARISH"
    agree = bull_count if bias == "BULLISH" else bear_count
    signals = bull_signals if bias == "BULLISH" else bear_signals

    # Flow Strength (0-100)
    dom_score = min(100.0, abs(buy_pct - 50.0) * 4.0)
    vwap_dist = abs(ltp - vwap) / max(ltp, 1e-6) * 100.0
    vwap_score = max(0.0, min(100.0, 100.0 - abs(vwap_dist - 0.6) * 25.0))
    strength_score = round((agree / 5.0) * 60.0 + dom_score * 0.25 + vwap_score * 0.15, 1)

    # Best aligned OB contribution (0-20)
    aligned_obs = [b for b in blocks if b["side"] == bias]
    best_ob = aligned_obs[0] if aligned_obs else (blocks[0] if blocks else None)
    ob_pts = 0.0
    if best_ob and best_ob["side"] == bias:
        st = best_ob["status"]
        dist = float(best_ob["distance_pct"])
        if st == "IN_ZONE":
            base = 20.0
        elif st == "RETESTED_HELD" and dist <= 0.75:
            base = 17.0
        elif dist <= 0.75:
            base = 15.0
        elif dist <= 1.5:
            base = 10.0
        else:
            base = 5.0
        ob_pts = base * (float(best_ob["quality"]) / 100.0)

    mom_pts = min(20.0, abs(chg_pct) * 4.0)
    setup_score = round(min(100.0, strength_score * 0.60 + mom_pts + ob_pts), 1)

    return {
        "bias": bias,
        "agree_count": int(agree),
        "total_signals": 5,
        "signals": signals,
        "strength_score": strength_score,
        "setup_score": setup_score,
        "best_ob": best_ob,
    }


def evaluate_order_block_edge(
    df: pd.DataFrame,
    target_r: float = 1.5,
    stop_atr_mult: float = 0.5,
    cost_pct: float = 0.05,
) -> Dict[str, Any]:
    """Self-auditing historical Order Block retest backtest (LIMIT at OB edge, 0.5 ATR stop, 1.5R target)."""
    if df is None or df.empty or len(df) < 35:
        return {
            "ok": False,
            "trades": 0,
            "win_rate_pct": 0.0,
            "net_r": 0.0,
            "avg_r": 0.0,
            "rules": [],
            "note": "Need at least 35 candles to audit Order Block retest edge.",
        }

    work = df.tail(min(len(df), 300)).copy()
    opens = work["Open"].astype(float).to_numpy()
    highs = work["High"].astype(float).to_numpy()
    lows = work["Low"].astype(float).to_numpy()
    closes = work["Close"].astype(float).to_numpy()
    vols = work["Volume"].astype(float).clip(lower=0.0).to_numpy()
    ranges = np.maximum(highs - lows, 1e-6)
    atr = _compute_atr(work, 14).to_numpy()
    tp = (highs + lows + closes) / 3.0
    cum_vwap = np.cumsum(tp * vols) / np.maximum(np.cumsum(vols), 1e-6)

    n = len(work)
    trades: List[Dict[str, Any]] = []
    lookback = 7

    for i in range(lookback, n - 6):
        avg_rng = float(np.mean(ranges[max(0, i - 14) : i]))
        atr_here = float(atr[i]) if atr[i] > 0 else avg_rng
        prior_hi = float(np.max(highs[i - lookback : i]))
        prior_lo = float(np.min(lows[i - lookback : i]))
        imp_end = min(n - 3, i + 3)
        fwd_hi = float(np.max(highs[i + 1 : imp_end + 1]))
        fwd_lo = float(np.min(lows[i + 1 : imp_end + 1]))

        side: Optional[str] = None
        if closes[i] < opens[i] and (fwd_hi - lows[i]) >= 1.8 * avg_rng and fwd_hi > prior_hi:
            side = "BULLISH"
        elif closes[i] > opens[i] and (highs[i] - fwd_lo) >= 1.8 * avg_rng and fwd_lo < prior_lo:
            side = "BEARISH"
        if not side:
            continue

        z_bot, z_top = float(lows[i]), float(highs[i])
        width_atr = (z_top - z_bot) / max(atr_here, 1e-6)
        entry = z_top if side == "BULLISH" else z_bot
        stop = (z_bot - stop_atr_mult * atr_here) if side == "BULLISH" else (z_top + stop_atr_mult * atr_here)
        risk = abs(entry - stop)
        if risk <= 1e-6:
            continue
        target = (entry + target_r * risk) if side == "BULLISH" else (entry - target_r * risk)

        # Wait for first retest of zone edge
        entry_bar = None
        for j in range(imp_end + 1, min(n - 1, i + 45)):
            if side == "BULLISH" and lows[j] <= z_top and closes[j] >= z_bot:
                entry_bar = j
                break
            if side == "BEARISH" and highs[j] >= z_bot and closes[j] <= z_top:
                entry_bar = j
                break
        if entry_bar is None:
            continue

        age_at_retest = entry_bar - i
        with_vwap = (entry >= cum_vwap[entry_bar]) if side == "BULLISH" else (entry <= cum_vwap[entry_bar])
        cost_r = (entry * (cost_pct / 100.0)) / risk

        outcome_r: Optional[float] = None
        for k in range(entry_bar + 1, min(n, entry_bar + 25)):
            if side == "BULLISH":
                if lows[k] <= stop:
                    outcome_r = -1.0 - cost_r
                    break
                if highs[k] >= target:
                    outcome_r = target_r - cost_r
                    break
            else:
                if highs[k] >= stop:
                    outcome_r = -1.0 - cost_r
                    break
                if lows[k] <= target:
                    outcome_r = target_r - cost_r
                    break
        if outcome_r is None:
            exit_p = float(closes[min(n - 1, entry_bar + 24)])
            raw_r = ((exit_p - entry) / risk) if side == "BULLISH" else ((entry - exit_p) / risk)
            outcome_r = raw_r - cost_r

        trades.append(
            {
                "side": side,
                "r": round(float(outcome_r), 3),
                "win": outcome_r > 0,
                "narrow_ok": width_atr < 2.5,
                "fresh_ok": age_at_retest < 30,
                "with_vwap": bool(with_vwap),
            }
        )

    if not trades:
        return {
            "ok": True,
            "trades": 0,
            "win_rate_pct": 0.0,
            "net_r": 0.0,
            "avg_r": 0.0,
            "rules": [],
            "note": "No clean Order Block retests triggered in this candle window.",
        }

    wins = sum(1 for t in trades if t["win"])
    net_r = sum(t["r"] for t in trades)

    def _rule_row(name: str, key: str) -> Dict[str, Any]:
        met = [t for t in trades if t[key]]
        brk = [t for t in trades if not t[key]]
        met_wr = (sum(1 for t in met if t["win"]) / len(met) * 100.0) if met else 0.0
        met_r = sum(t["r"] for t in met)
        brk_r = sum(t["r"] for t in brk)
        if len(met) < 4:
            verdict = "UNCLEAR"
        elif met_r > 0 and (not brk or (met_r / len(met)) >= (brk_r / max(1, len(brk)))):
            verdict = "HOLDING"
        else:
            verdict = "WEAKENING"
        return {
            "rule": name,
            "met_trades": len(met),
            "met_win_pct": round(met_wr, 1),
            "met_net_r": round(met_r, 2),
            "broken_trades": len(brk),
            "broken_net_r": round(brk_r, 2),
            "verdict": verdict,
        }

    rules = [
        _rule_row("Zone Width < 2.5 × ATR", "narrow_ok"),
        _rule_row("Fresh Retest (< 30 bars)", "fresh_ok"),
        _rule_row("Aligned with Session VWAP", "with_vwap"),
    ]

    return {
        "ok": True,
        "trades": len(trades),
        "win_rate_pct": round(wins / len(trades) * 100.0, 1),
        "net_r": round(net_r, 2),
        "avg_r": round(net_r / len(trades), 3),
        "rules": rules,
        "note": f"Audited {len(trades)} historical OB retests (LIMIT at edge, {stop_atr_mult}×ATR stop, {target_r}R target, {cost_pct}% cost).",
    }


def _fetch_ob_df(symbol: str, provider: Any, interval: str = "15m") -> Tuple[pd.DataFrame, str]:
    """Fetch intraday or daily OHLCV DataFrame cleanly with automatic daily fallback."""
    sym = symbol if symbol.endswith(".NS") or symbol.startswith("^") else f"{symbol}.NS"
    if interval in ("5m", "15m"):
        try:
            df = provider.fetch_history(sym, lookback_days=7, interval=interval)
            if df is not None and len(df) >= 20:
                return df, interval
        except Exception:
            pass
    df = provider.fetch_history(sym, lookback_days=220, interval="1d")
    return df, "1d"


def analyze_ticker_order_blocks(
    symbol: str,
    provider: Any,
    interval: str = "15m",
    include_edge: bool = True,
) -> Dict[str, Any]:
    """Run complete Order Block, Volume-at-Price (POC/VA70), 5-Signal Flow Confluence, and Edge Audit for one NSE ticker."""
    clean = str(symbol or "").strip().upper()
    if not clean:
        return {"ok": False, "error": "Ticker symbol is required."}
    sym = clean if clean.endswith(".NS") or clean.startswith("^") else f"{clean}.NS"
    df, used_tf = _fetch_ob_df(sym, provider, interval=interval)
    if df is None or df.empty or len(df) < 10:
        return {"ok": False, "symbol": sym, "error": f"Insufficient OHLCV candles for {sym}."}

    ltp = float(df["Close"].astype(float).iloc[-1])
    prev = float(df["Close"].astype(float).iloc[-2]) if len(df) >= 2 else ltp
    chg_pct = ((ltp - prev) / prev * 100.0) if prev > 0 else 0.0

    profile = compute_volume_profile(df, bins=18)
    blocks = detect_order_blocks(df, vwap=profile.get("vwap"), max_blocks=8)
    flow = compute_flow_confluence(ltp, chg_pct, profile, blocks)
    edge = evaluate_order_block_edge(df) if include_edge else None

    return {
        "ok": True,
        "symbol": sym,
        "short_symbol": sym.replace(".NS", ""),
        "timeframe": used_tf,
        "bars": int(len(df)),
        "ltp": round(ltp, 2),
        "chg_pct": round(chg_pct, 2),
        "profile": profile,
        "blocks": blocks,
        "flow": flow,
        "edge": edge,
    }


def scan_order_blocks_funnel(
    symbols: List[str],
    provider: Any,
    interval: str = "15m",
    max_symbols: int = 18,
) -> Dict[str, Any]:
    """Scan a list of NSE stocks and rank them by Order Block proximity & 5-Signal Flow Confluence."""
    results: List[Dict[str, Any]] = []
    for raw in symbols[:max_symbols]:
        try:
            res = analyze_ticker_order_blocks(raw, provider, interval=interval, include_edge=False)
            if not res.get("ok"):
                continue
            flow = res["flow"]
            best_ob = flow.get("best_ob")
            results.append(
                {
                    "symbol": res["symbol"],
                    "short_symbol": res["short_symbol"],
                    "timeframe": res["timeframe"],
                    "ltp": res["ltp"],
                    "chg_pct": res["chg_pct"],
                    "bias": flow["bias"],
                    "agree_count": flow["agree_count"],
                    "strength_score": flow["strength_score"],
                    "setup_score": flow["setup_score"],
                    "signals": flow["signals"],
                    "poc": res["profile"]["poc"],
                    "vwap": res["profile"]["vwap"],
                    "buy_pct": res["profile"]["buy_pct"],
                    "best_ob": best_ob,
                    "active_ob_count": len(res["blocks"]),
                }
            )
        except Exception:
            continue

    results.sort(key=lambda r: (r["setup_score"], r["agree_count"], abs(r["chg_pct"])), reverse=True)
    bulls = sum(1 for r in results if r["bias"] == "BULLISH")
    bears = len(results) - bulls
    in_zone = sum(1 for r in results if r.get("best_ob") and r["best_ob"]["status"] == "IN_ZONE")

    return {
        "ok": True,
        "scanned": len(results),
        "bulls": bulls,
        "bears": bears,
        "in_zone_count": in_zone,
        "interval_requested": interval,
        "items": results,
    }


OB_CSS = """
  /* Order Blocks, Volume-at-Price & Flow Confluence */
  .ob-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 10px; margin-top: 10px; }
  .ob-tile {
    padding: 12px 14px; border-radius: 11px; background: var(--card2); border: 1px solid var(--border);
    display: flex; flex-direction: column; gap: 8px; transition: border-color .15s ease;
  }
  .ob-tile:hover { border-color: var(--blue); }
  .ob-tile.bull { border-left: 3px solid var(--green); }
  .ob-tile.bear { border-left: 3px solid var(--red); }
  .ob-badge {
    display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 700;
  }
  .ob-badge.inzone { background: rgba(16,185,129,.22); color: var(--green); border: 1px solid rgba(16,185,129,.45); }
  .ob-badge.approaching { background: rgba(245,158,11,.18); color: var(--amber); border: 1px solid rgba(245,158,11,.4); }
  .ob-badge.retested { background: rgba(59,130,246,.18); color: var(--blue); border: 1px solid rgba(59,130,246,.4); }
  .ob-badge.untested { background: var(--surface); color: var(--muted); border: 1px solid var(--border); }
  .ob-sig-row { display: flex; flex-wrap: wrap; gap: 4px; }
  .ob-sig { font-size: 10.5px; padding: 2px 6px; border-radius: 6px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); }
  .ob-sig.on { background: rgba(16,185,129,.16); color: var(--green); border-color: rgba(16,185,129,.4); font-weight: 600; }
  .ob-sig.on-bear { background: rgba(239,68,68,.16); color: var(--red); border-color: rgba(239,68,68,.4); font-weight: 600; }

  .vp-ladder { display: flex; flex-direction: column; gap: 3px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }
  .vp-row { display: grid; grid-template-columns: 74px 1fr 56px; align-items: center; gap: 8px; }
  .vp-bar-track { height: 14px; background: var(--surface); border-radius: 4px; overflow: hidden; display: flex; position: relative; border: 1px solid transparent; }
  .vp-row.poc .vp-bar-track { border-color: var(--text-strong); }
  .vp-row.va .vp-price { color: var(--text-strong); font-weight: 600; }
  .vp-bar-buy { height: 100%; background: rgba(16,185,129,.78); }
  .vp-bar-sell { height: 100%; background: rgba(239,68,68,.72); }
  .vp-price { color: var(--muted); text-align: right; }
  .vp-meta { color: var(--muted); font-size: 10.5px; }
"""


OB_PANEL_HTML = """
    <!-- ORDER BLOCKS, VOLUME-AT-PRICE & FLOW CONFLUENCE SUB-VIEW -->
    <div class="card" data-sc-view="orderblocks">
      <div class="row" style="justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <div>
          <h2 style="margin:0">🧱 Order Blocks, Volume-at-Price (POC) &amp; Flow Confluence</h2>
          <div class="sub">Detects unmitigated Bullish/Bearish Order Blocks (&lt;2.5×ATR), builds a real Volume-at-Price ladder (POC + 70% Value Area + VWAP), scores 5-signal Flow Confluence, and audits historical OB retest edge.</div>
        </div>
        <div class="row" style="gap:6px">
          <select id="obInterval" style="width:auto;margin:0">
            <option value="15m">15m Intraday</option>
            <option value="5m">5m Intraday</option>
            <option value="1d">1D Swing</option>
          </select>
          <select id="obSideFilter" style="width:auto;margin:0" onchange="renderOrderBlockFunnel()">
            <option value="ALL">All Sides</option>
            <option value="BULLISH">Bullish Only</option>
            <option value="BEARISH">Bearish Only</option>
          </select>
          <button class="btn green" id="obScanBtn" onclick="runOrderBlockFunnel(this)">🧱 Scan Order Blocks</button>
        </div>
      </div>
      <div class="regime-bar" id="obSummaryLine">Click <strong>🧱 Scan Order Blocks</strong> to rank your NSE watchlist by Order Block proximity, POC/VWAP flow confluence, and setup quality.</div>
      <div class="ob-grid" id="obFunnelGrid"></div>
    </div>

    <div class="card" data-sc-view="orderblocks" id="obInspectorCard">
      <div class="row" style="justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <div>
          <h3 style="margin:0">🔬 Single-Stock Order Block Inspector, Volume-at-Price Ladder &amp; Edge Audit</h3>
          <div class="sub">Inspect any NSE stock's Volume-at-Price POC/70% Value Area, active Order Block zones, and self-auditing OB retest backtest (LIMIT at edge, 0.5×ATR stop, 1.5R target).</div>
        </div>
        <div class="row" style="gap:6px">
          <input id="obTickerInput" type="text" autocomplete="off" value="RELIANCE" placeholder="Type NSE ticker or company name..." style="width:220px;margin:0" />
          <button class="btn" id="obInspectBtn" onclick="runOrderBlockInspect(this)">🔬 Inspect &amp; Audit Edge</button>
        </div>
      </div>
      <div id="obInspectBody"><div class="sub">Enter any NSE symbol above or click <strong>🔬 Inspect</strong> on any funnel tile.</div></div>
    </div>
"""


OB_JS = """
/* ===== Order Blocks, Volume-at-Price & Edge Audit ===== */
let OB_LAST_FUNNEL = [];

function _obStatusBadge(st){
  const map = {
    IN_ZONE: ['inzone', '🎯 IN ZONE'],
    APPROACHING: ['approaching', '⚡ APPROACHING'],
    RETESTED_HELD: ['retested', '✅ RETESTED HELD'],
    UNTESTED: ['untested', '🧱 UNTESTED'],
  };
  const pair = map[st] || ['untested', st || '--'];
  return `<span class="ob-badge ${pair[0]}">${escHtml(pair[1])}</span>`;
}

async function runOrderBlockFunnel(btn){
  const tf = document.getElementById('obInterval')?.value || '15m';
  const sum = document.getElementById('obSummaryLine');
  const grid = document.getElementById('obFunnelGrid');
  await withBusy(btn || document.getElementById('obScanBtn'), 'Scanning OBs...', async ()=>{
    const res = await apiFetch('/api/orderblocks/scan', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({interval: tf})
    });
    if(!res || !res.ok){
      showToast((res && res.error) || 'Order Block scan failed.', 'err');
      return;
    }
    OB_LAST_FUNNEL = res.items || [];
    if(sum){
      sum.innerHTML = `Scanned <strong>${res.scanned}</strong> NSE stocks (${escHtml(tf)}) · <strong>${res.bulls}</strong> Bullish / <strong>${res.bears}</strong> Bearish · <strong>${res.in_zone_count}</strong> currently <strong>IN ZONE</strong>.`;
    }
    renderOrderBlockFunnel();
    if(OB_LAST_FUNNEL.length && grid){
      const topSym = OB_LAST_FUNNEL[0].short_symbol;
      const inp = document.getElementById('obTickerInput');
      if(inp && !inp.dataset.userEdited) inp.value = topSym;
    }
  });
}

function renderOrderBlockFunnel(){
  const grid = document.getElementById('obFunnelGrid');
  if(!grid) return;
  const sideFilter = document.getElementById('obSideFilter')?.value || 'ALL';
  const rows = OB_LAST_FUNNEL.filter(r => sideFilter === 'ALL' || r.bias === sideFilter);
  if(!rows.length){
    grid.innerHTML = '<div class="sub" style="padding:8px">No matching stocks yet. Click <strong>🧱 Scan Order Blocks</strong> above.</div>';
    return;
  }
  grid.innerHTML = rows.map(r=>{
    const isBull = r.bias === 'BULLISH';
    const sigCls = isBull ? 'on' : 'on-bear';
    const s = r.signals || {};
    const sigPills = isBull ? [
      ['LTP≥VWAP', s.above_vwap], ['LTP≥POC', s.above_poc], ['Buy≥50%', s.buy_dom], ['CVD≥0', s.cvd_pos], ['OB Align', s.aligned_ob]
    ] : [
      ['LTP<VWAP', s.below_vwap], ['LTP<POC', s.below_poc], ['Sell>50%', s.sell_dom], ['CVD<0', s.cvd_neg], ['OB Align', s.aligned_ob]
    ];
    const ob = r.best_ob;
    const obLine = ob
      ? `${_obStatusBadge(ob.status)} <span style="font-size:12px;color:var(--text-strong);font-weight:600">₹${ob.low}–₹${ob.high}</span> <span class="sub">(${ob.distance_pct}% away · Q${ob.quality})</span>`
      : '<span class="sub">No active unmitigated OB (&lt;2.5×ATR)</span>';
    return `
      <div class="ob-tile ${isBull ? 'bull' : 'bear'}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
          <div>
            <strong style="font-size:14.5px;color:var(--text-strong)">${escHtml(r.short_symbol)}</strong>
            <span style="font-size:12.5px;margin-left:6px;color:${r.chg_pct>=0?'var(--green)':'var(--red)'}">₹${r.ltp} (${r.chg_pct>=0?'+':''}${r.chg_pct}%)</span>
          </div>
          <span class="pill" style="font-size:11px">Setup ${r.setup_score}/100 · ${r.agree_count}/5</span>
        </div>
        <div>${obLine}</div>
        <div class="ob-sig-row">${sigPills.map(([lbl, on])=>`<span class="ob-sig ${on ? sigCls : ''}">${lbl}</span>`).join('')}</div>
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:11.5px;color:var(--muted)">
          <span>POC ₹${r.poc} · VWAP ₹${r.vwap} · Buy ${r.buy_pct}%</span>
          <div class="row" style="gap:4px">
            <button class="btn ghost sm" onclick="inspectOrderBlockSymbol('${escHtml(r.short_symbol)}')">🔬 Inspect</button>
            <button class="btn ghost sm" onclick="jumpToDeepDive('${escHtml(r.short_symbol)}')">📊 Chart</button>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

function inspectOrderBlockSymbol(sym){
  const inp = document.getElementById('obTickerInput');
  if(inp){ inp.value = sym; inp.dataset.userEdited = '1'; }
  document.getElementById('obInspectorCard')?.scrollIntoView({behavior:'smooth', block:'start'});
  runOrderBlockInspect();
}

async function runOrderBlockInspect(btn){
  const sym = (document.getElementById('obTickerInput')?.value || '').trim();
  const tf = document.getElementById('obInterval')?.value || '15m';
  const body = document.getElementById('obInspectBody');
  if(!sym){ showToast('Enter an NSE symbol first.', 'err'); return; }
  await withBusy(btn || document.getElementById('obInspectBtn'), 'Analyzing...', async ()=>{
    const res = await apiFetch('/api/orderblocks/analyze', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({symbol: sym, interval: tf, include_edge: true})
    });
    if(!res || !res.ok){
      if(body) body.innerHTML = `<div class="sub" style="color:var(--red)">${escHtml((res && res.error) || 'Analysis failed.')}</div>`;
      return;
    }
    const prof = res.profile || {};
    const flow = res.flow || {};
    const blocks = res.blocks || [];
    const edge = res.edge || {};

    const vpHtml = (prof.levels || []).map(lv=>{
      const buyW = (lv.width_pct * (lv.buy_pct / 100)).toFixed(1);
      const sellW = (lv.width_pct * (1 - lv.buy_pct / 100)).toFixed(1);
      const tags = [];
      if(lv.is_poc) tags.push('POC');
      if(Math.abs(lv.mid - res.ltp) <= Math.max(0.5, (lv.high - lv.low))) tags.push('LTP');
      return `
        <div class="vp-row ${lv.is_poc?'poc':''} ${lv.in_va?'va':''}" title="Band ₹${lv.low}–₹${lv.high} | Buy ${lv.buy_pct}% | ${lv.rel_vol}x avg vol">
          <div class="vp-price">₹${lv.mid.toFixed(1)}</div>
          <div class="vp-bar-track">
            <div class="vp-bar-buy" style="width:${buyW}%"></div>
            <div class="vp-bar-sell" style="width:${sellW}%"></div>
          </div>
          <div class="vp-meta">${tags.join(' ') || (lv.rel_vol + 'x')}</div>
        </div>
      `;
    }).join('');

    const obRows = blocks.length ? blocks.map(b=>`
      <tr>
        <td><strong style="color:${b.side==='BULLISH'?'var(--green)':'var(--red)'}">${b.side}</strong></td>
        <td>${_obStatusBadge(b.status)}</td>
        <td>₹${b.low}–₹${b.high}</td>
        <td>${b.distance_pct}%</td>
        <td>${b.width_atr}×ATR</td>
        <td><strong>${b.quality}/100</strong> <span class="sub">${escHtml((b.quality_notes||[]).join(', '))}</span></td>
        <td>Entry ₹${b.ref_entry} · SL ₹${b.ref_stop} · 1.5R ₹${b.ref_target_15r}</td>
      </tr>
    `).join('') : '<tr><td colspan="7" class="sub">No active unmitigated Order Blocks (&lt;2.5×ATR) in this window.</td></tr>';

    const ruleRows = (edge.rules || []).map(r=>`
      <tr>
        <td><strong>${escHtml(r.rule)}</strong></td>
        <td>${r.met_trades} trades (${r.met_win_pct}% win · ${r.met_net_r>=0?'+':''}${r.met_net_r}R)</td>
        <td>${r.broken_trades} trades (${r.broken_net_r>=0?'+':''}${r.broken_net_r}R)</td>
        <td><span class="ob-badge ${r.verdict==='HOLDING'?'inzone':(r.verdict==='WEAKENING'?'approaching':'untested')}">${escHtml(r.verdict)}</span></td>
      </tr>
    `).join('');

    if(body){
      body.innerHTML = `
        <div class="kpis" style="margin-bottom:12px">
          <div class="kpi"><div class="k">${escHtml(res.short_symbol)} (${escHtml(res.timeframe)})</div><div class="v">₹${res.ltp}</div><div class="s" style="color:${res.chg_pct>=0?'var(--green)':'var(--red)'}">${res.chg_pct>=0?'+':''}${res.chg_pct}%</div></div>
          <div class="kpi"><div class="k">Flow Bias &amp; Confluence</div><div class="v" style="color:${flow.bias==='BULLISH'?'var(--green)':'var(--red)'}">${escHtml(flow.bias)} (${flow.agree_count}/5)</div><div class="s">Setup Score: ${flow.setup_score}/100</div></div>
          <div class="kpi"><div class="k">POC / 70% Value Area</div><div class="v">₹${prof.poc}</div><div class="s">VA: ₹${prof.val} – ₹${prof.vah} · VWAP ₹${prof.vwap}</div></div>
          <div class="kpi"><div class="k">OB Retest Edge Audit</div><div class="v">${edge.trades || 0} trades</div><div class="s">Win ${edge.win_rate_pct || 0}% · Net ${(edge.net_r||0)>=0?'+':''}${edge.net_r || 0}R</div></div>
        </div>
        <div class="grid2" style="gap:14px;align-items:start">
          <div>
            <h4 style="margin:0 0 8px 0">📊 Volume-at-Price Ladder (Green = Buy · Red = Sell · Bold = 70% VA)</h4>
            <div class="vp-ladder">${vpHtml || '<div class="sub">No volume profile bars available.</div>'}</div>
          </div>
          <div>
            <h4 style="margin:0 0 8px 0">🧪 Order-Block Rule Health (Edge Report)</h4>
            <div class="sub" style="margin-bottom:6px">${escHtml(edge.note || '')}</div>
            <div style="overflow-x:auto">
              <table>
                <thead><tr><th>Rule</th><th>Met Rule</th><th>Broke Rule</th><th>Status</th></tr></thead>
                <tbody>${ruleRows || '<tr><td colspan="4" class="sub">Not enough retests yet.</td></tr>'}</tbody>
              </table>
            </div>
          </div>
        </div>
        <h4 style="margin:14px 0 6px 0">🧱 Active Unmitigated Order Blocks</h4>
        <div style="overflow-x:auto">
          <table>
            <thead><tr><th>Side</th><th>Status</th><th>Zone</th><th>Dist</th><th>Width</th><th>Quality</th><th>Reference Plan (0.5×ATR SL / 1.5R)</th></tr></thead>
            <tbody>${obRows}</tbody>
          </table>
        </div>
      `;
    }
  });
}
"""
