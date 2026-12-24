"""Deterministic technical indicators, regime & breadth filters, and NSE equity strategies."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class TradeSignal:
    symbol: str
    timestamp: str
    side: str
    order_type: str
    strategy_name: str
    regime: str
    limit_price: float
    stop_loss: float
    target_price: float
    atr: float
    confidence: float
    rationale: str

    @property
    def reward_to_risk(self) -> float:
        risk = abs(self.limit_price - self.stop_loss)
        if risk <= 0:
            return 0.0
        reward = abs(self.target_price - self.limit_price)
        return round(reward / risk, 2)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["reward_to_risk"] = self.reward_to_risk
        return d


def compute_indicators(df: pd.DataFrame, cfg: Dict[str, Any]) -> pd.DataFrame:
    out = df.copy()
    close = out["Close"]
    high = out["High"]
    low = out["Low"]
    vol = out["Volume"]

    trend_cfg = cfg.get("ema_rsi_trend", {})
    bb_cfg = cfg.get("bb_mean_reversion", {})
    regime_cfg = cfg.get("regime", {})

    fast_ema = int(trend_cfg.get("fast_ema", 20))
    slow_ema = int(trend_cfg.get("slow_ema", 50))
    rsi_period = int(trend_cfg.get("rsi_period", 14))
    atr_period = int(trend_cfg.get("atr_period", 14))
    bb_period = int(bb_cfg.get("bb_period", 20))
    bb_std = float(bb_cfg.get("bb_std", 2.0))
    adx_period = int(regime_cfg.get("adx_period", 14))

    out["ema_fast"] = close.ewm(span=fast_ema, adjust=False).mean()
    long_ema = int(trend_cfg.get("long_ema", 100))
    out["ema_slow"] = close.ewm(span=slow_ema, adjust=False).mean()
    out["ema_long"] = close.ewm(span=long_ema, adjust=False).mean()
    out["rs_score"] = 0.5 * close.pct_change(63).fillna(0.0) + 0.5 * close.pct_change(126).fillna(0.0)
    vol63 = close.pct_change().rolling(window=63, min_periods=20).std() * np.sqrt(252.0)
    out["rs_vol_adj"] = (out["rs_score"] / vol63.replace(0.0, np.nan)).fillna(0.0)
    out["vol_sma20"] = vol.rolling(window=20, min_periods=5).mean().replace(0.0, np.nan)

    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / rsi_period, min_periods=rsi_period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / rsi_period, min_periods=rsi_period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out["rsi"] = (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    out["atr"] = tr.ewm(alpha=1.0 / atr_period, min_periods=atr_period, adjust=False).mean()

    bb_mid = close.rolling(window=bb_period, min_periods=bb_period).mean()
    bb_sigma = close.rolling(window=bb_period, min_periods=bb_period).std(ddof=0)
    out["bb_mid"] = bb_mid
    out["bb_upper"] = bb_mid + bb_std * bb_sigma
    out["bb_lower"] = bb_mid - bb_std * bb_sigma

    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr_adx = tr.ewm(alpha=1.0 / adx_period, min_periods=adx_period, adjust=False).mean()
    plus_di = 100.0 * (
        pd.Series(plus_dm, index=out.index).ewm(alpha=1.0 / adx_period, adjust=False).mean()
        / atr_adx.replace(0.0, np.nan)
    )
    minus_di = 100.0 * (
        pd.Series(minus_dm, index=out.index).ewm(alpha=1.0 / adx_period, adjust=False).mean()
        / atr_adx.replace(0.0, np.nan)
    )
    out["plus_di"] = plus_di.fillna(0.0)
    out["minus_di"] = minus_di.fillna(0.0)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    out["adx"] = dx.ewm(alpha=1.0 / adx_period, min_periods=adx_period, adjust=False).mean().fillna(15.0)
    return out


def compute_market_breadth_pct(indicators_by_sym: Dict[str, pd.DataFrame], ts: pd.Timestamp) -> float:
    """Percentage of watchlist symbols trading above their slow EMA at timestamp ts."""
    above = 0
    total = 0
    for df in indicators_by_sym.values():
        if ts in df.index:
            row = df.loc[ts]
            if not np.isnan(row["ema_slow"]):
                total += 1
                if float(row["Close"]) > float(row["ema_slow"]):
                    above += 1
    return (above / total) * 100.0 if total > 0 else 50.0


def detect_regime(row: pd.Series, cfg: Dict[str, Any]) -> str:
    threshold = float(cfg.get("regime", {}).get("trending_adx_threshold", 20.0))
    return "TRENDING" if float(row["adx"]) >= threshold else "RANGE_BOUND"


def evaluate_ema_rsi_trend(
    symbol: str,
    df_ind: pd.DataFrame,
    cfg: Dict[str, Any],
    regime: str,
) -> Optional[TradeSignal]:
    """Trend-following pullback/resumption entry with 20-bar structural slope and anti-chase filter."""
    if len(df_ind) < 56:
        return None
    row = df_ind.iloc[-1]
    prev = df_ind.iloc[-2]
    slow_20_ago = float(df_ind["ema_slow"].iloc[-21])
    tcfg = cfg.get("ema_rsi_trend", {})

    close = float(row["Close"])
    open_px = float(row["Open"])
    ema_fast = float(row["ema_fast"])
    ema_slow = float(row["ema_slow"])
    rsi = float(row["rsi"])
    atr = float(row["atr"])
    plus_di = float(row.get("plus_di", 0.0))
    minus_di = float(row.get("minus_di", 0.0))
    vol_sma = float(row["vol_sma20"]) if not np.isnan(row["vol_sma20"]) else 0.0
    if np.isnan(atr) or atr <= 0 or ema_slow <= 0 or slow_20_ago <= 0:
        return None

    rsi_min = float(tcfg.get("rsi_entry_min", 48.0))
    rsi_max = float(tcfg.get("rsi_entry_max", 65.0))
    stop_mult = float(tcfg.get("atr_stop_mult", 2.0))
    rr_ratio = float(tcfg.get("rr_ratio", 2.6))
    min_vol_ratio = float(tcfg.get("min_volume_ratio", 0.85))
    min_ema_sep_pct = float(tcfg.get("min_ema_sep_pct", 0.5))
    min_slow_slope_20_pct = float(tcfg.get("min_slow_slope_20_pct", 0.8))
    max_ext_atr = float(tcfg.get("max_extension_atr", 1.3))

    ema_sep_pct = ((ema_fast - ema_slow) / ema_slow) * 100.0
    slow_slope_20_pct = ((ema_slow - slow_20_ago) / slow_20_ago) * 100.0
    not_overextended = close <= ema_fast + max_ext_atr * atr

    ema_long = float(row.get("ema_long", ema_slow))
    require_long_ema = bool(tcfg.get("require_long_ema", True))
    secular_ok = (not require_long_ema) or (ema_slow > ema_long and close > ema_long)
    structural_uptrend = (
        secular_ok
        and ema_sep_pct >= min_ema_sep_pct
        and slow_slope_20_pct >= min_slow_slope_20_pct
        and ema_fast >= float(prev["ema_fast"])
        and close > ema_fast
        and plus_di > minus_di
    )
    bullish_bar = close >= open_px and close > float(prev["Close"])
    volume_ok = vol_sma <= 0 or float(row["Volume"]) >= min_vol_ratio * vol_sma
    pullback_resume = (
        float(prev["Low"]) <= float(prev["ema_fast"]) * 1.01
        or float(prev["rsi"]) < rsi
    )

    if (
        structural_uptrend
        and not_overextended
        and bullish_bar
        and volume_ok
        and pullback_resume
        and rsi_min <= rsi <= rsi_max
    ):
        limit_price = round(close * 1.001, 2)
        stop_loss = round(limit_price - stop_mult * atr, 2)
        if stop_loss <= 0 or stop_loss >= limit_price:
            return None
        target_price = round(limit_price + rr_ratio * (limit_price - stop_loss), 2)
        conf = min(0.95, 0.60 + (float(row["adx"]) - 18.0) / 55.0)
        return TradeSignal(
            symbol=symbol,
            timestamp=str(df_ind.index[-1]),
            side="BUY",
            order_type="LIMIT",
            strategy_name="ema_rsi_trend",
            regime=regime,
            limit_price=limit_price,
            stop_loss=stop_loss,
            target_price=target_price,
            atr=round(atr, 2),
            confidence=round(max(0.55, conf), 2),
            rationale=(
                f"Structural uptrend (EMA50 20-bar slope {slow_slope_20_pct:+.2f}%, sep {ema_sep_pct:.2f}%, "
                f"DI+ {plus_di:.1f} > DI- {minus_di:.1f}), pullback resume at ₹{close:.2f}, RSI {rsi:.1f}."
            ),
        )
    return None


def evaluate_bb_mean_reversion(
    symbol: str,
    df_ind: pd.DataFrame,
    cfg: Dict[str, Any],
    regime: str,
) -> Optional[TradeSignal]:
    """Mean-reversion bounce entry targeting natural Bollinger range zone with strict R:R check."""
    if len(df_ind) < 56:
        return None
    row = df_ind.iloc[-1]
    prev = df_ind.iloc[-2]
    slow_20_ago = float(df_ind["ema_slow"].iloc[-21])
    bcfg = cfg.get("bb_mean_reversion", {})

    close = float(row["Close"])
    open_px = float(row["Open"])
    ema_slow = float(row["ema_slow"])
    bb_lower = float(row["bb_lower"])
    prev_bb_lower = float(prev["bb_lower"])
    bb_mid = float(row["bb_mid"])
    bb_upper = float(row["bb_upper"])
    rsi = float(row["rsi"])
    prev_rsi = float(prev["rsi"])
    atr = float(row["atr"])
    if (
        np.isnan(bb_lower)
        or np.isnan(prev_bb_lower)
        or np.isnan(bb_upper)
        or np.isnan(atr)
        or atr <= 0
        or slow_20_ago <= 0
    ):
        return None

    rsi_oversold = float(bcfg.get("rsi_oversold", 36.0))
    min_stop_mult = float(bcfg.get("min_stop_atr_mult", 1.0))
    max_stop_mult = float(bcfg.get("max_stop_atr_mult", 1.5))
    min_rr = float(bcfg.get("min_rr_ratio", 1.5))
    max_below_pct = float(bcfg.get("max_below_slow_ema_pct", 5.0))
    min_slow_slope_20_pct = float(bcfg.get("min_slow_slope_20_pct", -1.5))

    slow_slope_20_pct = ((ema_slow - slow_20_ago) / slow_20_ago) * 100.0
    not_crashing = (
        close >= ema_slow * (1.0 - max_below_pct / 100.0)
        and slow_slope_20_pct >= min_slow_slope_20_pct
    )
    touched_band = float(prev["Low"]) <= prev_bb_lower * 1.006 or float(row["Low"]) <= bb_lower * 1.006
    reversal_confirmed = (
        close > open_px
        and close > float(prev["Close"])
        and rsi >= prev_rsi
        and prev_rsi <= rsi_oversold
    )

    if not_crashing and touched_band and reversal_confirmed:
        limit_price = round(close * 1.001, 2)
        swing_stop = min(float(row["Low"]), float(prev["Low"])) - 0.30 * atr
        stop_loss = min(swing_stop, limit_price - min_stop_mult * atr)
        stop_loss = round(max(stop_loss, limit_price - max_stop_mult * atr), 2)
        if stop_loss <= 0 or stop_loss >= limit_price:
            return None

        natural_target = round(bb_mid + 0.35 * (bb_upper - bb_mid), 2)
        risk = limit_price - stop_loss
        reward = natural_target - limit_price
        if risk <= 0 or (reward / risk) < min_rr:
            return None

        conf = min(0.90, 0.58 + (rsi_oversold - prev_rsi) / 45.0)
        return TradeSignal(
            symbol=symbol,
            timestamp=str(df_ind.index[-1]),
            side="BUY",
            order_type="LIMIT",
            strategy_name="bb_mean_reversion",
            regime=regime,
            limit_price=limit_price,
            stop_loss=stop_loss,
            target_price=natural_target,
            atr=round(atr, 2),
            confidence=round(max(0.55, conf), 2),
            rationale=(
                f"Confirmed BB bounce at ₹{close:.2f} (prev RSI {prev_rsi:.1f} -> {rsi:.1f}), "
                f"natural range target ₹{natural_target:.2f} (R:R {reward/risk:.2f}), ADX {float(row['adx']):.1f}."
            ),
        )
    return None


def generate_signal(
    symbol: str,
    df_ind: pd.DataFrame,
    strategy_cfg: Dict[str, Any],
    market_breadth_pct: float = 50.0,
) -> Optional[TradeSignal]:
    if df_ind.empty or len(df_ind) < 56:
        return None

    min_breadth = float(strategy_cfg.get("min_breadth_pct", 40.0))
    if market_breadth_pct < min_breadth:
        return None

    regime = detect_regime(df_ind.iloc[-1], strategy_cfg)
    active = strategy_cfg.get("active", "auto_regime")

    if active == "ema_rsi_trend":
        return evaluate_ema_rsi_trend(symbol, df_ind, strategy_cfg, regime)
    if active == "bb_mean_reversion":
        return evaluate_bb_mean_reversion(symbol, df_ind, strategy_cfg, regime)
    if active == "auto_regime":
        if regime == "TRENDING":
            return evaluate_ema_rsi_trend(symbol, df_ind, strategy_cfg, regime)
        return evaluate_bb_mean_reversion(symbol, df_ind, strategy_cfg, regime)
    raise ValueError(f"Unknown strategy.active value: {active}")
