"""Hard-coded risk, heat, correlation, sector, rate-limit, and SEBI-compliance gate (non-bypassable by prompts)."""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, Iterable, Optional

from src.strategies import TradeSignal


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    quantity: int
    reason: str
    estimated_risk_inr: float = 0.0
    position_value_inr: float = 0.0


class RiskManager:
    """Validates every TradeSignal before virtual execution."""

    def __init__(self, risk_cfg: Dict[str, Any], sector_map: Dict[str, str] | None = None):
        self.max_risk_per_trade_pct = float(risk_cfg.get("max_risk_per_trade_pct", 1.0))
        self.max_portfolio_heat_pct = float(risk_cfg.get("max_portfolio_heat_pct", 4.0))
        self.max_correlation = float(risk_cfg.get("max_correlation", 0.75))
        self.max_position_pct = float(risk_cfg.get("max_position_pct", 15.0))
        self.max_open_positions = int(risk_cfg.get("max_open_positions", 5))
        self.max_positions_per_sector = int(risk_cfg.get("max_positions_per_sector", 2))
        self.daily_max_loss_pct = float(risk_cfg.get("daily_max_loss_pct", 2.5))
        self.max_portfolio_drawdown_pct = float(risk_cfg.get("max_portfolio_drawdown_pct", 10.0))
        self.max_orders_per_second = int(risk_cfg.get("max_orders_per_second", 5))
        self.allow_market_orders = bool(risk_cfg.get("allow_market_orders", False))
        self.min_rr_ratio = float(risk_cfg.get("min_rr_ratio", 1.5))
        # Institutional Liquidity (Amihud 2002 + ADV) & Governance hard gates
        self.min_adv_inr = float(risk_cfg.get("min_adv_inr", 50_000_000.0))  # ₹5 Cr default ADV floor
        self.max_amihud_illiq = float(risk_cfg.get("max_amihud_illiq", 2.0))  # Amihud ILLIQ * 1e8 ceiling
        self.max_pct_of_adv = float(risk_cfg.get("max_pct_of_adv", 1.0))  # Max single-order share of ADV (%)
        self.max_promoter_pledge_pct = float(risk_cfg.get("max_promoter_pledge_pct", 25.0))
        self.sector_map = sector_map or {}
        self._order_timestamps: Deque[float] = deque()

    def check_rate_limit(self, now_monotonic: float | None = None) -> bool:
        """Sliding 1-second window enforcing SEBI <10 OPS retail threshold."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        while self._order_timestamps and now - self._order_timestamps[0] >= 1.0:
            self._order_timestamps.popleft()
        if len(self._order_timestamps) >= self.max_orders_per_second:
            return False
        self._order_timestamps.append(now)
        return True

    def evaluate(
        self,
        signal: TradeSignal,
        equity_inr: float,
        peak_equity_inr: float,
        available_cash_inr: float,
        open_symbols: Iterable[str],
        daily_realized_pnl_inr: float,
        enforce_rate_limit: bool = True,
        now_monotonic: float | None = None,
        open_heat_pct: float = 0.0,
        risk_multiplier: float = 1.0,
        max_corr_with_open: Optional[float] = None,
        target_weight_pct: Optional[float] = None,
        adv_inr: Optional[float] = None,
        amihud_illiq: Optional[float] = None,
        governance_veto_reason: Optional[str] = None,
        promoter_pledge_pct: Optional[float] = None,
        vol_scale_factor: Optional[float] = None,
    ) -> RiskDecision:
        open_set = set(open_symbols)

        # Asymmetric safety clamp: external VIX / macro / LLM / vol-target multipliers can ONLY reduce or halt risk, never amplify it.
        vol_mult = max(0.0, min(1.0, float(vol_scale_factor))) if vol_scale_factor is not None else 1.0
        clamped_mult = max(0.0, min(1.0, float(risk_multiplier) * vol_mult))
        if clamped_mult <= 0.0:
            return RiskDecision(
                False, 0, "REJECTED: Effective risk multiplier is 0.0 (VIX/macro/LLM halt)."
            )

        # 1. SEBI / NSE circular NSE/MSD/67753: LIMIT orders only
        if not self.allow_market_orders and signal.order_type.upper() != "LIMIT":
            return RiskDecision(False, 0, "REJECTED: Only LIMIT orders are allowed (NSE/MSD/67753).")

        # 1b. Institutional Governance & Liquidity Hard Gates (Amihud 2002 + ADV + Pledge/Surveillance)
        if governance_veto_reason:
            return RiskDecision(False, 0, f"REJECTED: Governance gate — {governance_veto_reason}")
        if promoter_pledge_pct is not None and float(promoter_pledge_pct) >= self.max_promoter_pledge_pct:
            return RiskDecision(
                False,
                0,
                f"REJECTED: Promoter pledge {float(promoter_pledge_pct):.1f}% >= {self.max_promoter_pledge_pct:.0f}% cap.",
            )
        if adv_inr is not None and float(adv_inr) < self.min_adv_inr:
            return RiskDecision(
                False,
                0,
                f"REJECTED: Illiquid — 20D ADV ₹{float(adv_inr) / 1e7:.2f} Cr < floor ₹{self.min_adv_inr / 1e7:.1f} Cr.",
            )
        if amihud_illiq is not None and float(amihud_illiq) > self.max_amihud_illiq:
            return RiskDecision(
                False,
                0,
                f"REJECTED: Amihud (2002) illiquidity {float(amihud_illiq):.3f} > cap {self.max_amihud_illiq:.2f}.",
            )

        # 2. Portfolio max-drawdown circuit breaker
        if peak_equity_inr > 0:
            dd_pct = ((peak_equity_inr - equity_inr) / peak_equity_inr) * 100.0
            if dd_pct >= self.max_portfolio_drawdown_pct:
                return RiskDecision(
                    False,
                    0,
                    f"CIRCUIT_BREAKER: Portfolio drawdown {dd_pct:.2f}% >= {self.max_portfolio_drawdown_pct:.1f}%.",
                )

        # 3. Hard daily drawdown kill-switch
        max_daily_loss = equity_inr * (self.daily_max_loss_pct / 100.0)
        if daily_realized_pnl_inr <= -max_daily_loss:
            return RiskDecision(
                False,
                0,
                f"KILL_SWITCH: Daily loss ₹{abs(daily_realized_pnl_inr):,.2f} reached limit ₹{max_daily_loss:,.2f}.",
            )

        # 4. Duplicate position, max positions, sector concentration, and cross-stock correlation
        if signal.symbol in open_set:
            return RiskDecision(False, 0, f"REJECTED: Position already open in {signal.symbol}.")
        effective_max_pos = max(self.max_open_positions, 10) if target_weight_pct is not None else self.max_open_positions
        if len(open_set) >= effective_max_pos:
            return RiskDecision(
                False, 0, f"REJECTED: Max open positions ({effective_max_pos}) reached."
            )
        sig_sector = self.sector_map.get(signal.symbol)
        if sig_sector:
            sector_count = sum(1 for s in open_set if self.sector_map.get(s) == sig_sector)
            if sector_count >= self.max_positions_per_sector:
                return RiskDecision(
                    False,
                    0,
                    f"REJECTED: Sector cap ({self.max_positions_per_sector}) reached for {sig_sector}.",
                )
        if max_corr_with_open is not None and max_corr_with_open >= self.max_correlation:
            return RiskDecision(
                False,
                0,
                f"REJECTED: Correlation {max_corr_with_open:.2f} >= {self.max_correlation:.2f} with open book.",
            )

        # 5. Portfolio Heat cap (total open risk-to-stop % of equity; bypassed for wide-stop allocation rotation)
        current_heat = max(0.0, float(open_heat_pct))
        remaining_heat_pct = self.max_portfolio_heat_pct - current_heat
        if target_weight_pct is None and remaining_heat_pct <= 0.0:
            return RiskDecision(
                False,
                0,
                f"REJECTED: Portfolio heat cap ({current_heat:.2f}% >= {self.max_portfolio_heat_pct:.1f}%) reached.",
            )

        # 6. Geometry & reward-to-risk check
        if signal.stop_loss >= signal.limit_price or signal.target_price <= signal.limit_price:
            return RiskDecision(False, 0, "REJECTED: Invalid stop/target geometry for LONG entry.")
        if signal.reward_to_risk < self.min_rr_ratio:
            return RiskDecision(
                False,
                0,
                f"REJECTED: Reward/Risk {signal.reward_to_risk:.2f} below minimum {self.min_rr_ratio:.2f}.",
            )

        # 7. Rate limiter (SEBI <10 OPS compliance)
        if enforce_rate_limit and not self.check_rate_limit(now_monotonic):
            return RiskDecision(
                False,
                0,
                f"REJECTED: Rate limit ({self.max_orders_per_second} orders/sec) exceeded.",
            )

        # 8. Position sizing: allocation-weighted for factor rotation, risk-budgeted for swing trades
        risk_per_share = signal.limit_price - signal.stop_loss
        if target_weight_pct is not None:
            alloc_pct = min(float(target_weight_pct), self.max_position_pct)
            max_pos_inr = min(
                equity_inr * (alloc_pct / 100.0) * clamped_mult,
                available_cash_inr * 0.99,
            )
            qty = math.floor(max_pos_inr / signal.limit_price)
        else:
            effective_risk_pct = min(self.max_risk_per_trade_pct * clamped_mult, remaining_heat_pct)
            max_risk_inr = equity_inr * (effective_risk_pct / 100.0)
            max_pos_inr = min(
                equity_inr * (self.max_position_pct / 100.0) * clamped_mult,
                available_cash_inr * 0.99,
            )
            qty_by_risk = math.floor(max_risk_inr / risk_per_share)
            qty_by_alloc = math.floor(max_pos_inr / signal.limit_price)
            qty = min(qty_by_risk, qty_by_alloc)

        # Cap order size to max_pct_of_adv (market-impact guard)
        if adv_inr is not None and adv_inr > 0 and qty > 0:
            max_adv_order_inr = float(adv_inr) * (self.max_pct_of_adv / 100.0)
            qty_by_adv = math.floor(max_adv_order_inr / signal.limit_price)
            qty = min(qty, qty_by_adv)

        if qty <= 0:
            return RiskDecision(
                False,
                0,
                "REJECTED: Position size rounds to 0 shares under risk/heat/cash/ADV limits.",
            )

        return RiskDecision(
            approved=True,
            quantity=qty,
            reason="APPROVED",
            estimated_risk_inr=round(qty * risk_per_share, 2),
            position_value_inr=round(qty * signal.limit_price, 2),
        )
