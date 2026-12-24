"""Daily Complete-Portfolio Deep Analyzer & News-Driven Buy-More Advisory Engine."""

from __future__ import annotations

import html
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.institutional_research import (
    compute_auto_portfolio_intelligence,
    compute_auto_stock_intelligence,
)
from src.llm_brain import fetch_yahoo_news_headlines
from src.ticker_research import fetch_fundamentals

from src.secure_store import (
    DAILY_ADVISORY_NAME,
    atomic_write_json,
    resolve_secret_path,
    safe_read_json,
)

DEFAULT_DAILY_ADVISORY_FILE = "state/daily_portfolio_advisory.json"


def resolve_daily_advisory_path(base_dir: Optional[Path] = None) -> Path:
    return resolve_secret_path(DAILY_ADVISORY_NAME, base_dir=base_dir, legacy_rel=DEFAULT_DAILY_ADVISORY_FILE)

_POSITIVE_NEWS_KW = (
    "order win",
    "wins order",
    "bagged",
    "bags ",
    "contract",
    "deal",
    "buyback",
    "dividend",
    "bonus",
    "beat",
    "beats",
    "surge",
    "jumps",
    "rally",
    "upgrade",
    "outperform",
    "strong growth",
    "record",
    "profit jumps",
    "profit rises",
    "revenue rises",
    "expansion",
    "partnership",
    "approval",
    "usfda",
    "launch",
    "acquisition",
    "stake buy",
)
_NEGATIVE_NEWS_KW = (
    "downgrade",
    "underperform",
    "slump",
    "plunge",
    "crash",
    "falls",
    "drops",
    "miss",
    "misses",
    "loss",
    "fraud",
    "penalty",
    "fine",
    "sebi",
    "probe",
    "raid",
    "resigns",
    "exit",
    "recall",
    "warning",
    "weak guidance",
    "cuts guidance",
    "lawsuit",
    "default",
    "pledge",
)


def classify_headlines(headlines: List[str]) -> Dict[str, Any]:
    """Fast deterministic news catalyst & sentiment classifier for a holding's headlines."""
    if not headlines:
        return {
            "sentiment": "NONE",
            "has_catalyst": False,
            "pos_hits": 0,
            "neg_hits": 0,
            "top_headline": "",
            "headlines": [],
        }
    pos_hits = 0
    neg_hits = 0
    for h in headlines:
        hl = h.lower()
        if any(k in hl for k in _POSITIVE_NEWS_KW):
            pos_hits += 1
        if any(k in hl for k in _NEGATIVE_NEWS_KW):
            neg_hits += 1
    if pos_hits > neg_hits:
        sentiment = "POSITIVE"
    elif neg_hits > pos_hits:
        sentiment = "NEGATIVE"
    else:
        sentiment = "NEUTRAL"
    return {
        "sentiment": sentiment,
        "has_catalyst": (pos_hits + neg_hits) > 0,
        "pos_hits": pos_hits,
        "neg_hits": neg_hits,
        "top_headline": headlines[0],
        "headlines": headlines[:4],
    }


def _assign_daily_action(
    inst: Dict[str, Any],
    news: Dict[str, Any],
    pnl_pct: float,
    weight_pct: float,
) -> Tuple[str, str, str]:
    """Return (action_code, action_label, reason) for a single portfolio holding."""
    conv = float(inst.get("conviction_score", 5.0) or 5.0)
    dcf = inst.get("dcf") or {}
    cit = inst.get("citadel") or {}
    gs = inst.get("goldman") or {}
    jpm = inst.get("jpmorgan") or {}

    upside = dcf.get("upside_pct")
    verdict = str(dcf.get("verdict") or "N/A")
    cit_rating = str(cit.get("rating") or "HOLD").upper()
    risk = int(gs.get("risk_score", 5) or 5)
    moat = str(gs.get("moat") or "Moderate")
    blackout = bool(jpm.get("blackout", False))
    news_sent = str(news.get("sentiment", "NONE"))

    if blackout:
        return (
            "BLACKOUT",
            "📅 EARNINGS BLACKOUT",
            f"Reporting soon ({jpm.get('note', 'blackout window')}) — hold existing shares and wait for results before adding.",
        )

    is_value = (upside is not None and upside >= 10.0) or verdict == "UNDERVALUED"
    is_fair_or_better = (upside is None) or (upside >= -5.0)
    is_cit_buy = "BUY" in cit_rating
    is_cit_sell = "SELL" in cit_rating

    # Priority 1: Buy More (Value + News Catalyst)
    if (is_value or conv >= 7.0) and news_sent == "POSITIVE" and risk <= 6 and weight_pct < 20.0:
        up_txt = f"DCF {upside:+.1f}%" if upside is not None else f"Conviction {conv:.1f}/10"
        return (
            "BUY_MORE_NEWS",
            "🔥 BUY MORE (VALUE + NEWS)",
            f"Positive news catalyst + {up_txt}, {moat} moat, Systematic Quant {cit_rating}. High-value add zone.",
        )

    # Priority 2: Buy More (Value / High Conviction Dip)
    if (is_value and conv >= 6.0 and risk <= 6 and weight_pct < 20.0) or (
        conv >= 7.2 and is_fair_or_better and is_cit_buy and weight_pct < 18.0
    ):
        up_txt = f"DCF {upside:+.1f}% ({verdict})" if upside is not None else f"Conviction {conv:.1f}/10"
        return (
            "BUY_MORE_VALUE",
            "🟢 BUY MORE (HIGH VALUE)",
            f"{up_txt}, Systematic Quant {cit_rating} (R:R {cit.get('rr_ratio', '—')}x), {moat} moat, Risk {risk}/10.",
        )

    # Priority 3: Trim / Review Risk
    if (
        (upside is not None and upside <= -15.0 and is_cit_sell)
        or (news_sent == "NEGATIVE" and (is_cit_sell or risk >= 6))
        or (risk >= 8 and conv <= 4.5)
        or (weight_pct >= 25.0 and upside is not None and upside <= -10.0)
    ):
        parts = []
        if upside is not None and upside <= -10.0:
            parts.append(f"DCF {upside:+.1f}% (overvalued)")
        if is_cit_sell:
            parts.append(f"Systematic Quant {cit_rating}")
        if news_sent == "NEGATIVE":
            parts.append("negative news flow")
        if weight_pct >= 25.0:
            parts.append(f"oversized {weight_pct:.1f}% weight")
        if risk >= 7:
            parts.append(f"elevated Risk {risk}/10")
        return (
            "TRIM_RISK",
            "⚠️ TRIM / REVIEW RISK",
            "; ".join(parts).capitalize() + " — tighten GTT stop or trim partial profits.",
        )

    # Priority 4: Hold / Monitor
    up_txt = f"DCF {upside:+.1f}%" if upside is not None else "DCF N/A"
    news_note = f"; fresh {news_sent.lower()} news" if news.get("has_catalyst") else ""
    return (
        "HOLD",
        "🟡 HOLD / MONITOR",
        f"Conviction {conv:.1f}/10, {up_txt}, Systematic Quant {cit_rating}, Risk {risk}/10{news_note}.",
    )


def _deterministic_daily_brief(
    totals: Dict[str, Any],
    health_score: float,
    overall_status: str,
    buy_more: List[Dict[str, Any]],
    trim_risk: List[Dict[str, Any]],
    news_hits: List[Dict[str, Any]],
    inst_risk: Dict[str, Any],
) -> str:
    bw = inst_risk.get("bridgewater") or {}
    br = inst_risk.get("blackrock") or {}
    lines = [
        f"### Daily Portfolio Health: {overall_status} ({health_score:.1f}/10)",
        f"- **Complete Portfolio Value:** ₹{totals.get('total_current_inr', 0):,.0f} "
        f"(Invested ₹{totals.get('total_invested_inr', 0):,.0f} | P&L ₹{totals.get('total_pnl_inr', 0):+,.0f}, {totals.get('total_pnl_pct', 0):+.1f}%)",
        f"- **Macro Stress Test (-25% Nifty):** {bw.get('recession_stress_dd_pct', 0)}% "
        f"(₹{bw.get('recession_stress_dd_inr', 0):,.0f}) • USD/Export Hedge: {bw.get('export_usd_hedge_pct', 0)}% • Rate-Sensitive: {bw.get('rate_sensitive_pct', 0)}%",
        f"- **Strategic Allocation Rule:** {br.get('allocation_status', '—')} — {br.get('rebalance_rule', '—')}",
    ]
    if buy_more:
        lines.append("\n### 🔥 Stocks to Consider Buying More Today (Value & News)")
        for x in buy_more[:5]:
            lines.append(
                f"- **{x['symbol']}** ({x['action_label']}) — LTP ₹{x['ltp']:,.2f} | "
                f"Conviction {x['conviction_score']:.1f}/10 | DCF {x.get('dcf_upside_pct') or 0:+.1f}% | "
                f"Suggested Add Zone: {x['suggested_add_zone']} — {x['advisory_reason']}"
            )
    else:
        lines.append("\n### 🔥 Buy-More Opportunities")
        lines.append("- No holdings currently pass both the undervaluation and technical/news buy-more filters. Hold dry powder for staggered LIMIT dips.")

    if news_hits:
        lines.append("\n### 📰 Portfolio News Radar")
        for x in news_hits[:5]:
            lines.append(f"- **{x['symbol']}** ({x['news']['sentiment']}): {x['news']['top_headline']}")

    if trim_risk:
        lines.append("\n### ⚠️ Risk & Trim Watchlist")
        for x in trim_risk[:4]:
            lines.append(f"- **{x['symbol']}** ({x['action_label']}): {x['advisory_reason']}")

    return "\n".join(lines)


def analyze_complete_portfolio(
    snapshot: Dict[str, Any],
    cfg: Dict[str, Any],
    base_dir: Path,
    brain: Any = None,
    offline: bool = False,
) -> Dict[str, Any]:
    """Deep-analyze every holding in the synced Tickertape portfolio and generate daily advisory suggestions."""
    indian_eq = list(snapshot.get("indian_equities") or [])
    mutual_funds = list(snapshot.get("mutual_funds") or [])
    us_equities = list(snapshot.get("us_equities") or [])
    gold_other = list(snapshot.get("gold_other") or [])
    totals = dict(snapshot.get("totals") or {})

    symbols_ns = [x["nse_symbol"] for x in indian_eq if x.get("nse_symbol")]
    fetch_list = list(dict.fromkeys(symbols_ns + ["^NSEI"]))
    ohlcv_map: Dict[str, Any] = {}
    if fetch_list:
        try:
            cache_dir = Path(base_dir) / str(cfg.get("data", {}).get("cache_dir", "data/ohlcv"))
            provider = MarketDataProvider(cache_dir, offline_demo=offline, offline_regime="bull")
            ohlcv_map = provider.fetch_watchlist(fetch_list, lookback_days=260)
        except Exception:
            ohlcv_map = {}

    nifty_df = ohlcv_map.get("^NSEI")
    eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
    ecal = EarningsCalendar(
        cache_file=Path(base_dir) / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
        blackout_days=int(eb_cfg.get("days_before", 4)),
    )

    total_portfolio_val = max(float(totals.get("total_current_inr", 0.0) or 0.0), 1.0)

    def _analyze_one(holding: Dict[str, Any]) -> Dict[str, Any]:
        nse_sym = holding["nse_symbol"]
        df = ohlcv_map.get(nse_sym)
        fund = fetch_fundamentals(nse_sym, offline=offline)
        eb_blk, _eb_days, eb_note = ecal.check_blackout(nse_sym)
        inst = compute_auto_stock_intelligence(
            nse_sym,
            df,
            fund,
            nifty_df=nifty_df,
            earnings_info={"blackout": eb_blk, "note": eb_note},
            open_positions={},
        )
        headlines: List[str] = []
        if not offline:
            try:
                headlines = fetch_yahoo_news_headlines(nse_sym, max_items=4)
            except Exception:
                headlines = []
        news = classify_headlines(headlines)

        # Preserve authoritative broker/Tickertape LTP & current value whenever present;
        # only fall back to OHLCV Close if the synced holding has no LTP.
        broker_ltp = float(holding.get("ltp", 0.0) or 0.0)
        live_ltp = broker_ltp
        if live_ltp <= 0 and df is not None and not df.empty and "Close" in df.columns:
            try:
                live_ltp = round(float(df["Close"].iloc[-1]), 2)
            except Exception:
                pass
        qty = float(holding.get("qty", 0.0) or 0.0)
        avg_p = float(holding.get("avg_price", 0.0) or 0.0)
        invested = float(holding.get("invested_inr", 0.0) or 0.0) or round(qty * avg_p, 2)
        broker_cur = float(holding.get("current_value_inr", 0.0) or 0.0)
        cur_val = round(broker_cur, 2) if broker_cur > 0 else (round(qty * live_ltp, 2) if (qty > 0 and live_ltp > 0) else 0.0)
        pnl_inr = round(cur_val - invested, 2)
        pnl_pct = round((pnl_inr / invested * 100.0) if invested > 0 else float(holding.get("pnl_pct", 0.0) or 0.0), 2)
        weight_pct = round(cur_val / total_portfolio_val * 100.0, 2)

        action_code, action_label, reason = _assign_daily_action(inst, news, pnl_pct, weight_pct)
        cit = inst.get("citadel") or {}
        dcf = inst.get("dcf") or {}
        gs = inst.get("goldman") or {}
        entry_px = cit.get("entry") or live_ltp
        add_zone = (
            f"₹{entry_px:,.1f} (SL ₹{cit.get('stop_loss', 0):,.1f})"
            if cit.get("entry") and cit.get("stop_loss")
            else (f"₹{live_ltp:,.1f}" if live_ltp > 0 else "N/A")
        )
        sector = holding.get("sector")
        if not sector or sector == "Unknown":
            sector = fund.get("sector") or "Unknown"

        return {
            "symbol": holding["symbol"],
            "nse_symbol": nse_sym,
            "name": holding.get("name", holding["symbol"]),
            "sector": sector,
            "qty": qty,
            "avg_price": round(avg_p, 2),
            "ltp": live_ltp,
            "invested_inr": round(invested, 2),
            "current_value_inr": round(cur_val, 2),
            "pnl_inr": pnl_inr,
            "pnl_pct": pnl_pct,
            "weight_pct": weight_pct,
            "conviction_score": inst.get("conviction_score", 5.0),
            "conviction_label": inst.get("conviction_label", "Neutral"),
            "dcf_iv": dcf.get("intrinsic_value"),
            "dcf_upside_pct": dcf.get("upside_pct"),
            "dcf_verdict": dcf.get("verdict", "N/A"),
            "citadel_rating": cit.get("rating", "HOLD"),
            "rr_ratio": cit.get("rr_ratio"),
            "moat": gs.get("moat", "Moderate"),
            "risk_score": gs.get("risk_score", 5),
            "earnings_blackout": eb_blk,
            "earnings_note": eb_note,
            "news": news,
            "action_code": action_code,
            "action_label": action_label,
            "advisory_reason": reason,
            "suggested_add_zone": add_zone,
            "institutional": inst,
        }

    analyzed_eq: List[Dict[str, Any]] = []
    if indian_eq:
        with ThreadPoolExecutor(max_workers=4) as pool:
            analyzed_eq = list(pool.map(_analyze_one, indian_eq))

    # Build sector map and synthetic positions dict for Macro Stress / Strategic Allocation overlay
    sector_map = {x["nse_symbol"]: x["sector"] for x in analyzed_eq}
    synth_positions = {
        x["nse_symbol"]: {
            "qty": x["qty"],
            "avg_price": x["avg_price"],
            "last_price": x["ltp"],
            "market_value": x["current_value_inr"],
        }
        for x in analyzed_eq
    }
    eq_cur_total = sum(x["current_value_inr"] for x in analyzed_eq)
    other_cur_total = (
        sum(float(x.get("current_value_inr", 0.0) or 0.0) for x in mutual_funds)
        + sum(float(x.get("current_value_inr", 0.0) or 0.0) for x in us_equities)
        + sum(float(x.get("current_value_inr", 0.0) or 0.0) for x in gold_other)
    )
    updated_total_cur = round(eq_cur_total + other_cur_total, 2)
    updated_total_inv = round(
        sum(x["invested_inr"] for x in analyzed_eq)
        + sum(float(x.get("invested_inr", 0.0) or 0.0) for x in mutual_funds)
        + sum(float(x.get("invested_inr", 0.0) or 0.0) for x in us_equities)
        + sum(float(x.get("invested_inr", 0.0) or 0.0) for x in gold_other),
        2,
    )
    updated_pnl = round(updated_total_cur - updated_total_inv, 2)
    updated_pnl_pct = round((updated_pnl / updated_total_inv * 100.0) if updated_total_inv > 0 else 0.0, 2)
    totals.update(
        {
            "total_current_inr": updated_total_cur,
            "total_invested_inr": updated_total_inv,
            "total_pnl_inr": updated_pnl,
            "total_pnl_pct": updated_pnl_pct,
        }
    )

    sector_exposure: Dict[str, float] = {}
    for x in analyzed_eq:
        sec = x["sector"] or "Unknown"
        sector_exposure[sec] = round(sector_exposure.get(sec, 0.0) + x["weight_pct"], 1)

    xray_stub = {
        "total_equity_inr": updated_total_cur,
        "invested_inr": eq_cur_total,
        "cash_inr": other_cur_total,
        "sector_exposure_pct": sector_exposure,
    }
    inst_risk = compute_auto_portfolio_intelligence(xray_stub, synth_positions, sector_map)

    # Categorize daily suggestions
    buy_more = sorted(
        [x for x in analyzed_eq if x["action_code"] in ("BUY_MORE_NEWS", "BUY_MORE_VALUE")],
        key=lambda x: (1 if x["action_code"] == "BUY_MORE_NEWS" else 0, x["conviction_score"], x.get("dcf_upside_pct") or 0),
        reverse=True,
    )
    trim_risk = sorted(
        [x for x in analyzed_eq if x["action_code"] == "TRIM_RISK"],
        key=lambda x: (x["risk_score"], -(x.get("dcf_upside_pct") or 0)),
        reverse=True,
    )
    news_hits = [x for x in analyzed_eq if x["news"].get("headlines")]

    # Overall Portfolio Health Score (1-10)
    if analyzed_eq:
        avg_conv = sum(x["conviction_score"] for x in analyzed_eq) / len(analyzed_eq)
        avg_risk = sum(x["risk_score"] for x in analyzed_eq) / len(analyzed_eq)
        max_sec = max(sector_exposure.values()) if sector_exposure else 0.0
        health = avg_conv + (0.6 if avg_risk <= 4.5 else (-0.8 if avg_risk >= 6.5 else 0.0))
        if max_sec > 35.0:
            health -= 0.7
        health_score = round(max(1.0, min(10.0, health)), 1)
    else:
        health_score = 6.5 if updated_total_cur > 0 else 5.0

    if health_score >= 7.2:
        overall_status = "Strong & Opportunity-Ready" if buy_more else "Healthy & Well-Balanced"
    elif health_score >= 5.5:
        overall_status = "Balanced — Selective Adds" if buy_more else "Moderate — Monitor Watchlist"
    else:
        overall_status = "Elevated Risk — Review & Rebalance"

    det_brief = _deterministic_daily_brief(
        totals, health_score, overall_status, buy_more, trim_risk, news_hits, inst_risk
    )
    llm_brief = det_brief
    if brain is not None and getattr(brain, "enabled", False) and not offline and analyzed_eq:
        try:
            compact_rows = [
                {
                    "symbol": x["symbol"],
                    "ltp": x["ltp"],
                    "pnl_pct": x["pnl_pct"],
                    "weight_pct": x["weight_pct"],
                    "dcf_verdict": x["dcf_verdict"],
                    "dcf_upside_pct": x["dcf_upside_pct"],
                    "citadel": x["citadel_rating"],
                    "moat": x["moat"],
                    "risk": x["risk_score"],
                    "conviction": x["conviction_score"],
                    "action": x["action_label"],
                    "news_sentiment": x["news"]["sentiment"],
                    "top_headline": x["news"]["top_headline"],
                }
                for x in analyzed_eq[:20]
            ]
            sys_prompt = (
                "You are a senior institutional portfolio strategist (Institutional Equity + Macro Stress + DCF Valuation). "
                "Given the user's complete synced portfolio, institutional valuations (DCF, Systematic Quant technicals, Moat, Risk, Conviction), "
                "and today's live news headlines, write a crisp Daily Portfolio Advisory Brief in Markdown with 3 short sections:\n"
                "1) **Overall Portfolio Status** (health, concentration, macro stress risk, asset mix)\n"
                "2) **Stocks to Consider Buying More Today** (highlight undervalued holdings or positive news catalysts with exact entry zones)\n"
                "3) **Risk, Trim & News Watchlist** (overvalued, weak trend, negative news, or earnings blackouts).\n"
                "Keep it concrete, under 280 words, no fluff, and strictly grounded in the JSON provided."
            )
            user_prompt = json.dumps(
                {
                    "totals": totals,
                    "health_score": health_score,
                    "overall_status": overall_status,
                    "institutional_risk": inst_risk,
                    "holdings": compact_rows,
                },
                ensure_ascii=False,
            )
            reply = brain.chat(
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.2,
                max_tokens=700,
            )
            if reply and len(reply.strip()) > 60:
                llm_brief = reply.strip()
        except Exception:
            llm_brief = det_brief

    report = {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": snapshot.get("source", "tickertape_mcp"),
        "synced_at": snapshot.get("synced_at"),
        "totals": totals,
        "health_score": health_score,
        "overall_status": overall_status,
        "sector_exposure_pct": sector_exposure,
        "institutional_risk": inst_risk,
        "buy_more_opportunities": buy_more,
        "trim_risk_watchlist": trim_risk,
        "news_hits": news_hits,
        "indian_equities": analyzed_eq,
        "mutual_funds": mutual_funds,
        "us_equities": us_equities,
        "gold_other": gold_other,
        "daily_brief_md": llm_brief,
    }
    out_path = resolve_daily_advisory_path(Path(base_dir))
    atomic_write_json(out_path, report)
    return report


def format_telegram_daily_brief(report: Dict[str, Any]) -> str:
    """Format a concise HTML Daily Portfolio Advisory message for Telegram (strictly HTML-escaped)."""
    tot = report.get("totals") or {}
    bw = (report.get("institutional_risk") or {}).get("bridgewater") or {}
    buy_more = report.get("buy_more_opportunities") or []
    news_hits = report.get("news_hits") or []
    trim_risk = report.get("trim_risk_watchlist") or []

    status_esc = html.escape(str(report.get("overall_status", "Status")))
    score_esc = html.escape(str(report.get("health_score", "—")))
    lines = [
        f"💼 <b>Daily Portfolio Advisory</b> ({status_esc} • {score_esc}/10)",
        f"Value: <b>₹{tot.get('total_current_inr', 0):,.0f}</b> | P&amp;L: <b>₹{tot.get('total_pnl_inr', 0):+,.0f} ({tot.get('total_pnl_pct', 0):+.1f}%)</b>",
        f"Macro Stress -25% Stress DD: <b>{bw.get('recession_stress_dd_pct', 0)}%</b>",
    ]
    if buy_more:
        lines.append("\n🔥 <b>Buy-More Value / News Calls:</b>")
        for x in buy_more[:4]:
            up = f"{x['dcf_upside_pct']:+.0f}%" if x.get("dcf_upside_pct") is not None else "N/A"
            sym_esc = html.escape(str(x["symbol"]))
            cit_esc = html.escape(str(x.get("citadel_rating", "")))
            lines.append(
                f"• <b>{sym_esc}</b> ₹{x['ltp']:,.1f} | Conv {x['conviction_score']:.1f}/10 | DCF {up} | {cit_esc}"
            )
    if news_hits:
        lines.append("\n📰 <b>Holdings in the News:</b>")
        for x in news_hits[:3]:
            sym_esc = html.escape(str(x["symbol"]))
            sent_esc = html.escape(str(x["news"].get("sentiment", "")))
            hl = html.escape(str(x["news"].get("top_headline", ""))[:95])
            lines.append(f"• <b>{sym_esc}</b> ({sent_esc}): {hl}")
    if trim_risk:
        lines.append("\n⚠️ <b>Review / Risk Watch:</b>")
        for x in trim_risk[:3]:
            sym_esc = html.escape(str(x["symbol"]))
            cit_esc = html.escape(str(x.get("citadel_rating", "")))
            lines.append(f"• <b>{sym_esc}</b> — Risk {x['risk_score']}/10, {cit_esc}")
    return "\n".join(lines)
