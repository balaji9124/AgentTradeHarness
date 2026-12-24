"""Zero-lookahead historical backtester supporting Trend-Guarded Core-Satellite, Liquid ETF Sweep, Vol-Adjusted RS, and Zerodha costs."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from src.costs import calculate_nse_equity_cost
from src.risk_manager import RiskManager
from src.strategies import compute_indicators, compute_market_breadth_pct, generate_signal
from src.tax_model import calculate_indian_equity_taxes


@dataclass
class BacktestSummary:
    strategy: str
    product_type: str
    symbols_tested: int
    initial_capital_inr: float
    final_equity_inr: float
    net_return_pct: float
    total_trades: int
    wins: int
    losses: int
    win_rate_pct: float
    profit_factor: float
    expectancy_inr: float
    sharpe_ratio: float
    max_drawdown_pct: float
    total_charges_inr: float
    rejected_signals: int
    core_allocation_pct: float = 0.0
    core_symbol: str = ""
    core_switches: int = 0
    liquid_yield_inr: float = 0.0
    estimated_tax_inr: float = 0.0
    post_tax_equity_inr: float = 0.0
    post_tax_return_pct: float = 0.0


def _classify_stop_reason(pos: Dict[str, Any], is_gap: bool) -> str:
    if is_gap:
        return "STOP_LOSS_GAP"
    if pos.get("stop_stage") == "TRAILING":
        return "TRAILING_STOP"
    if pos.get("stop_stage") == "BREAKEVEN":
        return "BREAKEVEN_STOP"
    return "STOP_LOSS"


def run_backtest(
    market_data: Dict[str, pd.DataFrame],
    cfg: Dict[str, Any],
    reports_dir: Path,
    write_reports: bool = True,
) -> BacktestSummary:
    """Run a zero-lookahead bar-by-bar portfolio simulation across the watchlist (+ optional Trend-Guarded Core ETF & Liquid Sweep)."""
    from src.rotation_engine import ROTATION_STRATEGIES, run_rotation_backtest

    if str(cfg.get("strategy", {}).get("active", "")) in ROTATION_STRATEGIES:
        return run_rotation_backtest(market_data, cfg, reports_dir, write_reports=write_reports)

    if write_reports:
        reports_dir.mkdir(parents=True, exist_ok=True)

    initial_capital = float(cfg["capital"]["initial_inr"])
    product_type = str(cfg["capital"].get("product_type", "CNC"))
    slippage_bps = float(cfg["risk"].get("slippage_bps", 5.0))
    limit_fill_buffer_bps = float(cfg["risk"].get("limit_fill_buffer_bps", 10.0))
    pending_ttl = int(cfg["risk"].get("pending_order_ttl_bars", 2))
    exit_cfg = cfg.get("strategy", {}).get("exits", {})
    cooldown_bars = int(exit_cfg.get("stop_cooldown_bars", 5))
    risk_mgr = RiskManager(cfg["risk"], sector_map=cfg.get("sectors", {}))

    cs_cfg = cfg.get("core_satellite", {})
    core_symbol = str(cs_cfg.get("core_symbol", "NIFTYBEES.NS"))
    core_enabled = bool(cs_cfg.get("enabled", False)) and (core_symbol in market_data) and (len(market_data[core_symbol]) >= 10)
    core_alloc_pct = float(cs_cfg.get("core_allocation_pct", 60.0)) if core_enabled else 0.0
    liquid_yield_pct = float(cs_cfg.get("liquid_yield_pct", 0.0))
    daily_liquid_yield = ((1.0 + liquid_yield_pct / 100.0) ** (1.0 / 252.0) - 1.0) if liquid_yield_pct > 0 else 0.0

    tg_cfg = cs_cfg.get("trend_guard", {})
    tg_enabled = bool(tg_cfg.get("enabled", False)) and core_enabled
    tg_ema_period = int(tg_cfg.get("ema_period", 100))
    tg_hyst_pct = float(tg_cfg.get("hysteresis_pct", 1.0))

    core_df = market_data[core_symbol].copy() if core_enabled else None
    if core_df is not None:
        core_df["core_ema"] = core_df["Close"].ewm(span=tg_ema_period, adjust=False).mean()

    indicators_by_sym: Dict[str, pd.DataFrame] = {
        sym: compute_indicators(df, cfg["strategy"])
        for sym, df in market_data.items()
        if sym != core_symbol and len(df) >= 60
    }
    all_dates = sorted({ts for df in indicators_by_sym.values() for ts in df.index})

    core_cash = round(initial_capital * (core_alloc_pct / 100.0), 2)
    core_qty = 0
    core_bought = False
    core_switches = 0
    core_entry_px = 0.0
    core_entry_date = ""
    core_entry_cost = 0.0
    core_closed_trades: List[Dict[str, Any]] = []
    core_last_px = float(core_df["Close"].iloc[0]) if core_df is not None else 0.0

    cash = round(initial_capital - core_cash, 2)
    peak_active_equity = cash
    positions: Dict[str, Dict[str, Any]] = {}
    pending_orders: Dict[str, Dict[str, Any]] = {}
    symbol_cooldown: Dict[str, int] = {}
    last_known_px: Dict[str, float] = {sym: float(df["Close"].iloc[0]) for sym, df in indicators_by_sym.items()}
    closed_trades: List[Dict[str, Any]] = []
    rejected_reasons: Dict[str, int] = {}
    equity_curve: List[float] = []
    total_charges = 0.0
    liquid_yield_inr = 0.0
    prev_ts = None

    for bar_idx, ts in enumerate(all_dates):
        daily_pnl = 0.0

        # Idle cash overnight Liquid ETF (LIQUIDBEES / TREPS) yield sweep
        if daily_liquid_yield > 0 and bar_idx > 0:
            if cash > 0:
                inc = cash * daily_liquid_yield
                cash += inc
                liquid_yield_inr += inc
            if core_cash > 0:
                inc_c = core_cash * daily_liquid_yield
                core_cash += inc_c
                liquid_yield_inr += inc_c

        # Decrement per-symbol loss cooldowns
        for sym in list(symbol_cooldown.keys()):
            symbol_cooldown[sym] -= 1
            if symbol_cooldown[sym] <= 0:
                del symbol_cooldown[sym]

        # 0. Core ETF sleeve: buy-and-hold OR zero-lookahead Trend Guard with hysteresis
        if core_enabled and core_df is not None and ts in core_df.index:
            c_open = float(core_df.loc[ts, "Open"])
            core_last_px = float(core_df.loc[ts, "Close"])
            if not tg_enabled:
                if not core_bought and core_cash > c_open * 2:
                    fill_px = round(c_open * (1.0 + slippage_bps / 10_000.0), 2)
                    qty = int(core_cash * 0.995 // fill_px)
                    if qty > 0:
                        entry_cost = calculate_nse_equity_cost("BUY", fill_px, qty, product_type)
                        outflow = fill_px * qty + entry_cost.total
                        if outflow <= core_cash:
                            core_cash -= outflow
                            total_charges += entry_cost.total
                            core_qty = qty
                            core_bought = True
                            core_switches += 1
            elif prev_ts is not None and prev_ts in core_df.index:
                prev_row = core_df.loc[prev_ts]
                prev_close = float(prev_row["Close"])
                prev_ema = float(prev_row["core_ema"])
                enter_core = prev_close > prev_ema * (1.0 + tg_hyst_pct / 100.0)
                exit_core = prev_close < prev_ema * (1.0 - tg_hyst_pct / 100.0)
                if enter_core and core_qty == 0 and core_cash > c_open * 2:
                    fill_px = round(c_open * (1.0 + slippage_bps / 10_000.0), 2)
                    qty = int(core_cash * 0.995 // fill_px)
                    if qty > 0:
                        entry_cost = calculate_nse_equity_cost("BUY", fill_px, qty, product_type)
                        outflow = fill_px * qty + entry_cost.total
                        if outflow <= core_cash:
                            core_cash -= outflow
                            total_charges += entry_cost.total
                            core_qty = qty
                            core_entry_px = fill_px
                            core_entry_date = str(ts.date())
                            core_entry_cost = entry_cost.total
                            core_switches += 1
                elif exit_core and core_qty > 0:
                    fill_px = round(c_open * (1.0 - slippage_bps / 10_000.0), 2)
                    exit_cost = calculate_nse_equity_cost("SELL", fill_px, core_qty, product_type)
                    net_core_pnl = (fill_px - core_entry_px) * core_qty - (core_entry_cost + exit_cost.total)
                    core_closed_trades.append({
                        "symbol": core_symbol,
                        "entry_date": core_entry_date or str(ts.date()),
                        "exit_date": str(ts.date()),
                        "net_pnl_inr": round(net_core_pnl, 2),
                    })
                    core_cash += fill_px * core_qty - exit_cost.total
                    total_charges += exit_cost.total
                    core_qty = 0
                    core_switches += 1

        # 1. Process exits on existing open positions
        for sym in list(positions.keys()):
            df = indicators_by_sym[sym]
            if ts not in df.index:
                continue
            bar = df.loc[ts]
            last_known_px[sym] = float(bar["Close"])
            pos = positions[sym]
            pos["bars_held"] += 1

            bar_open = float(bar["Open"])
            bar_high = float(bar["High"])
            bar_low = float(bar["Low"])
            bar_close = float(bar["Close"])
            ema_slow = float(bar["ema_slow"])

            exit_reason = None
            raw_exit = None
            if bar_open <= pos["stop_loss"]:
                exit_reason = _classify_stop_reason(pos, is_gap=True)
                raw_exit = bar_open
            elif bar_low <= pos["stop_loss"]:
                exit_reason = _classify_stop_reason(pos, is_gap=False)
                raw_exit = pos["stop_loss"]
            elif bar_high >= pos["target_price"]:
                exit_reason = "TARGET_HIT"
                raw_exit = pos["target_price"]
            elif (
                exit_cfg.get("trend_breakdown_exit", False)
                and pos["strategy"] == "ema_rsi_trend"
                and bar_close < ema_slow
            ):
                exit_reason = "TREND_BREAK"
                raw_exit = bar_close
            elif pos["bars_held"] >= int(exit_cfg.get("max_hold_bars", 28)):
                exit_reason = "TIME_STOP"
                raw_exit = bar_close

            if exit_reason and raw_exit is not None:
                fill_px = round(raw_exit * (1.0 - slippage_bps / 10_000.0), 2)
                qty = pos["quantity"]
                exit_cost = calculate_nse_equity_cost("SELL", fill_px, qty, product_type)
                gross_pnl = (fill_px - pos["entry_price"]) * qty
                trade_charges = pos["entry_charges"] + exit_cost.total
                net_pnl = gross_pnl - trade_charges
                cash += fill_px * qty - exit_cost.total
                total_charges += exit_cost.total
                daily_pnl += net_pnl
                closed_trades.append(
                    {
                        "symbol": sym,
                        "entry_date": pos["entry_date"],
                        "exit_date": str(ts.date()),
                        "strategy": pos["strategy"],
                        "exit_reason": exit_reason,
                        "qty": qty,
                        "entry_price": pos["entry_price"],
                        "exit_price": fill_px,
                        "gross_pnl_inr": round(gross_pnl, 2),
                        "charges_inr": round(trade_charges, 2),
                        "net_pnl_inr": round(net_pnl, 2),
                        "bars_held": pos["bars_held"],
                    }
                )
                if net_pnl < 0 and cooldown_bars > 0:
                    symbol_cooldown[sym] = cooldown_bars
                del positions[sym]
            else:
                pos["highest_price"] = max(pos["highest_price"], bar_high)
                init_risk = max(0.01, pos["entry_price"] - pos["initial_stop_loss"])
                unrealized_r = (pos["highest_price"] - pos["entry_price"]) / init_risk
                if unrealized_r >= float(exit_cfg.get("breakeven_trigger_r", 1.0)):
                    be_buf = 1.0 + float(exit_cfg.get("breakeven_buffer_pct", 0.32)) / 100.0
                    be_stop = round(pos["entry_price"] * be_buf, 2)
                    if be_stop > pos["stop_loss"]:
                        pos["stop_loss"] = be_stop
                        if pos["stop_stage"] == "INITIAL":
                            pos["stop_stage"] = "BREAKEVEN"
                if unrealized_r >= float(exit_cfg.get("trailing_trigger_r", 1.35)):
                    trail = round(
                        pos["highest_price"] - float(exit_cfg.get("trailing_atr_mult", 1.55)) * pos["atr"],
                        2,
                    )
                    if trail > pos["stop_loss"]:
                        pos["stop_loss"] = trail
                        pos["stop_stage"] = "TRAILING"

        # 2. Fill pending LIMIT orders staged on previous bar(s) — zero same-bar lookahead
        for sym in list(pending_orders.keys()):
            df = indicators_by_sym[sym]
            if ts not in df.index:
                continue
            bar = df.loc[ts]
            order = pending_orders[sym]
            bar_open = float(bar["Open"])
            bar_low = float(bar["Low"])

            fill_trigger = order["limit_price"] * (1.0 - limit_fill_buffer_bps / 10_000.0)
            if bar_low <= fill_trigger:
                raw_fill = min(bar_open, order["limit_price"])
                fill_px = round(min(order["limit_price"], raw_fill * (1.0 + slippage_bps / 10_000.0)), 2)
                qty = order["quantity"]
                entry_cost = calculate_nse_equity_cost("BUY", fill_px, qty, product_type)
                outflow = fill_px * qty + entry_cost.total
                del pending_orders[sym]
                if outflow <= cash and sym not in positions:
                    cash -= outflow
                    total_charges += entry_cost.total
                    positions[sym] = {
                        "quantity": qty,
                        "entry_price": fill_px,
                        "initial_stop_loss": order["stop_loss"],
                        "stop_loss": order["stop_loss"],
                        "stop_stage": "INITIAL",
                        "target_price": order["target_price"],
                        "highest_price": fill_px,
                        "atr": order["atr"],
                        "entry_date": str(ts.date()),
                        "bars_held": 0,
                        "strategy": order["strategy"],
                        "entry_charges": entry_cost.total,
                    }
            else:
                order["bars_remaining"] -= 1
                if order["bars_remaining"] <= 0:
                    del pending_orders[sym]

        # 3. Compute end-of-bar equity using last_known_px (prevents fake drops on missing bars)
        for sym, df in indicators_by_sym.items():
            if ts in df.index:
                last_known_px[sym] = float(df.loc[ts, "Close"])
        mtm_active = sum(last_known_px[sym] * pos["quantity"] for sym, pos in positions.items())
        active_equity = cash + mtm_active
        peak_active_equity = max(peak_active_equity, active_equity)
        core_equity = core_cash + core_qty * core_last_px
        total_equity = active_equity + core_equity
        equity_curve.append(round(total_equity, 2))

        breadth_pct = compute_market_breadth_pct(indicators_by_sym, ts)

        # 4. Scan watchlist at bar close, rank by Relative Strength (Sharpe-Momentum if vol_adjusted), and stage LIMIT orders
        rs_cfg = cfg.get("strategy", {}).get("rs_ranking", {})
        rs_enabled = bool(rs_cfg.get("enabled", False))
        rs_top_n = int(rs_cfg.get("top_n", 8))
        rs_min = float(rs_cfg.get("min_rs_score", 0.0))
        rs_col = "rs_vol_adj" if bool(rs_cfg.get("vol_adjusted", True)) else "rs_score"
        rs_ranked = sorted(
            [
                (float(df.loc[ts, rs_col]), s)
                for s, df in indicators_by_sym.items()
                if ts in df.index and rs_col in df.columns
            ],
            reverse=True,
        )
        rs_top_set = {s for _, s in rs_ranked[:rs_top_n]}
        rs_lookup = {s: sc for sc, s in rs_ranked}

        active_or_pending = set(positions.keys()) | set(pending_orders.keys())
        candidates = []
        for sym, df in indicators_by_sym.items():
            if ts not in df.index or sym in active_or_pending or sym in symbol_cooldown:
                continue
            if rs_enabled and (sym not in rs_top_set or rs_lookup.get(sym, 0.0) < rs_min):
                continue
            loc = df.index.get_loc(ts)
            if isinstance(loc, slice) or loc < 56:
                continue
            hist = df.iloc[: loc + 1]
            sig = generate_signal(sym, hist, cfg["strategy"], market_breadth_pct=breadth_pct)
            if sig is not None:
                candidates.append((rs_lookup.get(sym, 0.0), sig))

        candidates.sort(key=lambda item: item[0], reverse=True)
        for _, sig in candidates:
            reserved_cash = sum(
                float(o["limit_price"]) * int(o["quantity"]) * 1.002
                for o in pending_orders.values()
            )
            avail_cash = max(0.0, cash - reserved_cash)
            open_risk_inr = sum(
                max(0.0, float(p["entry_price"]) - float(p["stop_loss"])) * int(p["quantity"])
                for p in positions.values()
            ) + sum(
                max(0.0, float(o["limit_price"]) - float(o["stop_loss"])) * int(o["quantity"])
                for o in pending_orders.values()
            )
            open_heat_pct = (open_risk_inr / active_equity * 100.0) if active_equity > 0 else 0.0

            max_corr = None
            df_cand = indicators_by_sym.get(sig.symbol)
            if df_cand is not None and active_or_pending:
                cand_loc = df_cand.index.get_loc(ts)
                if not isinstance(cand_loc, slice) and cand_loc >= 20:
                    cand_ret = df_cand["Close"].iloc[max(0, cand_loc - 63) : cand_loc + 1].pct_change().dropna()
                    for other in active_or_pending:
                        if other == sig.symbol or other not in indicators_by_sym:
                            continue
                        df_o = indicators_by_sym[other]
                        if ts in df_o.index:
                            oloc = df_o.index.get_loc(ts)
                            if not isinstance(oloc, slice) and oloc >= 20:
                                o_ret = df_o["Close"].iloc[max(0, oloc - 63) : oloc + 1].pct_change().dropna()
                                aligned = pd.concat([cand_ret, o_ret], axis=1).dropna()
                                if len(aligned) >= 15:
                                    c = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
                                    if pd.notna(c):
                                        max_corr = c if max_corr is None else max(max_corr, c)

            decision = risk_mgr.evaluate(
                signal=sig,
                equity_inr=active_equity,
                peak_equity_inr=peak_active_equity,
                available_cash_inr=avail_cash,
                open_symbols=active_or_pending,
                daily_realized_pnl_inr=daily_pnl,
                enforce_rate_limit=False,
                open_heat_pct=open_heat_pct,
                max_corr_with_open=max_corr,
            )
            if not decision.approved:
                rejected_reasons[decision.reason] = rejected_reasons.get(decision.reason, 0) + 1
                continue

            pending_orders[sig.symbol] = {
                "quantity": decision.quantity,
                "limit_price": sig.limit_price,
                "stop_loss": sig.stop_loss,
                "target_price": sig.target_price,
                "atr": sig.atr,
                "strategy": sig.strategy_name,
                "bars_remaining": pending_ttl,
            }
            active_or_pending.add(sig.symbol)

        prev_ts = ts

    final_equity = equity_curve[-1] if equity_curve else initial_capital
    net_return_pct = round(((final_equity - initial_capital) / initial_capital) * 100.0, 2)

    wins = sum(1 for t in closed_trades if t["net_pnl_inr"] > 0)
    losses = sum(1 for t in closed_trades if t["net_pnl_inr"] <= 0)
    total_trades = len(closed_trades)
    win_rate = round((wins / total_trades) * 100.0, 2) if total_trades else 0.0

    gross_profit = sum(t["net_pnl_inr"] for t in closed_trades if t["net_pnl_inr"] > 0)
    gross_loss = abs(sum(t["net_pnl_inr"] for t in closed_trades if t["net_pnl_inr"] < 0))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    expectancy = round(sum(t["net_pnl_inr"] for t in closed_trades) / total_trades, 2) if total_trades else 0.0

    eq_arr = np.array(equity_curve, dtype=float) if equity_curve else np.array([initial_capital])
    peaks = np.maximum.accumulate(eq_arr)
    dd_pct = np.where(peaks > 0, ((peaks - eq_arr) / peaks) * 100.0, 0.0)
    max_dd_pct = round(float(dd_pct.max()), 2) if len(dd_pct) else 0.0

    sharpe = 0.0
    if len(eq_arr) > 5:
        daily_ret = np.diff(eq_arr) / np.where(eq_arr[:-1] > 0, eq_arr[:-1], 1.0)
        std = float(np.std(daily_ret, ddof=1))
        if std > 1e-9:
            sharpe = round(float(np.mean(daily_ret) / std * math.sqrt(252)), 2)

    tax_sum = calculate_indian_equity_taxes(
        closed_trades + core_closed_trades,
        liquid_yield_inr=liquid_yield_inr,
        tax_cfg=cfg.get("tax"),
    )
    post_tax_equity = round(final_equity - tax_sum.total_tax_inr, 2)
    post_tax_return_pct = round(((post_tax_equity - initial_capital) / initial_capital) * 100.0, 2)

    summary = BacktestSummary(
        strategy=cfg["strategy"]["active"],
        product_type=product_type,
        symbols_tested=len(indicators_by_sym),
        initial_capital_inr=round(initial_capital, 2),
        final_equity_inr=round(final_equity, 2),
        net_return_pct=net_return_pct,
        total_trades=total_trades,
        wins=wins,
        losses=losses,
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        expectancy_inr=expectancy,
        sharpe_ratio=sharpe,
        max_drawdown_pct=max_dd_pct,
        total_charges_inr=round(total_charges, 2),
        rejected_signals=sum(rejected_reasons.values()),
        core_allocation_pct=core_alloc_pct,
        core_symbol=core_symbol if core_enabled else "",
        core_switches=core_switches,
        liquid_yield_inr=round(liquid_yield_inr, 2),
        estimated_tax_inr=tax_sum.total_tax_inr,
        post_tax_equity_inr=post_tax_equity,
        post_tax_return_pct=post_tax_return_pct,
    )

    if write_reports:
        (reports_dir / "backtest_latest.json").write_text(
            json.dumps(
                {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "summary": asdict(summary),
                    "rejected_breakdown": rejected_reasons,
                    "trades": closed_trades,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        core_line = (
            f"- **Core-Satellite Split:** {summary.core_allocation_pct:.0f}% Core (`{summary.core_symbol}`, "
            f"Trend-Guarded: {tg_enabled}, Switches: {summary.core_switches}) + "
            f"{100.0 - summary.core_allocation_pct:.0f}% Active Satellite"
            if summary.core_allocation_pct > 0
            else "- **Core-Satellite Split:** 100% Active Satellite"
        )
        md_lines = [
            f"# NSE Paper-Trading Backtest Report ({summary.strategy})",
            "",
            f"- **Mode:** `PAPER_ONLY` ({summary.product_type} | Next-Bar LIMIT Fills | Zero Lookahead)",
            core_line,
            f"- **Idle Cash Liquid Yield Sweep:** ₹{summary.liquid_yield_inr:,.2f} ({liquid_yield_pct:.1f}% p.a.)",
            f"- **Symbols Tested:** {summary.symbols_tested}",
            f"- **Initial Virtual Capital:** ₹{summary.initial_capital_inr:,.2f}",
            f"- **Final Virtual Equity (Pre-Tax):** ₹{summary.final_equity_inr:,.2f} ({summary.net_return_pct:+.2f}%)",
            f"- **Estimated Indian Tax (STCG/LTCG/Liquid):** ₹{summary.estimated_tax_inr:,.2f} -> **Post-Tax Equity:** ₹{summary.post_tax_equity_inr:,.2f} ({summary.post_tax_return_pct:+.2f}%)",
            f"- **Active Closed Trades:** {summary.total_trades} (Wins: {summary.wins}, Losses: {summary.losses}, Win Rate: {summary.win_rate_pct:.2f}%)",
            f"- **Active Profit Factor:** {summary.profit_factor:.2f} | **Expectancy:** ₹{summary.expectancy_inr:+,.2f}/trade",
            f"- **Portfolio Annualized Sharpe:** {summary.sharpe_ratio:.2f} | **Max Drawdown:** {summary.max_drawdown_pct:.2f}%",
            f"- **Total Simulated NSE/Zerodha Charges:** ₹{summary.total_charges_inr:,.2f}",
            f"- **Risk-Rejected Signals:** {summary.rejected_signals}",
            "",
            "## Recent Active Closed Trades (Last 10)",
            "| Symbol | Entry | Exit | Strategy | Reason | Qty | Net P&L (₹) |",
            "|---|---|---|---|---|---:|---:|",
        ]
        for t in closed_trades[-10:]:
            md_lines.append(
                f"| {t['symbol']} | {t['entry_date']} | {t['exit_date']} | {t['strategy']} | "
                f"{t['exit_reason']} | {t['qty']} | {t['net_pnl_inr']:+,.2f} |"
            )
        (reports_dir / "backtest_latest.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return summary
