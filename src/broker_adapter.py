"""Unified BrokerAdapter interface for dual-mode execution (PAPER and LIVE) with strict dual-key safety gates."""

from __future__ import annotations

import hashlib
import os
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.kite_auth import load_cached_kite_token
from src.session_clock import IST


class LiveExecutionLockedError(RuntimeError):
    """Raised when live execution is attempted without passing every dual-key safety gate."""


@dataclass(frozen=True)
class BrokerFunds:
    available_cash_inr: float
    used_margin_inr: float
    mode: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BrokerPosition:
    symbol: str
    quantity: int
    average_price: float
    last_price: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BrokerOrder:
    order_id: str
    client_order_id: str
    symbol: str
    side: str
    order_type: str
    quantity: int
    price: float
    status: str  # "DRY_RUN", "OPEN", "COMPLETE", "REJECTED", "CANCELLED"
    timestamp: str
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReconciliationReport:
    in_sync: bool
    matched_symbols: List[str] = field(default_factory=list)
    missing_at_broker: List[str] = field(default_factory=list)
    untracked_at_broker: List[str] = field(default_factory=list)
    quantity_mismatches: Dict[str, Dict[str, int]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def round_nse_tick(price: float) -> float:
    """Round price to valid NSE equity tick size: ₹0.01 below ₹250, ₹0.05 at or above ₹250."""
    px = float(price)
    if px <= 0:
        raise ValueError("Price must be positive.")
    tick = 0.01 if px < 250.0 else 0.05
    return round(round(px / tick) * tick, 2)


def make_client_order_id(symbol: str, side: str, bar_date: str, strategy_name: str = "") -> str:
    """Generate a deterministic, <=20-char idempotent broker tag (fits Zerodha Kite tag limit)."""
    clean_sym = symbol.replace(".NS", "").replace("-", "").replace("&", "")[:5].upper()
    digest = hashlib.sha256(f"{symbol}:{side}:{bar_date}:{strategy_name}".encode("utf-8")).hexdigest()[:10]
    side_c = "B" if side.upper() == "BUY" else "S"
    return f"NP{side_c}{clean_sym}{digest}"[:20]


def assert_live_armed(cfg: Dict[str, Any], order_value_inr: float = 0.0) -> None:
    """Strict dual-key safety gate required before ANY real-money broker order can be placed."""
    mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
    if mode != "LIVE":
        raise LiveExecutionLockedError(f"Refusing live order: config mode is '{mode}', not 'LIVE'.")

    live_cfg = cfg.get("live", {})
    risk_cfg = cfg.get("risk", {})

    if bool(risk_cfg.get("allow_market_orders", False)):
        raise LiveExecutionLockedError(
            "Refusing live order: risk.allow_market_orders must remain false (NSE/MSD/67753 LIMIT-only)."
        )

    if bool(live_cfg.get("dry_run", True)):
        raise LiveExecutionLockedError(
            "Refusing live order: live.dry_run is true. Set dry_run: false explicitly to arm real execution."
        )

    if bool(live_cfg.get("require_env_arming", True)) and os.environ.get("ALLOW_LIVE_ORDERS") != "YES":
        raise LiveExecutionLockedError(
            "Refusing live order: environment variable ALLOW_LIVE_ORDERS must be set to 'YES'."
        )

    max_order_inr = float(live_cfg.get("max_single_order_inr", 0.0))
    if max_order_inr <= 0:
        raise LiveExecutionLockedError(
            "Refusing live order: live.max_single_order_inr must be a positive INR safety cap."
        )
    if order_value_inr > max_order_inr:
        raise LiveExecutionLockedError(
            f"Refusing live order: order value ₹{order_value_inr:,.2f} exceeds cap ₹{max_order_inr:,.2f}."
        )


def reconcile_position_maps(
    local_positions: Dict[str, Dict[str, Any]],
    broker_positions: List[BrokerPosition],
) -> ReconciliationReport:
    """Compare local portfolio.json positions against live broker positions."""
    broker_map = {p.symbol: int(p.quantity) for p in broker_positions if int(p.quantity) != 0}
    local_map = {s: int(p.get("quantity", 0)) for s, p in local_positions.items() if int(p.get("quantity", 0)) != 0}

    matched: List[str] = []
    missing: List[str] = []
    untracked: List[str] = []
    mismatches: Dict[str, Dict[str, int]] = {}

    for sym, lqty in sorted(local_map.items()):
        if sym not in broker_map:
            missing.append(sym)
        elif broker_map[sym] != lqty:
            mismatches[sym] = {"local_qty": lqty, "broker_qty": broker_map[sym]}
        else:
            matched.append(sym)

    for sym in sorted(broker_map.keys()):
        if sym not in local_map:
            untracked.append(sym)

    in_sync = not missing and not untracked and not mismatches
    return ReconciliationReport(
        in_sync=in_sync,
        matched_symbols=matched,
        missing_at_broker=missing,
        untracked_at_broker=untracked,
        quantity_mismatches=mismatches,
    )


class BrokerAdapter(ABC):
    """Unified execution contract shared by PaperBroker and live Indian broker adapters."""

    @abstractmethod
    def get_funds(self) -> BrokerFunds:
        raise NotImplementedError

    @abstractmethod
    def get_positions(self) -> List[BrokerPosition]:
        raise NotImplementedError

    @abstractmethod
    def get_open_orders(self) -> List[BrokerOrder]:
        raise NotImplementedError

    @abstractmethod
    def get_filled_orders(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def place_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: int,
        price: float,
        client_order_id: str,
        product_type: str = "CNC",
    ) -> BrokerOrder:
        raise NotImplementedError

    @abstractmethod
    def place_gtt_stop_loss(
        self,
        symbol: str,
        quantity: int,
        trigger_price: float,
        limit_price: float,
        client_order_id: str,
    ) -> BrokerOrder:
        raise NotImplementedError

    @abstractmethod
    def modify_gtt_stop_loss(
        self,
        gtt_id: str,
        symbol: str,
        quantity: int,
        trigger_price: float,
        limit_price: float,
    ) -> BrokerOrder:
        raise NotImplementedError

    @abstractmethod
    def delete_gtt(self, gtt_id: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        raise NotImplementedError


class ZerodhaKiteAdapter(BrokerAdapter):
    """Dual-key-gated Zerodha Kite Connect adapter (supports DRY_RUN without SDK or real credentials)."""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.live_cfg = cfg.get("live", {})
        self.dry_run = bool(self.live_cfg.get("dry_run", True))
        self.api_key_env = str(self.live_cfg.get("api_key_env", "KITE_API_KEY"))
        self.access_token_env = str(self.live_cfg.get("access_token_env", "KITE_ACCESS_TOKEN"))
        self._kite = None
        self._dry_run_orders: List[BrokerOrder] = []

    def _connect_if_needed(self) -> Any:
        if self._kite is not None:
            return self._kite
        api_key = os.environ.get(self.api_key_env, "").strip()
        access_token = os.environ.get(self.access_token_env, "").strip() or load_cached_kite_token() or ""
        if not api_key or not access_token:
            raise LiveExecutionLockedError(
                f"Missing broker credentials in environment: {self.api_key_env} and {self.access_token_env}."
            )
        try:
            from kiteconnect import KiteConnect  # type: ignore
        except ImportError as exc:
            raise LiveExecutionLockedError(
                "kiteconnect SDK is not installed. Run `pip install kiteconnect` before live trading."
            ) from exc
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        self._kite = kite
        return kite

    @staticmethod
    def _to_kite_symbol(symbol: str) -> str:
        return symbol.replace(".NS", "").replace(".BO", "")

    @staticmethod
    def _from_kite_symbol(tradingsymbol: str) -> str:
        return tradingsymbol if "." in tradingsymbol else f"{tradingsymbol}.NS"

    def get_funds(self) -> BrokerFunds:
        if self.dry_run:
            return BrokerFunds(available_cash_inr=0.0, used_margin_inr=0.0, mode="LIVE_DRY_RUN")
        kite = self._connect_if_needed()
        eq = kite.margins(segment="equity")
        return BrokerFunds(
            available_cash_inr=float(eq.get("available", {}).get("cash", 0.0)),
            used_margin_inr=float(eq.get("utilised", {}).get("debits", 0.0)),
            mode="LIVE",
        )

    def get_positions(self) -> List[BrokerPosition]:
        if self.dry_run:
            return []
        kite = self._connect_if_needed()
        holdings = kite.holdings() or []
        out: List[BrokerPosition] = []
        for h in holdings:
            qty = int(h.get("quantity", 0)) + int(h.get("t1_quantity", 0))
            if qty > 0:
                out.append(
                    BrokerPosition(
                        symbol=self._from_kite_symbol(str(h["tradingsymbol"])),
                        quantity=qty,
                        average_price=float(h.get("average_price", 0.0)),
                        last_price=float(h.get("last_price", 0.0)),
                    )
                )
        return out

    def get_open_orders(self) -> List[BrokerOrder]:
        if self.dry_run:
            return list(self._dry_run_orders)
        kite = self._connect_if_needed()
        raw = kite.orders() or []
        out: List[BrokerOrder] = []
        for o in raw:
            status = str(o.get("status", "")).upper()
            if status in ("OPEN", "TRIGGER PENDING", "AMO REQ RECEIVED"):
                out.append(
                    BrokerOrder(
                        order_id=str(o["order_id"]),
                        client_order_id=str(o.get("tag") or ""),
                        symbol=self._from_kite_symbol(str(o["tradingsymbol"])),
                        side=str(o["transaction_type"]),
                        order_type=str(o["order_type"]),
                        quantity=int(o["quantity"]),
                        price=float(o.get("price") or 0.0),
                        status=status,
                        timestamp=str(o.get("order_timestamp") or ""),
                    )
                )
        return out

    def get_filled_orders(self) -> List[Dict[str, Any]]:
        """Return today's full or partial filled orders with exact filled_quantity and average_price."""
        if self.dry_run:
            return []
        kite = self._connect_if_needed()
        out: List[Dict[str, Any]] = []
        for o in kite.orders() or []:
            filled_qty = int(o.get("filled_quantity") or 0)
            if filled_qty > 0:
                out.append(
                    {
                        "order_id": str(o["order_id"]),
                        "client_order_id": str(o.get("tag") or ""),
                        "symbol": self._from_kite_symbol(str(o["tradingsymbol"])),
                        "side": str(o.get("transaction_type", "")).upper(),
                        "filled_quantity": filled_qty,
                        "pending_quantity": int(o.get("pending_quantity") or 0),
                        "average_price": float(o.get("average_price") or 0.0),
                        "status": str(o.get("status", "")).upper(),
                    }
                )
        return out

    def place_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: int,
        price: float,
        client_order_id: str,
        product_type: str = "CNC",
    ) -> BrokerOrder:
        if quantity <= 0 or price <= 0:
            raise ValueError("quantity and price must be positive.")
        now_ts = datetime.now(IST).isoformat(timespec="seconds")
        tick_px = round_nse_tick(price)
        order_val = float(quantity) * tick_px

        if self.dry_run:
            order = BrokerOrder(
                order_id=f"DRY-{client_order_id}",
                client_order_id=client_order_id,
                symbol=symbol,
                side=side.upper(),
                order_type="LIMIT",
                quantity=quantity,
                price=tick_px,
                status="DRY_RUN",
                timestamp=now_ts,
                note="Simulated dry-run LIMIT order; zero real capital risked.",
            )
            self._dry_run_orders.append(order)
            return order

        assert_live_armed(self.cfg, order_value_inr=order_val)
        kite = self._connect_if_needed()
        for existing in kite.orders() or []:
            if str(existing.get("tag") or "") == client_order_id:
                return BrokerOrder(
                    order_id=str(existing["order_id"]),
                    client_order_id=client_order_id,
                    symbol=symbol,
                    side=side.upper(),
                    order_type="LIMIT",
                    quantity=quantity,
                    price=tick_px,
                    status=str(existing.get("status", "OPEN")),
                    timestamp=now_ts,
                    note="Idempotent hit: order tag already present at broker.",
                )

        order_id = kite.place_order(
            variety=kite.VARIETY_REGULAR,
            exchange=kite.EXCHANGE_NSE,
            tradingsymbol=self._to_kite_symbol(symbol),
            transaction_type=kite.TRANSACTION_TYPE_BUY if side.upper() == "BUY" else kite.TRANSACTION_TYPE_SELL,
            quantity=int(quantity),
            product=kite.PRODUCT_CNC if product_type.upper() == "CNC" else kite.PRODUCT_MIS,
            order_type=kite.ORDER_TYPE_LIMIT,
            price=tick_px,
            tag=client_order_id[:20],
        )
        return BrokerOrder(
            order_id=str(order_id),
            client_order_id=client_order_id,
            symbol=symbol,
            side=side.upper(),
            order_type="LIMIT",
            quantity=quantity,
            price=tick_px,
            status="OPEN",
            timestamp=now_ts,
        )

    def place_gtt_stop_loss(
        self,
        symbol: str,
        quantity: int,
        trigger_price: float,
        limit_price: float,
        client_order_id: str,
    ) -> BrokerOrder:
        now_ts = datetime.now(IST).isoformat(timespec="seconds")
        trig_px = round_nse_tick(trigger_price)
        lim_px = round_nse_tick(limit_price)
        order_val = float(quantity) * lim_px
        if self.dry_run:
            order = BrokerOrder(
                order_id=f"DRY-GTT-{client_order_id}",
                client_order_id=client_order_id,
                symbol=symbol,
                side="SELL",
                order_type="GTT_SL_LIMIT",
                quantity=quantity,
                price=lim_px,
                status="DRY_RUN",
                timestamp=now_ts,
                note=f"Simulated GTT SL trigger ₹{trig_px:.2f} -> LIMIT ₹{lim_px:.2f}",
            )
            self._dry_run_orders.append(order)
            return order

        assert_live_armed(self.cfg, order_value_inr=order_val)
        kite = self._connect_if_needed()
        tsym = self._to_kite_symbol(symbol)
        gtt_res = kite.place_gtt(
            trigger_type=kite.GTT_TYPE_SINGLE,
            tradingsymbol=tsym,
            exchange=kite.EXCHANGE_NSE,
            trigger_values=[trig_px],
            last_price=round_nse_tick(trig_px * 1.02),
            orders=[
                {
                    "transaction_type": kite.TRANSACTION_TYPE_SELL,
                    "quantity": int(quantity),
                    "order_type": kite.ORDER_TYPE_LIMIT,
                    "product": kite.PRODUCT_CNC,
                    "price": lim_px,
                }
            ],
        )
        return BrokerOrder(
            order_id=str(gtt_res.get("trigger_id", "")),
            client_order_id=client_order_id,
            symbol=symbol,
            side="SELL",
            order_type="GTT_SL_LIMIT",
            quantity=quantity,
            price=lim_px,
            status="OPEN",
            timestamp=now_ts,
        )

    def modify_gtt_stop_loss(
        self,
        gtt_id: str,
        symbol: str,
        quantity: int,
        trigger_price: float,
        limit_price: float,
    ) -> BrokerOrder:
        now_ts = datetime.now(IST).isoformat(timespec="seconds")
        trig_px = round_nse_tick(trigger_price)
        lim_px = round_nse_tick(limit_price)
        order_val = float(quantity) * lim_px
        if self.dry_run:
            return BrokerOrder(
                order_id=str(gtt_id),
                client_order_id=str(gtt_id),
                symbol=symbol,
                side="SELL",
                order_type="GTT_SL_LIMIT",
                quantity=quantity,
                price=lim_px,
                status="DRY_RUN",
                timestamp=now_ts,
                note=f"Simulated GTT modify trigger ₹{trig_px:.2f} -> LIMIT ₹{lim_px:.2f}",
            )

        assert_live_armed(self.cfg, order_value_inr=order_val)
        kite = self._connect_if_needed()
        tsym = self._to_kite_symbol(symbol)
        kite.modify_gtt(
            trigger_id=int(gtt_id),
            trigger_type=kite.GTT_TYPE_SINGLE,
            tradingsymbol=tsym,
            exchange=kite.EXCHANGE_NSE,
            trigger_values=[trig_px],
            last_price=round_nse_tick(trig_px * 1.02),
            orders=[
                {
                    "transaction_type": kite.TRANSACTION_TYPE_SELL,
                    "quantity": int(quantity),
                    "order_type": kite.ORDER_TYPE_LIMIT,
                    "product": kite.PRODUCT_CNC,
                    "price": lim_px,
                }
            ],
        )
        return BrokerOrder(
            order_id=str(gtt_id),
            client_order_id=str(gtt_id),
            symbol=symbol,
            side="SELL",
            order_type="GTT_SL_LIMIT",
            quantity=quantity,
            price=lim_px,
            status="OPEN",
            timestamp=now_ts,
        )

    def delete_gtt(self, gtt_id: str) -> bool:
        if self.dry_run:
            self._dry_run_orders = [o for o in self._dry_run_orders if o.order_id != str(gtt_id)]
            return True
        assert_live_armed(self.cfg, order_value_inr=0.0)
        kite = self._connect_if_needed()
        kite.delete_gtt(int(gtt_id))
        return True

    def cancel_order(self, order_id: str) -> bool:
        if self.dry_run:
            self._dry_run_orders = [o for o in self._dry_run_orders if o.order_id != order_id]
            return True
        assert_live_armed(self.cfg, order_value_inr=0.0)
        kite = self._connect_if_needed()
        kite.cancel_order(variety=kite.VARIETY_REGULAR, order_id=order_id)
        return True


def create_broker_adapter(cfg: Dict[str, Any], base_dir: Path) -> Any:
    """Factory returning PaperBroker for PAPER/PAPER_ONLY or configured live adapter for LIVE."""
    mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
    if mode in ("PAPER_ONLY", "PAPER"):
        from src.paper_broker import PaperBroker

        return PaperBroker(cfg, base_dir)
    if mode == "LIVE":
        broker_name = str(cfg.get("live", {}).get("broker", "kite")).lower()
        if broker_name in ("kite", "zerodha"):
            return ZerodhaKiteAdapter(cfg)
        raise ValueError(f"Unsupported live broker adapter: '{broker_name}' (supported: kite).")
    raise ValueError(f"Unsupported mode: '{mode}' (use PAPER_ONLY, PAPER, or LIVE).")
