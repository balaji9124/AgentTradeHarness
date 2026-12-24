"""Institutional low-turnover NSE factor rotation engines (Monthly Momentum, Low-Vol Trend, and Dual-Factor Ensemble)."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.costs import calculate_nse_equity_cost
from src.strategies import TradeSignal
from src.tax_model import calculate_indian_equity_taxes

ROTATION_STRATEGIES = {"monthly_momentum", "low_vol_trend", "dual_factor_ensemble"}


def _prepare_factor_frames(
    market_data: Dict[str, pd.DataFrame],
    core_symbol: str,
    regime_ema: int = 200,
) -> Tuple[Optional[pd.DataFrame], Optional[pd.Series], Dict[str, pd.DataFrame], Dict[str, pd.Series], Dict[str, pd.Series], Dict[str, pd.Series]]:
    core_df = None
    core_ema = None
    if core_symbol in market_data and not market_data[core_symbol].empty:
        core_df = market_data[core_symbol].copy()
        core_df.index = pd.to_datetime(core_df.index).normalize()
        core_ema = core_df["Close"].ewm(span=regime_ema, adjust=False).mean()

    stocks: Dict[str, pd.DataFrame] = {}
    rs_map: Dict[str, pd.Series] = {}
    vol_map: Dict[str, pd.Series] = {}
    ema100_map: Dict[str, pd.Series] = {}

    for sym, raw_df in market_data.items():
        if sym == core_symbol or len(raw_df) < 130:
            continue
        df = raw_df.copy()
        df.index = pd.to_datetime(df.index).normalize()
        c = df["Close"]
        raw_rs = 0.5 * c.pct_change(63) + 0.5 * c.pct_change(126)
        vol = c.pct_change().rolling(63, min_periods=20).std() * np.sqrt(252.0)
        stocks[sym] = df
        rs_map[sym] = raw_rs
        vol_map[sym] = vol.replace(0.0, np.nan)
        ema100_map[sym] = c.ewm(span=100, adjust=False).mean()

    return core_df, core_ema, stocks, rs_map, vol_map, ema100_map


def rank_universe_for_sleeve(
    sleeve: str,
    ts: pd.Timestamp,
    stocks: Dict[str, pd.DataFrame],
    rs_map: Dict[str, pd.Series],
    vol_map: Dict[str, pd.Series],
    ema100_map: Dict[str, pd.Series],
) -> List[Tuple[float, str, float]]:
    """Return sorted [(score, symbol, ann_vol), ...] descending for 'monthly_momentum' or 'low_vol_trend'."""
    eligible: List[Tuple[float, str, float]] = []
    for sym, df in stocks.items():
        if ts not in df.index:
            continue
        rs = rs_map[sym].loc[ts]
        vol = vol_map[sym].loc[ts]
        c_px = float(df.loc[ts, "Close"])
        e100 = float(ema100_map[sym].loc[ts])
        if pd.isna(rs) or pd.isna(vol) or float(rs) <= 0:
            continue
        vol_f = float(vol)
        if sleeve == "low_vol_trend":
            if c_px < e100:
                continue
            eligible.append((-vol_f, sym, vol_f))
        else:
            eligible.append((float(rs) / max(0.08, vol_f), sym, vol_f))
    eligible.sort(key=lambda x: x[0], reverse=True)
    return eligible


def build_rotation_rebalance_plan(
    market_data: Dict[str, pd.DataFrame],
    cfg: Dict[str, Any],
    open_positions: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute live/paper rebalance sells & BUY LIMIT signals for the active rotation strategy."""
    strat_cfg = cfg.get("strategy", {})
    active = str(strat_cfg.get("active", "dual_factor_ensemble"))
    rot_cfg = strat_cfg.get("rotation", {})
    top_n = int(rot_cfg.get("top_n", 5))
    hold_buffer = int(rot_cfg.get("hold_buffer", 10))
    regime_ema = int(rot_cfg.get("regime_ema", 200))
    stop_pct_mom = float(rot_cfg.get("momentum_catastrophe_stop_pct", 20.0))
    stop_pct_lv = float(rot_cfg.get("low_vol_catastrophe_stop_pct", 15.0))
    core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))

    core_df, core_ema, stocks, rs_map, vol_map, ema100_map = _prepare_factor_frames(
        market_data, core_sym, regime_ema=regime_ema
    )
    if not stocks:
        return {"risk_on": False, "regime_note": "Insufficient history (<130 bars).", "sell_symbols": [], "buy_signals": [], "target_weights": {}}

    latest_ts = max(df.index[-1] for df in stocks.values())
    risk_on = True
    regime_note = "Nifty regime check skipped (benchmark unavailable)."
    if core_df is not None and core_ema is not None and not core_df.empty:
        c_last = float(core_df["Close"].iloc[-1])
        e_last = float(core_ema.iloc[-1])
        risk_on = c_last >= e_last
        regime_note = (
            f"{core_sym} ₹{c_last:.2f} >= EMA{regime_ema} ₹{e_last:.2f} (RISK-ON)"
            if risk_on
            else f"{core_sym} ₹{c_last:.2f} < EMA{regime_ema} ₹{e_last:.2f} (DEFENSIVE: step to LIQUIDBEES)"
        )

    if not risk_on:
        return {
            "as_of": str(latest_ts.date()),
            "strategy": active,
            "risk_on": False,
            "regime_note": regime_note,
            "sell_symbols": sorted(open_positions.keys()),
            "buy_signals": [],
            "target_weights": {},
        }

    sleeves = ["monthly_momentum", "low_vol_trend"] if active == "dual_factor_ensemble" else [active]
    sleeve_weight = 1.0 / len(sleeves)
    keep_union: set[str] = set()
    target_weights: Dict[str, float] = {}
    stop_pct_by_sym: Dict[str, float] = {}
    rationale_by_sym: Dict[str, str] = {}

    for sl in sleeves:
        ranked = rank_universe_for_sleeve(sl, latest_ts, stocks, rs_map, vol_map, ema100_map)
        keep_union.update(s for _, s, _ in ranked[:hold_buffer])
        selected = ranked[:top_n]
        if not selected:
            continue
        if sl == "low_vol_trend":
            inv_vols = {s: 1.0 / max(0.10, v) for _, s, v in selected}
            tot_iv = sum(inv_vols.values()) or 1.0
            for _, s, v in selected:
                w = sleeve_weight * (inv_vols[s] / tot_iv)
                target_weights[s] = target_weights.get(s, 0.0) + w
                stop_pct_by_sym[s] = min(stop_pct_by_sym.get(s, stop_pct_lv), stop_pct_lv)
                rationale_by_sym[s] = f"Low-Vol Trend leader (63d vol {v*100:.1f}%, Close > EMA100)."
        else:
            w = sleeve_weight / len(selected)
            for sc, s, _ in selected:
                target_weights[s] = target_weights.get(s, 0.0) + w
                stop_pct_by_sym[s] = min(stop_pct_by_sym.get(s, stop_pct_mom), stop_pct_mom)
                rationale_by_sym[s] = f"Monthly Momentum leader (Vol-Adj RS {sc:.2f})."

    sell_symbols = sorted(s for s in open_positions if s not in keep_union)
    buy_signals: List[TradeSignal] = []
    for sym, w in sorted(target_weights.items(), key=lambda kv: kv[1], reverse=True):
        if sym in open_positions or sym not in stocks:
            continue
        df = stocks[sym]
        close = float(df["Close"].iloc[-1])
        atr_s = (df["High"] - df["Low"]).rolling(14, min_periods=5).mean()
        atr = float(atr_s.iloc[-1]) if pd.notna(atr_s.iloc[-1]) else close * 0.02
        stop_pct = stop_pct_by_sym.get(sym, 18.0)
        limit_px = round(close * 1.002, 2)
        stop_px = round(limit_px * (1.0 - stop_pct / 100.0), 2)
        target_px = round(limit_px * (1.0 + (stop_pct * 2.0) / 100.0), 2)
        buy_signals.append(
            TradeSignal(
                symbol=sym,
                timestamp=str(latest_ts),
                side="BUY",
                order_type="LIMIT",
                strategy_name=active,
                regime="RISK_ON",
                limit_price=limit_px,
                stop_loss=stop_px,
                target_price=target_px,
                atr=round(atr, 2),
                confidence=round(min(0.95, 0.65 + w), 2),
                rationale=f"{rationale_by_sym.get(sym, active)} Target weight {w*100:.1f}%.",
            )
        )

    return {
        "as_of": str(latest_ts.date()),
        "strategy": active,
        "risk_on": True,
        "regime_note": regime_note,
        "sell_symbols": sell_symbols,
        "buy_signals": buy_signals,
        "target_weights": {k: round(v, 4) for k, v in target_weights.items()},
    }


def run_rotation_backtest(
    market_data: Dict[str, pd.DataFrame],
    cfg: Dict[str, Any],
    reports_dir: Path,
    write_reports: bool = True,
) -> Any:
    """Zero-lookahead historical backtest for monthly_momentum, low_vol_trend, and dual_factor_ensemble."""
    from src.backtester import BacktestSummary

    if write_reports:
        reports_dir.mkdir(parents=True, exist_ok=True)

    initial_capital = float(cfg["capital"]["initial_inr"])
    product_type = str(cfg["capital"].get("product_type", "CNC"))
    slip = float(cfg["risk"].get("slippage_bps", 5.0)) / 10_000.0
    strat_cfg = cfg.get("strategy", {})
    active = str(strat_cfg.get("active", "dual_factor_ensemble"))
    rot_cfg = strat_cfg.get("rotation", {})
    top_n = int(rot_cfg.get("top_n", 5))
    hold_buffer = int(rot_cfg.get("hold_buffer", 10))
    rebal_days = int(rot_cfg.get("rebalance_interval_bars", 21))
    regime_ema = int(rot_cfg.get("regime_ema", 200))
    stop_pct_mom = float(rot_cfg.get("momentum_catastrophe_stop_pct", 20.0))
    stop_pct_lv = float(rot_cfg.get("low_vol_catastrophe_stop_pct", 15.0))
    liquid_yield_pct = float(cfg.get("core_satellite", {}).get("liquid_yield_pct", 6.5))
    core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))

    core_df, core_ema, stocks, rs_map, vol_map, ema100_map = _prepare_factor_frames(
        market_data, core_sym, regime_ema=regime_ema
    )
    all_dates = sorted({ts for df in stocks.values() for ts in df.index})
    sleeves = ["monthly_momentum", "low_vol_trend"] if active == "dual_factor_ensemble" else [active]
    sleeve_cap = initial_capital / len(sleeves)
    daily_liq = ((1.0 + liquid_yield_pct / 100.0) ** (1.0 / 252.0) - 1.0) if liquid_yield_pct > 0 else 0.0

    sleeve_state: Dict[str, Dict[str, Any]] = {
        sl: {
            "cash": sleeve_cap,
            "holdings": {},
            "pending_sells": [],
            "pending_buys": [],
            "stop_pct": stop_pct_lv if sl == "low_vol_trend" else stop_pct_mom,
            "inv_vol": sl == "low_vol_trend",
        }
        for sl in sleeves
    }

    closed_trades: List[Dict[str, Any]] = []
    eq_curve: List[float] = []
    total_charges = 0.0
    liquid_yield_inr = 0.0
    last_px: Dict[str, float] = {}

    for i, ts in enumerate(all_dates):
        if i < 126:
            continue

        for sl, st in sleeve_state.items():
            if st["cash"] > 0 and eq_curve:
                inc = st["cash"] * daily_liq
                st["cash"] += inc
                liquid_yield_inr += inc

            # 1. Catastrophe GTT stops
            stop_pct = st["stop_pct"]
            if stop_pct > 0:
                for sym in list(st["holdings"].keys()):
                    if ts not in stocks[sym].index:
                        continue
                    bar = stocks[sym].loc[ts]
                    pos = st["holdings"][sym]
                    stop_px = pos["stop_px"]
                    if float(bar["Open"]) <= stop_px or float(bar["Low"]) <= stop_px:
                        raw_ex = float(bar["Open"]) if float(bar["Open"]) <= stop_px else stop_px
                        px = round(raw_ex * (1.0 - slip), 2)
                        st["holdings"].pop(sym)
                        cost = calculate_nse_equity_cost("SELL", px, pos["qty"], product_type).total
                        st["cash"] += px * pos["qty"] - cost
                        total_charges += cost
                        net_pnl = (px - pos["entry_px"]) * pos["qty"] - (pos["entry_cost"] + cost)
                        closed_trades.append({
                            "symbol": sym,
                            "entry_date": pos["entry_date"],
                            "exit_date": str(ts.date()),
                            "strategy": sl,
                            "exit_reason": "CATASTROPHE_STOP",
                            "qty": pos["qty"],
                            "entry_price": pos["entry_px"],
                            "exit_price": px,
                            "charges_inr": round(pos["entry_cost"] + cost, 2),
                            "net_pnl_inr": round(net_pnl, 2),
                        })
                        if sym in st["pending_sells"]:
                            st["pending_sells"].remove(sym)

            # 2. Execute next-day-open rebalance sells
            for sym in st["pending_sells"]:
                if sym in st["holdings"] and ts in stocks[sym].index:
                    px = round(float(stocks[sym].loc[ts, "Open"]) * (1.0 - slip), 2)
                    pos = st["holdings"].pop(sym)
                    cost = calculate_nse_equity_cost("SELL", px, pos["qty"], product_type).total
                    st["cash"] += px * pos["qty"] - cost
                    total_charges += cost
                    net_pnl = (px - pos["entry_px"]) * pos["qty"] - (pos["entry_cost"] + cost)
                    closed_trades.append({
                        "symbol": sym,
                        "entry_date": pos["entry_date"],
                        "exit_date": str(ts.date()),
                        "strategy": sl,
                        "exit_reason": "REBALANCE_EXIT",
                        "qty": pos["qty"],
                        "entry_price": pos["entry_px"],
                        "exit_price": px,
                        "charges_inr": round(pos["entry_cost"] + cost, 2),
                        "net_pnl_inr": round(net_pnl, 2),
                    })
            st["pending_sells"] = []

            # 3. Execute next-day-open rebalance buys
            if st["pending_buys"]:
                weights: Dict[str, float] = {}
                for sym in st["pending_buys"]:
                    v = float(vol_map[sym].loc[ts]) if (ts in vol_map[sym].index and pd.notna(vol_map[sym].loc[ts])) else 0.25
                    weights[sym] = (1.0 / max(0.10, v)) if st["inv_vol"] else 1.0
                w_sum = sum(weights.values()) or 1.0
                avail_cash = st["cash"]
                for sym in st["pending_buys"]:
                    if sym in st["holdings"] or ts not in stocks[sym].index:
                        continue
                    alloc = min(st["cash"] * 0.992, avail_cash * (weights[sym] / w_sum) * 0.992)
                    px = round(float(stocks[sym].loc[ts, "Open"]) * (1.0 + slip), 2)
                    qty = int(alloc // px)
                    if qty > 0:
                        cost = calculate_nse_equity_cost("BUY", px, qty, product_type).total
                        if px * qty + cost <= st["cash"]:
                            st["cash"] -= px * qty + cost
                            total_charges += cost
                            st["holdings"][sym] = {
                                "qty": qty,
                                "entry_px": px,
                                "entry_date": str(ts.date()),
                                "entry_cost": cost,
                                "stop_px": round(px * (1.0 - stop_pct / 100.0), 2) if stop_pct > 0 else 0.0,
                            }
            st["pending_buys"] = []

        # 4. End-of-bar MTM equity
        for sym, df in stocks.items():
            if ts in df.index:
                last_px[sym] = float(df.loc[ts, "Close"])
        tot_eq = 0.0
        for st in sleeve_state.values():
            tot_eq += st["cash"] + sum(last_px.get(s, p["entry_px"]) * p["qty"] for s, p in st["holdings"].items())
        eq_curve.append(round(tot_eq, 2))

        # 5. Schedule next rebalance at bar close every rebal_days
        if (i - 126) % rebal_days == 0:
            risk_on = True
            if core_df is not None and core_ema is not None and ts in core_df.index:
                risk_on = float(core_df.loc[ts, "Close"]) >= float(core_ema.loc[ts])
            for sl, st in sleeve_state.items():
                if not risk_on:
                    st["pending_sells"] = list(st["holdings"].keys())
                    st["pending_buys"] = []
                else:
                    ranked = rank_universe_for_sleeve(sl, ts, stocks, rs_map, vol_map, ema100_map)
                    keep_set = {s for _, s, _ in ranked[:hold_buffer]}
                    st["pending_sells"] = [s for s in st["holdings"] if s not in keep_set]
                    stay = len(st["holdings"]) - len(st["pending_sells"])
                    need = max(0, top_n - stay)
                    st["pending_buys"] = [s for _, s, _ in ranked if s not in st["holdings"]][:need]

    final_equity = eq_curve[-1] if eq_curve else initial_capital
    net_return_pct = round(((final_equity - initial_capital) / initial_capital) * 100.0, 2)
    wins = sum(1 for t in closed_trades if t["net_pnl_inr"] > 0)
    losses = sum(1 for t in closed_trades if t["net_pnl_inr"] <= 0)
    total_trades = len(closed_trades)
    win_rate = round((wins / total_trades) * 100.0, 2) if total_trades else 0.0
    gp = sum(t["net_pnl_inr"] for t in closed_trades if t["net_pnl_inr"] > 0)
    gl = abs(sum(t["net_pnl_inr"] for t in closed_trades if t["net_pnl_inr"] < 0))
    pf = round(gp / gl, 2) if gl > 0 else (99.0 if gp > 0 else 0.0)
    expectancy = round(sum(t["net_pnl_inr"] for t in closed_trades) / total_trades, 2) if total_trades else 0.0

    arr = np.array(eq_curve, dtype=float) if eq_curve else np.array([initial_capital])
    peaks = np.maximum.accumulate(arr)
    dd = np.where(peaks > 0, ((peaks - arr) / peaks) * 100.0, 0.0)
    max_dd = round(float(dd.max()), 2) if len(dd) else 0.0
    sharpe = 0.0
    if len(arr) > 5:
        rets = np.diff(arr) / np.where(arr[:-1] > 0, arr[:-1], 1.0)
        std = float(np.std(rets, ddof=1))
        if std > 1e-9:
            sharpe = round(float(np.mean(rets) / std * math.sqrt(252)), 2)

    tax_sum = calculate_indian_equity_taxes(closed_trades, liquid_yield_inr=liquid_yield_inr, tax_cfg=cfg.get("tax"))
    post_tax_eq = round(final_equity - tax_sum.total_tax_inr, 2)
    post_tax_ret = round(((post_tax_eq - initial_capital) / initial_capital) * 100.0, 2)

    summary = BacktestSummary(
        strategy=active,
        product_type=product_type,
        symbols_tested=len(stocks),
        initial_capital_inr=round(initial_capital, 2),
        final_equity_inr=round(final_equity, 2),
        net_return_pct=net_return_pct,
        total_trades=total_trades,
        wins=wins,
        losses=losses,
        win_rate_pct=win_rate,
        profit_factor=pf,
        expectancy_inr=expectancy,
        sharpe_ratio=sharpe,
        max_drawdown_pct=max_dd,
        total_charges_inr=round(total_charges, 2),
        rejected_signals=0,
        core_allocation_pct=0.0,
        core_symbol="",
        core_switches=0,
        liquid_yield_inr=round(liquid_yield_inr, 2),
        estimated_tax_inr=tax_sum.total_tax_inr,
        post_tax_equity_inr=post_tax_eq,
        post_tax_return_pct=post_tax_ret,
    )

    if write_reports:
        (reports_dir / "backtest_latest.json").write_text(
            json.dumps(
                {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "summary": asdict(summary),
                    "rejected_breakdown": {},
                    "trades": closed_trades,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        md = [
            f"# NSE Active Rotation Backtest Report ({summary.strategy})",
            "",
            f"- **Capital Mode:** 100% Active Capital (`core_satellite.enabled: false` | Next-Day Open Execution | Zero Lookahead)",
            f"- **Idle Cash Liquid Yield Sweep:** ₹{summary.liquid_yield_inr:,.2f} ({liquid_yield_pct:.1f}% p.a.)",
            f"- **Initial Capital:** ₹{summary.initial_capital_inr:,.2f} -> **Pre-Tax:** ₹{summary.final_equity_inr:,.2f} ({summary.net_return_pct:+.2f}%)",
            f"- **Estimated Indian Tax:** ₹{summary.estimated_tax_inr:,.2f} -> **Post-Tax:** ₹{summary.post_tax_equity_inr:,.2f} ({summary.post_tax_return_pct:+.2f}%)",
            f"- **Trades:** {summary.total_trades} (WR {summary.win_rate_pct:.1f}%, PF {summary.profit_factor:.2f}, Expectancy ₹{summary.expectancy_inr:+,.0f})",
            f"- **Sharpe:** {summary.sharpe_ratio:.2f} | **Max Drawdown:** {summary.max_drawdown_pct:.2f}% | **Charges:** ₹{summary.total_charges_inr:,.2f}",
        ]
        (reports_dir / "backtest_latest.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    return summary
