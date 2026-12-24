"""CLI entrypoint for the NSE virtual-funding paper-trading pilot (v8 Two-Brain + Session-Aware)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

if __name__ == "__main__":
    from src.bootstrap import ensure_dependencies

    ensure_dependencies(
        repo_root=Path(__file__).resolve().parent.parent,
        reexec_argv=["-m", "src.pilot_runner", *sys.argv[1:]],
    )

import pandas as pd
import yaml

from src.backtester import run_backtest
from src.broker_adapter import ZerodhaKiteAdapter, create_broker_adapter, make_client_order_id, reconcile_position_maps, round_nse_tick
from src.kite_auth import DEFAULT_SESSION_FILE, kite_login_flow, resolve_kite_session_path
from src.tickertape_import import preview_or_apply_tickertape_import
from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.llm_brain import LocalLLMBrain
from src.locking import StateLockError, acquire_state_lock
from src.notifier import Notifier
from src.paper_broker import PaperBroker
from src.risk_manager import RiskManager
from src.session_clock import IST, get_nse_session_status
from src.rotation_engine import ROTATION_STRATEGIES, build_rotation_rebalance_plan
from src.strategies import TradeSignal, compute_indicators, compute_market_breadth_pct, generate_signal


def load_config(config_path: Path) -> Dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    mode = str(cfg.get("mode", "")).upper()
    if mode not in ("PAPER_ONLY", "PAPER", "LIVE"):
        raise RuntimeError(f"Safety lock: invalid mode '{mode}'. Use 'PAPER_ONLY', 'PAPER', or 'LIVE'.")
    return cfg


def _build_brain(cfg: Dict[str, Any], args: argparse.Namespace) -> LocalLLMBrain:
    llm_cfg = dict(cfg.get("llm_brain", {}))
    if getattr(args, "no_llm", False) or getattr(args, "offline_demo", False):
        llm_cfg["enabled"] = False
    return LocalLLMBrain(llm_cfg)


def _fetch_india_vix(
    provider: MarketDataProvider, cfg: Dict[str, Any], args: argparse.Namespace
) -> Optional[float]:
    vix_cfg = cfg.get("strategy", {}).get("vix_guard", {})
    if not vix_cfg.get("enabled", True) or getattr(args, "offline_demo", False):
        return None
    vix_sym = str(vix_cfg.get("symbol", "^INDIAVIX"))
    try:
        vix_data = provider.fetch_watchlist(
            [vix_sym],
            lookback_days=60,
            interval="1d",
            refresh=getattr(args, "refresh", False),
        )
        df = vix_data.get(vix_sym)
        if df is not None and not df.empty:
            return round(float(df["Close"].iloc[-1]), 2)
    except Exception:
        return None
    return None


def _compute_max_correlation(
    symbol: str,
    open_symbols: Iterable[str],
    data: Dict[str, pd.DataFrame],
    window: int = 63,
) -> Optional[float]:
    df_cand = data.get(symbol)
    if df_cand is None or len(df_cand) < 20:
        return None
    cand_ret = df_cand["Close"].pct_change().dropna().tail(window)
    max_corr: Optional[float] = None
    for other in open_symbols:
        if other == symbol or other not in data:
            continue
        other_ret = data[other]["Close"].pct_change().dropna().tail(window)
        aligned = pd.concat([cand_ret, other_ret], axis=1).dropna()
        if len(aligned) >= 15:
            c = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
            if pd.notna(c):
                max_corr = c if max_corr is None else max(max_corr, c)
    return round(max_corr, 4) if max_corr is not None else None


def _compute_rs_vs_nifty(
    symbol: str,
    data: Dict[str, pd.DataFrame],
    core_symbol: str = "NIFTYBEES.NS",
    window: int = 63,
) -> Optional[float]:
    df_sym = data.get(symbol)
    df_core = data.get(core_symbol)
    if df_sym is None or df_core is None or len(df_sym) <= window or len(df_core) <= window:
        return None
    sym_ret = (float(df_sym["Close"].iloc[-1]) / float(df_sym["Close"].iloc[-1 - window])) - 1.0
    core_ret = (float(df_core["Close"].iloc[-1]) / float(df_core["Close"].iloc[-1 - window])) - 1.0
    return round(sym_ret - core_ret, 4)


def _build_review_packet(cfg: Dict[str, Any], base_dir: Path) -> Dict[str, Any]:
    broker = PaperBroker(cfg, base_dir)
    bt_json = base_dir / cfg["paths"]["reports_dir"] / "backtest_latest.json"
    trades = []
    if broker.trades_log.exists():
        for line in broker.trades_log.read_text(encoding="utf-8").splitlines():
            if line.strip():
                trades.append(json.loads(line))
    signals = []
    if broker.signals_log.exists():
        for line in broker.signals_log.read_text(encoding="utf-8").splitlines():
            if line.strip():
                signals.append(json.loads(line))

    return {
        "mode": "PAPER_ONLY",
        "portfolio_state": broker.state,
        "paper_trade_events": len(trades),
        "recent_paper_trades": trades[-10:],
        "signals_logged": len(signals),
        "recent_signals": signals[-15:],
        "latest_backtest_summary": json.loads(bt_json.read_text(encoding="utf-8")).get("summary")
        if bt_json.exists()
        else None,
        "tuning_prompt_hint": (
            "Analyze win rate, profit factor, max drawdown, exit reasons, LLM vetoes, and charges. "
            "Propose at most 2 concrete config.yaml parameter adjustments for the next paper-trading pilot."
        ),
    }


def cmd_session(cfg: Dict[str, Any], _base_dir: Path, _args: argparse.Namespace) -> None:
    sess_cfg = cfg.get("session", {})
    status = get_nse_session_status(
        extra_holidays=sess_cfg.get("holidays"),
        product_type=str(cfg["capital"].get("product_type", "CNC")),
    )
    print(json.dumps(status.to_dict(), indent=2))


def cmd_backtest(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    provider = MarketDataProvider(
        base_dir / cfg["data"]["cache_dir"],
        offline_demo=args.offline_demo,
        offline_regime=args.regime,
    )
    symbols = list(cfg["watchlist"])
    cs_cfg = cfg.get("core_satellite", {})
    csym = str(cs_cfg.get("core_symbol", "NIFTYBEES.NS"))
    if csym and csym not in symbols:
        symbols.append(csym)
    data = provider.fetch_watchlist_parallel(
        symbols,
        lookback_days=int(cfg["data"]["lookback_days"]),
        interval=cfg["data"]["interval"],
        refresh=args.refresh,
    )
    summary = run_backtest(data, cfg, base_dir / cfg["paths"]["reports_dir"])
    print(json.dumps(summary.__dict__, indent=2))


def cmd_scan(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    provider = MarketDataProvider(
        base_dir / cfg["data"]["cache_dir"],
        offline_demo=args.offline_demo,
        offline_regime=args.regime,
    )
    broker = PaperBroker(cfg, base_dir)
    risk_mgr = RiskManager(cfg["risk"], sector_map=cfg.get("sectors", {}))
    scan_syms = list(cfg["watchlist"])
    core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
    if core_sym and core_sym not in scan_syms:
        scan_syms.append(core_sym)
    data = provider.fetch_watchlist_parallel(
        scan_syms,
        lookback_days=int(cfg["data"]["lookback_days"]),
        interval=cfg["data"]["interval"],
        refresh=args.refresh,
    )
    active_strat = str(cfg.get("strategy", {}).get("active", "dual_factor_ensemble"))
    if active_strat in ROTATION_STRATEGIES:
        plan = build_rotation_rebalance_plan(data, cfg, broker.state["positions"])
        latest_px = {sym: float(df["Close"].iloc[-1]) for sym, df in data.items() if not df.empty}
        equity = broker.mark_to_market_equity(latest_px)
        peak_for_risk = broker.state["peak_equity_inr"]
        open_syms = set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys())
        found = []
        for sig in plan["buy_signals"]:
            w_pct = plan["target_weights"].get(sig.symbol, 0.10) * 100.0
            dec = risk_mgr.evaluate(
                signal=sig,
                equity_inr=equity,
                peak_equity_inr=peak_for_risk,
                available_cash_inr=broker.available_cash_for_new_orders(),
                open_symbols=open_syms,
                daily_realized_pnl_inr=broker.state["daily_realized_pnl_inr"],
                enforce_rate_limit=False,
                target_weight_pct=w_pct,
            )
            found.append({"signal": sig.to_dict(), "target_weight_pct": round(w_pct, 2), "risk_decision": dec.__dict__})
        print(
            json.dumps(
                {
                    "mode": cfg.get("mode", "PAPER_ONLY"),
                    "strategy": active_strat,
                    "risk_on": plan["risk_on"],
                    "regime_note": plan["regime_note"],
                    "rebalance_sells": plan["sell_symbols"],
                    "target_weights": plan["target_weights"],
                    "equity_inr": equity,
                    "signals_found": len(found),
                    "candidates": found,
                },
                indent=2,
            )
        )
        return
    indicators_by_sym = {s: compute_indicators(df, cfg["strategy"]) for s, df in data.items() if s != core_sym and len(df) >= 56}
    latest_ts = max(df.index[-1] for df in indicators_by_sym.values()) if indicators_by_sym else None
    breadth = compute_market_breadth_pct(indicators_by_sym, latest_ts) if latest_ts is not None else 50.0
    latest_px = {sym: float(df["Close"].iloc[-1]) for sym, df in data.items() if not df.empty}
    total_equity = broker.mark_to_market_equity(latest_px)
    equity = broker.active_equity(latest_px) if broker.core_enabled else total_equity
    peak_for_risk = broker.state.get("peak_active_equity_inr", equity) if broker.core_enabled else broker.state["peak_equity_inr"]
    open_heat = broker.compute_open_heat_pct(equity)
    open_syms = set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys())

    found = []
    for sym, df_ind in indicators_by_sym.items():
        if broker.is_in_cooldown(sym):
            continue
        sig = generate_signal(sym, df_ind, cfg["strategy"], market_breadth_pct=breadth)
        if sig is None:
            continue
        max_corr = _compute_max_correlation(sym, open_syms, data)
        decision = risk_mgr.evaluate(
            signal=sig,
            equity_inr=equity,
            peak_equity_inr=peak_for_risk,
            available_cash_inr=broker.available_cash_for_new_orders(),
            open_symbols=open_syms,
            daily_realized_pnl_inr=broker.state["daily_realized_pnl_inr"],
            enforce_rate_limit=False,
            open_heat_pct=open_heat,
            max_corr_with_open=max_corr,
        )
        found.append({"signal": sig.to_dict(), "max_corr_with_open": max_corr, "risk_decision": decision.__dict__})

    print(
        json.dumps(
            {
                "mode": "PAPER_ONLY",
                "market_breadth_pct": round(breadth, 1),
                "open_heat_pct": open_heat,
                "equity_inr": equity,
                "signals_found": len(found),
                "candidates": found,
            },
            indent=2,
        )
    )


def cmd_paper_step(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    sess_cfg = cfg.get("session", {})
    enforce_ist = bool(sess_cfg.get("enforce_ist_policy", True))
    force_eod = bool(getattr(args, "force_eod", False)) or bool(getattr(args, "offline_demo", False))
    session = get_nse_session_status(
        extra_holidays=sess_cfg.get("holidays"),
        product_type=str(cfg["capital"].get("product_type", "CNC")),
    )
    print(f"[SESSION] {session.phase} ({session.ist_timestamp}) — {session.recommended_action}")

    provider = MarketDataProvider(
        base_dir / cfg["data"]["cache_dir"],
        offline_demo=args.offline_demo,
        offline_regime=args.regime,
    )
    is_live_mode = str(cfg.get("mode", "PAPER_ONLY")).upper() == "LIVE"
    broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if is_live_mode else cfg, base_dir)
    live_adapter = create_broker_adapter(cfg, base_dir) if is_live_mode else None
    risk_mgr = RiskManager(cfg["risk"], sector_map=cfg.get("sectors", {}))
    brain = _build_brain(cfg, args)
    notifier = Notifier(cfg.get("notifications"), dry_run=bool(getattr(args, "offline_demo", False)))

    symbols = list(cfg["watchlist"])
    core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
    if core_sym and core_sym not in symbols:
        symbols.append(core_sym)

    data = provider.fetch_watchlist_parallel(
        symbols,
        lookback_days=int(cfg["data"]["lookback_days"]),
        interval=cfg["data"]["interval"],
        refresh=args.refresh,
    )
    watchlist_data = {s: df for s, df in data.items() if s in cfg["watchlist"]}
    indicators_by_sym = {s: compute_indicators(df, cfg["strategy"]) for s, df in watchlist_data.items() if len(df) >= 56}
    latest_ts = max(df.index[-1] for df in indicators_by_sym.values()) if indicators_by_sym else None
    if latest_ts is not None:
        broker.advance_cooldowns(str(latest_ts))
        yield_earned = broker.accrue_daily_liquid_yield(str(latest_ts))
        if yield_earned > 0:
            print(f"[LIQUID SWEEP] Accrued ₹{yield_earned:,.2f} overnight LIQUIDBEES carry.")

    # 0. Sync 60% Core ETF sleeve (NIFTYBEES.NS) so live paper ledger mirrors backtester
    core_close_px = None
    if core_sym in data and len(data[core_sym]) >= 2:
        c_df = data[core_sym]
        tg_ema_n = int(cfg.get("core_satellite", {}).get("trend_guard", {}).get("ema_period", 100))
        c_ema = c_df["Close"].ewm(span=tg_ema_n, adjust=False).mean()
        core_close_px = float(c_df["Close"].iloc[-1])
        core_ev = broker.sync_core_sleeve(
            core_open=float(c_df["Open"].iloc[-1]),
            core_close=core_close_px,
            prev_close=float(c_df["Close"].iloc[-2]),
            prev_ema=float(c_ema.iloc[-2]),
            timestamp=str(c_df.index[-1]),
        )
        if core_ev:
            print(f"[CORE] {core_ev['event']} {core_ev['symbol']} qty={core_ev['quantity']} @ ₹{core_ev['fill_price']:.2f}")
            notifier.send("NSE Paper Pilot: Core ETF", f"{core_ev['event']} {core_ev['symbol']} qty={core_ev['quantity']} @ ₹{core_ev['fill_price']:.2f}")

    # 1. Force MIS intraday square-off if in closing window (15:10-15:25 IST)
    exits = 0
    if enforce_ist and session.force_mis_squareoff and not force_eod:
        for sym in list(broker.state["positions"].keys()):
            df_ind = indicators_by_sym.get(sym)
            if df_ind is None or df_ind.empty:
                continue
            pos_snap = dict(broker.state["positions"][sym])
            if live_adapter is not None:
                lex = execute_live_exit(live_adapter, sym, pos_snap, float(df_ind["Close"].iloc[-1]), str(df_ind.index[-1]), "MIS_SQUAREOFF", broker.product_type)
                print(f"[LIVE EXIT] {sym} MIS_SQUAREOFF sell_id={lex['sell_order']['order_id']} gtt_cancelled={lex['cancelled_gtt']}")
            closed = broker.force_close_position(
                sym,
                exit_price=float(df_ind["Close"].iloc[-1]),
                timestamp=str(df_ind.index[-1]),
                reason="MIS_SQUAREOFF",
            )
            if closed:
                exits += 1
                print(f"[MIS SQUAREOFF] {sym}: Net P&L ₹{closed['net_pnl_inr']:+,.2f}")

    # 2. Check deterministic exits & ratchet trailing stops on open positions
    if force_eod or not enforce_ist or session.monitor_stops:
        for sym in list(broker.state["positions"].keys()):
            df_ind = indicators_by_sym.get(sym)
            if df_ind is None or df_ind.empty:
                continue
            pos_snap = dict(broker.state["positions"][sym])
            last = df_ind.iloc[-1]
            closed = broker.update_and_check_exits(
                sym,
                bar_open=float(last["Open"]),
                bar_high=float(last["High"]),
                bar_low=float(last["Low"]),
                bar_close=float(last["Close"]),
                ema_slow=float(last["ema_slow"]),
                timestamp=str(df_ind.index[-1]),
            )
            if closed:
                if closed.get("event") == "SPLIT_ANOMALY_HOLD":
                    print(f"[SPLIT GUARD] {sym}: {closed['reason']}")
                    notifier.send("NSE Pilot: Split Guard Alert", f"{sym} held for manual split check ({closed['reason']})")
                else:
                    if live_adapter is not None and closed.get("exit_reason") in ("TIME_STOP", "TREND_BREAK", "TARGET_HIT"):
                        lex = execute_live_exit(live_adapter, sym, pos_snap, float(last["Close"]), str(df_ind.index[-1]), str(closed["exit_reason"]), broker.product_type)
                        print(f"[LIVE EXIT] {sym} {closed['exit_reason']} sell_id={lex['sell_order']['order_id']} gtt_cancelled={lex['cancelled_gtt']}")
                    exits += 1
                    print(f"[EXIT] {sym} ({closed['exit_reason']}): Net P&L ₹{closed['net_pnl_inr']:+,.2f}")
                    notifier.send("NSE Pilot: Position Closed", f"{sym} ({closed['exit_reason']}) Net P&L ₹{closed['net_pnl_inr']:+,.2f}")

    # 3. LLM Open-Position Catalyst Audit (can ONLY HOLD, TIGHTEN_TO_BREAKEVEN, or EXIT_AT_OPEN)
    for sym in list(broker.state["positions"].keys()):
        pos = broker.state["positions"][sym]
        if pos.get("split_review_required"):
            print(f"[SPLIT HOLD] {sym}: skipping exit/LLM audit until adjust-split clears split_review_required.")
            continue
        audit = brain.audit_open_position(sym, pos)
        if audit.action == "TIGHTEN_TO_BREAKEVEN":
            new_stop = broker.tighten_stop_to_breakeven(sym, audit.rationale)
            print(f"[LLM AUDIT] {sym} -> TIGHTEN_TO_BREAKEVEN (SL ₹{new_stop}): {audit.rationale}")
        elif audit.action == "EXIT_AT_OPEN":
            df_ind = indicators_by_sym.get(sym)
            px = float(df_ind["Close"].iloc[-1]) if (df_ind is not None and not df_ind.empty) else float(pos["entry_price"])
            ts = str(df_ind.index[-1]) if (df_ind is not None and not df_ind.empty) else str(latest_ts)
            pos_snap = dict(pos)
            if live_adapter is not None:
                lex = execute_live_exit(live_adapter, sym, pos_snap, px, ts, "LLM_CATALYST_EXIT", broker.product_type)
                print(f"[LIVE EXIT] {sym} LLM_CATALYST_EXIT sell_id={lex['sell_order']['order_id']} gtt_cancelled={lex['cancelled_gtt']}")
            closed = broker.force_close_position(sym, exit_price=px, timestamp=ts, reason="LLM_CATALYST_EXIT")
            if closed:
                exits += 1
                print(f"[LLM EXIT] {sym}: Net P&L ₹{closed['net_pnl_inr']:+,.2f} — {audit.rationale}")
                notifier.send("NSE Pilot: LLM Catalyst Exit", f"{sym} exited: {audit.rationale}")

    # 4. Fill pending LIMIT orders from previous session against today's bar
    fills = 0
    if force_eod or not enforce_ist or session.monitor_stops:
        for sym in list(broker.state["pending_orders"].keys()):
            df_ind = indicators_by_sym.get(sym)
            if df_ind is None or df_ind.empty:
                continue
            last = df_ind.iloc[-1]
            opened = broker.process_pending_order(
                sym, bar_open=float(last["Open"]), bar_low=float(last["Low"]), timestamp=str(df_ind.index[-1])
            )
            if opened:
                fills += 1
                print(
                    f"[FILL] {sym} qty={opened['quantity']} @ ₹{opened['fill_price']:.2f} "
                    f"(SL ₹{opened['stop_loss']:.2f}, TGT ₹{opened['target_price']:.2f})"
                )

    latest_px = {sym: float(df["Close"].iloc[-1]) for sym, df in watchlist_data.items() if not df.empty}
    if core_close_px is not None:
        latest_px[core_sym] = core_close_px

    # 4b. Stale market-data guard (block new entries if latest live bar is >7 calendar days old)
    if latest_ts is not None and not force_eod and not getattr(args, "offline_demo", False):
        age_days = (pd.Timestamp.now().normalize() - pd.Timestamp(latest_ts).normalize()).days
        if age_days > 7:
            broker.record_equity_snapshot(str(latest_ts), latest_px, core_close=core_close_px)
            print(f"[STALE DATA] Latest bar ({str(latest_ts)[:10]}) is {age_days} days old; pausing new entries.")
            notifier.send("NSE Pilot: Stale Data", f"Latest bar {str(latest_ts)[:10]} is {age_days}d old; entries paused.")
            return

    # 5. Check session policy before staging new entries
    allow_staging = force_eod or not enforce_ist or session.allow_eod_staging or session.allow_new_entries
    if not allow_staging:
        if latest_ts is not None:
            broker.record_equity_snapshot(str(latest_ts), latest_px, core_close=core_close_px)
        print(
            f"\nPaper step complete (entries paused during {session.phase}) | "
            f"Exits: {exits} | Fills: {fills} | Virtual Cash: ₹{broker.state['cash_inr']:,.2f}"
        )
        return

    # 6. Macro Posture Gate (India VIX + Breadth + Nifty EMA100 + LLM macro overlay)
    breadth = compute_market_breadth_pct(indicators_by_sym, latest_ts) if latest_ts is not None else 50.0
    india_vix = _fetch_india_vix(provider, cfg, args)
    nifty_above_ema100 = True
    tg_cfg = cfg.get("core_satellite", {}).get("trend_guard", {})
    tg_ema_n = int(tg_cfg.get("ema_period", 100))
    tg_hyst = float(tg_cfg.get("hysteresis_pct", 1.0))
    if core_sym in data and len(data[core_sym]) >= tg_ema_n:
        core_close = data[core_sym]["Close"]
        c_px = float(core_close.iloc[-1])
        c_ema = float(core_close.ewm(span=tg_ema_n, adjust=False).mean().iloc[-1])
        nifty_above_ema100 = bool(c_px > c_ema)
        if tg_cfg.get("enabled", True):
            if c_px > c_ema * (1.0 + tg_hyst / 100.0):
                core_action = f"RISK-ON ({core_sym})"
            elif c_px < c_ema * (1.0 - tg_hyst / 100.0):
                core_action = "DEFENSIVE (Park 60% Core in LIQUIDBEES)"
            else:
                core_action = "HOLD CURRENT (Inside hysteresis band)"
            print(f"[CORE TREND] {core_sym} ₹{c_px:.2f} vs EMA{tg_ema_n} ₹{c_ema:.2f} -> {core_action}")

    macro = brain.assess_macro_posture(india_vix, breadth, nifty_above_ema100)
    print(f"[MACRO] mult={macro.macro_risk_multiplier:.1f}x ({macro.source}) — {macro.regime_note}")

    latest_px = {sym: float(df["Close"].iloc[-1]) for sym, df in watchlist_data.items() if not df.empty}
    if core_close_px is not None:
        latest_px[core_sym] = core_close_px
    total_equity = broker.mark_to_market_equity(latest_px)
    equity = broker.active_equity(latest_px) if broker.core_enabled else total_equity
    peak_for_risk = broker.state.get("peak_active_equity_inr", equity) if broker.core_enabled else broker.state["peak_equity_inr"]

    active_strat = str(cfg.get("strategy", {}).get("active", "dual_factor_ensemble"))
    rotation_target_weights: Dict[str, float] = {}
    if active_strat in ROTATION_STRATEGIES:
        rot_plan = build_rotation_rebalance_plan(data, cfg, broker.state["positions"])
        print(f"[ROTATION] {active_strat} | {rot_plan['regime_note']} | sells={len(rot_plan['sell_symbols'])} buys={len(rot_plan['buy_signals'])}")
        for sym in rot_plan["sell_symbols"]:
            if sym not in broker.state["positions"]:
                continue
            pos_snap = dict(broker.state["positions"][sym])
            if pos_snap.get("split_review_required"):
                continue
            df_ind = indicators_by_sym.get(sym)
            px = float(df_ind["Close"].iloc[-1]) if (df_ind is not None and not df_ind.empty) else float(pos_snap["entry_price"])
            ts = str(df_ind.index[-1]) if (df_ind is not None and not df_ind.empty) else str(latest_ts)
            if live_adapter is not None:
                lex = execute_live_exit(live_adapter, sym, pos_snap, px, ts, "REBALANCE_EXIT", broker.product_type)
                print(f"[LIVE EXIT] {sym} REBALANCE_EXIT sell_id={lex['sell_order']['order_id']} gtt_cancelled={lex['cancelled_gtt']}")
            closed = broker.force_close_position(sym, exit_price=px, timestamp=ts, reason="REBALANCE_EXIT")
            if closed:
                exits += 1
                print(f"[REBALANCE EXIT] {sym}: Net P&L ₹{closed['net_pnl_inr']:+,.2f}")
                notifier.send("NSE Pilot: Rebalance Exit", f"{sym} exited on factor rebalance (Net P&L ₹{closed['net_pnl_inr']:+,.2f})")
        ordered_signals = list(rot_plan["buy_signals"])
        rotation_target_weights = {k: v * 100.0 for k, v in rot_plan["target_weights"].items()}
    else:
        rs_cfg = cfg.get("strategy", {}).get("rs_ranking", {})
        rs_enabled = bool(rs_cfg.get("enabled", False))
        rs_top_n = int(rs_cfg.get("top_n", 8))
        rs_min = float(rs_cfg.get("min_rs_score", 0.0))
        rs_col = "rs_vol_adj" if bool(rs_cfg.get("vol_adjusted", True)) else "rs_score"
        rs_ranked = sorted(
            [(float(df[rs_col].iloc[-1]), s) for s, df in indicators_by_sym.items() if rs_col in df.columns],
            reverse=True,
        )
        rs_top_set = {s for _, s in rs_ranked[:rs_top_n]}
        rs_lookup = {s: sc for sc, s in rs_ranked}

        candidates: List[tuple[float, TradeSignal]] = []
        for sym, df_ind in indicators_by_sym.items():
            if broker.is_in_cooldown(sym):
                continue
            if rs_enabled and (sym not in rs_top_set or rs_lookup.get(sym, 0.0) < rs_min):
                continue
            sig = generate_signal(sym, df_ind, cfg["strategy"], market_breadth_pct=breadth)
            if sig is not None:
                candidates.append((rs_lookup.get(sym, 0.0), sig))

        candidates.sort(key=lambda item: item[0], reverse=True)
        ordered_signals = [sig for _, sig in candidates]

    # 7. Qualitative LLM tie-breaker when more deterministic leaders fire than slots remain
    active_count = len(set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys()))
    slots_left = max(0, risk_mgr.max_open_positions - active_count)
    if len(ordered_signals) > max(1, slots_left) and slots_left > 0:
        ordered_signals = brain.rank_competing_candidates(ordered_signals, slots_left)

    eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
    eb_enabled = bool(eb_cfg.get("enabled", True))
    ecal = EarningsCalendar(
        cache_file=base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
        blackout_days=int(eb_cfg.get("days_before", 4)),
        manual_overrides=eb_cfg.get("manual_dates"),
        offline=bool(getattr(args, "offline_demo", False)),
    )

    staged = 0
    for sig in ordered_signals:
        if eb_enabled:
            is_blackout, days_to_earn, eb_note = ecal.check_blackout(sig.symbol)
        else:
            is_blackout, days_to_earn, eb_note = False, None, "Earnings blackout disabled."
        if is_blackout:
            broker.log_signal(
                sig,
                False,
                f"REJECTED: {eb_note}",
                0,
                extra={"session_phase": session.phase, "days_to_earnings": days_to_earn, "earnings_blackout": True},
            )
            print(f"[SKIP] {sig.symbol}: {eb_note}")
            continue

        rs_vs_nifty = _compute_rs_vs_nifty(sig.symbol, data, core_symbol=core_sym)
        verdict = brain.vet_candidate(sig, rs_vs_nifty=rs_vs_nifty, india_vix=india_vix)
        effective_mult = min(macro.macro_risk_multiplier, verdict.confidence_multiplier)
        open_syms = set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys())
        open_heat = broker.compute_open_heat_pct(equity)
        max_corr = _compute_max_correlation(sig.symbol, open_syms, watchlist_data)

        decision = risk_mgr.evaluate(
            signal=sig,
            equity_inr=equity,
            peak_equity_inr=peak_for_risk,
            available_cash_inr=broker.available_cash_for_new_orders(),
            open_symbols=open_syms,
            daily_realized_pnl_inr=broker.state["daily_realized_pnl_inr"],
            enforce_rate_limit=True,
            open_heat_pct=open_heat,
            risk_multiplier=effective_mult,
            max_corr_with_open=None if rotation_target_weights else max_corr,
            target_weight_pct=rotation_target_weights.get(sig.symbol),
        )
        broker.log_signal(
            sig,
            decision.approved,
            decision.reason,
            decision.quantity,
            extra={
                "session_phase": session.phase,
                "india_vix": india_vix,
                "open_heat_pct": open_heat,
                "max_corr_with_open": max_corr,
                "rs_vs_nifty_63d": rs_vs_nifty,
                "days_to_earnings": days_to_earn,
                "macro_posture": macro.to_dict(),
                "llm_verdict": verdict.to_dict(),
                "effective_risk_multiplier": effective_mult,
            },
        )
        if decision.approved:
            if live_adapter is not None:
                rec_chk = reconcile_position_maps(broker.state.get("positions", {}), live_adapter.get_positions())
                if not rec_chk.in_sync and not bool(cfg.get("live", {}).get("dry_run", True)):
                    msg = f"LIVE HALT: Broker holdings out of sync before staging {sig.symbol}: {rec_chk.to_dict()}"
                    print(f"[HALT] {msg}")
                    notifier.send("NSE Pilot: LIVE Reconciliation Halt", msg[:180])
                    break
                tag = make_client_order_id(sig.symbol, "BUY", str(sig.timestamp)[:10], sig.strategy_name)
                live_ord = live_adapter.place_limit_order(
                    symbol=sig.symbol,
                    side="BUY",
                    quantity=decision.quantity,
                    price=round_nse_tick(sig.limit_price),
                    client_order_id=tag,
                    product_type=broker.product_type,
                )
                print(f"[LIVE ORDER] {sig.symbol} id={live_ord.order_id} status={live_ord.status} tag={tag}")
            broker.stage_pending_limit_buy(sig, decision.quantity)
            staged += 1
            print(
                f"[STAGE LIMIT] {sig.symbol} qty={decision.quantity} @ ₹{sig.limit_price:.2f} "
                f"(SL ₹{sig.stop_loss:.2f}, mult={effective_mult:.1f}x, LLM={verdict.action})"
            )
            notifier.send("NSE Pilot: Staged LIMIT", f"{sig.symbol} qty={decision.quantity} @ ₹{sig.limit_price:.2f} (SL ₹{sig.stop_loss:.2f})")
        else:
            print(f"[SKIP] {sig.symbol}: {decision.reason} (LLM={verdict.action}: {verdict.rationale})")

    if latest_ts is not None:
        broker.record_equity_snapshot(str(latest_ts), latest_px, core_close=core_close_px)
    print(
        f"\nPaper step complete | Exits: {exits} | Fills: {fills} | Staged LIMIT: {staged} | "
        f"Total Equity: ₹{broker.mark_to_market_equity(latest_px):,.2f} | "
        f"Open Heat: {broker.compute_open_heat_pct(equity):.2f}% | "
        f"Active Cash: ₹{broker.state['cash_inr']:,.2f} | Open: {len(broker.state['positions'])}"
    )


def cmd_live_paper(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Session-aware polling loop for live virtual-funding paper trading during NSE IST hours."""
    cycles = 0
    max_cycles = int(args.max_cycles)
    interval_sec = max(1, int(args.interval_sec))
    notifier = Notifier(cfg.get("notifications"), dry_run=bool(getattr(args, "offline_demo", False)))
    try:
        while max_cycles <= 0 or cycles < max_cycles:
            cycles += 1
            print(f"\n--- Live Paper Cycle #{cycles} ---")
            try:
                cmd_paper_step(cfg, base_dir, args)
            except Exception as exc:
                print(f"[ERROR] Live cycle #{cycles} failed: {exc}")
                notifier.send("NSE Pilot: Cycle Error", str(exc)[:180])
            if max_cycles > 0 and cycles >= max_cycles:
                break
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        print("\n[STOPPED] Live paper loop terminated cleanly by user.")


def cmd_status(cfg: Dict[str, Any], base_dir: Path, _args: argparse.Namespace) -> None:
    broker = PaperBroker(cfg, base_dir)
    print(json.dumps(broker.state, indent=2))


def cmd_review(cfg: Dict[str, Any], base_dir: Path, _args: argparse.Namespace) -> None:
    """Emit a compact JSON diagnostic packet suitable for local LLM (Qwen4) fine-tuning review."""
    print(json.dumps(_build_review_packet(cfg, base_dir), indent=2))


def cmd_llm_review(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Run Qwen4 weekly post-trade forensics directly via LM Studio and print structured config diffs."""
    packet = _build_review_packet(cfg, base_dir)
    brain = _build_brain(cfg, args)
    result = brain.generate_weekly_forensics(packet)
    print(json.dumps({"mode": "PAPER_ONLY", **result}, indent=2))



def cmd_llm_audit(cfg: Dict[str, Any], base_dir: Path, _args: argparse.Namespace) -> None:
    """Compute counterfactual A/B attribution scorecard for Qwen4 APPROVE vs REDUCE_50 vs VETO decisions."""
    broker = PaperBroker(cfg, base_dir)
    cache_dir = base_dir / cfg["data"]["cache_dir"]
    latest_px: Dict[str, float] = {}
    if cache_dir.exists():
        for csv_path in cache_dir.glob("*.csv"):
            sym = csv_path.stem.rsplit("_", 1)[0]
            try:
                df = pd.read_csv(csv_path, index_col=0)
                if not df.empty and "Close" in df.columns:
                    latest_px[sym] = float(df["Close"].iloc[-1])
            except Exception:
                continue

    buckets: Dict[str, List[float]] = {"APPROVE": [], "REDUCE_50": [], "VETO": []}
    total_logged = 0
    if broker.signals_log.exists():
        for line in broker.signals_log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            verdict = rec.get("llm_verdict")
            if not isinstance(verdict, dict):
                continue
            total_logged += 1
            action = str(verdict.get("action", "APPROVE")).upper()
            sym = rec.get("symbol")
            entry_ref = float(rec.get("limit_price", 0.0))
            cur_px = latest_px.get(sym)
            if cur_px and entry_ref > 0 and action in buckets:
                fwd_ret_pct = round(((cur_px - entry_ref) / entry_ref) * 100.0, 2)
                buckets[action].append(fwd_ret_pct)

    scorecard = {}
    for act, rets in buckets.items():
        scorecard[act] = {
            "count": len(rets),
            "avg_counterfactual_ret_pct": round(sum(rets) / len(rets), 2) if rets else None,
            "positive_pct": round(sum(1 for r in rets if r > 0) / len(rets) * 100.0, 1) if rets else None,
        }
    print(
        json.dumps(
            {
                "mode": "PAPER_ONLY",
                "llm_verdicts_evaluated": total_logged,
                "ab_scorecard": scorecard,
            },
            indent=2,
        )
    )


def cmd_doctor(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Run full preflight health diagnostics on config, state, IST clock, split flags, and LM Studio."""
    import urllib.request

    broker = PaperBroker(cfg, base_dir)
    sess = get_nse_session_status(
        extra_holidays=cfg.get("session", {}).get("holidays"),
        product_type=str(cfg["capital"].get("product_type", "CNC")),
    )
    split_flagged = [s for s, p in broker.state.get("positions", {}).items() if p.get("split_review_required")]
    lm_url = str(cfg.get("llm_brain", {}).get("base_url", "http://localhost:1234/v1")).rstrip("/") + "/models"
    lm_reachable = False
    if not getattr(args, "offline_demo", False):
        try:
            with urllib.request.urlopen(lm_url, timeout=2):
                lm_reachable = True
        except Exception:
            lm_reachable = False

    import sys
    bak_exists = broker.state_file.with_suffix(".json.bak").exists()
    eq_rows = (
        max(0, len(broker.equity_curve_csv.read_text(encoding="utf-8").strip().splitlines()) - 1)
        if broker.equity_curve_csv.exists()
        else 0
    )
    cache_dir = base_dir / cfg["data"]["cache_dir"]
    cache_files = list(cache_dir.glob("*.csv")) if cache_dir.exists() else []
    newest_cache_age_h = (
        round((time.time() - max(f.stat().st_mtime for f in cache_files)) / 3600.0, 1)
        if cache_files
        else None
    )
    report = {
        "mode": cfg.get("mode"),
        "paper_only_lock_ok": str(cfg.get("mode", "")).upper() in ("PAPER_ONLY", "PAPER"),
        "live_dry_run": bool(cfg.get("live", {}).get("dry_run", True)),
        "live_broker": str(cfg.get("live", {}).get("broker", "kite")),
        "active_strategy": str(cfg.get("strategy", {}).get("active", "dual_factor_ensemble")),
        "nse_official_mcp_enabled": bool(cfg.get("nse_official_mcp", {}).get("enabled", True)),
        "telegram_configured": bool(__import__("src.telegram_client", fromlist=["load_telegram_credentials"]).load_telegram_credentials(cfg)[0]),
        "active_watchdogs_count": len([w for w in __import__("src.portfolio_analytics", fromlist=["WatchdogStore"]).WatchdogStore(base_dir / "state/watchdogs.json").load() if not w.get("triggered")]),
        "python_executable": sys.executable,
        "ist_session_phase": sess.phase,
        "core_sleeve_enabled": broker.core_enabled,
        "core_sleeve_qty": broker.state.get("core_sleeve", {}).get("quantity", 0),
        "open_positions": len(broker.state.get("positions", {})),
        "pending_orders": len(broker.state.get("pending_orders", {})),
        "available_cash_for_new_orders_inr": broker.available_cash_for_new_orders(),
        "split_review_flagged_symbols": split_flagged,
        "backup_file_exists": bak_exists,
        "equity_curve_exists": broker.equity_curve_csv.exists(),
        "equity_curve_rows": eq_rows,
        "cache_csv_count": len(cache_files),
        "newest_cache_age_hours": newest_cache_age_h,
        "lm_studio_reachable": lm_reachable,
        "lm_fail_open": bool(cfg.get("llm_brain", {}).get("fail_open", True)),
        "status": "OK" if (str(cfg.get("mode", "")).upper() in ("PAPER_ONLY", "PAPER", "LIVE") and not split_flagged) else "ATTENTION_REQUIRED",
    }
    print(json.dumps(report, indent=2))


def cmd_adjust_split(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Apply a corporate stock-split/bonus ratio to an open position and clear split_review_required."""
    broker = PaperBroker(cfg, base_dir)
    rec = broker.apply_corporate_split(args.symbol, float(args.ratio))
    if not rec:
        print(json.dumps({"mode": "PAPER_ONLY", "status": "not_found", "symbol": args.symbol}, indent=2))
        return
    print(json.dumps({"mode": "PAPER_ONLY", "status": "adjusted", **rec}, indent=2))




def execute_live_exit(
    live_adapter: Any,
    symbol: str,
    pos: Dict[str, Any],
    ref_price: float,
    timestamp: str,
    reason: str,
    product_type: str = "CNC",
) -> Dict[str, Any]:
    """Cancel any active broker-side GTT stop and place a marketable SELL LIMIT exit order (NSE/MSD/67753 compliant)."""
    cancelled_gtt = False
    gtt_id = pos.get("gtt_id")
    if gtt_id:
        cancelled_gtt = bool(live_adapter.delete_gtt(str(gtt_id)))
    qty = int(pos.get("gtt_qty") or pos["quantity"])
    # Marketable LIMIT 0.3% below reference close/open, rounded to valid NSE tick size
    lim_px = round_nse_tick(max(0.05, float(ref_price) * 0.997))
    tag = make_client_order_id(symbol, "SELL", str(timestamp)[:10], reason)
    sell_ord = live_adapter.place_limit_order(
        symbol=symbol,
        side="SELL",
        quantity=qty,
        price=lim_px,
        client_order_id=tag,
        product_type=product_type,
    )
    return {
        "cancelled_gtt": cancelled_gtt,
        "gtt_id": str(gtt_id) if gtt_id else None,
        "sell_order": sell_ord.to_dict(),
    }

def sync_live_fills_and_gtts(
    cfg: Dict[str, Any],
    base_dir: Path,
    adapter: Any,
    broker: PaperBroker,
    notifier: Notifier,
    prune_expired_day_orders: bool = False,
) -> Dict[str, Any]:
    """Detect full/partial BUY fills at broker and attach/ratchet protective broker-side GTT stop-losses."""
    attached: List[Dict[str, Any]] = []
    ratcheted: List[Dict[str, Any]] = []
    filled_orders = adapter.get_filled_orders()

    for fo in filled_orders:
        if fo.get("side") != "BUY":
            continue
        sym = fo["symbol"]
        filled_qty = int(fo.get("filled_quantity", 0))
        if filled_qty <= 0:
            continue
        pos = broker.state.get("positions", {}).get(sym)
        if not pos and sym in broker.state.get("pending_orders", {}):
            avg_px = float(fo.get("average_price") or broker.state["pending_orders"][sym]["limit_price"])
            broker.promote_live_fill(sym, filled_qty, avg_px, datetime.now(IST).isoformat(timespec="seconds"))
            pos = broker.state.get("positions", {}).get(sym)
        if not pos:
            continue
        if not pos.get("gtt_id"):
            sl_trig = round_nse_tick(float(pos["stop_loss"]))
            sl_lim = round_nse_tick(sl_trig * 0.995)
            tag = make_client_order_id(sym, "SELL", str(pos.get("entry_time", ""))[:10], "GTT_SL")
            gtt = adapter.place_gtt_stop_loss(sym, filled_qty, sl_trig, sl_lim, tag)
            pos["gtt_id"] = gtt.order_id
            pos["gtt_trigger"] = sl_trig
            pos["gtt_qty"] = filled_qty
            broker._save_state()
            attached.append({"symbol": sym, "gtt_id": gtt.order_id, "qty": filled_qty, "trigger": sl_trig, "status": gtt.status})
            notifier.send("NSE Pilot: GTT Stop Attached", f"{sym} qty={filled_qty} SL trigger ₹{sl_trig:.2f} ({gtt.status})")

    for sym, pos in broker.state.get("positions", {}).items():
        if pos.get("split_review_required"):
            continue
        gtt_id = pos.get("gtt_id")
        if not gtt_id:
            continue
        target_trig = round_nse_tick(float(pos["stop_loss"]))
        cur_trig = float(pos.get("gtt_trigger", 0.0))
        if target_trig > cur_trig:
            sl_lim = round_nse_tick(target_trig * 0.995)
            qty = int(pos.get("gtt_qty") or pos["quantity"])
            mod = adapter.modify_gtt_stop_loss(str(gtt_id), sym, qty, target_trig, sl_lim)
            pos["gtt_trigger"] = target_trig
            broker._save_state()
            ratcheted.append({"symbol": sym, "gtt_id": str(gtt_id), "new_trigger": target_trig, "status": mod.status})
            notifier.send("NSE Pilot: GTT Stop Ratcheted", f"{sym} GTT SL raised to ₹{target_trig:.2f}")

    pruned_pending: List[str] = []
    if prune_expired_day_orders:
        open_syms = {o.symbol for o in adapter.get_open_orders()}
        filled_syms = {fo["symbol"] for fo in filled_orders if fo.get("side") == "BUY"}
        for sym in list(broker.state.get("pending_orders", {}).keys()):
            if sym not in open_syms and sym not in filled_syms:
                del broker.state["pending_orders"][sym]
                pruned_pending.append(sym)
        if pruned_pending:
            broker._save_state()

    return {"attached_gtts": attached, "ratcheted_gtts": ratcheted, "pruned_expired_orders": pruned_pending}


def cmd_sync_fills(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Intraday 09:45 / 13:00 IST check: attach broker-side GTT stops to filled buys and ratchet trailing GTTs."""
    mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
    broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, base_dir)
    notifier = Notifier(cfg.get("notifications"), dry_run=bool(getattr(args, "offline_demo", False)))
    if mode != "LIVE":
        print(json.dumps({"mode": mode, "status": "skipped", "note": "sync-fills only dispatches GTTs in LIVE mode."}, indent=2))
        return
    adapter = create_broker_adapter(cfg, base_dir)
    res = sync_live_fills_and_gtts(cfg, base_dir, adapter, broker, notifier)
    print(json.dumps({"mode": mode, "dry_run": bool(cfg.get("live", {}).get("dry_run", True)), **res}, indent=2))

def cmd_reconcile(cfg: Dict[str, Any], base_dir: Path, _args: argparse.Namespace) -> None:
    """Check dual-key live arming status and reconcile local positions against the active broker adapter."""
    import os

    mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
    live_cfg = cfg.get("live", {})
    paper_state = PaperBroker(
        {**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, base_dir
    ).state
    if mode == "LIVE":
        adapter = create_broker_adapter(cfg, base_dir)
        broker_positions = adapter.get_positions()
        funds = adapter.get_funds().to_dict()
        report = reconcile_position_maps(paper_state.get("positions", {}), broker_positions).to_dict()
    else:
        funds = {"available_cash_inr": float(paper_state["cash_inr"]), "mode": mode}
        report = {"in_sync": True, "matched_symbols": sorted(paper_state.get("positions", {}).keys()), "note": "Paper mode uses local ledger directly."}

    armed_checks = {
        "mode_is_live": mode == "LIVE",
        "dry_run_is_false": not bool(live_cfg.get("dry_run", True)),
        "env_allow_live_orders_yes": os.environ.get("ALLOW_LIVE_ORDERS") == "YES",
        "limit_only_enforced": not bool(cfg.get("risk", {}).get("allow_market_orders", False)),
        "max_single_order_inr_set": float(live_cfg.get("max_single_order_inr", 0.0)) > 0,
        "static_ip_verified": bool(live_cfg.get("static_ip_verified", False)),
    }
    print(
        json.dumps(
            {
                "mode": mode,
                "live_broker": str(live_cfg.get("broker", "kite")),
                "live_armed": all(armed_checks.values()),
                "arming_checks": armed_checks,
                "funds": funds,
                "reconciliation": report,
            },
            indent=2,
        )
    )


def cmd_kite_login(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Morning Zerodha Kite Connect 2FA login helper saving access_token with 0600 permissions."""
    live_cfg = cfg.get("live", {})
    res = kite_login_flow(
        session_file=resolve_kite_session_path(base_dir),
        request_token=args.request_token,
        api_key_env=str(live_cfg.get("api_key_env", "KITE_API_KEY")),
    )
    print(json.dumps(res, indent=2))


def cmd_import_tickertape(_cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Preview or apply an exported Tickertape screener CSV into config.yaml watchlist/sectors."""
    cfg_path = Path(args.config).resolve()
    res = preview_or_apply_tickertape_import(
        csv_path=Path(args.csv).resolve(),
        config_path=cfg_path,
        apply=bool(args.apply),
        replace_watchlist=bool(args.replace),
        max_symbols=int(args.max_symbols),
    )
    print(json.dumps(res, indent=2))


def cmd_advisor_daemon(cfg: Dict[str, Any], base_dir: Path, args: argparse.Namespace) -> None:
    """Run the always-on NSE Market-Hours Financial Advisor & Two-Way Telegram Copilot."""
    from src.advisor_daemon import AdvisorDaemon

    daemon = AdvisorDaemon(
        cfg=cfg,
        base_dir=base_dir,
        offline_demo=bool(getattr(args, "offline_demo", False)),
        offline_regime=str(getattr(args, "regime", "bull")),
        no_llm=bool(getattr(args, "no_llm", False)),
    )
    if getattr(args, "once", False):
        print(json.dumps(daemon.run_once(), indent=2))
    else:
        daemon.run_forever(max_cycles=int(getattr(args, "max_cycles", 0)), sleep_sec=int(getattr(args, "sleep_sec", 5)))


def cmd_telegram_test(cfg: Dict[str, Any], base_dir: Path, _args: argparse.Namespace) -> None:
    """Send a quick test message to verify TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID."""
    from src.telegram_client import TelegramBotClient, load_telegram_credentials

    tok, cid = load_telegram_credentials(cfg, base_dir)
    client = TelegramBotClient(tok, cid)
    if not client.is_configured:
        print(json.dumps({"ok": False, "error": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars first."}, indent=2))
        return
    ok = client.send_message(
        "✅ <b>NSE Financial Advisor connected!</b>\n"
        "Try <code>/pulse</code>, <code>/portfolio</code>, <code>/ask INFY</code>, or ask any market question."
    )
    print(json.dumps({"ok": ok, "chat_id_configured": True}, indent=2))


def cmd_dashboard(_cfg: Dict[str, Any], _base_dir: Path, args: argparse.Namespace) -> None:
    """Launch the local Web Control Center UI (http://127.0.0.1:8585)."""
    from src.dashboard import serve_dashboard

    serve_dashboard(
        config_path=Path(args.config).resolve(),
        port=int(getattr(args, "port", 8585)),
        open_browser=not bool(getattr(args, "no_browser", False)),
        offline_demo=bool(getattr(args, "offline_demo", False)),
        auto_reload=bool(getattr(args, "reload", False)) and not bool(getattr(args, "no_reload", False)),
    )


def cmd_mcp_server(_cfg: Dict[str, Any], _base_dir: Path, args: argparse.Namespace) -> None:
    """Run the zero-dependency Model Context Protocol (MCP) stdio server for AI agent integration."""
    from src.mcp_server import NSEMCPServer

    server = NSEMCPServer(
        config_path=Path(args.config).resolve(),
        offline_demo=bool(getattr(args, "offline_demo", False)),
    )
    server.serve_stdio()

def cmd_reset(cfg: Dict[str, Any], base_dir: Path, _args: argparse.Namespace) -> None:
    broker = PaperBroker(cfg, base_dir)
    broker.reset()
    print(f"Reset virtual portfolio to ₹{broker.initial_capital:,.2f} (PAPER_ONLY).")


def main() -> None:
    parser = argparse.ArgumentParser(description="NSE Virtual-Funding Paper-Trading Pilot (v8)")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("backtest", "scan", "paper-step", "live-paper"):
        p = sub.add_parser(name)
        p.add_argument("--refresh", action="store_true", help="Force refresh NSE market data")
        p.add_argument("--offline-demo", action="store_true", help="Use deterministic synthetic NSE OHLCV")
        p.add_argument(
            "--regime",
            default="mixed",
            choices=["mixed", "bull", "bear", "sideways"],
            help="Synthetic regime when --offline-demo is enabled",
        )
        if name in ("paper-step", "live-paper"):
            p.add_argument("--no-llm", action="store_true", help="Bypass local LLM brain for this run")
            p.add_argument("--force-eod", action="store_true", help="Bypass IST session window check")
        if name == "live-paper":
            p.add_argument("--interval-sec", type=int, default=300, help="Polling interval in seconds")
            p.add_argument("--max-cycles", type=int, default=1, help="Number of cycles (0 = run continuously)")

    sub.add_parser("session")
    sub.add_parser("status")
    sub.add_parser("review")
    p_llm_rev = sub.add_parser("llm-review")
    p_llm_rev.add_argument("--no-llm", action="store_true", help="Skip calling LM Studio")
    sub.add_parser("llm-audit")
    p_doc = sub.add_parser("doctor")
    p_doc.add_argument("--offline-demo", action="store_true", help="Skip network/LM Studio probe")
    p_sp = sub.add_parser("adjust-split")
    p_sp.add_argument("--symbol", required=True, help="Ticker symbol e.g. TCS.NS")
    p_sp.add_argument("--ratio", type=float, required=True, help="Split multiplier e.g. 2.0 for 2-for-1")
    p_kl = sub.add_parser("kite-login")
    p_kl.add_argument("--request-token", default=None, help="Redirect request_token from Kite login URL")
    p_tt = sub.add_parser("import-tickertape")
    p_tt.add_argument("--csv", required=True, help="Path to exported Tickertape screener CSV")
    p_tt.add_argument("--apply", action="store_true", help="Write changes to config.yaml (with .bak backup)")
    p_tt.add_argument("--replace", action="store_true", help="Replace watchlist instead of merging")
    p_tt.add_argument("--max-symbols", type=int, default=50, help="Maximum symbols to import")
    p_sf = sub.add_parser("sync-fills")
    p_sf.add_argument("--offline-demo", action="store_true", help="Suppress desktop notifications")
    sub.add_parser("reconcile")
    p_adv = sub.add_parser("advisor-daemon")
    p_adv.add_argument("--once", action="store_true", help="Run a single advisor cycle and exit")
    p_adv.add_argument("--max-cycles", type=int, default=0, help="Max loop cycles (0 = run continuously)")
    p_adv.add_argument("--sleep-sec", type=int, default=5, help="Seconds between Telegram poll cycles")
    p_adv.add_argument("--offline-demo", action="store_true", help="Use deterministic synthetic NSE OHLCV")
    p_adv.add_argument("--regime", default="bull", choices=["mixed", "bull", "bear", "sideways"])
    p_adv.add_argument("--no-llm", action="store_true", help="Bypass local Qwen4 LLM")
    sub.add_parser("telegram-test")
    p_dash = sub.add_parser("dashboard")
    p_dash.add_argument("--port", type=int, default=8585, help="Localhost port (default 8585)")
    p_dash.add_argument("--no-browser", action="store_true", help="Do not auto-open web browser")
    p_dash.add_argument("--offline-demo", action="store_true", help="Use deterministic synthetic NSE OHLCV")
    p_dash.add_argument("--reload", action="store_true", help="Auto-restart dashboard and refresh browser on src/ edits")
    p_dash.add_argument("--no-reload", action="store_true", help="Disable auto-reload watcher")
    p_mcp = sub.add_parser("mcp-server")
    p_mcp.add_argument("--offline-demo", action="store_true", help="Use deterministic synthetic NSE OHLCV")
    sub.add_parser("reset")

    args = parser.parse_args()
    config_path = Path(args.config).resolve()
    base_dir = config_path.parent
    cfg = load_config(config_path)

    handlers = {
        "session": cmd_session,
        "backtest": cmd_backtest,
        "scan": cmd_scan,
        "paper-step": cmd_paper_step,
        "live-paper": cmd_live_paper,
        "status": cmd_status,
        "review": cmd_review,
        "llm-review": cmd_llm_review,
        "llm-audit": cmd_llm_audit,
        "doctor": cmd_doctor,
        "adjust-split": cmd_adjust_split,
        "kite-login": cmd_kite_login,
        "import-tickertape": cmd_import_tickertape,
        "sync-fills": cmd_sync_fills,
        "reconcile": cmd_reconcile,
        "advisor-daemon": cmd_advisor_daemon,
        "telegram-test": cmd_telegram_test,
        "dashboard": cmd_dashboard,
        "mcp-server": cmd_mcp_server,
        "reset": cmd_reset,
    }
    lock_path = base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
    if args.command in ("paper-step", "live-paper", "sync-fills", "adjust-split", "reset"):
        with acquire_state_lock(lock_path):
            handlers[args.command](cfg, base_dir, args)
    else:
        handlers[args.command](cfg, base_dir, args)


if __name__ == "__main__":
    main()
