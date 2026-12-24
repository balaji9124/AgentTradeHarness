"""Virtual-funding paper broker with Core-Satellite parity, Liquid sweep, split guard, equity curve logging, and atomic JSON state."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.costs import calculate_nse_equity_cost
from src.session_clock import IST
from src.strategies import TradeSignal


@dataclass
class OpenPosition:
    symbol: str
    quantity: int
    entry_price: float
    initial_stop_loss: float
    stop_loss: float
    stop_stage: str
    target_price: float
    highest_price: float
    atr: float
    entry_time: str
    last_bar_ts: str
    bars_held: int
    strategy_name: str
    entry_charges_inr: float
    split_review_required: bool = False


class PaperBroker:
    """Strictly virtual-funding broker simulator. Contains zero live order methods."""

    def __init__(self, cfg: Dict[str, Any], base_dir: Path):
        if str(cfg.get("mode", "")).upper() not in ("PAPER_ONLY", "PAPER"):
            raise RuntimeError("Safety lock: PaperBroker only runs in 'PAPER_ONLY' or 'PAPER' mode.")

        self.cfg = cfg
        self.base_dir = base_dir
        self.product_type = str(cfg["capital"].get("product_type", "CNC"))
        self.initial_capital = float(cfg["capital"]["initial_inr"])
        self.slippage_bps = float(cfg["risk"].get("slippage_bps", 5.0))
        self.limit_fill_buffer_bps = float(cfg["risk"].get("limit_fill_buffer_bps", 10.0))
        self.split_anomaly_drop_pct = float(cfg["risk"].get("split_anomaly_drop_pct", 40.0))
        self.pending_ttl = int(cfg["risk"].get("pending_order_ttl_bars", 2))
        self.exit_cfg = cfg.get("strategy", {}).get("exits", {})
        self.cooldown_bars = int(self.exit_cfg.get("stop_cooldown_bars", 5))

        cs_cfg = cfg.get("core_satellite", {})
        self.core_enabled = bool(cs_cfg.get("enabled", False))
        self.core_symbol = str(cs_cfg.get("core_symbol", "NIFTYBEES.NS"))
        self.core_alloc_pct = float(cs_cfg.get("core_allocation_pct", 60.0)) if self.core_enabled else 0.0
        self.liquid_yield_pct = float(cs_cfg.get("liquid_yield_pct", 0.0))
        self.tg_cfg = cs_cfg.get("trend_guard", {})

        self.state_file = base_dir / cfg["paths"]["state_file"]
        self.trades_log = base_dir / cfg["paths"]["trades_log"]
        self.signals_log = base_dir / cfg["paths"]["signals_log"]
        self.equity_curve_csv = base_dir / cfg["paths"].get("equity_curve_csv", "logs/equity_curve.csv")
        for p in (self.state_file, self.trades_log, self.signals_log, self.equity_curve_csv):
            p.parent.mkdir(parents=True, exist_ok=True)

        self.state = self._load_or_init_state()

    def _default_core_sleeve(self) -> Dict[str, Any]:
        core_cash = round(self.initial_capital * (self.core_alloc_pct / 100.0), 2)
        return {
            "enabled": self.core_enabled,
            "symbol": self.core_symbol,
            "allocation_pct": self.core_alloc_pct,
            "cash_inr": core_cash,
            "quantity": 0,
            "entry_price": 0.0,
            "entry_date": None,
            "entry_charges_inr": 0.0,
            "last_price": 0.0,
            "switches": 0,
            "last_sync_ts": None,
        }

    def _default_state(self) -> Dict[str, Any]:
        core = self._default_core_sleeve()
        active_cash = round(self.initial_capital - core["cash_inr"], 2)
        return {
            "mode": "PAPER_ONLY",
            "created_at": datetime.now(IST).isoformat(timespec="seconds"),
            "initial_capital_inr": self.initial_capital,
            "cash_inr": active_cash,
            "peak_equity_inr": self.initial_capital,
            "peak_active_equity_inr": active_cash,
            "realized_pnl_inr": 0.0,
            "total_charges_inr": 0.0,
            "liquid_yield_inr": 0.0,
            "last_yield_date": None,
            "benchmark_start_px": None,
            "daily_date": datetime.now(IST).strftime("%Y-%m-%d"),
            "daily_realized_pnl_inr": 0.0,
            "last_cooldown_bar": None,
            "symbol_cooldowns": {},
            "core_sleeve": core,
            "positions": {},
            "pending_orders": {},
        }

    def _load_or_init_state(self) -> Dict[str, Any]:
        bak = self.state_file.with_suffix(".json.bak")
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, ValueError):
                if bak.exists():
                    data = json.loads(bak.read_text(encoding="utf-8"))
                    self._save_state(data)
                else:
                    raise
            today = datetime.now(IST).strftime("%Y-%m-%d")
            if data.get("daily_date") != today:
                data["daily_date"] = today
                data["daily_realized_pnl_inr"] = 0.0
            data.setdefault("peak_equity_inr", self.initial_capital)
            data.setdefault("peak_active_equity_inr", data.get("cash_inr", self.initial_capital))
            data.setdefault("liquid_yield_inr", 0.0)
            data.setdefault("last_yield_date", None)
            data.setdefault("benchmark_start_px", None)
            data.setdefault("pending_orders", {})
            data.setdefault("symbol_cooldowns", {})
            data.setdefault("last_cooldown_bar", None)
            if "core_sleeve" not in data:
                # Backward-compatible migration for older state files
                data["core_sleeve"] = {
                    "enabled": False,
                    "symbol": self.core_symbol,
                    "allocation_pct": 0.0,
                    "cash_inr": 0.0,
                    "quantity": 0,
                    "entry_price": 0.0,
                    "entry_date": None,
                    "entry_charges_inr": 0.0,
                    "last_price": 0.0,
                    "switches": 0,
                    "last_sync_ts": None,
                }
            return data
        state = self._default_state()
        self._save_state(state)
        return state

    def _save_state(self, state: Optional[Dict[str, Any]] = None) -> None:
        payload = state if state is not None else self.state
        if self.state_file.exists():
            try:
                existing_raw = self.state_file.read_text(encoding="utf-8")
                json.loads(existing_raw)  # Never overwrite good backup with corrupt JSON
                bak = self.state_file.with_suffix(".json.bak")
                bak.write_text(existing_raw, encoding="utf-8")
            except Exception:
                pass
        tmp = self.state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def _append_jsonl(self, path: Path, record: Dict[str, Any]) -> None:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

    def reset(self) -> None:
        self.state = self._default_state()
        self._save_state()
        for p in (self.trades_log, self.signals_log, self.equity_curve_csv):
            if p.exists():
                p.unlink()

    def advance_cooldowns(self, bar_ts: str) -> None:
        """Decrement active symbol cooldowns once per new market bar timestamp."""
        if self.state.get("last_cooldown_bar") == bar_ts:
            return
        cooldowns = self.state.setdefault("symbol_cooldowns", {})
        for sym in list(cooldowns.keys()):
            cooldowns[sym] = int(cooldowns[sym]) - 1
            if cooldowns[sym] <= 0:
                del cooldowns[sym]
        self.state["last_cooldown_bar"] = bar_ts
        self._save_state()

    def is_in_cooldown(self, symbol: str) -> bool:
        return int(self.state.get("symbol_cooldowns", {}).get(symbol, 0)) > 0

    def accrue_daily_liquid_yield(self, bar_date: str) -> float:
        """Accrue one trading day of LIQUIDBEES/TREPS yield on idle active & core cash (idempotent per date)."""
        day = str(bar_date)[:10]
        if self.liquid_yield_pct <= 0 or self.state.get("last_yield_date") == day:
            return 0.0
        # Skip accruing on the very first initialization date
        if self.state.get("last_yield_date") is None:
            self.state["last_yield_date"] = day
            self._save_state()
            return 0.0

        daily_rate = (1.0 + self.liquid_yield_pct / 100.0) ** (1.0 / 252.0) - 1.0
        earned = 0.0
        if self.state["cash_inr"] > 0:
            inc = round(self.state["cash_inr"] * daily_rate, 2)
            self.state["cash_inr"] = round(self.state["cash_inr"] + inc, 2)
            earned += inc
        core = self.state.get("core_sleeve", {})
        if core.get("cash_inr", 0.0) > 0:
            inc_c = round(float(core["cash_inr"]) * daily_rate, 2)
            core["cash_inr"] = round(float(core["cash_inr"]) + inc_c, 2)
            earned += inc_c
        self.state["liquid_yield_inr"] = round(float(self.state.get("liquid_yield_inr", 0.0)) + earned, 2)
        self.state["last_yield_date"] = day
        self._save_state()
        return round(earned, 2)

    def sync_core_sleeve(
        self,
        core_open: float,
        core_close: float,
        prev_close: Optional[float],
        prev_ema: Optional[float],
        timestamp: str,
    ) -> Optional[Dict[str, Any]]:
        """Manage the 60% NIFTYBEES.NS Core ETF sleeve (buy-and-hold or Trend-Guarded) with full Zerodha CNC costs."""
        core = self.state.get("core_sleeve")
        if not core or not core.get("enabled"):
            return None
        core["last_price"] = round(core_close, 2)
        if core.get("last_sync_ts") == timestamp:
            self._save_state()
            return None
        core["last_sync_ts"] = timestamp

        tg_enabled = bool(self.tg_cfg.get("enabled", False))
        tg_hyst = float(self.tg_cfg.get("hysteresis_pct", 1.0))
        event_rec: Optional[Dict[str, Any]] = None

        if not tg_enabled:
            if int(core["quantity"]) == 0 and float(core["cash_inr"]) > core_open * 2:
                fill_px = round(core_open * (1.0 + self.slippage_bps / 10_000.0), 2)
                qty = int((float(core["cash_inr"]) * 0.995) // fill_px)
                if qty > 0:
                    cost = calculate_nse_equity_cost("BUY", fill_px, qty, self.product_type)
                    outflow = round(fill_px * qty + cost.total, 2)
                    if outflow <= float(core["cash_inr"]):
                        core["cash_inr"] = round(float(core["cash_inr"]) - outflow, 2)
                        core["quantity"] = qty
                        core["entry_price"] = fill_px
                        core["entry_date"] = str(timestamp)[:10]
                        core["entry_charges_inr"] = cost.total
                        core["switches"] = int(core.get("switches", 0)) + 1
                        self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + cost.total, 2)
                        event_rec = {
                            "event": "CORE_BUY",
                            "symbol": core["symbol"],
                            "timestamp": timestamp,
                            "quantity": qty,
                            "fill_price": fill_px,
                            "charges_inr": cost.total,
                        }
                        self._append_jsonl(self.trades_log, event_rec)
        elif prev_close is not None and prev_ema is not None and prev_ema > 0:
            enter_core = prev_close > prev_ema * (1.0 + tg_hyst / 100.0)
            exit_core = prev_close < prev_ema * (1.0 - tg_hyst / 100.0)
            if enter_core and int(core["quantity"]) == 0 and float(core["cash_inr"]) > core_open * 2:
                fill_px = round(core_open * (1.0 + self.slippage_bps / 10_000.0), 2)
                qty = int((float(core["cash_inr"]) * 0.995) // fill_px)
                if qty > 0:
                    cost = calculate_nse_equity_cost("BUY", fill_px, qty, self.product_type)
                    outflow = round(fill_px * qty + cost.total, 2)
                    if outflow <= float(core["cash_inr"]):
                        core["cash_inr"] = round(float(core["cash_inr"]) - outflow, 2)
                        core["quantity"] = qty
                        core["entry_price"] = fill_px
                        core["entry_date"] = str(timestamp)[:10]
                        core["entry_charges_inr"] = cost.total
                        core["switches"] = int(core.get("switches", 0)) + 1
                        self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + cost.total, 2)
                        event_rec = {
                            "event": "CORE_BUY",
                            "symbol": core["symbol"],
                            "timestamp": timestamp,
                            "quantity": qty,
                            "fill_price": fill_px,
                            "charges_inr": cost.total,
                        }
                        self._append_jsonl(self.trades_log, event_rec)
            elif exit_core and int(core["quantity"]) > 0:
                qty = int(core["quantity"])
                fill_px = round(core_open * (1.0 - self.slippage_bps / 10_000.0), 2)
                cost = calculate_nse_equity_cost("SELL", fill_px, qty, self.product_type)
                gross = round((fill_px - float(core["entry_price"])) * qty, 2)
                net = round(gross - (float(core["entry_charges_inr"]) + cost.total), 2)
                core["cash_inr"] = round(float(core["cash_inr"]) + fill_px * qty - cost.total, 2)
                core["quantity"] = 0
                core["switches"] = int(core.get("switches", 0)) + 1
                self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + cost.total, 2)
                self.state["realized_pnl_inr"] = round(self.state["realized_pnl_inr"] + net, 2)
                event_rec = {
                    "event": "CORE_SELL_DEFENSIVE",
                    "symbol": core["symbol"],
                    "timestamp": timestamp,
                    "quantity": qty,
                    "fill_price": fill_px,
                    "net_pnl_inr": net,
                    "charges_inr": cost.total,
                }
                self._append_jsonl(self.trades_log, event_rec)

        self._save_state()
        return event_rec

    def log_signal(
        self,
        signal: TradeSignal,
        approved: bool,
        reason: str,
        qty: int,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        payload: Dict[str, Any] = {
            "logged_at": datetime.now(IST).isoformat(timespec="seconds"),
            "approved": approved,
            "reason": reason,
            "quantity": qty,
            **signal.to_dict(),
        }
        if extra:
            payload.update(extra)
        self._append_jsonl(self.signals_log, payload)

    def active_equity(self, latest_prices: Dict[str, float]) -> float:
        pos_val = 0.0
        for sym, pos in self.state["positions"].items():
            px = latest_prices.get(sym, pos["entry_price"])
            pos_val += px * pos["quantity"]
        eq = round(self.state["cash_inr"] + pos_val, 2)
        if eq > float(self.state.get("peak_active_equity_inr", eq)):
            self.state["peak_active_equity_inr"] = eq
            self._save_state()
        return eq

    def core_equity(self, core_price: Optional[float] = None) -> float:
        core = self.state.get("core_sleeve", {})
        if not core or not core.get("enabled"):
            return 0.0
        px = core_price if (core_price is not None and core_price > 0) else float(core.get("last_price") or core.get("entry_price") or 0.0)
        return round(float(core.get("cash_inr", 0.0)) + int(core.get("quantity", 0)) * px, 2)

    def mark_to_market_equity(self, latest_prices: Dict[str, float]) -> float:
        act = self.active_equity(latest_prices)
        core_px = latest_prices.get(self.core_symbol)
        tot = round(act + self.core_equity(core_px), 2)
        if tot > float(self.state.get("peak_equity_inr", self.initial_capital)):
            self.state["peak_equity_inr"] = tot
            self._save_state()
        return tot

    def record_equity_snapshot(
        self, bar_date: str, latest_prices: Dict[str, float], core_close: Optional[float] = None
    ) -> None:
        """Append or update one idempotent daily row in logs/equity_curve.csv with benchmark alpha."""
        day = str(bar_date)[:10]
        act_eq = self.active_equity(latest_prices)
        core_eq = self.core_equity(core_close)
        tot_eq = round(act_eq + core_eq, 2)
        heat = self.compute_open_heat_pct(act_eq if act_eq > 0 else tot_eq)
        port_ret = round(((tot_eq - self.initial_capital) / self.initial_capital) * 100.0, 2)

        bench_ret = 0.0
        if core_close and core_close > 0:
            if not self.state.get("benchmark_start_px"):
                self.state["benchmark_start_px"] = round(core_close, 2)
                self._save_state()
            start_px = float(self.state["benchmark_start_px"])
            bench_ret = round(((core_close - start_px) / start_px) * 100.0, 2)
        alpha = round(port_ret - bench_ret, 2)

        headers = [
            "date",
            "total_equity_inr",
            "active_equity_inr",
            "core_equity_inr",
            "cash_inr",
            "open_positions",
            "open_heat_pct",
            "core_close",
            "portfolio_return_pct",
            "benchmark_return_pct",
            "alpha_pct",
        ]
        rows: list[Dict[str, Any]] = []
        if self.equity_curve_csv.exists():
            with self.equity_curve_csv.open("r", encoding="utf-8", newline="") as fh:
                rows = [r for r in csv.DictReader(fh) if r.get("date") != day]
        rows.append(
            {
                "date": day,
                "total_equity_inr": tot_eq,
                "active_equity_inr": act_eq,
                "core_equity_inr": core_eq,
                "cash_inr": self.state["cash_inr"],
                "open_positions": len(self.state["positions"]),
                "open_heat_pct": heat,
                "core_close": round(core_close, 2) if core_close else "",
                "portfolio_return_pct": port_ret,
                "benchmark_return_pct": bench_ret,
                "alpha_pct": alpha,
            }
        )
        rows.sort(key=lambda r: str(r["date"]))
        tmp_csv = self.equity_curve_csv.with_suffix(".csv.tmp")
        with tmp_csv.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=headers)
            w.writeheader()
            w.writerows(rows)
        tmp_csv.replace(self.equity_curve_csv)

    def available_cash_for_new_orders(self) -> float:
        """Return active cash minus notional + 0.2% cost buffer reserved by staged pending LIMIT orders."""
        reserved = sum(
            float(o["limit_price"]) * int(o["quantity"]) * 1.002
            for o in self.state.get("pending_orders", {}).values()
        )
        return round(max(0.0, float(self.state["cash_inr"]) - reserved), 2)

    def compute_open_heat_pct(self, equity_inr: float) -> float:
        """Total remaining downside risk to stop-loss across open positions & pending orders (% of equity)."""
        if equity_inr <= 0:
            return 0.0
        total_risk_inr = 0.0
        for pos in self.state["positions"].values():
            risk_per_sh = max(0.0, float(pos["entry_price"]) - float(pos["stop_loss"]))
            total_risk_inr += risk_per_sh * int(pos["quantity"])
        for order in self.state["pending_orders"].values():
            risk_per_sh = max(0.0, float(order["limit_price"]) - float(order["stop_loss"]))
            total_risk_inr += risk_per_sh * int(order["quantity"])
        return round((total_risk_inr / equity_inr) * 100.0, 4)

    def tighten_stop_to_breakeven(
        self, symbol: str, reason: str = "LLM_CATALYST_TIGHTEN"
    ) -> Optional[float]:
        """Asymmetrically safe stop adjustment: can ONLY tighten stop up to net-positive breakeven, never widen."""
        pos = self.state["positions"].get(symbol)
        if not pos:
            return None
        be_buf = 1.0 + float(self.exit_cfg.get("breakeven_buffer_pct", 0.32)) / 100.0
        be_stop = round(float(pos["entry_price"]) * be_buf, 2)
        current_stop = float(pos["stop_loss"])
        if be_stop > current_stop:
            pos["stop_loss"] = be_stop
            if pos.get("stop_stage", "INITIAL") == "INITIAL":
                pos["stop_stage"] = "BREAKEVEN"
            self._save_state()
            self._append_jsonl(
                self.signals_log,
                {
                    "logged_at": datetime.now(IST).isoformat(timespec="seconds"),
                    "event": "STOP_TIGHTEN",
                    "symbol": symbol,
                    "old_stop": current_stop,
                    "new_stop": be_stop,
                    "reason": reason,
                },
            )
            return be_stop
        return current_stop

    def _close_position_record(
        self,
        symbol: str,
        pos: Dict[str, Any],
        raw_exit_price: float,
        timestamp: str,
        exit_reason: str,
    ) -> Dict[str, Any]:
        slip = 1.0 - (self.slippage_bps / 10_000.0)
        fill_price = round(raw_exit_price * slip, 2)
        qty = int(pos["quantity"])
        exit_cost = calculate_nse_equity_cost("SELL", fill_price, qty, self.product_type)

        proceeds = round(fill_price * qty - exit_cost.total, 2)
        gross_pnl = round((fill_price - pos["entry_price"]) * qty, 2)
        total_trade_charges = round(pos["entry_charges_inr"] + exit_cost.total, 2)
        net_pnl = round(gross_pnl - total_trade_charges, 2)

        self.state["cash_inr"] = round(self.state["cash_inr"] + proceeds, 2)
        self.state["realized_pnl_inr"] = round(self.state["realized_pnl_inr"] + net_pnl, 2)
        self.state["daily_realized_pnl_inr"] = round(self.state["daily_realized_pnl_inr"] + net_pnl, 2)
        self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + exit_cost.total, 2)
        if net_pnl < 0 and self.cooldown_bars > 0:
            self.state.setdefault("symbol_cooldowns", {})[symbol] = self.cooldown_bars
        del self.state["positions"][symbol]
        self._save_state()

        rec = {
            "event": "CLOSE_LONG",
            "exit_reason": exit_reason,
            "symbol": symbol,
            "timestamp": timestamp,
            "quantity": qty,
            "entry_price": pos["entry_price"],
            "exit_price": fill_price,
            "gross_pnl_inr": gross_pnl,
            "charges_inr": total_trade_charges,
            "net_pnl_inr": net_pnl,
            "bars_held": pos["bars_held"],
            "strategy_name": pos["strategy_name"],
        }
        self._append_jsonl(self.trades_log, rec)
        return rec


    def apply_corporate_split(self, symbol: str, ratio: float) -> Optional[Dict[str, Any]]:
        """Adjust an open paper position or Core ETF sleeve after a split/bonus (e.g. ratio=2.0 for 2-for-1)."""
        if ratio <= 0:
            raise ValueError("Split ratio must be positive.")
        core = self.state.get("core_sleeve", {})
        if core and core.get("enabled") and symbol == core.get("symbol") and int(core.get("quantity", 0)) > 0:
            core["quantity"] = int(round(int(core["quantity"]) * ratio))
            core["entry_price"] = round(float(core["entry_price"]) / ratio, 2)
            core["last_price"] = round(float(core["last_price"]) / ratio, 2)
            self._save_state()
            rec = {
                "logged_at": datetime.now(IST).isoformat(timespec="seconds"),
                "event": "CORPORATE_SPLIT_APPLIED_CORE",
                "symbol": symbol,
                "ratio": ratio,
                "new_quantity": core["quantity"],
                "new_entry_price": core["entry_price"],
            }
            self._append_jsonl(self.signals_log, rec)
            return rec
        pos = self.state["positions"].get(symbol)
        if not pos:
            return None
        pos["quantity"] = int(round(int(pos["quantity"]) * ratio))
        for field in ("entry_price", "initial_stop_loss", "stop_loss", "target_price", "highest_price", "atr"):
            pos[field] = round(float(pos[field]) / ratio, 2)
        pos["split_review_required"] = False
        self._save_state()
        rec = {
            "logged_at": datetime.now(IST).isoformat(timespec="seconds"),
            "event": "CORPORATE_SPLIT_APPLIED",
            "symbol": symbol,
            "ratio": ratio,
            "new_quantity": pos["quantity"],
            "new_entry_price": pos["entry_price"],
            "new_stop_loss": pos["stop_loss"],
        }
        self._append_jsonl(self.signals_log, rec)
        return rec

    def force_close_position(
        self,
        symbol: str,
        exit_price: float,
        timestamp: str,
        reason: str = "LLM_CATALYST_EXIT",
    ) -> Optional[Dict[str, Any]]:
        """Execute an auditable exit for thesis-breaking catalyst news or MIS intraday square-off."""
        pos = self.state["positions"].get(symbol)
        if not pos:
            return None
        return self._close_position_record(symbol, pos, exit_price, timestamp, reason)

    def partial_close_position(
        self,
        symbol: str,
        quantity: int,
        exit_price: float,
        timestamp: str,
        reason: str = "MANUAL_PARTIAL_CLOSE",
    ) -> Optional[Dict[str, Any]]:
        """Close part (or all) of an open paper position with realistic NSE slippage & charges."""
        pos = self.state["positions"].get(symbol)
        if not pos:
            return None
        total_qty = int(pos["quantity"])
        qty = int(quantity)
        if qty <= 0:
            raise ValueError("Close quantity must be positive.")
        if qty >= total_qty:
            return self._close_position_record(symbol, pos, exit_price, timestamp, reason)

        slip = 1.0 - (self.slippage_bps / 10_000.0)
        fill_price = round(exit_price * slip, 2)
        exit_cost = calculate_nse_equity_cost("SELL", fill_price, qty, self.product_type)
        entry_fee_share = round(float(pos.get("entry_charges_inr", 0.0)) * (qty / total_qty), 2)

        proceeds = round(fill_price * qty - exit_cost.total, 2)
        gross_pnl = round((fill_price - float(pos["entry_price"])) * qty, 2)
        total_trade_charges = round(entry_fee_share + exit_cost.total, 2)
        net_pnl = round(gross_pnl - total_trade_charges, 2)

        self.state["cash_inr"] = round(self.state["cash_inr"] + proceeds, 2)
        self.state["realized_pnl_inr"] = round(self.state["realized_pnl_inr"] + net_pnl, 2)
        self.state["daily_realized_pnl_inr"] = round(self.state["daily_realized_pnl_inr"] + net_pnl, 2)
        self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + exit_cost.total, 2)

        pos["quantity"] = total_qty - qty
        pos["entry_charges_inr"] = round(max(0.0, float(pos.get("entry_charges_inr", 0.0)) - entry_fee_share), 2)
        self._save_state()

        rec = {
            "event": "PARTIAL_CLOSE_LONG",
            "exit_reason": reason,
            "symbol": symbol,
            "timestamp": timestamp,
            "quantity": qty,
            "remaining_quantity": pos["quantity"],
            "partial": True,
            "entry_price": pos["entry_price"],
            "exit_price": fill_price,
            "gross_pnl_inr": gross_pnl,
            "charges_inr": total_trade_charges,
            "net_pnl_inr": net_pnl,
            "bars_held": pos["bars_held"],
            "strategy_name": pos["strategy_name"],
        }
        self._append_jsonl(self.trades_log, rec)
        return rec

    def modify_position_levels(
        self,
        symbol: str,
        stop_loss: Optional[float] = None,
        target_price: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Update Stop-Loss and/or Target Price on an open paper position."""
        pos = self.state["positions"].get(symbol)
        if not pos:
            return None
        old_sl = float(pos.get("stop_loss", 0.0))
        old_tp = float(pos.get("target_price", 0.0))
        entry = float(pos.get("entry_price", 0.0))
        if stop_loss is not None:
            pos["stop_loss"] = round(float(stop_loss), 2)
            if pos["stop_loss"] > entry and entry > 0:
                pos["stop_stage"] = "TRAILING"
            elif pos["stop_loss"] >= entry and entry > 0:
                pos["stop_stage"] = "BREAKEVEN"
            else:
                pos["stop_stage"] = "INITIAL"
        if target_price is not None:
            pos["target_price"] = round(float(target_price), 2)
        self._save_state()
        rec = {
            "logged_at": datetime.now(IST).isoformat(timespec="seconds"),
            "event": "MODIFY_POSITION_LEVELS",
            "symbol": symbol,
            "old_stop_loss": old_sl,
            "new_stop_loss": pos["stop_loss"],
            "old_target_price": old_tp,
            "new_target_price": pos["target_price"],
            "stop_stage": pos.get("stop_stage", "INITIAL"),
        }
        self._append_jsonl(self.signals_log, rec)
        return dict(pos)


    def promote_live_fill(
        self,
        symbol: str,
        filled_quantity: int,
        average_price: float,
        timestamp: str,
    ) -> Optional[Dict[str, Any]]:
        """Promote a pending_order directly into positions when real broker reports an intraday fill."""
        order = self.state.get("pending_orders", {}).get(symbol)
        if not order or filled_quantity <= 0 or average_price <= 0:
            return None
        fill_price = round(float(average_price), 2)
        qty = int(filled_quantity)
        cost = calculate_nse_equity_cost("BUY", fill_price, qty, self.product_type)
        total_outflow = round(fill_price * qty + cost.total, 2)

        del self.state["pending_orders"][symbol]
        self.state["cash_inr"] = round(max(0.0, self.state["cash_inr"] - total_outflow), 2)
        self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + cost.total, 2)
        pos = OpenPosition(
            symbol=symbol,
            quantity=qty,
            entry_price=fill_price,
            initial_stop_loss=float(order["stop_loss"]),
            stop_loss=float(order["stop_loss"]),
            stop_stage="INITIAL",
            target_price=float(order["target_price"]),
            highest_price=fill_price,
            atr=float(order["atr"]),
            entry_time=timestamp,
            last_bar_ts=timestamp,
            bars_held=0,
            strategy_name=str(order["strategy_name"]),
            entry_charges_inr=cost.total,
        )
        self.state["positions"][symbol] = asdict(pos)
        self._save_state()
        rec = {
            "event": "OPEN_LONG_LIVE_SYNC",
            "symbol": symbol,
            "timestamp": timestamp,
            "quantity": qty,
            "fill_price": fill_price,
            "stop_loss": order["stop_loss"],
            "target_price": order["target_price"],
            "charges_inr": cost.total,
            "strategy_name": order["strategy_name"],
        }
        self._append_jsonl(self.trades_log, rec)
        return rec

    def stage_pending_limit_buy(self, signal: TradeSignal, quantity: int) -> None:
        """Stage a LIMIT buy order to be filled on subsequent bar(s) — zero same-bar lookahead."""
        self.state["pending_orders"][signal.symbol] = {
            "symbol": signal.symbol,
            "quantity": quantity,
            "limit_price": signal.limit_price,
            "stop_loss": signal.stop_loss,
            "target_price": signal.target_price,
            "atr": signal.atr,
            "strategy_name": signal.strategy_name,
            "rationale": signal.rationale,
            "staged_at": signal.timestamp,
            "last_bar_ts": signal.timestamp,
            "bars_remaining": self.pending_ttl,
        }
        self._save_state()

    def process_pending_order(
        self, symbol: str, bar_open: float, bar_low: float, timestamp: str
    ) -> Optional[Dict[str, Any]]:
        """Fill a staged LIMIT buy order if a newer bar penetrated limit_price by limit_fill_buffer_bps."""
        order = self.state["pending_orders"].get(symbol)
        if not order:
            return None
        if order.get("last_bar_ts") == timestamp or order.get("staged_at") == timestamp:
            return None

        fill_trigger = order["limit_price"] * (1.0 - self.limit_fill_buffer_bps / 10_000.0)
        if bar_low <= fill_trigger:
            raw_fill = min(bar_open, order["limit_price"])
            slip = 1.0 + (self.slippage_bps / 10_000.0)
            fill_price = round(min(order["limit_price"], raw_fill * slip), 2)
            qty = int(order["quantity"])
            cost = calculate_nse_equity_cost("BUY", fill_price, qty, self.product_type)
            total_outflow = round(fill_price * qty + cost.total, 2)

            del self.state["pending_orders"][symbol]
            if total_outflow > self.state["cash_inr"]:
                self._save_state()
                return None

            self.state["cash_inr"] = round(self.state["cash_inr"] - total_outflow, 2)
            self.state["total_charges_inr"] = round(self.state["total_charges_inr"] + cost.total, 2)
            pos = OpenPosition(
                symbol=symbol,
                quantity=qty,
                entry_price=fill_price,
                initial_stop_loss=order["stop_loss"],
                stop_loss=order["stop_loss"],
                stop_stage="INITIAL",
                target_price=order["target_price"],
                highest_price=fill_price,
                atr=order["atr"],
                entry_time=timestamp,
                last_bar_ts=timestamp,
                bars_held=0,
                strategy_name=order["strategy_name"],
                entry_charges_inr=cost.total,
            )
            self.state["positions"][symbol] = asdict(pos)
            self._save_state()

            rec = {
                "event": "OPEN_LONG",
                "symbol": symbol,
                "timestamp": timestamp,
                "quantity": qty,
                "fill_price": fill_price,
                "stop_loss": order["stop_loss"],
                "target_price": order["target_price"],
                "charges_inr": cost.total,
                "strategy_name": order["strategy_name"],
                "rationale": order["rationale"],
            }
            self._append_jsonl(self.trades_log, rec)
            return rec

        order["last_bar_ts"] = timestamp
        order["bars_remaining"] -= 1
        if order["bars_remaining"] <= 0:
            del self.state["pending_orders"][symbol]
        self._save_state()
        return None

    def update_and_check_exits(
        self,
        symbol: str,
        bar_open: float,
        bar_high: float,
        bar_low: float,
        bar_close: float,
        ema_slow: float,
        timestamp: str,
    ) -> Optional[Dict[str, Any]]:
        """Check corporate-action split guard, stop-loss (gap-aware), target, trailing stop, and time stop."""
        pos = self.state["positions"].get(symbol)
        if not pos:
            return None
        if pos.get("last_bar_ts") == timestamp:
            return None

        if pos.get("split_review_required"):
            return None

        # Corporate-action / stock-split & reverse-split safety guard: >40% drop or >150% overnight jump
        # on a Nifty 50 stock is almost certainly an unadjusted corporate action or bad feed tick.
        split_floor = float(pos["entry_price"]) * (1.0 - self.split_anomaly_drop_pct / 100.0)
        split_ceil = float(pos["entry_price"]) * 2.5
        if bar_open < split_floor or bar_open > split_ceil:
            pos["split_review_required"] = True
            pos["last_bar_ts"] = timestamp
            self._save_state()
            direction = "below" if bar_open < split_floor else "above"
            alert = {
                "event": "SPLIT_ANOMALY_HOLD",
                "symbol": symbol,
                "timestamp": timestamp,
                "entry_price": pos["entry_price"],
                "observed_open": bar_open,
                "reason": (
                    f"Overnight open ₹{bar_open:.2f} is anomalously {direction} entry "
                    f"₹{pos['entry_price']:.2f}; holding for manual corporate-action/split check."
                ),
            }
            self._append_jsonl(self.signals_log, alert)
            return alert

        pos["last_bar_ts"] = timestamp
        pos["bars_held"] = int(pos.get("bars_held", 0)) + 1
        exit_reason = None
        raw_exit_price = None

        stage = pos.get("stop_stage", "INITIAL")
        if bar_open <= pos["stop_loss"]:
            exit_reason = "STOP_LOSS_GAP"
            raw_exit_price = bar_open
        elif bar_low <= pos["stop_loss"]:
            exit_reason = (
                "TRAILING_STOP"
                if stage == "TRAILING"
                else ("BREAKEVEN_STOP" if stage == "BREAKEVEN" else "STOP_LOSS")
            )
            raw_exit_price = pos["stop_loss"]
        elif bar_high >= pos["target_price"]:
            exit_reason = "TARGET_HIT"
            raw_exit_price = pos["target_price"]
        elif (
            self.exit_cfg.get("trend_breakdown_exit", False)
            and pos["strategy_name"] == "ema_rsi_trend"
            and bar_close < ema_slow
        ):
            exit_reason = "TREND_BREAK"
            raw_exit_price = bar_close
        elif pos["bars_held"] >= int(self.exit_cfg.get("max_hold_bars", 28)):
            exit_reason = "TIME_STOP"
            raw_exit_price = bar_close

        if exit_reason and raw_exit_price is not None:
            return self._close_position_record(symbol, pos, raw_exit_price, timestamp, exit_reason)

        # Ratchet breakeven & ATR trailing stop for next bar
        pos["highest_price"] = max(float(pos.get("highest_price", pos["entry_price"])), bar_high)
        init_risk = max(0.01, float(pos["entry_price"]) - float(pos.get("initial_stop_loss", pos["stop_loss"])))
        unrealized_r = (pos["highest_price"] - float(pos["entry_price"])) / init_risk

        be_trigger = float(self.exit_cfg.get("breakeven_trigger_r", 1.0))
        trail_trigger = float(self.exit_cfg.get("trailing_trigger_r", 1.4))
        trail_mult = float(self.exit_cfg.get("trailing_atr_mult", 1.6))

        new_stop = float(pos["stop_loss"])
        if unrealized_r >= be_trigger:
            be_buf = 1.0 + float(self.exit_cfg.get("breakeven_buffer_pct", 0.32)) / 100.0
            be_stop = round(float(pos["entry_price"]) * be_buf, 2)
            if be_stop > new_stop:
                new_stop = be_stop
                if stage == "INITIAL":
                    stage = "BREAKEVEN"
        if unrealized_r >= trail_trigger:
            trail_stop = round(pos["highest_price"] - trail_mult * float(pos.get("atr", init_risk)), 2)
            if trail_stop > new_stop:
                new_stop = trail_stop
                stage = "TRAILING"

        pos["stop_loss"] = new_stop
        pos["stop_stage"] = stage
        self._save_state()
        return None

    def get_funds(self) -> Dict[str, Any]:
        return {
            "available_cash_inr": self.available_cash_for_new_orders(),
            "total_cash_inr": float(self.state["cash_inr"]),
            "mode": str(self.cfg.get("mode", "PAPER_ONLY")).upper(),
        }

    def get_broker_positions(self) -> list[Dict[str, Any]]:
        return [
            {
                "symbol": sym,
                "quantity": int(pos["quantity"]),
                "average_price": float(pos["entry_price"]),
            }
            for sym, pos in self.state.get("positions", {}).items()
        ]
