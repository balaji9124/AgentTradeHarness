"""Indian equity capital-gains tax engine (FY Apr 1 - Mar 31: 20% STCG, 12.5% LTCG above ₹1.25L exemption)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable


@dataclass(frozen=True)
class TaxSummary:
    stcg_realized_inr: float
    ltcg_realized_inr: float
    stcg_tax_inr: float
    ltcg_tax_inr: float
    liquid_yield_tax_inr: float
    total_tax_inr: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _parse_date(val: Any) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    return datetime.fromisoformat(str(val)[:10]).date()


def indian_financial_year(d: date) -> str:
    """Return Indian Financial Year label (e.g., 'FY2025-26' for dates Apr 1, 2025 .. Mar 31, 2026)."""
    start_year = d.year if d.month >= 4 else d.year - 1
    return f"FY{start_year}-{str(start_year + 1)[-2:]}"


def calculate_indian_equity_taxes(
    closed_trades: Iterable[Dict[str, Any]],
    liquid_yield_inr: float = 0.0,
    tax_cfg: Dict[str, Any] | None = None,
) -> TaxSummary:
    """
    Compute Indian equity delivery STCG/LTCG taxes per financial year with loss offset & ₹1.25L LTCG exemption.
    Each trade dict should contain: entry_date, exit_date, net_pnl_inr.
    """
    cfg = tax_cfg or {}
    stcg_rate = float(cfg.get("stcg_rate_pct", 20.0)) / 100.0
    ltcg_rate = float(cfg.get("ltcg_rate_pct", 12.5)) / 100.0
    ltcg_exemption = float(cfg.get("ltcg_annual_exemption_inr", 125_000.0))
    liquid_rate = float(cfg.get("liquid_yield_tax_pct", 30.0)) / 100.0

    fy_stcg: Dict[str, float] = defaultdict(float)
    fy_ltcg: Dict[str, float] = defaultdict(float)

    for t in closed_trades:
        entry_d = _parse_date(t["entry_date"])
        exit_d = _parse_date(t["exit_date"])
        pnl = float(t["net_pnl_inr"])
        fy = indian_financial_year(exit_d)
        held_days = (exit_d - entry_d).days
        if held_days >= 365:
            fy_ltcg[fy] += pnl
        else:
            fy_stcg[fy] += pnl

    total_stcg_net = 0.0
    total_ltcg_net = 0.0
    stcg_tax = 0.0
    ltcg_tax = 0.0

    # Process FYs chronologically with loss carry-forward (STCL offsets STCG + LTCG; LTCL offsets LTCG)
    all_fys = sorted(set(fy_stcg.keys()) | set(fy_ltcg.keys()))
    st_loss_cf = 0.0
    lt_loss_cf = 0.0

    for fy in all_fys:
        st = fy_stcg[fy] - st_loss_cf
        lt = fy_ltcg[fy] - lt_loss_cf
        st_loss_cf = 0.0
        lt_loss_cf = 0.0

        # Short-term loss can offset long-term gain in the same FY
        if st < 0 and lt > 0:
            offset = min(-st, lt)
            st += offset
            lt -= offset

        if st < 0:
            st_loss_cf = -st
            st = 0.0
        if lt < 0:
            lt_loss_cf = -lt
            lt = 0.0

        total_stcg_net += st
        total_ltcg_net += lt
        stcg_tax += st * stcg_rate
        ltcg_tax += max(0.0, lt - ltcg_exemption) * ltcg_rate

    liquid_tax = max(0.0, float(liquid_yield_inr)) * liquid_rate
    total_tax = stcg_tax + ltcg_tax + liquid_tax

    return TaxSummary(
        stcg_realized_inr=round(total_stcg_net, 2),
        ltcg_realized_inr=round(total_ltcg_net, 2),
        stcg_tax_inr=round(stcg_tax, 2),
        ltcg_tax_inr=round(ltcg_tax, 2),
        liquid_yield_tax_inr=round(liquid_tax, 2),
        total_tax_inr=round(total_tax, 2),
    )
