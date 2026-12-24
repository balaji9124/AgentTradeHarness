"""Portfolio X-Ray (sector concentration, correlation clusters, -10% Nifty stress test, STCG->LTCG tax optimizer) & Custom Watchdogs."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.market_mechanics import TickerMechanics
from src.session_clock import IST
from src.ticker_research import normalize_nse_symbol


def compute_portfolio_xray(
    positions: Dict[str, Dict[str, Any]],
    market_data: Dict[str, pd.DataFrame],
    sector_map: Dict[str, str],
    cash_inr: float,
    core_symbol: str = "NIFTYBEES.NS",
    now_ist: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Audit open positions for sector concentration, correlation clusters, Nifty -10% stress, and LTCG proximity."""
    dt = now_ist or datetime.now(IST)
    today_date = dt.date()
    holdings_detail: List[Dict[str, Any]] = []
    sector_values: Dict[str, float] = {}
    invested_total = 0.0
    weighted_beta_num = 0.0

    core_ret = None
    if core_symbol in market_data and len(market_data[core_symbol]) >= 30:
        core_ret = market_data[core_symbol]["Close"].pct_change().dropna().tail(126)

    for sym, pos in positions.items():
        qty = int(pos.get("quantity", 0))
        entry_px = float(pos.get("entry_price", 0.0))
        sl_px = float(pos.get("stop_loss", 0.0))
        df = market_data.get(sym)
        ltp = float(df["Close"].iloc[-1]) if (df is not None and not df.empty) else entry_px
        val = qty * ltp
        invested_total += val
        unrealized = (ltp - entry_px) * qty
        unrealized_pct = ((ltp - entry_px) / entry_px * 100.0) if entry_px > 0 else 0.0

        # Holding period & STCG (20%) vs LTCG (12.5%) check
        entry_str = str(pos.get("entry_time") or pos.get("entry_date") or pos.get("entry_timestamp") or "")[:10]
        days_held = 0
        try:
            days_held = max(0, (today_date - datetime.strptime(entry_str, "%Y-%m-%d").date()).days)
        except Exception:
            days_held = 0
        days_to_ltcg = max(0, 365 - days_held)
        tax_status = "LTCG_ELIGIBLE (12.5%)" if days_held >= 365 else (
            f"NEAR_LTCG ({days_to_ltcg}d left)" if days_to_ltcg <= 45 else f"STCG ({days_held}d held)"
        )
        tax_saving_if_wait = round(max(0.0, unrealized) * 0.075, 2) if (0 < days_to_ltcg <= 60) else 0.0

        # Empirical beta vs NIFTYBEES
        beta = 1.0
        if core_ret is not None and df is not None and len(df) >= 30:
            s_ret = df["Close"].pct_change().dropna().tail(126)
            aligned = pd.concat([s_ret, core_ret], axis=1).dropna()
            if len(aligned) >= 20:
                var_m = float(np.var(aligned.iloc[:, 1], ddof=1))
                if var_m > 1e-10:
                    cov = float(np.cov(aligned.iloc[:, 0], aligned.iloc[:, 1], ddof=1)[0, 1])
                    beta = round(max(0.2, min(2.5, cov / var_m)), 2)

        weighted_beta_num += val * beta
        sec = sector_map.get(sym, "Other")
        sector_values[sec] = sector_values.get(sec, 0.0) + val

        holdings_detail.append({
            "symbol": sym,
            "sector": sec,
            "qty": qty,
            "entry_price": round(entry_px, 2),
            "ltp": round(ltp, 2),
            "value_inr": round(val, 2),
            "unrealized_pnl_inr": round(unrealized, 2),
            "unrealized_pnl_pct": round(unrealized_pct, 2),
            "stop_loss": round(sl_px, 2),
            "beta": beta,
            "days_held": days_held,
            "days_to_ltcg": days_to_ltcg,
            "tax_status": tax_status,
            "ltcg_tax_saving_inr": tax_saving_if_wait,
        })

    total_eq = invested_total + float(cash_inr)
    portfolio_beta = round(weighted_beta_num / total_eq, 2) if total_eq > 0 else 0.0
    nifty_10_drop_est_inr = round(-(invested_total * (weighted_beta_num / invested_total if invested_total > 0 else 0.0) * 0.10), 2)
    sector_exposure = {
        sec: {"value_inr": round(v, 2), "pct_of_equity": round((v / total_eq) * 100.0, 1) if total_eq > 0 else 0.0}
        for sec, v in sorted(sector_values.items(), key=lambda kv: kv[1], reverse=True)
    }

    # High-correlation pairs (>= 0.70 over 63 trading bars)
    corr_clusters: List[Dict[str, Any]] = []
    held_syms = sorted(positions.keys())
    for i in range(len(held_syms)):
        for j in range(i + 1, len(held_syms)):
            s1, s2 = held_syms[i], held_syms[j]
            if s1 in market_data and s2 in market_data:
                r1 = market_data[s1]["Close"].pct_change().dropna().tail(63)
                r2 = market_data[s2]["Close"].pct_change().dropna().tail(63)
                al = pd.concat([r1, r2], axis=1).dropna()
                if len(al) >= 15:
                    c = float(al.iloc[:, 0].corr(al.iloc[:, 1]))
                    if pd.notna(c) and c >= 0.70:
                        corr_clusters.append({"pair": [s1, s2], "corr_63d": round(c, 2)})

    warnings: List[str] = []
    for sec, info in sector_exposure.items():
        if info["pct_of_equity"] >= 35.0:
            warnings.append(f"High {sec} concentration ({info['pct_of_equity']:.1f}% of equity).")
    if corr_clusters:
        warnings.append(f"{len(corr_clusters)} high-correlation pair(s) >= 0.70 detected.")
    tax_harvest_candidates = [h["symbol"] for h in holdings_detail if h["unrealized_pnl_inr"] <= -2500.0 and h["days_held"] < 365]
    near_ltcg_winners = [h["symbol"] for h in holdings_detail if 0 < h["days_to_ltcg"] <= 45 and h["unrealized_pnl_inr"] > 0]

    unrealized_total = round(sum(h["unrealized_pnl_inr"] for h in holdings_detail), 2)
    ltcg_count = sum(1 for h in holdings_detail if h["days_held"] >= 365)
    stcg_count = len(holdings_detail) - ltcg_count
    xray_out = {
        "total_equity_inr": round(total_eq, 2),
        "invested_inr": round(invested_total, 2),
        "cash_inr": round(float(cash_inr), 2),
        "cash_pct": round((float(cash_inr) / total_eq) * 100.0, 1) if total_eq > 0 else 100.0,
        "unrealized_pnl_inr": unrealized_total,
        "stcg_count": stcg_count,
        "ltcg_count": ltcg_count,
        "portfolio_beta": portfolio_beta,
        "nifty_minus_10pct_stress_inr": nifty_10_drop_est_inr,
        "sector_exposure": sector_exposure,
        "high_corr_pairs": corr_clusters,
        "near_ltcg_winners": near_ltcg_winners,
        "tax_loss_harvest_candidates": tax_harvest_candidates,
        "warnings": warnings,
        "holdings": holdings_detail,
    }
    from src.institutional_research import compute_auto_portfolio_intelligence

    xray_out["institutional_risk"] = compute_auto_portfolio_intelligence(xray_out, positions, sector_map)
    return xray_out


class WatchdogStore:
    """Persistent custom price/RSI watchdog rules stored in state/watchdogs.json."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def save(self, items: List[Dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def add_rule(self, raw_symbol: str, metric: str, operator: str, threshold: float, note: str = "") -> Dict[str, Any]:
        sym = normalize_nse_symbol(raw_symbol)
        metric_l = metric.strip().lower()
        op_l = operator.strip()
        if metric_l not in ("price", "rsi"):
            raise ValueError("metric must be 'price' or 'rsi'")
        if op_l not in ("<=", ">=", "<", ">"):
            raise ValueError("operator must be one of <=, >=, <, >")
        items = self.load()
        rule = {
            "id": uuid.uuid4().hex[:8],
            "symbol": sym,
            "metric": metric_l,
            "operator": op_l,
            "threshold": round(float(threshold), 2),
            "note": note.strip(),
            "triggered": False,
            "created_at": datetime.now(IST).isoformat(timespec="seconds"),
        }
        items.append(rule)
        self.save(items)
        return rule

    def remove_rule(self, rule_id: str) -> bool:
        items = self.load()
        kept = [r for r in items if r.get("id") != rule_id]
        if len(kept) == len(items):
            return False
        self.save(kept)
        return True

    def evaluate(self, mechanics_map: Dict[str, TickerMechanics]) -> List[Dict[str, Any]]:
        """Evaluate active watchdog rules against live mechanics, marking triggered rules once."""
        items = self.load()
        fired: List[Dict[str, Any]] = []
        changed = False
        for r in items:
            if r.get("triggered"):
                continue
            m = mechanics_map.get(r["symbol"])
            if m is None:
                continue
            val = m.ltp if r["metric"] == "price" else m.rsi14
            thr = float(r["threshold"])
            op = r["operator"]
            hit = (val <= thr) if op == "<=" else ((val >= thr) if op == ">=" else ((val < thr) if op == "<" else (val > thr)))
            if hit:
                r["triggered"] = True
                r["triggered_at"] = datetime.now(IST).isoformat(timespec="seconds")
                r["triggered_value"] = val
                changed = True
                fired.append({
                    "rule": r,
                    "message": (
                        f"🔔 <b>WATCHDOG TRIGGERED: {r['symbol']}</b>\n"
                        f"{r['metric'].upper()} is <b>{val}</b> ({op} {thr})"
                        + (f"\nNote: {r['note']}" if r.get("note") else "")
                    ),
                })
        if changed:
            self.save(items)
        return fired
