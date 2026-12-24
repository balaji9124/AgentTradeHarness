"""Always-on NSE Market-Hours Financial Advisor Daemon & Two-Way Telegram Copilot."""

from __future__ import annotations

import html
import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from src.broker_adapter import create_broker_adapter, make_client_order_id, round_nse_tick
from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.llm_brain import LocalLLMBrain, fetch_yahoo_news_headlines
from src.nse_official_mcp import NSEOfficialMCPClient
from src.market_mechanics import (
    TickerMechanics,
    collect_fresh_symbol_headlines,
    compute_ticker_mechanics,
    detect_urgent_position_alerts,
)
from src.broker_feed import KiteReadOnlyQuoteFeed
from src.locking import acquire_state_lock
from src.notifier import Notifier
from src.portfolio_analytics import WatchdogStore, compute_portfolio_xray
from src.paper_broker import PaperBroker
from src.risk_manager import RiskManager
from src.rotation_engine import ROTATION_STRATEGIES, build_rotation_rebalance_plan
from src.session_clock import IST, get_nse_session_status
from src.strategies import TradeSignal
from src.ticker_research import build_deepdive_packet, compare_tickers, run_deepdive_turn
from src.telegram_client import (
    TelegramBotClient,
    TelegramIncoming,
    build_back_to_menu_keyboard,
    build_main_menu_keyboard,
    build_opportunities_menu_keyboard,
    build_quick_stock_keyboard,
    build_trade_approval_keyboard,
    load_telegram_credentials,
)


def _norm_nse_symbol(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9&.-]", "", raw.strip().upper())
    if not s:
        return ""
    return s if s.endswith(".NS") or s.startswith("^") else f"{s}.NS"


class AdvisorDaemon:
    """Runs live market-hours monitoring (P0/P1/P2 alerts) + two-way Telegram financial advisor Q&A."""

    def __init__(
        self,
        cfg: Dict[str, Any],
        base_dir: Path,
        offline_demo: bool = False,
        offline_regime: str = "bull",
        no_llm: bool = False,
        telegram_client: Optional[TelegramBotClient] = None,
        brain: Optional[LocalLLMBrain] = None,
    ):
        self.cfg = cfg
        self.base_dir = base_dir
        self.offline_demo = offline_demo
        self.offline_regime = offline_regime
        self.adv_cfg = cfg.get("advisor", {})
        self.tg_cfg = cfg.get("telegram", {})
        self.state_path = base_dir / str(self.adv_cfg.get("state_file", "state/advisor_state.json"))
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state = self._load_state()

        self.provider = MarketDataProvider(
            base_dir / cfg["data"]["cache_dir"],
            offline_demo=offline_demo,
            offline_regime=offline_regime,
        )
        is_live = str(cfg.get("mode", "PAPER_ONLY")).upper() == "LIVE"
        self.is_live_mode = is_live
        self.broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if is_live else cfg, base_dir)
        self.live_adapter = create_broker_adapter(cfg, base_dir) if is_live else None
        self.risk_mgr = RiskManager(cfg["risk"], sector_map=cfg.get("sectors", {}))
        self.notifier = Notifier(cfg.get("notifications"), dry_run=offline_demo)

        if brain is not None:
            self.brain = brain
        else:
            llm_cfg = dict(cfg.get("llm_brain", {}))
            if no_llm or offline_demo:
                llm_cfg["enabled"] = False
            self.brain = LocalLLMBrain(llm_cfg)

        if telegram_client is not None:
            self.tg = telegram_client
        else:
            tok, cid = load_telegram_credentials(cfg, base_dir)
            self.tg = TelegramBotClient(tok, cid)

        eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
        self.ecal = EarningsCalendar(
            cache_file=base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
            blackout_days=int(eb_cfg.get("days_before", 4)),
            manual_overrides=eb_cfg.get("manual_dates"),
            offline=offline_demo,
        )
        self._market_cache: Dict[str, pd.DataFrame] = {}
        self._mechanics_cache: Dict[str, TickerMechanics] = {}
        self._last_price_poll = -1e9
        self._last_news_poll = -1e9
        self._last_signal_poll = -1e9
        self.watchdogs = WatchdogStore(base_dir / "state/watchdogs.json")
        self.nse_mcp = NSEOfficialMCPClient(cfg)
        self.lock_path = base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")

    def _load_state(self) -> Dict[str, Any]:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "telegram_offset": 0,
            "seen_headlines": [],
            "sent_p0_today": {},
            "sent_p1_today": {},
            "sent_briefings": {},
            "pending_proposals": {},
        }

    def _save_state(self) -> None:
        # Cap seen_headlines to last 500 to keep state tiny
        self.state["seen_headlines"] = self.state.get("seen_headlines", [])[-500:]
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def _today_ist_str(self, now_ist: Optional[datetime] = None) -> str:
        dt = now_ist or datetime.now(IST)
        return dt.strftime("%Y-%m-%d")


    def reload_broker(self) -> PaperBroker:
        """Reload PaperBroker from disk so daemon never reads stale positions/cash."""
        self.broker = PaperBroker({**self.cfg, "mode": "PAPER_ONLY"} if self.is_live_mode else self.cfg, self.base_dir)
        return self.broker

    def refresh_market_snapshot(self, force_refresh: bool = False) -> Dict[str, TickerMechanics]:
        symbols = list(self.cfg["watchlist"])
        core_sym = str(self.cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
        if core_sym and core_sym not in symbols:
            symbols.append(core_sym)
        self.reload_broker()
        for pos_sym in self.broker.state.get("positions", {}).keys():
            if pos_sym not in symbols:
                symbols.append(pos_sym)
        for wd in self.watchdogs.load():
            if not wd.get("triggered") and wd.get("symbol") and wd["symbol"] not in symbols:
                symbols.append(wd["symbol"])
        data = self.provider.fetch_watchlist(
            symbols,
            lookback_days=int(self.cfg["data"]["lookback_days"]),
            interval=self.cfg["data"]["interval"],
            refresh=force_refresh,
        )
        self._market_cache = data
        live_quotes: Dict[str, Dict[str, Any]] = {}
        if not self.offline_demo:
            try:
                kf = KiteReadOnlyQuoteFeed()
                qmap = kf.get_quotes(symbols)
                live_quotes = {s: {"ltp": q.ltp, "bid": q.bid, "ask": q.ask} for s, q in qmap.items()}
            except Exception:
                live_quotes = {}
            if not live_quotes and self.nse_mcp.enabled and self.nse_mcp.use_for_live_quotes:
                try:
                    live_quotes = self.nse_mcp.get_live_quotes_batch(symbols)
                except Exception:
                    live_quotes = {}
        mech: Dict[str, TickerMechanics] = {}
        for sym, df in data.items():
            m = compute_ticker_mechanics(sym, df, live_quote=live_quotes.get(sym))
            if m is not None:
                mech[sym] = m
        self._mechanics_cache = mech
        return mech

    def build_market_pulse_text(self) -> str:
        if not self._mechanics_cache:
            self.refresh_market_snapshot()
        core_sym = str(self.cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
        core_m = self._mechanics_cache.get(core_sym)
        stocks = [m for s, m in self._mechanics_cache.items() if s != core_sym]
        above_ema50 = sum(1 for m in stocks if m.ltp >= m.ema50)
        breadth = (above_ema50 / len(stocks) * 100.0) if stocks else 0.0
        gainers = sorted(stocks, key=lambda x: x.day_change_pct, reverse=True)[:3]
        losers = sorted(stocks, key=lambda x: x.day_change_pct)[:3]

        latest_px = {s: m.ltp for s, m in self._mechanics_cache.items()}
        eq = self.broker.mark_to_market_equity(latest_px)
        lines = [
            f"📊 <b>NSE Market Pulse</b> ({datetime.now(IST).strftime('%H:%M IST')})",
        ]
        if core_m:
            reg = "RISK-ON ✅" if core_m.ltp >= core_m.ema100 else "DEFENSIVE ⚠️"
            lines.append(
                f"• <b>{core_sym}</b>: ₹{core_m.ltp:,.2f} ({core_m.day_change_pct:+.2f}%) | {reg}"
            )
        lines.append(f"• <b>Watchlist Breadth (&gt;EMA50):</b> {breadth:.1f}% ({above_ema50}/{len(stocks)})")
        if gainers:
            g_str = ", ".join(f"{g.symbol.replace('.NS','')} {g.day_change_pct:+.1f}%" for g in gainers)
            lines.append(f"• <b>Leaders:</b> {g_str}")
        if losers:
            l_str = ", ".join(f"{l.symbol.replace('.NS','')} {l.day_change_pct:+.1f}%" for l in losers)
            lines.append(f"• <b>Laggards:</b> {l_str}")
        lines.append(
            f"• <b>Portfolio Equity:</b> ₹{eq:,.0f} | Cash: ₹{self.broker.available_cash_for_new_orders():,.0f} | Open: {len(self.broker.state['positions'])}"
        )
        return "\n".join(lines)

    def build_portfolio_text(self) -> str:
        if not self._mechanics_cache:
            self.refresh_market_snapshot()
        latest_px = {s: m.ltp for s, m in self._mechanics_cache.items()}
        eq = self.broker.mark_to_market_equity(latest_px)
        pos_map = self.broker.state.get("positions", {})
        pend_map = self.broker.state.get("pending_orders", {})
        lines = [
            f"💼 <b>Portfolio Snapshot</b> ({self.cfg.get('mode', 'PAPER_ONLY')})",
            f"Equity: <b>₹{eq:,.0f}</b> | Free Cash: <b>₹{self.broker.available_cash_for_new_orders():,.0f}</b>",
        ]
        if not pos_map:
            lines.append("• No open positions.")
        else:
            for sym, p in pos_map.items():
                ltp = latest_px.get(sym, float(p["entry_price"]))
                ep = float(p["entry_price"])
                sl = float(p["stop_loss"])
                qty = int(p["quantity"])
                pnl = (ltp - ep) * qty
                pnl_pct = ((ltp - ep) / ep * 100.0) if ep > 0 else 0.0
                sl_dist = ((ltp - sl) / ltp * 100.0) if ltp > 0 else 0.0
                lines.append(
                    f"• <b>{sym}</b> x{qty} @ ₹{ep:,.1f} → ₹{ltp:,.1f} (<b>{pnl_pct:+.1f}%</b> / ₹{pnl:+,.0f}) | SL ₹{sl:,.1f} ({sl_dist:.1f}% away)"
                )
        if pend_map:
            lines.append(f"⏳ <b>Pending LIMITs:</b> {', '.join(pend_map.keys())}")
        return "\n".join(lines)

    def handle_ask_symbol(self, raw_symbol: str, custom_question: str = "") -> str:
        sym = _norm_nse_symbol(raw_symbol)
        if not sym:
            return "Usage: <code>/ask INFY</code> or <code>/ask TCS.NS</code>"
        if sym not in self._market_cache:
            fetched = self.provider.fetch_watchlist(
                [sym], lookback_days=int(self.cfg["data"]["lookback_days"]), interval=self.cfg["data"]["interval"]
            )
            if sym in fetched:
                self._market_cache[sym] = fetched[sym]
                m_new = compute_ticker_mechanics(sym, fetched[sym])
                if m_new:
                    self._mechanics_cache[sym] = m_new
        m = self._mechanics_cache.get(sym)
        if m is None:
            return f"Could not fetch NSE data for <b>{html.escape(sym)}</b>."

        is_blk, days_e, eb_note = self.ecal.check_blackout(sym)
        headlines = [] if self.offline_demo else fetch_yahoo_news_headlines(sym, max_items=4)
        pos = self.broker.state.get("positions", {}).get(sym)
        ctx = {
            "symbol": sym,
            "mechanics": m.to_dict(),
            "earnings_blackout": is_blk,
            "days_to_earnings": days_e,
            "earnings_note": eb_note,
            "currently_held": pos,
            "headlines": headlines,
        }
        q = custom_question or f"Give a crisp buy/hold/avoid advisor view on {sym} using these live market mechanics and headlines."
        advice = self.brain.answer_advisor_query(q, ctx)
        trend_tag = "UPTREND ✅" if (m.ltp > m.ema50 > m.ema100) else ("MIXED ⚠️" if m.ltp > m.ema100 else "WEAK 🔻")
        return (
            f"🔎 <b>{sym} Advisor Brief</b> — {trend_tag}\n"
            f"LTP: <b>₹{m.ltp:,.2f}</b> ({m.day_change_pct:+.2f}%) | vs VWAP: {m.vs_vwap_pct:+.2f}% | RVOL: {m.rvol:.1f}x\n"
            f"EMA20/50/100: ₹{m.ema20:,.1f} / ₹{m.ema50:,.1f} / ₹{m.ema100:,.1f} | RSI14: {m.rsi14:.1f} | 3M RS: {m.rs_63d_pct:+.1f}%\n"
            f"Earnings: {html.escape(eb_note)}\n\n"
            f"🧠 <b>Advisor Take:</b> {html.escape(advice)}"
        )

    def run_signal_scan_and_notify(self, force_send: bool = False) -> List[Dict[str, Any]]:
        """Evaluate active strategy signals and send deduplicated P1 Buy/Sell Call cards."""
        if not self._market_cache:
            self.refresh_market_snapshot()
        today = self._today_ist_str()
        sent_p1 = self.state.setdefault("sent_p1_today", {})
        if sent_p1.get("date") != today:
            sent_p1.clear()
            sent_p1["date"] = today
            sent_p1["symbols"] = []

        plan = build_rotation_rebalance_plan(self._market_cache, self.cfg, self.broker.state.get("positions", {}))
        latest_px = {s: m.ltp for s, m in self._mechanics_cache.items()}
        eq = self.broker.mark_to_market_equity(latest_px)
        open_syms = set(self.broker.state["positions"].keys()) | set(self.broker.state["pending_orders"].keys())
        allow_stage = bool(self.adv_cfg.get("allow_one_tap_stage", True))
        dispatched: List[Dict[str, Any]] = []

        # 1. Rebalance SELL alerts
        for sym in plan.get("sell_symbols", []):
            key = f"SELL:{sym}"
            if not force_send and key in sent_p1["symbols"]:
                continue
            m = self._mechanics_cache.get(sym)
            ltp = m.ltp if m else 0.0
            msg = (
                f"🟢 <b>P1 SELL CALL: {sym}</b> ({plan['strategy']})\n"
                f"Reason: Dropped outside keep-band / {plan['regime_note']}\n"
                f"Current LTP: ₹{ltp:,.2f} | Action: Review &amp; exit at open/limit."
            )
            self.tg.send_message(msg)
            self.notifier.send(f"P1 SELL CALL: {sym}", f"LTP ₹{ltp:,.2f} — {plan['regime_note']}")
            sent_p1["symbols"].append(key)
            dispatched.append({"side": "SELL", "symbol": sym})

        # 2. BUY LIMIT calls
        for sig in plan.get("buy_signals", []):
            key = f"BUY:{sig.symbol}"
            if not force_send and key in sent_p1["symbols"]:
                continue
            is_blk, _, eb_note = self.ecal.check_blackout(sig.symbol)
            if is_blk:
                continue
            w_pct = plan["target_weights"].get(sig.symbol, 0.10) * 100.0
            dec = self.risk_mgr.evaluate(
                signal=sig,
                equity_inr=eq,
                peak_equity_inr=self.broker.state["peak_equity_inr"],
                available_cash_inr=self.broker.available_cash_for_new_orders(),
                open_symbols=open_syms,
                daily_realized_pnl_inr=self.broker.state["daily_realized_pnl_inr"],
                enforce_rate_limit=False,
                target_weight_pct=w_pct,
            )
            if not dec.approved:
                continue
            verdict = self.brain.vet_candidate(sig)
            if verdict.action == "VETO":
                continue

            prop_id = uuid.uuid4().hex[:8]
            m = self._mechanics_cache.get(sig.symbol)
            self.state.setdefault("pending_proposals", {})[prop_id] = {
                "signal": sig.to_dict(),
                "quantity": dec.quantity,
                "target_weight_pct": round(w_pct, 2),
                "rationale": verdict.rationale,
                "status": "PENDING",
                "created_at": datetime.now(IST).isoformat(timespec="seconds"),
            }
            sl_pct = ((sig.limit_price - sig.stop_loss) / sig.limit_price) * 100.0
            mech_line = (
                f"RVOL {m.rvol:.1f}x | vs VWAP {m.vs_vwap_pct:+.1f}% | RSI {m.rsi14:.0f} | 3M RS {m.rs_63d_pct:+.1f}%"
                if m
                else ""
            )
            card = (
                f"🟢 <b>P1 BUY CALL: {sig.symbol}</b> ({sig.strategy_name})\n"
                f"• <b>LIMIT Entry:</b> ₹{sig.limit_price:,.2f} | <b>Qty:</b> {dec.quantity} (₹{dec.position_value_inr:,.0f}, {w_pct:.1f}%)\n"
                f"• <b>Catastrophe GTT SL:</b> ₹{sig.stop_loss:,.2f} (-{sl_pct:.1f}%) | <b>Target:</b> ₹{sig.target_price:,.2f}\n"
                f"• <b>Mechanics:</b> {mech_line}\n"
                f"• <b>Earnings:</b> {html.escape(eb_note)}\n"
                f"• <b>Bionic LLM ({verdict.action}):</b> {html.escape(verdict.rationale)}"
            )
            kb = build_trade_approval_keyboard(prop_id, allow_stage=allow_stage)
            self.tg.send_message(card, reply_markup=kb)
            self.notifier.send(f"P1 BUY CALL: {sig.symbol}", f"LIMIT ₹{sig.limit_price:,.2f} qty={dec.quantity}")
            sent_p1["symbols"].append(key)
            dispatched.append({"side": "BUY", "symbol": sig.symbol, "proposal_id": prop_id, "quantity": dec.quantity})

        self._save_state()
        return dispatched

    def _load_tickertape_snapshot(self, try_live_sync: bool = False) -> Optional[Dict[str, Any]]:
        try:
            from src.tickertape_mcp import TickertapeMCPClient
            tt = TickertapeMCPClient(self.base_dir)
            if try_live_sync and not self.offline_demo and tt.is_connected():
                try:
                    return tt.fetch_complete_portfolio()
                except Exception:
                    pass
            return tt.load_portfolio_snapshot()
        except Exception:
            return None

    def _load_tickertape_equity_symbols(self) -> List[str]:
        snap = self._load_tickertape_snapshot(try_live_sync=False)
        if not snap:
            return []
        return [
            str(x["nse_symbol"])
            for x in (snap.get("indian_equities") or [])
            if x.get("nse_symbol")
        ]

    def handle_opportunities_command(self, raw_text: str) -> str:
        """Run the dynamic multi-horizon NSE scanner from Telegram (/opportunities [intraday|short|medium|long] [5m|15m])."""
        from src.opportunity_scanner import format_telegram_opportunities, scan_multi_horizon_opportunities

        tokens = [t.strip().lower() for t in raw_text.split()[1:] if t.strip()]
        horizon_aliases = {
            "intraday": "intraday",
            "scalp": "intraday",
            "scalps": "intraday",
            "short": "short_term",
            "swing": "short_term",
            "short_term": "short_term",
            "medium": "medium_term",
            "positional": "medium_term",
            "medium_term": "medium_term",
            "long": "long_term",
            "value": "long_term",
            "long_term": "long_term",
        }
        selected_horizons: List[str] = []
        intraday_iv = "5m"
        uni_mode = "dynamic"
        for tok in tokens:
            if tok in ("5m", "15m"):
                intraday_iv = tok
                if "intraday" not in selected_horizons:
                    selected_horizons.append("intraday")
            elif tok in ("watchlist", "broad", "nse_broad", "dynamic"):
                uni_mode = "nse_broad" if tok == "broad" else tok
            elif tok in horizon_aliases:
                h = horizon_aliases[tok]
                if h not in selected_horizons:
                    selected_horizons.append(h)

        horizons_arg = selected_horizons or ["intraday", "short_term", "medium_term", "long_term"]
        res = scan_multi_horizon_opportunities(
            cfg=self.cfg,
            base_dir=self.base_dir,
            universe_mode=uni_mode,
            horizons=horizons_arg,
            intraday_interval=intraday_iv,
            offline=self.offline_demo,
            nse_mcp=self.nse_mcp,
            max_per_horizon=4,
        )
        return format_telegram_opportunities(res, horizons=horizons_arg, max_per_section=3)

    def build_tickertape_advisory_text(self, try_live_sync: bool = False) -> Optional[str]:
        snap = self._load_tickertape_snapshot(try_live_sync=try_live_sync)
        if not snap:
            return None
        from src.portfolio_advisory import analyze_complete_portfolio, format_telegram_daily_brief
        rep = analyze_complete_portfolio(
            snap,
            self.cfg,
            self.base_dir,
            brain=self.brain,
            offline=self.offline_demo,
        )
        return format_telegram_daily_brief(rep)

    def register_bot_menu(self) -> bool:
        """Register native Telegram '/' menu commands so the Telegram Menu button works out of the box."""
        if self.offline_demo or not self.tg.is_configured:
            return False
        return self.tg.set_my_commands()

    def _main_menu_text(self) -> str:
        return (
            "🤖 <b>NSE Advisor Pro — Interactive Menu</b>\n"
            "Tap any option below (no commands to memorize), or type any market/portfolio question directly:"
        )

    def _quick_stock_choices(self) -> List[str]:
        pos_syms = list(self.broker.state.get("positions", {}).keys())
        wl_syms = list(self.cfg.get("watchlist", []))
        return list(dict.fromkeys(pos_syms + wl_syms))[:6]

    def _dispatch_menu_callback(self, ev: TelegramIncoming) -> Optional[str]:
        """Handle tap-first menu:* / opps:* / dd:* inline keyboard callbacks."""
        data = ev.text.strip()
        if data == "menu:main":
            self.state.pop("pending_input", None)
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", "Main Menu")
            reply = self._main_menu_text()
            self.tg.send_message(reply, reply_markup=build_main_menu_keyboard())
            return reply

        if data == "menu:opps":
            self.state.pop("pending_input", None)
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", "Pick a trading horizon")
            reply = (
                "🚀 <b>Dynamic NSE Opportunities — Choose Horizon</b>\n"
                "Scans live NSE Movers + 127+ liquid stocks with VIX, breadth, earnings &amp; LIMIT+ATR guardrails:"
            )
            self.tg.send_message(reply, reply_markup=build_opportunities_menu_keyboard())
            return reply

        if data.startswith("opps:"):
            seg = data.split(":")
            horizon = seg[1] if len(seg) >= 2 else "all"
            iv = seg[2] if len(seg) >= 3 else ""
            self.tg.answer_callback_query(ev.callback_id or "", f"Scanning {horizon}...")
            cmd_txt = "/opportunities" if horizon == "all" else f"/opportunities {horizon} {iv}".strip()
            reply = self.handle_opportunities_command(cmd_txt)
            self.tg.send_message(reply, reply_markup=build_back_to_menu_keyboard(include_opps=True))
            return reply

        if data == "menu:prompt_deepdive":
            self.state["pending_input"] = "deepdive"
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", "Pick or type a ticker")
            reply = (
                "🧠 <b>Deep Dive Stock</b>\n"
                "Tap a quick ticker below or just reply with any NSE symbol (e.g. <code>BEL</code>, <code>HAL</code>, <code>INFY</code>):"
            )
            self.tg.send_message(reply, reply_markup=build_quick_stock_keyboard("dd", self._quick_stock_choices()))
            return reply

        if data == "menu:prompt_compare":
            self.state["pending_input"] = "compare"
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", "Type 2-4 tickers")
            reply = (
                "⚔️ <b>Compare Stocks Head-to-Head</b>\n"
                "Reply with 2 to 4 NSE tickers separated by spaces (e.g. <code>INFY TCS HCLTECH</code>):"
            )
            self.tg.send_message(reply, reply_markup=build_back_to_menu_keyboard())
            return reply

        if data == "menu:prompt_watch":
            self.state["pending_input"] = "watch"
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", "Type watchdog rule")
            reply = (
                "🔔 <b>Set Price / RSI Watchdog</b>\n"
                "Reply with a rule like <code>BEL &lt;= 300</code> or <code>INFY rsi &lt;= 38</code> (or tap Main Menu to cancel):"
            )
            self.tg.send_message(reply, reply_markup=build_back_to_menu_keyboard())
            return reply

        if data.startswith("dd:"):
            sym = data.split(":", 1)[1].strip()
            self.state.pop("pending_input", None)
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", f"Analyzing {sym}...")
            synthetic = TelegramIncoming(
                update_id=ev.update_id, chat_id=ev.chat_id, kind="message", text=f"/deepdive {sym}", username=ev.username
            )
            return self.handle_incoming_event(synthetic)

        menu_to_cmd = {
            "menu:pulse": ("Fetching Market Pulse...", "/pulse"),
            "menu:portfolio": ("Loading Open Positions...", "/portfolio"),
            "menu:advisory": ("Running Portfolio Advisory...", "/advisory"),
            "menu:xray": ("Running Portfolio X-Ray...", "/xray"),
            "menu:scan": ("Running Strategy Scan...", "/scan"),
            "menu:breadth": ("Fetching NSE Breadth...", "/breadth"),
        }
        if data in menu_to_cmd:
            toast_txt, cmd = menu_to_cmd[data]
            self.state.pop("pending_input", None)
            self._save_state()
            self.tg.answer_callback_query(ev.callback_id or "", toast_txt)
            synthetic = TelegramIncoming(
                update_id=ev.update_id, chat_id=ev.chat_id, kind="message", text=cmd, username=ev.username
            )
            return self.handle_incoming_event(synthetic)

        return None

    def handle_incoming_event(self, ev: TelegramIncoming) -> str:
        """Process a single verified owner Telegram message or inline button callback."""
        if ev.kind == "callback_query":
            menu_reply = self._dispatch_menu_callback(ev)
            if menu_reply is not None:
                return menu_reply
            parts = ev.text.split(":", 1)
            action, prop_id = (parts[0], parts[1]) if len(parts) == 2 else (ev.text, "")
            prop = self.state.get("pending_proposals", {}).get(prop_id)
            if not prop:
                self.tg.answer_callback_query(ev.callback_id or "", "Proposal expired.")
                return "Proposal expired."

            if action == "skip":
                prop["status"] = "SKIPPED"
                self._save_state()
                self.tg.answer_callback_query(ev.callback_id or "", "Skipped.")
                reply = f"❌ Skipped {prop['signal']['symbol']}."
                self.tg.send_message(reply)
                return reply

            if action == "why":
                self.tg.answer_callback_query(ev.callback_id or "", "Analyzing...")
                reply = self.handle_ask_symbol(
                    prop["signal"]["symbol"],
                    custom_question=f"Explain why {prop['signal']['symbol']} triggered a BUY call and highlight the top 2 risks.",
                )
                self.tg.send_message(reply)
                return reply

            if action == "stage":
                if prop.get("status") != "PENDING":
                    self.tg.answer_callback_query(ev.callback_id or "", f"Already {prop.get('status')}.")
                    return f"Already {prop.get('status')}."
                sig = TradeSignal(**{k: v for k, v in prop["signal"].items() if k != "reward_to_risk"})
                qty = int(prop["quantity"])
                if self.live_adapter is not None:
                    tag = make_client_order_id(sig.symbol, "BUY", str(sig.timestamp)[:10], sig.strategy_name)
                    ord_res = self.live_adapter.place_limit_order(
                        symbol=sig.symbol,
                        side="BUY",
                        quantity=qty,
                        price=round_nse_tick(sig.limit_price),
                        client_order_id=tag,
                        product_type=self.broker.product_type,
                    )
                    live_note = f" | Broker: {ord_res.status} ({ord_res.order_id})"
                else:
                    live_note = " | Mode: PAPER_ONLY"
                with acquire_state_lock(self.lock_path):
                    self.reload_broker()
                    self.broker.stage_pending_limit_buy(sig, qty)
                prop["status"] = "STAGED"
                self._save_state()
                self.tg.answer_callback_query(ev.callback_id or "", "Staged LIMIT order!")
                reply = f"✅ Staged <b>BUY LIMIT {sig.symbol}</b> x{qty} @ ₹{sig.limit_price:,.2f} (SL ₹{sig.stop_loss:,.2f}){live_note}"
                self.tg.send_message(reply)
                return reply

        # Text commands & free-text Q&A
        txt = ev.text.strip()
        low = txt.lower()
        reply_markup: Optional[Dict[str, Any]] = build_back_to_menu_keyboard()

        # Support guided menu prompts (user tapped Deep Dive / Compare / Watchdog and replied with plain text)
        pending = self.state.get("pending_input")
        if pending and not low.startswith("/") and low not in ("menu", "cancel", "hi", "hello"):
            self.state.pop("pending_input", None)
            self._save_state()
            if pending == "deepdive":
                txt = f"/deepdive {txt}"
            elif pending == "compare":
                txt = f"/compare {txt}"
            elif pending == "watch":
                txt = f"/watch {txt}"
            low = txt.lower()

        if low in ("/start", "/menu", "/help", "menu", "cancel"):
            self.state.pop("pending_input", None)
            self._save_state()
            reply = self._main_menu_text()
            self.tg.send_message(reply, reply_markup=build_main_menu_keyboard())
            return reply
        elif low.startswith("/pulse"):
            reply = self.build_market_pulse_text()
        elif low.startswith("/portfolio"):
            reply = self.build_portfolio_text()
        elif low.startswith("/opportunities") or low.startswith("/opps"):
            reply = self.handle_opportunities_command(txt)
        elif low.startswith("/advisory"):
            adv_txt = self.build_tickertape_advisory_text(try_live_sync=True)
            reply = adv_txt or "💼 No Tickertape portfolio synced yet. Open <b>Portfolio Advisory</b> in the dashboard and click <b>Connect Tickertape MCP</b> (or import a holdings CSV)."
        elif low.startswith("/deepdive"):
            parts = txt.split(maxsplit=2)
            sym = parts[1] if len(parts) >= 2 else ""
            q = parts[2] if len(parts) >= 3 else f"Give a crisp investment decision brief on {sym}: profitability, valuation, red flags, and verdict."
            if not self._market_cache:
                self.refresh_market_snapshot()
            pkt = build_deepdive_packet(sym, self._market_cache, self.broker.state.get("positions", {}), ecal=self.ecal, offline=self.offline_demo)
            ans = run_deepdive_turn(pkt, q, [], self.brain)
            gf = ", ".join(pkt["flags"]["green_flags"][:3]) or "None"
            rf = ", ".join(pkt["flags"]["red_flags"][:3]) or "None"
            reply = f"🧠 <b>DEEP DIVE: {pkt['symbol']}</b>\n✓ {html.escape(gf)}\n⚠ {html.escape(rf)}\n\n{html.escape(ans)}"
        elif low.startswith("/compare"):
            raw_syms = [s.strip() for s in re.split(r"[,;\s]+", txt[len("/compare"):].strip()) if s.strip()]
            if not self._market_cache:
                self.refresh_market_snapshot()
            cmp_res = compare_tickers(raw_syms, self._market_cache, self.broker.state.get("positions", {}), self.ecal, self.brain, offline=self.offline_demo)
            rows_txt = "\n".join(
                f"• <b>{r['symbol']}</b>{' 🏆' if r['symbol']==cmp_res['leader'] else ''}: LTP ₹{r['ltp']} | 3M {r['rs_63d_pct']}% | P/E {r['trailing_pe']} | ROE {r['roe_pct']}% | Score {r['composite_score']}"
                for r in cmp_res["rows"]
            )
            reply = f"⚔️ <b>HEAD-TO-HEAD COMPARE</b>\n{rows_txt}\n\n🧠 {html.escape(cmp_res['verdict'])}"
        elif low.startswith("/ask"):
            parts = txt.split(maxsplit=2)
            sym = parts[1] if len(parts) >= 2 else ""
            q = parts[2] if len(parts) >= 3 else ""
            reply = self.handle_ask_symbol(sym, custom_question=q)
        elif low.startswith("/breadth"):
            br = self.nse_mcp.get_market_breadth()
            mv = self.nse_mcp.get_live_movers(top_n=5)
            reply = (
                "🇮🇳 <b>NSE OFFICIAL MCP — MARKET BREADTH &amp; MOVERS</b>\n"
                f"Breadth: <code>{html.escape(json.dumps(br.get('data', br.get('error', 'n/a')), default=str)[:500])}</code>\n"
                f"Movers: <code>{html.escape(json.dumps(mv.get('data', mv.get('error', 'n/a')), default=str)[:500])}</code>"
            )
        elif low.startswith("/xray"):
            self.reload_broker()
            if not self._market_cache:
                self.refresh_market_snapshot()
            xr = compute_portfolio_xray(
                self.broker.state.get("positions", {}),
                self._market_cache,
                self.cfg.get("sectors", {}),
                self.broker.available_cash_for_new_orders(),
                core_symbol=str(self.cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS")),
            )
            warn_s = "\n".join(f"⚠️ {w}" for w in xr["warnings"]) or "✅ No concentration or correlation warnings."
            ltcg_s = ", ".join(xr["near_ltcg_winners"]) or "None"
            reply = (
                f"🩺 <b>PORTFOLIO X-RAY &amp; TAX CHECK</b>\n"
                f"Equity: <b>₹{xr['total_equity_inr']:,.0f}</b> (Cash {xr['cash_pct']}%) | Beta: <b>{xr['portfolio_beta']}</b>\n"
                f"Nifty -10% Stress Est: <b>₹{xr['nifty_minus_10pct_stress_inr']:+,.0f}</b>\n"
                f"Near-LTCG Winners (&le;45d): {html.escape(ltcg_s)}\n"
                f"{html.escape(warn_s)}"
            )
        elif low.startswith("/watch"):
            parts = txt.split()
            if len(parts) == 1:
                rules = [r for r in self.watchdogs.load() if not r.get("triggered")]
                reply = "🔔 <b>Active Watchdogs:</b>\n" + (
                    "\n".join(f"• [{r['id']}] {r['symbol']} {r['metric']} {r['operator']} {r['threshold']}" for r in rules)
                    if rules
                    else "None. Add one like <code>/watch BEL &lt;= 300</code> or <code>/watch INFY rsi &lt;= 38</code>."
                )
            else:
                try:
                    if len(parts) >= 5 and parts[2].lower() in ("price", "rsi"):
                        rule = self.watchdogs.add_rule(parts[1], parts[2], parts[3], float(parts[4]))
                    elif len(parts) >= 4:
                        rule = self.watchdogs.add_rule(parts[1], "price", parts[2], float(parts[3]))
                    else:
                        raise ValueError("Usage: /watch BEL <= 300 or /watch INFY rsi <= 38")
                    reply = f"✅ Watchdog set: <b>{rule['symbol']}</b> {rule['metric']} {rule['operator']} {rule['threshold']} (id <code>{rule['id']}</code>)"
                except Exception as exc:
                    reply = f"Watchdog error: {html.escape(str(exc))}"
        elif low.startswith("/scan"):
            calls = self.run_signal_scan_and_notify(force_send=True)
            reply = f"Scan complete: {len(calls)} actionable call(s) dispatched." if calls else "Scan complete: no new buy/sell calls right now."
        else:
            # Free-text financial advisor question grounded in live pulse + portfolio
            if not self._mechanics_cache:
                self.refresh_market_snapshot()
            latest_px = {s: m.ltp for s, m in self._mechanics_cache.items()}
            ctx = {
                "ist_time": datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
                "equity_inr": self.broker.mark_to_market_equity(latest_px),
                "available_cash_inr": self.broker.available_cash_for_new_orders(),
                "open_positions": self.broker.state.get("positions", {}),
                "market_pulse_summary": self.build_market_pulse_text(),
            }
            ans = self.brain.answer_advisor_query(txt, ctx)
            reply = f"🧠 <b>Advisor:</b> {html.escape(ans)}"

        self.tg.send_message(reply, reply_markup=reply_markup)
        return reply

    def poll_telegram_once(self, poll_timeout: int = 0) -> int:
        offset = int(self.state.get("telegram_offset", 0))
        events = self.tg.get_updates(offset=offset, poll_timeout=poll_timeout)
        handled = 0
        for ev in events:
            self.state["telegram_offset"] = max(int(self.state.get("telegram_offset", 0)), ev.update_id + 1)
            self.handle_incoming_event(ev)
            handled += 1
        if handled:
            self._save_state()
        return handled

    def run_once(self, now_ist: Optional[datetime] = None) -> Dict[str, Any]:
        """Run one deterministic advisor cycle (prices/P0 alerts, news sentinel, P1 signals, P2 briefings, Telegram Q&A)."""
        dt = now_ist or datetime.now(IST)
        today = self._today_ist_str(dt)
        sess = get_nse_session_status(dt, extra_holidays=self.cfg.get("session", {}).get("holidays"))
        in_market_window = sess.is_trading_day and (9 * 60 + 5 <= dt.hour * 60 + dt.minute <= 15 * 60 + 40)

        summary: Dict[str, Any] = {
            "ist_time": dt.strftime("%Y-%m-%d %H:%M:%S IST"),
            "session_phase": sess.phase,
            "in_market_window": in_market_window,
            "p0_alerts": 0,
            "news_alerts": 0,
            "p1_calls": 0,
            "briefings_sent": [],
            "telegram_handled": 0,
        }

        self.reload_broker()
        # 1. Always process owner's incoming Telegram questions (24x7 on-call responsiveness)
        summary["telegram_handled"] = self.poll_telegram_once(poll_timeout=0)

        now_mono = time.monotonic()
        price_int = int(self.adv_cfg.get("price_poll_sec", 60))
        news_int = int(self.adv_cfg.get("news_poll_sec", 300))
        sig_int = int(self.adv_cfg.get("signal_poll_sec", 900))

        # 2. During market window (or offline demo), run live mechanics + P0/P1/P2 loops
        if in_market_window or self.offline_demo:
            if (now_mono - self._last_price_poll >= price_int) or not self._mechanics_cache:
                self.refresh_market_snapshot(force_refresh=not self.offline_demo)
                self._last_price_poll = now_mono
                p0_list = detect_urgent_position_alerts(
                    self.broker.state.get("positions", {}),
                    self._mechanics_cache,
                    stop_proximity_pct=float(self.adv_cfg.get("stop_proximity_pct", 1.5)),
                    sharp_drop_pct=float(self.adv_cfg.get("sharp_drop_pct", 3.0)),
                )
                sent_p0 = self.state.setdefault("sent_p0_today", {})
                if sent_p0.get("date") != today:
                    sent_p0.clear()
                    sent_p0["date"] = today
                    sent_p0["keys"] = []
                for al in p0_list:
                    k = f"{al['type']}:{al['symbol']}"
                    if k not in sent_p0["keys"]:
                        self.tg.send_message(al["message"])
                        self.notifier.send(f"P0 {al['type']}: {al['symbol']}", al["message"])
                        sent_p0["keys"].append(k)
                        summary["p0_alerts"] += 1
                # Also evaluate user's custom price/RSI watchdogs
                for wf in self.watchdogs.evaluate(self._mechanics_cache):
                    self.tg.send_message(wf["message"])
                    self.notifier.send(f"Watchdog: {wf['rule']['symbol']}", wf["message"])
                    summary["p0_alerts"] += 1

            # 3. News Sentinel (paper holdings + synced Tickertape portfolio holdings + top watchlist)
            if now_mono - self._last_news_poll >= news_int:
                self._last_news_poll = now_mono
                tt_syms = self._load_tickertape_equity_symbols()
                tt_set = set(tt_syms)
                watch_syms = list(dict.fromkeys(
                    list(self.broker.state.get("positions", {}).keys()) + tt_syms + list(self.cfg["watchlist"][:10])
                ))
                seen_set = set(self.state.get("seen_headlines", []))
                fresh_map, new_hashes = collect_fresh_symbol_headlines(watch_syms, seen_set, offline=self.offline_demo)
                if new_hashes:
                    self.state["seen_headlines"] = list(seen_set)
                for sym, headlines in fresh_map.items():
                    is_hold = (sym in self.broker.state.get("positions", {})) or (sym in tt_set)
                    impact = self.brain.classify_news_impact(sym, headlines, is_holding=is_hold)
                    if impact["impact"] in ("THESIS_BREAKER", "HIGH_IMPACT_BULLISH"):
                        hold_tag = " [PORTFOLIO HOLDING]" if is_hold else ""
                        badge = f"🔴 P0 THESIS-BREAKING NEWS{hold_tag}" if impact["impact"] == "THESIS_BREAKER" else f"🟢 NEWS CATALYST{hold_tag}"
                        val_note = ""
                        if impact["impact"] == "HIGH_IMPACT_BULLISH" and is_hold:
                            try:
                                from src.institutional_research import compute_auto_stock_intelligence
                                from src.ticker_research import fetch_fundamentals
                                fund = fetch_fundamentals(sym, offline=self.offline_demo)
                                inst = compute_auto_stock_intelligence(sym, self._market_cache.get(sym), fund, nifty_df=self._market_cache.get("^NSEI"))
                                dcf = inst.get("dcf") or {}
                                cit = inst.get("citadel") or {}
                                conv = float(inst.get("conviction_score", 5.0) or 5.0)
                                up = dcf.get("upside_pct")
                                up_s = f"{up:+.1f}%" if up is not None else "N/A"
                                if (up is not None and up >= 10.0) or conv >= 7.0:
                                    val_note = f"\n🔥 <b>BUY-MORE VALUE SIGNAL:</b> Conv {conv:.1f}/10 | DCF {dcf.get('verdict','N/A')} ({up_s}) | Systematic Quant {cit.get('rating','—')} (Entry ₹{cit.get('entry','—')})"
                            except Exception:
                                pass
                        msg = (
                            f"{badge}: <b>{sym}</b>\n"
                            f"{html.escape(impact['summary'])}{val_note}\n"
                            f"<i>Headline: {html.escape(headlines[0])}</i>"
                        )
                        self.tg.send_message(msg)
                        if impact["impact"] == "THESIS_BREAKER":
                            self.notifier.send(f"P0 NEWS: {sym}", impact["summary"])
                        summary["news_alerts"] += 1

            # 4. Signal & Buy/Sell Call Engine
            if now_mono - self._last_signal_poll >= sig_int:
                self._last_signal_poll = now_mono
                calls = self.run_signal_scan_and_notify(force_send=False)
                summary["p1_calls"] = len(calls)

            # 5. Scheduled P2 Briefings (09:05, 12:30, 15:35 IST)
            sent_b = self.state.setdefault("sent_briefings", {})
            if sent_b.get("date") != today:
                sent_b.clear()
                sent_b["date"] = today
                sent_b["slots"] = []
            hhmm = dt.strftime("%H:%M")
            for slot_name, target_hhmm in (("PRE_MARKET", "09:05"), ("MID_DAY", "12:30"), ("POST_MARKET", "15:35")):
                if hhmm >= target_hhmm and slot_name not in sent_b["slots"]:
                    # Only send within a 15-minute window of the scheduled briefing
                    t_h, t_m = map(int, target_hhmm.split(":"))
                    diff_min = (dt.hour * 60 + dt.minute) - (t_h * 60 + t_m)
                    if 0 <= diff_min <= 15:
                        brief = f"🔵 <b>{slot_name.replace('_', ' ')} BRIEFING</b>\n\n{self.build_market_pulse_text()}"
                        self.tg.send_message(brief)
                        if slot_name in ("PRE_MARKET", "POST_MARKET"):
                            try:
                                tt_brief = self.build_tickertape_advisory_text(try_live_sync=True)
                                if tt_brief:
                                    self.tg.send_message(tt_brief)
                            except Exception:
                                pass
                        sent_b["slots"].append(slot_name)
                        summary["briefings_sent"].append(slot_name)

        self._save_state()
        return summary

    def run_forever(self, max_cycles: int = 0, sleep_sec: int = 5) -> None:
        cycles = 0
        self.register_bot_menu()
        print(f"[ADVISOR] NSE Market-Hours Financial Advisor started (telegram_configured={self.tg.is_configured}).")
        try:
            while max_cycles <= 0 or cycles < max_cycles:
                cycles += 1
                try:
                    res = self.run_once()
                    if res["p0_alerts"] or res["p1_calls"] or res["news_alerts"] or res["telegram_handled"] or res["briefings_sent"]:
                        print(f"[ADVISOR] Cycle #{cycles}: {json.dumps(res)}")
                except Exception as exc:
                    print(f"[ADVISOR ERROR] Cycle #{cycles}: {exc}")
                if max_cycles > 0 and cycles >= max_cycles:
                    break
                time.sleep(max(1, sleep_sec))
        except KeyboardInterrupt:
            print("\n[ADVISOR] Stopped cleanly by user.")
