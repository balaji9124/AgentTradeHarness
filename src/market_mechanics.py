"""Live NSE market mechanics analyzer (VWAP, RVOL, ORB, RS, stop proximity) and deduplicated news sentinel."""

from __future__ import annotations

import hashlib
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.llm_brain import fetch_yahoo_news_headlines

USER_AGENT = "NSE-Paper-Trader/1.0"
INDIAN_MARKET_RSS_FEEDS = [
    "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "https://www.moneycontrol.com/rss/marketreports.xml",
]


@dataclass(frozen=True)
class TickerMechanics:
    symbol: str
    ltp: float
    prev_close: float
    day_change_pct: float
    gap_pct: float
    vwap_proxy: float
    vs_vwap_pct: float
    rvol: float
    ema20: float
    ema50: float
    ema100: float
    rsi14: float
    atr14: float
    rs_63d_pct: float
    orb_status: str  # "BREAKOUT_UP", "BREAKDOWN_DOWN", "INSIDE_RANGE"
    spread_bps: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_ticker_mechanics(
    symbol: str,
    df: pd.DataFrame,
    live_quote: Optional[Dict[str, Any]] = None,
) -> Optional[TickerMechanics]:
    """Compute actionable market mechanics from OHLCV history + optional live broker quote."""
    if df is None or len(df) < 25:
        return None
    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    open_s = df["Open"].astype(float)
    vol = df["Volume"].astype(float)

    last_close = float(close.iloc[-1])
    prev_close = float(close.iloc[-2]) if len(close) >= 2 else last_close
    ltp = float(live_quote["ltp"]) if (live_quote and live_quote.get("ltp")) else last_close
    bar_open = float(open_s.iloc[-1])
    bar_high = max(float(high.iloc[-1]), ltp)
    bar_low = min(float(low.iloc[-1]), ltp)

    day_chg = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
    gap_pct = ((bar_open - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0

    # Typical-price 5-bar VWAP proxy (or intraday VWAP when live feed supplies intraday bars)
    tp = (high + low + close) / 3.0
    v_tail = vol.tail(5)
    vwap = float((tp.tail(5) * v_tail).sum() / v_tail.sum()) if float(v_tail.sum()) > 0 else ltp
    vs_vwap = ((ltp - vwap) / vwap * 100.0) if vwap > 0 else 0.0

    avg_vol = float(vol.tail(21).iloc[:-1].mean()) if len(vol) >= 21 else float(vol.mean())
    rvol = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0

    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    ema100 = float(close.ewm(span=100, adjust=False).mean().iloc[-1])

    delta = close.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    rs_val = float(gain.iloc[-1]) / max(1e-9, float(loss.iloc[-1]))
    rsi14 = 100.0 - (100.0 / (1.0 + rs_val))

    tr = pd.concat(
        [high - low, (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1
    ).max(axis=1)
    atr14 = float(tr.rolling(14, min_periods=5).mean().iloc[-1])
    rs_63d = (
        ((ltp / float(close.iloc[-64])) - 1.0) * 100.0
        if len(close) >= 64 and float(close.iloc[-64]) > 0
        else 0.0
    )

    prev_hi = float(high.iloc[-2]) if len(high) >= 2 else bar_high
    prev_lo = float(low.iloc[-2]) if len(low) >= 2 else bar_low
    if ltp > prev_hi and rvol >= 1.2:
        orb = "BREAKOUT_UP"
    elif ltp < prev_lo and rvol >= 1.2:
        orb = "BREAKDOWN_DOWN"
    else:
        orb = "INSIDE_RANGE"

    spread_bps = None
    if live_quote and live_quote.get("bid") and live_quote.get("ask") and ltp > 0:
        spread_bps = round(((float(live_quote["ask"]) - float(live_quote["bid"])) / ltp) * 10_000.0, 2)

    return TickerMechanics(
        symbol=symbol,
        ltp=round(ltp, 2),
        prev_close=round(prev_close, 2),
        day_change_pct=round(day_chg, 2),
        gap_pct=round(gap_pct, 2),
        vwap_proxy=round(vwap, 2),
        vs_vwap_pct=round(vs_vwap, 2),
        rvol=round(rvol, 2),
        ema20=round(ema20, 2),
        ema50=round(ema50, 2),
        ema100=round(ema100, 2),
        rsi14=round(rsi14, 1),
        atr14=round(atr14, 2),
        rs_63d_pct=round(rs_63d, 2),
        orb_status=orb,
        spread_bps=spread_bps,
    )


def detect_urgent_position_alerts(
    positions: Dict[str, Dict[str, Any]],
    mechanics_map: Dict[str, TickerMechanics],
    stop_proximity_pct: float = 1.5,
    sharp_drop_pct: float = 3.0,
) -> List[Dict[str, Any]]:
    """Detect P0 Urgent risk alerts on open positions (stop proximity or sharp intraday drop)."""
    alerts: List[Dict[str, Any]] = []
    for sym, pos in positions.items():
        m = mechanics_map.get(sym)
        if m is None:
            continue
        sl = float(pos.get("stop_loss", 0.0))
        if sl > 0 and m.ltp > 0:
            dist_pct = ((m.ltp - sl) / m.ltp) * 100.0
            if dist_pct <= stop_proximity_pct:
                alerts.append({
                    "priority": "P0",
                    "type": "STOP_PROXIMITY",
                    "symbol": sym,
                    "ltp": m.ltp,
                    "stop_loss": sl,
                    "dist_pct": round(dist_pct, 2),
                    "message": (
                        f"🔴 <b>P0 STOP PROXIMITY: {sym}</b>\n"
                        f"LTP ₹{m.ltp:,.2f} is only <b>{dist_pct:.2f}%</b> above GTT SL ₹{sl:,.2f} "
                        f"(Day {m.day_change_pct:+.2f}%, RVOL {m.rvol:.1f}x)."
                    ),
                })
        if m.day_change_pct <= -abs(sharp_drop_pct):
            alerts.append({
                "priority": "P0",
                "type": "SHARP_DROP",
                "symbol": sym,
                "ltp": m.ltp,
                "day_change_pct": m.day_change_pct,
                "message": (
                    f"🔴 <b>P0 SHARP DROP: {sym}</b>\n"
                    f"Down <b>{m.day_change_pct:.2f}%</b> today at ₹{m.ltp:,.2f} "
                    f"(RVOL {m.rvol:.1f}x, vs VWAP {m.vs_vwap_pct:+.2f}%). Check news / GTT SL ₹{sl:,.2f}."
                ),
            })
    return alerts


def headline_hash(symbol: str, headline: str) -> str:
    return hashlib.sha1(f"{symbol}|{headline.strip().lower()}".encode("utf-8")).hexdigest()[:16]


def fetch_indian_rss_headlines(max_per_feed: int = 8) -> List[str]:
    """Zero-dependency RSS headline fetcher for Indian equity market news."""
    out: List[str] = []
    for url in INDIAN_MARKET_RSS_FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=6) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)
            for item in root.findall(".//item")[:max_per_feed]:
                title_el = item.find("title")
                if title_el is not None and title_el.text:
                    out.append(title_el.text.strip())
        except Exception:
            continue
    return out


def collect_fresh_symbol_headlines(
    symbols: List[str],
    seen_hashes: set[str],
    offline: bool = False,
) -> Tuple[Dict[str, List[str]], List[str]]:
    """Return ({symbol: [new_headlines...]}, [new_hashes]) without repeating previously seen items."""
    if offline:
        return {}, []
    fresh_by_sym: Dict[str, List[str]] = {}
    new_hashes: List[str] = []
    for sym in symbols:
        raw = fetch_yahoo_news_headlines(sym, max_items=4)
        unseen = []
        for h in raw:
            hh = headline_hash(sym, h)
            if hh not in seen_hashes:
                unseen.append(h)
                seen_hashes.add(hh)
                new_hashes.append(hh)
        if unseen:
            fresh_by_sym[sym] = unseen
    return fresh_by_sym, new_hashes
