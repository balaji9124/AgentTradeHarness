"""Elegant mouse-first Local Web App (http://127.0.0.1:8585) — Zero-CLI NSE Trader, Decision Room & Advisor."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import html
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from src.advisor_daemon import AdvisorDaemon
from src.data_provider import MarketDataProvider
from src.earnings_calendar import EarningsCalendar
from src.llm_brain import (
    DEFAULT_LLM_TOKEN_FILE,
    LLM_PROVIDERS,
    LocalLLMBrain,
    infer_llm_provider,
    load_llm_api_token,
    resolve_llm_token_path,
    save_llm_api_token,
)
import platform
from src.broker_adapter import create_broker_adapter, make_client_order_id, round_nse_tick
from src.kite_auth import DEFAULT_SESSION_FILE as DEFAULT_KITE_SESSION_FILE, load_cached_kite_token, resolve_kite_session_path, save_kite_session
from src.locking import acquire_state_lock
from src.nse_official_mcp import NSEOfficialMCPClient
from src.paper_broker import PaperBroker
from src.portfolio_analytics import WatchdogStore, compute_portfolio_xray
from src.risk_manager import RiskManager
from src.rotation_engine import build_rotation_rebalance_plan
from src.session_clock import get_nse_session_status
from src.strategies import TradeSignal
from src.telegram_client import DEFAULT_TELEGRAM_SESSION_FILE, TelegramBotClient, load_telegram_credentials, save_telegram_credentials
from src.secure_store import get_secure_data_dir, safe_read_json
from src.ticker_research import (
    build_deepdive_packet,
    compare_tickers,
    get_ticker_directory,
    normalize_nse_symbol,
    run_deepdive_turn,
    search_nse_tickers,
)
from src.tickertape_import import preview_or_apply_tickertape_import
from src.institutional_research import PLAYBOOK_CATALOG, run_playbook, run_playbook_followup
from src.help_center import HELP_CSS, HELP_JS, HELP_TAB_HTML, answer_help_question
from src.order_blocks import OB_CSS, OB_JS, OB_PANEL_HTML, analyze_ticker_order_blocks, scan_order_blocks_funnel
from src.institutional_desk import DESK_CSS, DESK_JS, DESK_PANEL_HTML, audit_ticker_institutional_desk, scan_institutional_desk, stage_desk_paper_order

HTML_UI = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>AgentTradeHarness — Paper Trading &amp; Research Workbench</title>
<script>
(function(){
  try{
    var t = localStorage.getItem('nse_advisor_theme') || 'auto';
    if(t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  }catch(e){}
})();
</script>
<style>
  :root {
    color-scheme: dark light;
    --bg:#0b0b0d; --side:#111114; --card:#161619; --card2:#1f1f24;
    --surface:#0f0f12; --surface-hover:#1c1c21; --code-bg:#09090b;
    --popover-bg:#18181c; --savebar-bg:rgba(17,17,20,.96); --table-head:#131316;
    --border:#27272c; --border-strong:#3b3b44;
    --text:#f4f4f5; --text-strong:#ffffff; --muted:#9a9aa6; --soft-text:#d4d4d8;
    --green:#22c55e; --green-text:#86efac; --red:#ef4444; --red-text:#fca5a5;
    --blue:#3b82f6; --accent:#3b82f6; --accent-text:#93c5fd;
    --indigo:#a78bfa; --amber:#f59e0b; --amber-text:#fde68a;
    --err-text:#fecaca; --badge-bg:#1f1f24;
    --shadow:rgba(0,0,0,.55); --card-shadow:0 1px 2px rgba(0,0,0,.30);
    --tip-bg:#1f1f24; --tip-text:#fafafa; --tip-border:#3f3f46;
    --toast-bg:#1f1f24; --toast-text:#ffffff;
  }
  @media (prefers-color-scheme: light) {
    :root:not([data-theme="dark"]) {
      color-scheme: light;
      --bg:#f4f7fb; --side:#ffffff; --card:#ffffff; --card2:#f1f5f9;
      --surface:#f8fafc; --surface-hover:#eef2f7; --code-bg:#f1f5f9;
      --popover-bg:#ffffff; --savebar-bg:rgba(255,255,255,.95); --table-head:#f1f5f9;
      --border:#d8e1ee; --border-strong:#b8c7dc;
      --text:#0f172a; --text-strong:#020617; --muted:#475569; --soft-text:#334155;
      --green:#16a34a; --green-text:#15803d; --red:#dc2626; --red-text:#b91c1c;
      --blue:#2563eb; --accent:#2563eb; --accent-text:#1d4ed8;
      --indigo:#4f46e5; --amber:#d97706; --amber-text:#b45309;
      --err-text:#991b1b; --badge-bg:#e2e8f0;
      --shadow:rgba(15,23,42,.14); --card-shadow:0 1px 3px rgba(15,23,42,.06);
      --tip-bg:#0f172a; --tip-text:#f8fafc; --tip-border:#334155;
      --toast-bg:#0f172a; --toast-text:#ffffff;
    }
  }
  :root[data-theme="light"] {
    color-scheme: light;
    --bg:#f4f7fb; --side:#ffffff; --card:#ffffff; --card2:#f1f5f9;
    --surface:#f8fafc; --surface-hover:#eef2f7; --code-bg:#f1f5f9;
    --popover-bg:#ffffff; --savebar-bg:rgba(255,255,255,.95); --table-head:#f1f5f9;
    --border:#d8e1ee; --border-strong:#b8c7dc;
    --text:#0f172a; --text-strong:#020617; --muted:#475569; --soft-text:#334155;
    --green:#16a34a; --green-text:#15803d; --red:#dc2626; --red-text:#b91c1c;
    --blue:#2563eb; --accent:#2563eb; --accent-text:#1d4ed8;
    --indigo:#4f46e5; --amber:#d97706; --amber-text:#b45309;
    --err-text:#991b1b; --badge-bg:#e2e8f0;
    --shadow:rgba(15,23,42,.14); --card-shadow:0 1px 3px rgba(15,23,42,.06);
    --tip-bg:#0f172a; --tip-text:#f8fafc; --tip-border:#334155;
    --toast-bg:#0f172a; --toast-text:#ffffff;
  }
  :root[data-theme="dark"] { color-scheme: dark; }
  * { box-sizing:border-box; font-family:-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",Roboto,sans-serif; }
  body { margin:0; background:var(--bg); color:var(--text); display:flex; min-height:100vh; transition:background-color .18s ease, color .18s ease; }
  .num { font-variant-numeric:tabular-nums; }
  /* Sidebar */
  aside { width:240px; background:var(--side); border-right:1px solid var(--border); padding:20px 14px; display:flex; flex-direction:column; gap:6px; position:sticky; top:0; height:100vh; }
  .brand { font-size:16px; font-weight:700; color:var(--text-strong); padding:6px 10px 14px; border-bottom:1px solid var(--border); margin-bottom:8px; }
  .brand span { display:block; font-size:11px; font-weight:500; color:var(--muted); margin-top:3px; }
  .nav-btn { display:flex; align-items:center; gap:10px; width:100%; background:transparent; color:var(--muted); border:1px solid transparent; border-radius:10px; padding:10px 12px; font-size:13.5px; font-weight:600; cursor:pointer; text-align:left; transition:.15s; }
  .nav-btn:hover { background:var(--card2); color:var(--text); }
  .nav-btn.active { background:linear-gradient(135deg,rgba(59,130,246,.18),rgba(99,102,241,.14)); color:var(--text-strong); border-color:rgba(99,102,241,.42); }
  .side-footer { margin-top:auto; padding-top:12px; border-top:1px solid var(--border); font-size:12px; color:var(--muted); display:flex; flex-direction:column; gap:6px; }
  /* Main */
  main { flex:1; min-width:0; padding:22px 28px; width:100%; }
  .topbar { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:20px; }
  .pills { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .pill { padding:5px 11px; border-radius:999px; font-size:12px; font-weight:600; background:var(--card); border:1px solid var(--border); color:var(--muted); display:inline-flex; align-items:center; gap:4px; }
  .pill.ok { background:rgba(34,197,94,.14); color:var(--green-text); border-color:rgba(34,197,94,.38); }
  .pill.warn { background:rgba(245,158,11,.14); color:var(--amber-text); border-color:rgba(245,158,11,.38); }
  .pill.off { background:rgba(239,68,68,.14); color:var(--red-text); border-color:rgba(239,68,68,.38); }
  .pill.info { background:rgba(59,130,246,.14); color:var(--accent-text); border-color:rgba(59,130,246,.35); }
  .tab { display:none; }
  .tab.active { display:block; animation:fade .15s ease; }
  @keyframes fade { from{opacity:.4;transform:translateY(3px)} to{opacity:1;transform:none} }
  /* Cards & Grids */
  .kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:14px; margin-bottom:18px; }
  .grid2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(340px,1fr)); gap:16px; margin-bottom:16px; }
  .card { background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px; margin-bottom:16px; box-shadow:var(--card-shadow); }
  .card h2 { margin:0 0 12px; font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
  .kpi-val { font-size:26px; font-weight:700; margin:4px 0; color:var(--text-strong); }
  .kpi-clickable { cursor:pointer; transition:border-color .15s, transform .12s, box-shadow .15s; position:relative; }
  .kpi-clickable:hover { border-color:var(--blue); transform:translateY(-2px); box-shadow:0 6px 18px var(--shadow); }
  .kpi-cue { font-size:11.5px; font-weight:600; color:var(--accent-text); margin-top:6px; display:inline-flex; align-items:center; gap:4px; }
  @keyframes focusFlash { 0%{box-shadow:0 0 0 0 rgba(59,130,246,.65);border-color:var(--blue)} 60%{box-shadow:0 0 0 6px rgba(59,130,246,.18);border-color:var(--blue)} 100%{box-shadow:var(--card-shadow)} }
  .flash-focus { animation:focusFlash 1.25s ease; }
  .sub { font-size:12.5px; color:var(--muted); }
  .sub-inline { display:inline-flex; align-items:center; gap:5px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  button.btn { cursor:pointer; border:none; border-radius:9px; padding:9px 15px; font-size:13px; font-weight:600; color:#fff; background:var(--blue); transition:.15s; }
  button.btn:hover { filter:brightness(1.08); }
  button.btn.green { background:var(--green); color:#fff; }
  button.btn.red { background:var(--red); color:#fff; }
  button.btn.ghost { background:var(--card2); color:var(--text); border:1px solid var(--border); }
  button.btn.ghost:hover { border-color:var(--blue); }
  button.btn.danger-ghost { background:rgba(239,68,68,.1); color:var(--red-text); border:1px solid rgba(239,68,68,.35); }
  button.btn.danger-ghost:hover { background:rgba(239,68,68,.2); }
  button.btn.sm { padding:6px 11px; font-size:12px; }
  .chip { cursor:pointer; background:var(--card2); border:1px solid var(--border); color:var(--text); border-radius:999px; padding:5px 11px; font-size:12px; font-weight:600; transition:.12s; }
  .chip:hover { border-color:var(--blue); color:var(--accent-text); }
  .flag-g { display:inline-block; background:rgba(34,197,94,.14); color:var(--green-text); border:1px solid rgba(34,197,94,.35); border-radius:7px; padding:3px 9px; font-size:12px; margin:3px 4px 3px 0; }
  .flag-r { display:inline-block; background:rgba(239,68,68,.14); color:var(--red-text); border:1px solid rgba(239,68,68,.35); border-radius:7px; padding:3px 9px; font-size:12px; margin:3px 4px 3px 0; }
  input, select, textarea { width:100%; padding:10px 12px; border-radius:9px; border:1px solid var(--border); background:var(--surface); color:var(--text); font-size:13.5px; margin-bottom:10px; }
  label { display:block; font-size:12px; color:var(--muted); margin-bottom:4px; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { text-align:left; padding:10px 9px; border-bottom:1px solid var(--border); vertical-align:middle; }
  th { color:var(--muted); font-weight:600; font-size:11.5px; text-transform:uppercase; letter-spacing:.03em; }
  .pnl-pos { color:var(--green-text); font-weight:700; }
  .pnl-neg { color:var(--red-text); font-weight:700; }
  .pos-sub { font-size:11.5px; color:var(--muted); margin-top:2px; }
  .pending-box { margin-top:14px; padding-top:14px; border-top:1px dashed var(--border); }
  .pending-head { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:8px; }
  .pending-title { font-size:12.5px; font-weight:700; color:var(--text); display:inline-flex; align-items:center; gap:6px; }
  /* Layman Help Tooltips (Unobtrusive ? icon + shared floating bubble) */
  .help-tip { display:inline-flex; align-items:center; justify-content:center; width:16px; height:16px; border-radius:50%; border:1px solid var(--border-strong); background:var(--card2); color:var(--muted); font-size:10.5px; font-weight:700; line-height:1; cursor:help; vertical-align:middle; text-transform:none; letter-spacing:0; flex-shrink:0; transition:.15s; user-select:none; }
  .help-tip:hover, .help-tip:focus { border-color:var(--blue); color:var(--accent-text); background:rgba(59,130,246,.14); outline:none; }
  .global-tip { position:fixed; z-index:2000; max-width:275px; background:var(--tip-bg); color:var(--tip-text); border:1px solid var(--tip-border); border-radius:10px; padding:9px 12px; font-size:12.5px; line-height:1.45; font-weight:400; box-shadow:0 12px 30px var(--shadow); pointer-events:none; opacity:0; transform:translateY(3px); transition:opacity .12s ease, transform .12s ease; }
  .global-tip.show { opacity:1; transform:none; }
  .chat-box { background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:14px; min-height:220px; max-height:380px; overflow-y:auto; display:flex; flex-direction:column; gap:10px; margin-bottom:12px; }
  .msg { padding:10px 13px; border-radius:11px; font-size:13.5px; line-height:1.5; white-space:pre-wrap; max-width:92%; }
  .msg.user { background:rgba(59,130,246,.18); border:1px solid rgba(59,130,246,.38); align-self:flex-end; }
  .msg.ai { background:var(--card2); border:1px solid var(--border); align-self:flex-start; }
  pre { background:var(--code-bg); border:1px solid var(--border); border-radius:10px; padding:12px; font-size:12px; overflow:auto; max-height:260px; white-space:pre-wrap; color:var(--text); }
  .toast { position:fixed; bottom:20px; right:20px; background:var(--toast-bg); border:1px solid var(--blue); color:var(--toast-text); padding:11px 16px; border-radius:10px; font-size:13px; display:none; z-index:99; box-shadow:0 10px 25px var(--shadow); }
  /* v25 Configuration Studio */
  .subtabs { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:16px; border-bottom:1px solid var(--border); padding-bottom:12px; }
  .subtab-btn { cursor:pointer; background:var(--card); border:1px solid var(--border); color:var(--muted); border-radius:9px; padding:8px 14px; font-size:13px; font-weight:600; transition:.15s; }
  .subtab-btn:hover { color:var(--text); border-color:var(--blue); }
  .subtab-btn.active { background:rgba(59,130,246,.16); color:var(--text-strong); border-color:var(--blue); }
  .stab { display:none; }
  .stab.active { display:block; animation:fade .15s ease; }
  .fgrid { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px 16px; margin-bottom:10px; }
  .field { display:flex; flex-direction:column; }
  .field label { font-size:12.5px; font-weight:600; color:var(--text); margin-bottom:4px; }
  .field input, .field select, .field textarea { margin-bottom:3px; }
  .hint { font-size:11.5px; color:var(--muted); line-height:1.35; }
  .chk-row { display:flex; align-items:flex-start; gap:8px; background:var(--surface); border:1px solid var(--border); border-radius:9px; padding:9px 11px; margin-bottom:8px; cursor:pointer; }
  .chk-row input[type=checkbox] { width:auto; margin:2px 0 0; accent-color:var(--blue); }
  .chk-row .chk-title { font-size:13px; font-weight:600; color:var(--text); }
  .lock-box { background:rgba(245,158,11,.11); border:1px solid rgba(245,158,11,.35); border-radius:9px; padding:10px 12px; font-size:12.5px; color:var(--amber-text); margin-bottom:10px; }
  .save-bar { position:sticky; bottom:12px; background:var(--savebar-bg); backdrop-filter:blur(8px); border:1px solid var(--blue); border-radius:12px; padding:11px 16px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; z-index:40; margin-top:12px; }
  details.adv { background:var(--surface); border:1px solid var(--border); border-radius:11px; padding:12px 14px; margin-top:12px; }
  details.adv summary { cursor:pointer; font-size:13px; font-weight:700; color:var(--text); list-style:none; }
  details.adv[open] summary { margin-bottom:12px; padding-bottom:8px; border-bottom:1px solid var(--border); }
  /* v26 UX Polish: Interactive Pills, Retry Cards, Search, Markdown, Spinners */
  .pill.clickable { cursor:pointer; transition:.15s; }
  .pill.clickable:hover { filter:brightness(1.1); transform:translateY(-1px); }
  .llm-pop { position:fixed; top:64px; right:24px; width:410px; max-width:calc(100vw - 32px); background:var(--popover-bg); border:1px solid var(--border-strong); border-radius:14px; padding:16px; box-shadow:0 16px 40px var(--shadow); z-index:999; display:none; }
  .llm-pop.open { display:block; }
  .llm-pop-hdr { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; }
  .llm-pop-hdr h3 { margin:0; font-size:13px; letter-spacing:.4px; text-transform:uppercase; color:var(--muted); }
  .llm-pop .field { margin-bottom:10px; }
  .conn-banner { display:none; background:rgba(239,68,68,.14); border:1px solid rgba(239,68,68,.42); color:var(--err-text); border-radius:11px; padding:10px 14px; margin-bottom:14px; justify-content:space-between; align-items:center; gap:10px; font-size:13px; }
  .err-card { background:rgba(239,68,68,.1); border:1px solid rgba(239,68,68,.38); border-radius:11px; padding:12px 14px; color:var(--err-text); font-size:13px; line-height:1.45; margin-top:8px; }
  .err-card .err-title { font-weight:700; color:var(--red-text); margin-bottom:4px; }
  .err-actions { display:flex; gap:8px; flex-wrap:wrap; margin-top:10px; }
  .msg.ai h3, .msg.ai h4 { margin:8px 0 4px; font-size:14px; color:var(--text-strong); }
  .msg.ai ul { margin:6px 0 6px 18px; padding:0; }
  .msg.ai li { margin:3px 0; }
  .msg.ai code { background:var(--code-bg); padding:1px 5px; border-radius:5px; font-size:12px; }
  .msg.err { background:rgba(239,68,68,.11); border:1px solid rgba(239,68,68,.4); color:var(--err-text); }
  .spin { display:inline-block; width:13px; height:13px; border:2px solid rgba(255,255,255,.35); border-top-color:#fff; border-radius:50%; animation:sp .7s linear infinite; vertical-align:-2px; margin-right:6px; }
  @keyframes sp { to{transform:rotate(360deg)} }
  button.btn:disabled { opacity:.55; cursor:not-allowed; }
  .search-bar { display:flex; gap:10px; align-items:center; margin-bottom:14px; }
  .search-bar input { margin:0; flex:1; }
  .dirty-dot { display:inline-flex; align-items:center; gap:6px; font-size:12.5px; font-weight:600; color:var(--muted); }
  .dirty-dot.dirty { color:var(--amber); }
  .res-panel { background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:14px; margin-top:12px; }
  .res-head { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:10px; }
  .mini-kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin-bottom:10px; }
  .mini-kpi { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:10px 12px; }
  .mini-kpi .mk-l { font-size:11px; color:var(--muted); text-transform:uppercase; }
  .mini-kpi .mk-v { font-size:17px; font-weight:700; margin-top:2px; color:var(--text-strong); }
  .regime-bar { padding:10px 14px; border-radius:10px; font-size:13px; font-weight:600; margin-top:10px; background:var(--card2); border:1px solid var(--border); color:var(--text); }
  .regime-bar.on { background:rgba(34,197,94,.12); border-color:rgba(34,197,94,.38); color:var(--green-text); }
  .regime-bar.off { background:rgba(245,158,11,.12); border-color:rgba(245,158,11,.38); color:var(--amber-text); }
  /* Type-ahead Suggestion Dropdown */
  .ac-menu { position:fixed; background:var(--popover-bg); border:1px solid var(--border-strong); border-radius:11px; box-shadow:0 16px 36px var(--shadow); max-height:270px; overflow-y:auto; z-index:1300; display:none; padding:4px; }
  .ac-menu.open { display:block; }
  .ac-item { display:flex; align-items:center; justify-content:space-between; gap:10px; padding:8px 10px; border-radius:8px; cursor:pointer; font-size:13px; transition:background .1s; }
  .ac-item:hover, .ac-item.active { background:rgba(59,130,246,.18); }
  .ac-left { display:flex; align-items:center; gap:8px; min-width:0; flex:1; }
  .ac-sym { font-weight:700; color:var(--text-strong); white-space:nowrap; }
  .ac-star { color:var(--amber); font-size:11px; }
  .ac-name { color:var(--muted); font-size:12px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .ac-sec { font-size:11px; color:var(--accent-text); background:rgba(59,130,246,.14); border:1px solid rgba(59,130,246,.28); border-radius:999px; padding:2px 8px; white-space:nowrap; flex-shrink:0; }
  .ac-sec.remote { color:var(--green-text); background:rgba(34,197,94,.12); border-color:rgba(34,197,94,.28); }
  /* Institutional Research Playbooks */
  .pb-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(265px,1fr)); gap:12px; margin-bottom:6px; }
  .pb-card { background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:13px 14px; cursor:pointer; transition:.15s; display:flex; flex-direction:column; gap:6px; text-align:left; }
  .pb-card:hover { border-color:var(--blue); background:var(--surface-hover); transform:translateY(-1px); }
  .pb-card.active { border-color:var(--indigo); background:linear-gradient(135deg,rgba(59,130,246,.16),rgba(99,102,241,.12)); box-shadow:0 0 0 1px rgba(99,102,241,.35); }
  .pb-top { display:flex; align-items:center; justify-content:space-between; gap:8px; }
  .pb-num { font-size:11px; font-weight:800; color:var(--amber-text); background:rgba(245,158,11,.14); border:1px solid rgba(245,158,11,.35); border-radius:6px; padding:2px 7px; letter-spacing:.04em; }
  .pb-firm { font-size:11px; font-weight:600; color:var(--accent-text); background:rgba(59,130,246,.12); border:1px solid rgba(59,130,246,.28); border-radius:999px; padding:2px 8px; }
  .pb-title { font-size:13.5px; font-weight:700; color:var(--text-strong); line-height:1.3; }
  .pb-sub { font-size:11.5px; color:var(--muted); line-height:1.4; }
  .pb-table-wrap { overflow-x:auto; border:1px solid var(--border); border-radius:10px; background:var(--surface); }
  .pb-table-wrap table { margin:0; }
  .pb-table-wrap th { background:var(--table-head); position:sticky; top:0; white-space:nowrap; }
  .pb-table-wrap td { white-space:nowrap; }
  .pb-report { background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:18px 20px; font-size:13.5px; line-height:1.65; color:var(--text); }
  .pb-report h3 { margin:14px 0 8px; font-size:15px; color:var(--text-strong); border-bottom:1px solid var(--border); padding-bottom:5px; }
  .pb-report h3:first-child { margin-top:0; }
  .pb-report h4 { margin:12px 0 6px; font-size:13.8px; color:var(--accent-text); }
  .pb-report ul, .pb-report ol { margin:6px 0 10px 20px; padding:0; }
  .pb-report li { margin:4px 0; }
  .pb-report code { background:var(--card2); padding:1px 6px; border-radius:5px; font-size:12px; color:var(--accent-text); }
  .pb-report table { margin:10px 0; border:1px solid var(--border); border-radius:8px; overflow:hidden; }
  .pb-kpi-ok { color:var(--green-text); }
  .pb-kpi-warn { color:var(--amber-text); }
  .pb-kpi-off { color:var(--red-text); }
  .auto-inst-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:10px; margin-top:10px; }
  .auto-inst-card { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:11px 12px; cursor:pointer; transition:border-color .15s, transform .12s; }
  .auto-inst-card:hover { border-color:var(--accent); transform:translateY(-1px); }
  .auto-inst-head { display:flex; justify-content:space-between; align-items:center; gap:6px; font-size:11.5px; color:var(--muted); margin-bottom:5px; }
  .auto-inst-val { font-size:15.5px; font-weight:700; color:var(--text-strong); }
  .auto-inst-sub { font-size:11.5px; color:var(--muted); margin-top:4px; line-height:1.4; }
  .inst-badges { display:flex; flex-wrap:wrap; gap:5px; margin:8px 0 10px; }
  .inst-badge { display:inline-flex; align-items:center; gap:4px; font-size:11px; padding:2px 7px; border-radius:999px; background:var(--badge-bg); border:1px solid var(--border); color:var(--soft-text); }
  .inst-badge.ok { background:rgba(34,197,94,.12); border-color:rgba(34,197,94,.35); color:var(--green-text); }
  .inst-badge.warn { background:rgba(245,158,11,.12); border-color:rgba(245,158,11,.35); color:var(--amber-text); }
  .inst-badge.off { background:rgba(239,68,68,.12); border-color:rgba(239,68,68,.35); color:var(--red-text); }
  .xray-inst-box { margin-top:12px; padding:12px; border-radius:10px; background:var(--surface); border:1px solid var(--border); }
  /* OpenTick-Inspired Interactive NSE Candlestick Chart */
  .chart-card { padding:16px 18px; }
  .chart-toolbar { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:10px; }
  .chart-grp { display:flex; gap:5px; flex-wrap:wrap; align-items:center; }
  .chart-pill { cursor:pointer; background:var(--card2); border:1px solid var(--border); color:var(--muted); border-radius:7px; padding:4px 9px; font-size:11.5px; font-weight:600; transition:.12s; }
  .chart-pill:hover { border-color:var(--blue); color:var(--text); }
  .chart-pill.on { background:rgba(59,130,246,.18); border-color:var(--blue); color:var(--accent-text); }
  .chart-ohlc { display:flex; flex-wrap:wrap; gap:12px; align-items:center; font-size:12px; color:var(--muted); background:var(--surface); border:1px solid var(--border); border-radius:9px; padding:7px 11px; margin-bottom:10px; font-variant-numeric:tabular-nums; }
  .chart-ohlc b { color:var(--text-strong); }
  .chart-wrap { position:relative; width:100%; height:410px; background:var(--surface); border:1px solid var(--border); border-radius:11px; overflow:hidden; touch-action:none; }
  .chart-wrap canvas { width:100%; height:100%; display:block; cursor:crosshair; }
  .replay-bar { display:none; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; background:rgba(245,158,11,.12); border:1px solid rgba(245,158,11,.35); border-radius:9px; padding:7px 11px; margin-bottom:10px; font-size:12px; color:var(--amber-text); }
  .replay-bar.open { display:flex; }
  /* Position Action Modals */
  .modal-backdrop { position:fixed; inset:0; background:rgba(2,6,23,.62); backdrop-filter:blur(3px); z-index:1500; display:none; align-items:center; justify-content:center; padding:16px; }
  .modal-backdrop.open { display:flex; }
  .modal-box { width:100%; max-width:440px; background:var(--popover-bg); border:1px solid var(--border-strong); border-radius:14px; padding:18px 20px; box-shadow:0 20px 50px var(--shadow); }
  .modal-hdr { display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; }
  .modal-hdr h3 { margin:0; font-size:15px; color:var(--text-strong); }
  .qty-presets { display:flex; gap:6px; margin-bottom:10px; }
  .modal-preview { background:var(--surface); border:1px solid var(--border); border-radius:9px; padding:10px 12px; font-size:12.5px; color:var(--text); margin:10px 0 14px; line-height:1.5; }
  /* Connect AI Agents Modal */
  .agent-modal-box { max-width:740px; max-height:88vh; overflow-y:auto; padding:20px 22px; }
  .agent-meta-row { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px; font-size:12px; color:var(--muted); }
  .agent-pill-tag { display:inline-flex; align-items:center; gap:5px; padding:3px 9px; border-radius:999px; font-size:11px; font-weight:600; background:var(--surface); border:1px solid var(--border-strong); color:var(--text-strong); }
  .agent-ep-grid { display:grid; grid-template-columns:1fr; gap:6px; margin-bottom:14px; }
  .agent-ep-row { display:flex; align-items:center; justify-content:space-between; gap:10px; background:var(--surface); border:1px solid var(--border); border-radius:8px; padding:7px 10px; font-size:12px; }
  .agent-ep-label { font-weight:600; color:var(--text-strong); white-space:nowrap; min-width:138px; }
  .agent-ep-val { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11.5px; color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex:1; }
  .agent-tabs { display:flex; flex-wrap:wrap; gap:6px; margin:12px 0 10px; border-bottom:1px solid var(--border); padding-bottom:10px; }
  .agent-tab-btn { padding:6px 11px; border-radius:8px; font-size:12px; font-weight:600; background:var(--surface); color:var(--muted); border:1px solid var(--border); cursor:pointer; transition:all .15s ease; }
  .agent-tab-btn:hover { color:var(--text-strong); border-color:var(--border-strong); }
  .agent-tab-btn.active { background:var(--accent); color:#fff; border-color:var(--accent); }
  .agent-snip-block { margin-bottom:12px; }
  .agent-snip-hdr { display:flex; align-items:center; justify-content:space-between; margin-bottom:5px; font-size:12px; font-weight:600; color:var(--text-strong); }
  .agent-code-pre { margin:0; padding:10px 12px; background:var(--surface); border:1px solid var(--border); border-radius:9px; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11.5px; line-height:1.45; color:var(--text); overflow-x:auto; white-space:pre-wrap; word-break:break-word; max-height:220px; overflow-y:auto; }
  .agent-safety-box { background:rgba(16,185,129,.08); border:1px solid rgba(16,185,129,.28); border-radius:10px; padding:10px 12px; margin-top:12px; font-size:12px; color:var(--text); }
  .agent-safety-box ul { margin:6px 0 0; padding-left:18px; line-height:1.5; }
  .agent-warn-note { margin-top:8px; font-size:11.5px; color:var(--amber-text); }
  /* Mandatory Regulatory & Privacy Consent Gate */
  .consent-backdrop { position:fixed; inset:0; background:rgba(2,6,23,.82); backdrop-filter:blur(8px); z-index:99999; display:none; align-items:center; justify-content:center; padding:18px; }
  .consent-backdrop.open { display:flex; }
  .consent-box { width:100%; max-width:580px; max-height:90vh; overflow-y:auto; background:var(--popover-bg); border:1px solid var(--border-strong); border-radius:16px; padding:22px 24px; box-shadow:0 24px 64px rgba(0,0,0,.6); }
  .consent-badge { display:inline-flex; align-items:center; gap:6px; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; padding:3px 9px; border-radius:999px; background:rgba(245,158,11,.15); color:var(--amber-text); border:1px solid rgba(245,158,11,.35); margin-bottom:10px; }
  .consent-box h2 { margin:0 0 6px; font-size:18px; color:var(--text-strong); }
  .consent-sub { margin:0 0 14px; font-size:13px; color:var(--muted); line-height:1.5; }
  .consent-points { background:var(--surface); border:1px solid var(--border); border-radius:11px; padding:12px 14px; margin:0 0 14px; display:flex; flex-direction:column; gap:8px; font-size:12.5px; color:var(--text); line-height:1.5; }
  .consent-points div { display:flex; gap:8px; align-items:flex-start; }
  .consent-points strong { color:var(--text-strong); }
  .consent-checks { display:flex; flex-direction:column; gap:9px; margin:0 0 16px; }
  .consent-check { display:flex; align-items:flex-start; gap:9px; font-size:12.5px; color:var(--text); cursor:pointer; user-select:none; line-height:1.45; padding:8px 10px; border-radius:9px; background:var(--card2); border:1px solid var(--border); }
  .consent-check input[type="checkbox"] { margin-top:2px; width:15px; height:15px; accent-color:var(--blue); flex-shrink:0; cursor:pointer; }
  .consent-check.opt { background:transparent; border-style:dashed; color:var(--muted); }
  .consent-actions { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; }
  .consent-actions .btn[disabled] { opacity:.45; cursor:not-allowed; pointer-events:none; }
  /* Calm, Decluttered Settings & Connections */
  #tab-settings { padding-bottom: 104px; }
  .settings-quickbar { display:flex; align-items:center; flex-wrap:wrap; gap:6px; margin:-4px 0 14px; }
  .settings-quickbar .sq-label { font-size:11.5px; font-weight:600; color:var(--muted); margin-right:2px; }
  .search-meta { display:none; align-items:center; justify-content:space-between; gap:10px; background:rgba(59,130,246,.10); border:1px solid rgba(59,130,246,.32); color:var(--accent-text); border-radius:9px; padding:8px 12px; font-size:12.5px; font-weight:600; margin-bottom:12px; }
  .search-meta.open { display:flex; }
  .settings-hint-strip { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; background:var(--surface); border:1px solid var(--border); border-radius:11px; padding:10px 14px; margin-bottom:14px; font-size:12.5px; color:var(--muted); }
  .settings-hint-strip b { color:var(--text-strong); }
  details.adv-card { background:var(--card); border:1px solid var(--border); border-radius:14px; margin-bottom:14px; box-shadow:var(--card-shadow); overflow:hidden; transition:border-color .15s; }
  details.adv-card:hover { border-color:var(--border-strong); }
  details.adv-card[open] { border-color:rgba(59,130,246,.42); }
  details.adv-card > summary { list-style:none; cursor:pointer; padding:14px 18px; display:flex; align-items:center; justify-content:space-between; gap:12px; user-select:none; }
  details.adv-card > summary::-webkit-details-marker { display:none; }
  .adv-sum-left { display:flex; flex-direction:column; gap:2px; min-width:0; }
  .adv-sum-title { font-size:13.5px; font-weight:700; color:var(--text-strong); display:flex; align-items:center; gap:7px; }
  .adv-sum-desc { font-size:12px; color:var(--muted); }
  .adv-sum-right { display:flex; align-items:center; gap:8px; flex-shrink:0; }
  .adv-chev { display:inline-block; font-size:11px; color:var(--muted); transition:transform .16s ease; }
  details.adv-card[open] .adv-chev { transform:rotate(90deg); color:var(--accent-text); }
  details.adv-card > .card { margin:0; border:none; border-top:1px solid var(--border); border-radius:0; box-shadow:none; }
  details.adv-card > .card > h2 { display:none; }
  .settings-divider { font-size:11.5px; font-weight:700; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:18px 2px 10px; display:flex; align-items:center; gap:8px; }
  .settings-divider::after { content:''; flex:1; height:1px; background:var(--border); }
  .search-hit { outline:2px solid rgba(59,130,246,.55); outline-offset:3px; border-radius:9px; background:rgba(59,130,246,.07); transition:background .15s; }
  .settings-grid-solo { display:block; }
  .stab .grid2 { align-items:start; }
  .savebar { z-index:900; }
  /* Categorized Sidebar with Sub-Menus (Trading vs Long-Term Investing) */
  aside { width:262px; flex-shrink:0; overflow-y:auto; gap:3px; padding:16px 12px; }
  .nav-cat { display:flex; align-items:center; justify-content:space-between; font-size:10.5px; font-weight:800; letter-spacing:.07em; text-transform:uppercase; color:var(--muted); padding:10px 10px 4px; margin-top:4px; }
  .nav-cat:first-of-type { margin-top:0; padding-top:4px; }
  .nav-cat-badge { font-size:9.5px; font-weight:700; padding:1px 6px; border-radius:999px; letter-spacing:.03em; }
  .nav-cat-badge.trade { background:rgba(59,130,246,.16); color:var(--accent-text); border:1px solid rgba(59,130,246,.32); }
  .nav-cat-badge.invest { background:rgba(34,197,94,.14); color:var(--green-text); border:1px solid rgba(34,197,94,.32); }
  .nav-cat-badge.sys { background:var(--card2); color:var(--muted); border:1px solid var(--border); }
  .nav-btn { padding:8.5px 11px; font-size:13px; justify-content:space-between; }
  .nav-btn-main { display:inline-flex; align-items:center; gap:9px; min-width:0; }
  .nav-group { border-radius:11px; border:1px solid transparent; transition:background-color .16s ease, border-color .16s ease; }
  .nav-group.open { background:rgba(148,163,184,.055); border-color:var(--border); padding:2px 2px 4px; margin:2px 0; }
  .nav-meta { display:inline-flex; align-items:center; gap:3px; padding:2px 6px 2px 7px; border-radius:999px; background:var(--card2); border:1px solid var(--border-strong); color:var(--soft-text); font-size:10.5px; font-weight:700; line-height:1; flex-shrink:0; font-variant-numeric:tabular-nums; transition:background-color .15s ease, border-color .15s ease, color .15s ease; }
  .nav-chev-svg { display:block; flex-shrink:0; transition:transform .18s cubic-bezier(.4,0,.2,1); }
  .nav-btn:hover .nav-meta, .nav-meta:hover { border-color:var(--blue); color:var(--accent-text); background:rgba(59,130,246,.12); }
  .nav-btn[data-cat="sys"]:hover .nav-meta, .nav-btn[data-cat="sys"] .nav-meta:hover { border-color:var(--border-strong); color:var(--text-strong); background:var(--surface-hover); }
  .nav-group.open > .nav-btn .nav-meta { background:rgba(59,130,246,.15); border-color:rgba(59,130,246,.38); color:var(--accent-text); }
  .nav-group.open > .nav-btn[data-cat="sys"] .nav-meta { background:var(--card2); border-color:var(--border-strong); color:var(--text-strong); }
  .nav-group.open > .nav-btn .nav-chev-svg { transform:rotate(90deg); }
  .nav-sub { display:none; flex-direction:column; gap:2px; margin:2px 0 4px 12px; padding-left:10px; border-left:2px solid rgba(59,130,246,.32); }
  #ng-settings .nav-sub { border-left-color:var(--border-strong); }
  .nav-group.open > .nav-sub { display:flex; }
  .nav-sub-btn { display:flex; align-items:center; gap:7px; width:100%; background:transparent; color:var(--muted); border:1px solid transparent; border-radius:8px; padding:6.5px 9px; font-size:12px; font-weight:600; cursor:pointer; text-align:left; transition:.13s; }
  .nav-sub-btn:hover { background:var(--card2); color:var(--text); }
  .nav-sub-btn.active { background:rgba(59,130,246,.14); color:var(--accent-text); border-color:rgba(59,130,246,.32); }
  .subview-hidden { display:none !important; }
  .page-cat-tag { display:inline-flex; align-items:center; gap:5px; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; padding:2px 8px; border-radius:999px; vertical-align:middle; margin-left:8px; }
  .page-cat-tag.trade { background:rgba(59,130,246,.15); color:var(--accent-text); border:1px solid rgba(59,130,246,.32); }
  .page-cat-tag.invest { background:rgba(34,197,94,.14); color:var(--green-text); border:1px solid rgba(34,197,94,.32); }
  .page-cat-tag.sys { background:var(--card2); color:var(--muted); border:1px solid var(--border); }

  /* === Elevated Typography, Spacing & Stunning Sidebar Polish === */
  html { -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; text-rendering: optimizeLegibility; }
  * { font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "Inter", "Segoe UI", Roboto, sans-serif; }
  code, pre, .mono { font-family: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Monaco, Consolas, monospace; }
  body { font-size: 14px; line-height: 1.5; letter-spacing: -0.006em; }

  /* Executive Main Workspace Rhythm */
  main { flex:1; min-width:0; padding:26px 34px 40px; width:100%; }
  .topbar { margin-bottom:24px; padding-bottom:16px; border-bottom:1px solid var(--border); gap:14px; }
  #pageTitle { font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", sans-serif; font-size:22px; font-weight:750; letter-spacing:-0.025em; line-height:1.25; margin:0; color:var(--text-strong); display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
  .kpis { gap:18px; margin-bottom:22px; }
  .grid2 { gap:20px; margin-bottom:20px; }
  .card { border-radius:16px; padding:22px 24px; margin-bottom:20px; border-color:var(--border); transition:border-color .16s ease, box-shadow .16s ease; }
  .card h2 { margin:0 0 14px; font-size:11.5px; font-weight:750; letter-spacing:.075em; color:var(--muted); }
  .kpi-val { font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", sans-serif; font-size:30px; font-weight:760; letter-spacing:-0.03em; line-height:1.15; margin:6px 0 4px; font-variant-numeric:tabular-nums; }
  .sub { font-size:13px; line-height:1.45; }
  table { font-size:13.5px; }
  th { padding:11px 12px; font-size:11px; letter-spacing:.055em; }
  td { padding:13px 12px; }
  tbody tr { transition:background-color .12s ease; }
  tbody tr:hover { background:var(--surface-hover); }
  input, select, textarea { padding:10px 13px; border-radius:10px; font-size:13.5px; transition:border-color .14s ease, box-shadow .14s ease; }
  input:focus, select:focus, textarea:focus { outline:none; border-color:var(--blue); box-shadow:0 0 0 3px rgba(59,130,246,.16); }
  button.btn { border-radius:10px; padding:9px 16px; font-size:13px; font-weight:650; letter-spacing:-0.01em; }
  button.btn.sm { padding:6.5px 12px; font-size:12.5px; }
  .pill { padding:5px 11px; font-size:12px; font-weight:650; letter-spacing:-0.005em; }

  /* Stunning, Intuitive Left Navigation Bar */
  aside {
    width: 274px;
    flex-shrink: 0;
    padding: 18px 14px 16px;
    gap: 3px;
    background: linear-gradient(180deg, var(--side) 0%, var(--bg) 100%);
    border-right: 1px solid var(--border);
    box-shadow: 2px 0 18px rgba(0,0,0,.14);
    scrollbar-width: thin;
    scrollbar-color: var(--border) transparent;
  }
  :root[data-theme="light"] aside { box-shadow: 2px 0 14px rgba(15,23,42,.04); background: var(--side); }
  @media (prefers-color-scheme: light) {
    :root:not([data-theme="dark"]) aside { box-shadow: 2px 0 14px rgba(15,23,42,.04); background: var(--side); }
  }
  aside::-webkit-scrollbar { width: 5px; }
  aside::-webkit-scrollbar-thumb { background: var(--border); border-radius: 99px; }

  .brand {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 6px 8px 16px;
    margin-bottom: 10px;
    border-bottom: 1px solid var(--border);
  }
  .brand-logo {
    width: 36px;
    height: 36px;
    border-radius: 11px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 18px;
    background: linear-gradient(135deg, rgba(255,255,255,.10), rgba(255,255,255,.03));
    border: 1px solid var(--border-strong);
    box-shadow: 0 4px 12px rgba(0,0,0,.22);
    flex-shrink: 0;
  }
  .brand-text { display:flex; flex-direction:column; min-width:0; }
  .brand-text strong { font-size:15px; font-weight:760; letter-spacing:-0.02em; color:var(--text-strong); line-height:1.2; }
  .brand-text span { font-size:11.5px; font-weight:500; color:var(--muted); margin-top:2px; }

  .nav-cat {
    padding: 14px 10px 5px;
    margin-top: 2px;
    font-size: 10.5px;
    font-weight: 800;
    letter-spacing: .08em;
  }
  .nav-cat-badge {
    font-size: 9.5px;
    font-weight: 750;
    padding: 2px 7px;
    border-radius: 999px;
    letter-spacing: .04em;
  }

  .nav-btn {
    position: relative;
    padding: 9px 11px;
    border-radius: 10px;
    font-size: 13.2px;
    font-weight: 600;
    letter-spacing: -0.01em;
    color: var(--muted);
    transition: background-color .14s ease, color .14s ease, border-color .14s ease, transform .1s ease;
  }
  .nav-btn:hover { background: var(--card2); color: var(--text-strong); }
  .nav-btn-main { display:inline-flex; align-items:center; gap:10px; min-width:0; }
  .nav-ico { width:20px; text-align:center; font-size:14.5px; flex-shrink:0; opacity:.9; }
  .nav-lbl { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }

  .nav-btn.active {
    background: linear-gradient(135deg, rgba(59,130,246,.16), rgba(99,102,241,.10));
    color: var(--text-strong);
    border-color: rgba(59,130,246,.36);
    font-weight: 680;
  }
  .nav-btn.active::before {
    content: '';
    position: absolute;
    left: 0;
    top: 7px;
    bottom: 7px;
    width: 3.5px;
    border-radius: 0 4px 4px 0;
    background: var(--blue);
  }
  .nav-btn[data-cat="invest"].active {
    background: linear-gradient(135deg, rgba(34,197,94,.15), rgba(16,185,129,.08));
    border-color: rgba(34,197,94,.36);
  }
  .nav-btn[data-cat="invest"].active::before { background: var(--green); }
  .nav-btn[data-cat="sys"].active {
    background: var(--card2);
    border-color: var(--border-strong);
  }
  .nav-btn[data-cat="sys"].active::before { background: var(--muted); }

  .nav-sub {
    margin: 4px 4px 4px 17px;
    padding-left: 10px;
    gap: 3px;
    border-left: 2px solid rgba(59,130,246,.34);
  }
  #ng-settings .nav-sub { border-left-color: var(--border-strong); }
  .nav-sub-btn {
    position: relative;
    padding: 7px 10px;
    border-radius: 8px;
    font-size: 12.5px;
    font-weight: 560;
    color: var(--muted);
    transition: background-color .13s ease, color .13s ease;
  }
  .nav-sub-btn:hover { background: var(--card2); color: var(--text-strong); }
  .nav-sub-btn.active {
    background: rgba(59,130,246,.14);
    color: var(--accent-text);
    border-color: rgba(59,130,246,.30);
    font-weight: 650;
  }

  .side-footer {
    margin-top: auto;
    padding: 12px;
    border-top: none;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 13px;
    gap: 7px;
    font-size: 11.5px;
    line-height: 1.4;
  }
  .side-footer #sideSession, .side-footer #sideStrategy {
    color: var(--muted);
    font-family: ui-monospace, "SF Mono", Menlo, monospace;
    font-size: 11px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .side-footer #sideDaemonBtn { width: 100%; padding: 8px 12px; font-size: 12.5px; margin-top: 2px; }

</style>
</head>
<body>
<aside>
  <div class="brand"><div class="brand-logo">📈</div><div class="brand-text"><strong>AgentTradeHarness</strong><span>AI Paper Desk &amp; Research Workbench</span></div></div>

  <div class="nav-cat"><span>⚡ Active Trading</span><span class="nav-cat-badge trade">Short-Term</span></div>

  <div class="nav-group open" id="ng-overview">
    <button class="nav-btn active" data-tab="overview" aria-expanded="true" onclick="openSubView('overview','positions', this, true)">
      <span class="nav-btn-main"><span class="nav-ico">📊</span><span class="nav-lbl">Trading Desk</span></span>
      <span class="nav-meta" title="Expand / collapse 2 sub-views" onclick="toggleNavGroup(event, 'overview')"><span>2</span><svg class="nav-chev-svg" viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path d="M6 3.5L10.5 8L6 12.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
    </button>
    <div class="nav-sub">
      <button class="nav-sub-btn active" data-sub="overview:positions" onclick="openSubView('overview','positions', this)">📌 Positions &amp; Tools</button>
      <button class="nav-sub-btn" data-sub="overview:watchdogs" onclick="openSubView('overview','watchdogs', this)">🔔 Watchdogs &amp; Quick Dive</button>
    </div>
  </div>

  <div class="nav-group" id="ng-scanner">
    <button class="nav-btn" data-tab="scanner" aria-expanded="false" onclick="openSubView('scanner','opportunities', this, true)" data-tip="Find Intraday scalps, Short/Medium Swing setups, Institutional 9-Agent Desk, and Strategy Backtests.">
      <span class="nav-btn-main"><span class="nav-ico">🚀</span><span class="nav-lbl">Trade Opportunities</span></span>
      <span class="nav-meta" title="Expand / collapse 4 sub-views" onclick="toggleNavGroup(event, 'scanner')"><span>4</span><svg class="nav-chev-svg" viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path d="M6 3.5L10.5 8L6 12.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
    </button>
    <div class="nav-sub">
      <button class="nav-sub-btn" data-sub="scanner:opportunities" onclick="openSubView('scanner','opportunities', this)">⚡ Intraday &amp; Swing Scanner</button>
      <button class="nav-sub-btn" data-sub="scanner:orderblocks" onclick="openSubView('scanner','orderblocks', this)">🧱 Order Blocks &amp; Flow</button>
      <button class="nav-sub-btn" data-sub="scanner:desk" onclick="openSubView('scanner','desk', this)">🏛️ Institutional 9-Agent Desk</button>
      <button class="nav-sub-btn" data-sub="scanner:backtest" onclick="openSubView('scanner','backtest', this)">🧪 Rebalance &amp; Backtest</button>
    </div>
  </div>

  <button class="nav-btn" data-tab="decision" onclick="openTab('decision', this)" data-tip="Interactive NSE candlestick chart with overlays, Bar Replay, and AI stock Q&amp;A.">
    <span class="nav-btn-main"><span class="nav-ico">📈</span><span class="nav-lbl">Chart &amp; Ticker Dive</span></span>
  </button>

  <div class="nav-cat"><span>🏛️ Long-Term Investing</span><span class="nav-cat-badge invest">Wealth</span></div>

  <button class="nav-btn" data-tab="portfolio" data-cat="invest" onclick="openTab('portfolio', this)" data-tip="Full Indian equity, mutual fund, US &amp; gold portfolio advisory, tax X-Ray, and buy-more ideas.">
    <span class="nav-btn-main"><span class="nav-ico">💼</span><span class="nav-lbl">Portfolio Advisory</span></span>
  </button>

  <button class="nav-btn" data-tab="longterm" data-cat="invest" onclick="openSubView('scanner','longterm', this)" data-tip="Multi-year quality compounders &amp; DCF/moat opportunities for long-term wealth building.">
    <span class="nav-btn-main"><span class="nav-ico">🌱</span><span class="nav-lbl">Long-Term Compounders</span></span>
  </button>

  <button class="nav-btn" data-tab="compare" data-cat="invest" onclick="openTab('compare', this)" data-tip="Side-by-side fundamental &amp; valuation comparison across 2 to 4 NSE stocks.">
    <span class="nav-btn-main"><span class="nav-ico">⚔️</span><span class="nav-lbl">Head-to-Head Compare</span></span>
  </button>

  <button class="nav-btn" data-tab="playbooks" data-cat="invest" onclick="openTab('playbooks', this)" data-tip="Institutional Wall Street research memos (DCF, Earnings, Moat, Sector &amp; Risk Playbooks).">
    <span class="nav-btn-main"><span class="nav-ico">🏛️</span><span class="nav-lbl">Research Playbooks</span></span>
  </button>

  <div class="nav-cat"><span>⚙️ System &amp; Config</span><span class="nav-cat-badge sys">Setup</span></div>

  <div class="nav-group" id="ng-settings">
    <button class="nav-btn" data-tab="settings" data-cat="sys" aria-expanded="false" onclick="openSubView('settings','st-broker', this, true)">
      <span class="nav-btn-main"><span class="nav-ico">⚙️</span><span class="nav-lbl">Settings &amp; Connections</span></span>
      <span class="nav-meta" title="Expand / collapse 4 sub-views" onclick="toggleNavGroup(event, 'settings')"><span>4</span><svg class="nav-chev-svg" viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path d="M6 3.5L10.5 8L6 12.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
    </button>
    <div class="nav-sub">
      <button class="nav-sub-btn" data-sub="settings:st-broker" onclick="openSubView('settings','st-broker', this)">🏦 Mode, Capital &amp; Broker</button>
      <button class="nav-sub-btn" data-sub="settings:st-strategy" onclick="openSubView('settings','st-strategy', this)">📈 Strategy &amp; Exits</button>
      <button class="nav-sub-btn" data-sub="settings:st-risk" onclick="openSubView('settings','st-risk', this)">🛡️ Risk, SEBI &amp; Taxes</button>
      <button class="nav-sub-btn" data-sub="settings:st-connect" onclick="openSubView('settings','st-connect', this)">🔌 Telegram, AI &amp; Watchlist</button>
    </div>
  </div>

  <button class="nav-btn" data-tab="help" data-cat="sys" onclick="openTab('help', this)">
    <span class="nav-btn-main"><span class="nav-ico">❓</span><span class="nav-lbl">Help &amp; Learn 101</span></span>
  </button>

  <div class="side-footer">
    <div id="sideSession">Session: --</div>
    <div id="sideStrategy">Strategy: --</div>
    <button class="btn green sm" id="sideDaemonBtn" onclick="toggleDaemon()">Start Market Advisor</button>
    <div class="side-disclaimer" style="font-size:10px;line-height:1.35;color:var(--muted);border-top:1px solid var(--border);padding-top:6px;margin-top:2px">Educational &amp; paper-trading workbench only. Not a SEBI-registered IA/RA or empaneled Algo Provider. <a href="#" onclick="openComplianceModal(true);return false;" style="color:var(--accent-text);text-decoration:underline">Disclaimer &amp; Privacy</a></div>
  </div>
</aside>

<main>
  <div class="topbar">
    <div>
      <div style="font-size:20px;font-weight:700;color:var(--text-strong)" id="pageTitle">Overview &amp; Portfolio</div>
      <div class="sub" id="sessionLine">Connecting to local engine...</div>
    </div>
    <div class="pills">
      <span class="pill clickable" id="modeBadge" data-tip="PAPER_ONLY uses simulated money — zero real orders are placed. Click to configure in Settings." onclick="jumpToSettings('st-broker')">PAPER_ONLY</span>
      <span class="pill clickable" id="daemonBadge" data-tip="Background helper that watches markets, checks your stop-losses, and sends Telegram alerts automatically. Click to turn on or off." onclick="toggleDaemon()">Advisor Daemon: OFF</span>
      <span class="pill clickable" id="tgBadge" data-tip="Connect your Telegram bot so you can get alerts and tap buttons from your phone. Click to set up." onclick="jumpToSettings('st-connect', 'tgToken')">Telegram: --</span>
      <span class="pill clickable" id="llmBadge" data-tip="Your AI analyst (Local AI Server or Cloud API like OpenAI, Claude, Grok, Gemini). Click to switch models or speed." onclick="toggleLlmPopover(event)">AI Analyst: --</span>
      <button class="btn ghost sm" id="agentConnectBtn" onclick="openAgentConnectModal()" data-tip="Connect Claude, Gemini, ChatGPT, Grok, Cursor, or LM Studio via MCP / OpenAPI 3.1">🤖 Connect Agents</button>
      <button class="btn ghost sm" id="helpQuickBtn" onclick="openTab('help')" data-tip="Interactive Help, Stock Market 101, Risk Calculator &amp; FAQs">❓ Help</button>
      <button class="btn ghost sm" id="themeToggleBtn" onclick="cycleTheme()" data-tip="Follows your Mac's Light/Dark setting by default. Click to switch between Auto, Light, and Dark.">🌗 Auto</button>
      <button class="btn ghost sm" id="refreshBtn" onclick="refreshState(this)">↻ Refresh</button>
    </div>
  </div>
  <div class="conn-banner" id="connBanner">
    <span id="connBannerMsg">Lost connection to local AgentTradeHarness server.</span>
    <button class="btn sm red" onclick="refreshState()">↻ Reconnect Now</button>
  </div>
  <div class="llm-pop" id="llmPopover" onclick="event.stopPropagation()">
    <div class="llm-pop-hdr">
      <h3>⚡ AI Analyst &amp; Reasoning Effort</h3>
      <button class="btn ghost sm" style="padding:3px 8px" onclick="closeLlmPopover()">✕</button>
    </div>
    <div class="sub" id="llmPopStatus" style="margin-bottom:10px">Loading available models...</div>
    <div class="field">
      <label id="popLlmModelLabel">Active AI Model</label>
      <select id="popLlmModel"></select>
    </div>
    <div class="fgrid" style="grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px">
      <div class="field" style="margin-bottom:0">
        <label>Reasoning Effort</label>
        <select id="popLlmEffort">
          <option value="default">Model Default</option>
          <option value="off">Off (Fastest)</option>
          <option value="low">Low</option>
          <option value="medium">Medium</option>
          <option value="high">High (Deep)</option>
        </select>
      </div>
      <div class="field" id="popLlmCtxWrap" style="margin-bottom:0">
        <label>Load Context</label>
        <select id="popLlmCtx">
          <option value="16384">16K tokens</option>
          <option value="32768" selected>32K tokens</option>
          <option value="65536">64K tokens</option>
          <option value="131072">128K tokens</option>
        </select>
      </div>
    </div>
    <div class="row" style="gap:6px">
      <button class="btn green sm" id="popApplyBtn" onclick="applyQuickLlmUI(this)">⚡ Apply &amp; Load</button>
      <button class="btn ghost sm" id="popUnloadBtn" onclick="unloadActiveLlmUI(this)">⏹ Unload</button>
      <button class="btn ghost sm" onclick="loadLlmModelsUI(true)">↻ Refresh</button>
      <button class="btn ghost sm" onclick="closeLlmPopover();jumpToSettings('st-connect','cfg_llm_provider')">⚙️ Settings</button>
    </div>
    <div id="llmPopMsg" style="display:none;margin-top:8px"></div>
  </div>

  <!-- TAB 1: OVERVIEW -->
  <section id="tab-overview" class="tab active">
    <div class="kpis" data-ov-view="positions">
      <div class="card" style="margin:0">
        <div class="sub sub-inline">Available Active Cash <span class="help-tip" tabindex="0" data-tip="Money free to buy new stocks right now. Any cash reserved for waiting LIMIT buy orders is already subtracted.">?</span></div>
        <div class="kpi-val num" id="cashKpi">₹--</div>
        <div class="sub" id="modeSub">100% Active Capital</div>
      </div>
      <div class="card kpi-clickable" id="posKpiCard" style="margin:0" onclick="scrollToPositions()" title="Click to jump to your Open Positions &amp; Pending Orders">
        <div class="sub sub-inline">Open Positions <span class="help-tip" tabindex="0" onclick="event.stopPropagation()" data-tip="Stocks you currently hold in your trading book. Click this card to jump straight to them, check live P&amp;L, or close a position.">?</span></div>
        <div class="kpi-val num" id="posCountKpi">0</div>
        <div class="sub" id="pendSub">Pending LIMITs: 0</div>
        <div class="kpi-cue">View &amp; manage below ↓</div>
      </div>
      <div class="card" style="margin:0">
        <div class="sub sub-inline">Active Strategy <span class="help-tip" tabindex="0" data-tip="The rulebook the advisor uses to pick buys and exits. Dual-Factor combines strong price momentum with quality fundamentals.">?</span></div>
        <div class="kpi-val" style="font-size:18px;margin-top:8px" id="stratKpi">--</div>
        <div class="sub">Dual-Factor 5Y: +54.7% post-tax</div>
      </div>
    </div>

    <div class="card" id="positionsCard" data-ov-view="positions">
      <div class="row" style="justify-content:space-between;align-items:flex-start;margin-bottom:10px">
        <div>
          <h2 style="margin:0 0 4px">Open Positions &amp; Pending Orders <span class="help-tip" tabindex="0" data-tip="Your active stock holdings and queued buy orders. Every position has an automatic safety stop-loss and profit target.">?</span></h2>
          <div class="sub">Everything you currently hold or have queued to buy. Inspect any stock or close / cancel in one click.</div>
        </div>
        <span class="pill info" id="posSummaryPill">0 Open • 0 Pending</span>
      </div>
      <div class="pb-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Stock</th>
              <th>Qty</th>
              <th>Avg Buy <span class="help-tip" tabindex="0" data-tip="The average price paid per share when this trade opened.">?</span></th>
              <th>Last Price &amp; P&amp;L <span class="help-tip" tabindex="0" data-tip="Latest cached NSE price and your current profit or loss (in ₹ and %).">?</span></th>
              <th>Stop-Loss &amp; Cushion <span class="help-tip" tabindex="0" data-tip="Your automatic safety floor. If price drops here, the trade exits to limit loss. Cushion shows how far price is above it.">?</span></th>
              <th>Target <span class="help-tip" tabindex="0" data-tip="Your planned profit-taking price.">?</span></th>
              <th>Status <span class="help-tip" tabindex="0" data-tip="Initial Stop = starting safety net. Breakeven = stop moved to buy price (risk-free). Trailing = stop moved up to lock in profits.">?</span></th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody id="posBody"><tr><td colspan="8" class="sub">No open positions yet. Run a scan or click <b>⚡ Run Paper Step</b> to find setups.</td></tr></tbody>
        </table>
      </div>
      <div class="pending-box" id="pendingOrdersWrap" style="display:none">
        <div class="pending-head">
          <span class="pending-title">⏳ Pending LIMIT Buy Orders <span class="help-tip" tabindex="0" data-tip="Buy orders waiting for a stock to reach your chosen limit price. You never overpay — if price doesn't come to you, it expires safely.">?</span></span>
          <span class="sub" id="pendingCountNote">0 waiting</span>
        </div>
        <div class="pb-table-wrap">
          <table>
            <thead>
              <tr><th>Stock</th><th>Qty</th><th>Limit ₹</th><th>Stop / Target ₹</th><th>Status</th><th>Action</th></tr>
            </thead>
            <tbody id="pendingBody"></tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="card" data-ov-view="positions">
      <h2>One-Click Market &amp; Portfolio Tools <span class="help-tip" tabindex="0" data-tip="Quick everyday actions. Hover over any button to see what it does in plain English.">?</span></h2>
      <div class="row">
        <button class="btn green sm" id="mainDaemonBtn" onclick="toggleDaemon(this)" data-tip="Starts or stops the background assistant that watches the market and sends Telegram alerts.">▶ Start Market Advisor</button>
        <button class="btn sm" onclick="openTab('scanner'); runMultiHorizonScan()" data-tip="Opens Trade Opportunities and scans the NSE for Intraday scalps plus Short, Medium, and Long-term stock ideas.">🚀 Find Trade Opportunities</button>
        <button class="btn ghost sm" onclick="runOverviewTool('/api/portfolio/xray', 'Portfolio X-Ray & Tax', this)" data-tip="Checks sector balance, risk, and Indian STCG/LTCG tax impact on your holdings.">🩺 Portfolio X-Ray &amp; Tax</button>
        <button class="btn ghost sm" onclick="runOverviewTool('/api/nse-mcp/breadth', 'NSE Official Breadth & Movers', this)" data-tip="Shows how many NSE stocks are rising vs falling right now — a quick gauge of market mood.">🇮🇳 NSE Official Breadth</button>
        <button class="btn ghost sm" onclick="runOverviewTool('/api/action/paper-step', 'Paper Trading Step', this)" data-tip="Runs one practice-trading cycle: checks waiting LIMIT orders, stop-losses, targets, and new setups.">⚡ Run Paper Step</button>
        <button class="btn ghost sm" onclick="runOverviewTool('/api/action/reconcile', 'Broker Reconciliation', this)" data-tip="Compares local holdings with your broker to make sure nothing is out of sync.">🔄 Reconcile Broker</button>
        <button class="btn ghost sm" onclick="postAction('/api/action/telegram-test', {}, this)" data-tip="Sends a quick test message to your Telegram bot to confirm alerts are working.">✈️ Ping Telegram</button>
      </div>
      <div id="quickPanel" class="res-panel" style="display:none"></div>
    </div>

    <div class="card" data-ov-view="watchdogs">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <h2 style="margin:0">Quick Ticker Deep Dive (Click Any Stock) <span class="help-tip" tabindex="0" data-tip="Click any stock pill to open its full analysis room — fundamentals, technicals, risk score, and AI Q&amp;A.">?</span></h2>
        <input id="wlFilterInput" autocomplete="off" placeholder="Search ticker, company, or sector..." style="width:240px;margin:0;padding:6px 10px;font-size:12.5px" oninput="renderWatchlistPills()" />
      </div>
      <div class="row" id="watchlistPills"></div>
    </div>

    <div class="card" data-ov-view="watchdogs">
      <h2>Custom Price &amp; RSI Watchdogs (Live Telegram Alerts) <span class="help-tip" tabindex="0" data-tip="Personal price or momentum (RSI) alarms. Whenever a stock crosses your number, you get an instant Telegram alert.">?</span></h2>
      <div class="row" style="margin-bottom:10px">
        <div style="width:165px"><input id="wdSym" autocomplete="off" placeholder="Ticker (e.g. INFY)" style="margin:0" /></div>
        <div style="width:110px"><select id="wdMetric" style="margin:0"><option value="price">Price (₹)</option><option value="rsi">RSI (14)</option></select></div>
        <div style="width:80px"><select id="wdOp" style="margin:0"><option value="<=">&lt;=</option><option value=">=">&gt;=</option><option value="<">&lt;</option><option value=">">&gt;</option></select></div>
        <div style="width:120px"><input id="wdThr" type="number" step="0.05" placeholder="Threshold" style="margin:0" /></div>
        <div style="flex:1;min-width:140px"><input id="wdNote" placeholder="Optional note (e.g. Support zone)" style="margin:0" /></div>
        <button class="btn" onclick="addWatchdog()">🔔 Add Watchdog</button>
      </div>
      <table>
        <thead><tr><th>Symbol</th><th>Condition</th><th>Note</th><th>Status</th><th>Action</th></tr></thead>
        <tbody id="wdBody"><tr><td colspan="5" class="sub">No custom watchdogs configured yet.</td></tr></tbody>
      </table>
    </div>
  </section>

  <!-- TAB 2: TICKER DECISION ROOM -->
  <section id="tab-decision" class="tab">
    <div class="card">
      <h2>Select Ticker for Live Investment Decision Room</h2>
      <div class="row">
        <div style="flex:1;min-width:200px"><input id="ddSymbol" autocomplete="off" placeholder="Type NSE ticker or company (e.g. INFY, Infosys, TRENT, M&M)..." style="margin:0" /></div>
        <button class="btn" id="ddRunBtn" onclick="startDeepDive(this)">🔎 Run Full Deep Dive</button>
        <button class="btn ghost" onclick="clearDeepDiveChat()">Reset Thread</button>
      </div>
      <div class="row" style="margin-top:10px" id="ddQuickPills"></div>
    </div>

    <div class="card chart-card" id="ddChartCard" style="display:none">
      <div class="chart-toolbar">
        <div class="chart-grp">
          <h2 style="margin:0" id="ddChartTitle">📈 Interactive NSE Chart</h2>
          <span class="help-tip" tabindex="0" data-tip="Interactive candlestick chart powered by live NSE data. Drag to pan, scroll to zoom, toggle EMA/Bollinger/RSI overlays, or use Bar Replay to practice setups bar-by-bar.">?</span>
        </div>
        <div class="chart-grp">
          <button class="chart-pill on" id="ctf_1d" onclick="switchChartTf('1d')">1D</button>
          <button class="chart-pill" id="ctf_15m" onclick="switchChartTf('15m')">15m</button>
          <button class="chart-pill" id="ctf_5m" onclick="switchChartTf('5m')">5m</button>
          <span style="width:1px;height:16px;background:var(--border);margin:0 2px"></span>
          <button class="chart-pill on" id="cind_ema" onclick="toggleChartInd('ema')" data-tip="20 &amp; 50-period Exponential Moving Averages to spot trend direction.">EMA 20/50</button>
          <button class="chart-pill" id="cind_bb" onclick="toggleChartInd('bb')" data-tip="Bollinger Bands (20, 2) showing volatility envelope and breakout zones.">BB</button>
          <button class="chart-pill on" id="cind_trend" onclick="toggleChartInd('trend')" data-tip="SMA 200 on Daily charts (long-term trend) or Session VWAP on 5m/15m intraday charts.">SMA200/VWAP</button>
          <button class="chart-pill on" id="cind_rsi" onclick="toggleChartInd('rsi')" data-tip="Relative Strength Index (14). Above 70 = stretched/overbought, below 30 = oversold.">RSI 14</button>
          <span style="width:1px;height:16px;background:var(--border);margin:0 2px"></span>
          <button class="chart-pill" onclick="NSEChart.zoom(0.75)" title="Zoom In">＋</button>
          <button class="chart-pill" onclick="NSEChart.zoom(1.3)" title="Zoom Out">－</button>
          <button class="chart-pill" onclick="NSEChart.resetView()" title="Reset View">↺</button>
          <button class="chart-pill" id="cReplayToggle" onclick="NSEChart.toggleReplay()" data-tip="Hide recent candles and play the chart forward bar-by-bar to practice reading setups.">⏮ Replay</button>
        </div>
      </div>
      <div class="replay-bar" id="chartReplayBar">
        <span><b>⏮ Bar Replay Mode</b> — <span id="replayPosLabel">Bar 0 / 0</span> (click chart to jump, or step forward)</span>
        <div class="chart-grp">
          <button class="btn sm" id="replayPlayBtn" onclick="NSEChart.toggleReplayPlay()">▶ Play</button>
          <button class="btn ghost sm" onclick="NSEChart.stepReplay(1)">⏭ Step +1</button>
          <button class="btn ghost sm" id="replaySpeedBtn" onclick="NSEChart.cycleReplaySpeed()">1×</button>
          <button class="btn danger-ghost sm" onclick="NSEChart.toggleReplay(false)">✕ Exit Replay</button>
        </div>
      </div>
      <div class="chart-ohlc" id="chartOhlcBar">Hover over any candle to inspect OHLC, Volume &amp; Indicators...</div>
      <div class="chart-wrap"><canvas id="nseChartCanvas"></canvas></div>
    </div>

    <div id="ddMetricsWrap" style="display:none">
      <div class="kpis" id="ddMetricTiles"></div>
      <div class="card" id="ddAutoInstCard" style="display:none">
        <div class="row" style="justify-content:space-between;align-items:center">
          <div>
            <h2 style="margin:0">🏛️ Auto-Applied Institutional Intelligence</h2>
            <div class="sub">Intrinsic DCF, Systematic Technicals, Pre-Earnings, Statistical Patterns &amp; Risk — applied automatically. Click any card for the full memo.</div>
          </div>
          <span class="pill ok" id="ddConvictionPill">Conviction: —</span>
        </div>
        <div class="auto-inst-grid" id="ddAutoInstGrid"></div>
      </div>
      <div class="card">
        <h2>Quality &amp; Risk Signals</h2>
        <div id="ddFlags"></div>
        <div class="sub" id="ddMetaLine" style="margin-top:8px"></div>
        <div class="row" style="margin-top:10px">
          <button class="btn ghost sm" onclick="startDeepDive()">↻ Refresh Analysis</button>
          <button class="btn ghost sm" onclick="compareCurrentTicker()">⚔️ Compare with Peers</button>
          <button class="btn ghost sm" onclick="prefillWatchdogFromDD()">🔔 Set Price Watchdog</button>
          <button class="btn ghost sm" onclick="jumpToPlaybook('morgan_dcf', CURRENT_DD_SYMBOL)">💰 Intrinsic DCF</button>
          <button class="btn ghost sm" onclick="jumpToPlaybook('jpmorgan_earnings', CURRENT_DD_SYMBOL)">📅 Pre-Earnings</button>
          <button class="btn ghost sm" onclick="jumpToPlaybook('citadel_technical', CURRENT_DD_SYMBOL)">📐 Systematic Quant Technicals</button>
          <button class="btn ghost sm" onclick="jumpToPlaybook('renaissance_patterns', CURRENT_DD_SYMBOL)">🧬 Statistical Quant Patterns</button>
        </div>
      </div>
    </div>

    <div class="card">
      <h2>Live Discussion with Your Financial Advisor (Multi-Turn)</h2>
      <div class="chat-box" id="ddChatBox">
        <div class="msg ai">Pick any NSE ticker above and click <b>Run Full Deep Dive</b>. I'll load live price mechanics, valuation, ROE/growth, debt, earnings proximity, and red flags—then we can debate whether it's worth your capital.</div>
      </div>
      <div class="row" style="margin-bottom:10px">
        <span class="chip" onclick="sendFollowUp('What is the future profitability outlook and competitive moat?')">📈 Future Profitability</span>
        <span class="chip" onclick="sendFollowUp('Give me the toughest Bear Case and what could go wrong in the next 6-12 months.')">🐻 Bear Case &amp; Risks</span>
        <span class="chip" onclick="sendFollowUp('If I want to invest ₹1,00,000 here, suggest a disciplined staggered entry & stop-loss plan.')">🎯 ₹1L Entry Plan</span>
        <span class="chip" onclick="sendFollowUp('Does this stock overlap or correlate too much with my existing portfolio?')">🧩 Portfolio Fit</span>
      </div>
      <div class="row">
        <div style="flex:1"><input id="ddFollowInput" placeholder="Ask a follow-up question about this stock..." style="margin:0" onkeydown="if(event.key==='Enter') sendFollowUp()" /></div>
        <button class="btn" id="ddSendBtn" onclick="sendFollowUp()">Send</button>
      </div>
    </div>
  </section>

  <!-- TAB 3: HEAD-TO-HEAD COMPARE -->
  <section id="tab-compare" class="tab">
    <div class="card">
      <h2>Head-to-Head Stock Showdown (2 to 4 Tickers)</h2>
      <div class="row">
        <div style="flex:1"><input id="cmpInput" autocomplete="off" value="INFY, TCS, HCLTECH" placeholder="Type 2-4 tickers or company names separated by commas (e.g. INFY, TCS, HCLTECH)" style="margin:0" /></div>
        <button class="btn" id="cmpBtn" onclick="runCompare(this)">⚔️ Compare Now</button>
      </div>
      <div class="row" style="margin-top:10px">
        <span class="chip" onclick="document.getElementById('cmpInput').value='INFY, TCS, HCLTECH'; runCompare()">IT Leaders</span>
        <span class="chip" onclick="document.getElementById('cmpInput').value='HDFCBANK, ICICIBANK, SBIN'; runCompare()">Top Banks</span>
        <span class="chip" onclick="document.getElementById('cmpInput').value='M&M, MARUTI, BAJAJ-AUTO'; runCompare()">Auto Leaders</span>
        <span class="chip" onclick="document.getElementById('cmpInput').value='SUNPHARMA, CIPLA, DRREDDY'; runCompare()">Pharma</span>
      </div>
    </div>
    <div class="card" id="cmpResultsCard" style="display:none">
      <h2>Comparison Matrix</h2>
      <div style="overflow-x:auto"><table id="cmpTable"></table></div>
      <div class="msg ai" id="cmpVerdict" style="margin-top:14px;max-width:100%"></div>
    </div>
  </section>

  <!-- TAB 4: SCANNER & BACKTEST -->
  <section id="tab-scanner" class="tab">
    <div class="card" data-sc-view="opportunities">
      <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
        <div>
          <h2 style="margin:0">🚀 Dynamic Multi-Horizon Market Opportunity Scanner</h2>
          <div class="sub">Scans live NSE Official MCP Movers + 127+ liquid NSE stocks across Intraday (5m/15m ORB &amp; VWAP Scalps), Short-Term Swing, Medium-Term Factor Rotation &amp; Long-Term DCF/Moat Compounders — every signal gated by VIX, breadth, earnings blackout &amp; LIMIT+ATR stops.</div>
        </div>
      </div>
      <div class="row" style="flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <select id="mhUniverse" style="width:auto;min-width:250px;margin:0">
          <option value="dynamic">🌐 Dynamic Full NSE (Live Movers + 127+ Liquid)</option>
          <option value="nse_broad">🇮🇳 Broad NSE Liquid (127+ Nifty/Midcaps)</option>
          <option value="watchlist">📋 My Watchlist Only</option>
        </select>
        <select id="mhIntraInterval" style="width:auto;margin:0">
          <option value="5m">⚡ Intraday: 5m Scalps</option>
          <option value="15m">⚡ Intraday: 15m Breakouts</option>
        </select>
        <button class="btn" id="mhScanBtn" onclick="runMultiHorizonScan(this)">🔍 Scan All 4 Horizons</button>
      </div>
      <div class="regime-bar" id="mhRegimeBar">Click <b>Scan All 4 Horizons</b> to discover intraday breakouts/scalps and short/medium/long-term setups across the dynamic NSE universe.</div>
      <div class="row" id="mhHorizonTabs" style="flex-wrap:wrap;gap:6px;margin-top:10px">
        <button class="btn sm" id="mhTab_intraday" onclick="selectHorizonTab('intraday')" data-tip="Same-day quick breakouts &amp; scalps (5m/15m candles). Always closed before market close.">⚡ Intraday Breakouts &amp; Scalps <span id="mhCnt_intraday">(0)</span></button>
        <button class="btn ghost sm" id="mhTab_short_term" onclick="selectHorizonTab('short_term')" data-tip="Multi-day swing setups typically held for a few days to 2–3 weeks.">📈 Short-Term Swing <span id="mhCnt_short_term">(0)</span></button>
        <button class="btn ghost sm" id="mhTab_medium_term" onclick="selectHorizonTab('medium_term')" data-tip="Positional trend leaders built to hold for several weeks to a few months.">🚀 Medium-Term Positional <span id="mhCnt_medium_term">(0)</span></button>
        <button class="btn ghost sm" id="mhTab_long_term" onclick="selectHorizonTab('long_term')" data-tip="High-quality, fundamentally strong compounders suited for 6+ months.">🏛️ Long-Term Compounders <span id="mhCnt_long_term">(0)</span></button>
      </div>
    </div>
    <div id="mhCards" class="grid2" style="margin-bottom:14px"></div>

    <div class="card" data-sc-view="backtest">
      <h2>Active Strategy Rebalance &amp; Backtest</h2>
      <div class="row">
        <button class="btn ghost" id="scanBtn" onclick="runVisualScan(this)">📡 Scan Active Strategy Calls</button>
        <button class="btn ghost" id="btBtn" onclick="runBacktestUI(this)">🧪 Run Full Backtest</button>
      </div>
      <div class="regime-bar" id="scanRegimeLine">Click Scan to evaluate today's Dual-Factor Ensemble leaders and rebalance calls.</div>
      <div id="scanSellsWrap" style="display:none;margin-top:10px"></div>
    </div>
    <div id="scanCards" class="grid2"></div>
    <div class="card" id="btCard" data-sc-view="backtest" style="display:none">
      <h2>Backtest Output</h2>
      <pre id="btOut"></pre>
    </div>
    <!-- __OB_PANEL_SLOT__ -->
    <!-- __DESK_PANEL_SLOT__ -->
  </section>

  <!-- TAB: COMPLETE PORTFOLIO & DAILY ADVISORY (TICKERTAPE MCP) -->
  <section id="tab-portfolio" class="tab">
    <div class="card">
      <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:10px">
        <div>
          <h2 style="margin:0">💼 Complete Portfolio &amp; Daily Advisory (Tickertape MCP)</h2>
          <div class="sub">Pull your full Indian equities, Mutual Funds, US stocks &amp; Gold via Official Tickertape MCP (OAuth 2.1 + PKCE, read-only), deep-analyze every holding with DCF, Systematic Quant Technicals, Fundamental Moat/Risk &amp; live news, and get daily Buy-More calls.</div>
        </div>
        <span class="pill warn" id="ttStatusPill">Tickertape MCP: Checking...</span>
      </div>
      <div class="row" style="flex-wrap:wrap;gap:8px">
        <button class="btn" id="ttConnectBtn" onclick="connectTickertapeMCP(this)">🔗 Connect Tickertape MCP</button>
        <button class="btn green" id="ttSyncBtn" onclick="syncTickertapePortfolio(this)">🔄 Sync Complete Portfolio</button>
        <button class="btn" id="ttAnalyzeBtn" onclick="runDailyPortfolioAdvisory(this)">🧠 Run Daily Deep Advisory</button>
        <button class="btn ghost" id="ttTgBtn" onclick="sendPortfolioAdvisoryTelegram(this)">✈️ Send Brief to Telegram</button>
        <button class="btn ghost sm" id="ttDisconnectBtn" onclick="disconnectTickertapeMCP()" style="display:none">Disconnect</button>
      </div>
      <div class="sub" id="ttMetaLine" style="margin-top:8px">Connect Tickertape MCP (read-only portfolio scope) or import a holdings CSV below to begin.</div>
      <details class="adv" style="margin-top:10px">
        <summary>📄 Import Holdings CSV (Tickertape / Zerodha / Groww Fallback)</summary>
        <div class="sub" style="margin:6px 0">Paste a holdings CSV (columns: Symbol/Ticker, Qty, Avg Price, LTP or Current Value) to load or supplement your portfolio instantly.</div>
        <textarea id="ttCsvInput" rows="4" style="width:100%;background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:8px;font-family:monospace;font-size:12px" placeholder="Symbol,Qty,Avg Price,LTP,Sector&#10;TCS,10,3400,2513,IT&#10;HDFCBANK,25,1520,1640,Banking"></textarea>
        <div class="row" style="margin-top:8px">
          <button class="btn sm" onclick="importHoldingsCSV(this)">📥 Load CSV &amp; Run Deep Advisory</button>
        </div>
      </details>
    </div>

    <div id="ttAdvisoryWrap" style="display:none">
      <div class="kpis" id="ttOverviewKpis"></div>

      <div class="card" id="ttInstRiskCard" style="display:none">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
          <h2 style="margin:0">🛡️ Portfolio-Wide Macro Stress Risk &amp; Strategic Allocation Status</h2>
          <div class="row">
            <button class="btn ghost sm" onclick="jumpToPlaybook('bridgewater_risk', '')">🛡️ Full Macro Stress Test</button>
            <button class="btn ghost sm" onclick="jumpToPlaybook('blackrock_portfolio', '')">🏦 Strategic Allocation Policy</button>
          </div>
        </div>
        <div id="ttInstRiskBody"></div>
      </div>

      <div class="card" id="ttBuyMoreCard">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
          <h2 style="margin:0">🔥 Today's Buy-More Value &amp; News Catalyst Suggestions</h2>
          <span class="sub" id="ttBuyMoreCount">0 calls</span>
        </div>
        <div class="auto-inst-grid" id="ttBuyMoreGrid"></div>
      </div>

      <div class="card">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
          <h2 style="margin:0">🤖 Daily Portfolio Advisory Brief (AI Analyst + Institutional Quant)</h2>
          <span class="sub" id="ttBriefTimestamp"></span>
        </div>
        <div class="pb-report" id="ttDailyBriefBody"></div>
      </div>

      <div class="card">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
          <h2 style="margin:0">📊 Complete Indian Equity Holdings — Deep Institutional Matrix</h2>
          <span class="sub" id="ttEqCount"></span>
        </div>
        <div style="overflow-x:auto">
          <table id="ttEqTable"></table>
        </div>
      </div>

      <div class="card" id="ttOtherAssetsCard" style="display:none">
        <h2 style="margin:0 0 8px">🌐 Mutual Funds, US Equities &amp; Gold / Other Assets</h2>
        <div id="ttOtherAssetsBody"></div>
      </div>
    </div>
  </section>

  <!-- TAB 5: WALL STREET INSTITUTIONAL PLAYBOOKS (01-09) -->
  <section id="tab-playbooks" class="tab">
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <h2 style="margin:0">🏛️ Institutional Research Playbooks (01–09)</h2>
        <span class="sub">Grounded in live NSE data, Screener.in financials &amp; AI Analyst</span>
      </div>
      <div class="pb-grid" id="pbSelectorGrid">
        <div class="sub">Loading institutional playbooks...</div>
      </div>
    </div>

    <div class="card" id="pbFormCard">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <div>
          <div style="font-size:16px;font-weight:700" id="pbActiveTitle">Select a Playbook</div>
          <div class="sub" id="pbActiveSub">Pick any of the 9 institutional frameworks above to configure inputs.</div>
        </div>
        <span class="pb-firm" id="pbActiveFirm">--</span>
      </div>
      <div class="fgrid" id="pbFormFields"></div>
      <div class="row" style="margin-top:6px">
        <button class="btn green" id="pbRunBtn" onclick="runActivePlaybook(this)">🚀 Run Institutional Playbook</button>
        <button class="btn ghost sm" onclick="resetActivePlaybookForm()">↺ Reset Defaults</button>
        <button class="btn ghost sm" id="pbPrefillPosBtn" style="display:none" onclick="prefillMacroStressPositions()">📥 Auto-Fill My Portfolio</button>
      </div>
      <div id="pbErrBox" style="display:none;margin-top:10px"></div>
    </div>

    <div id="pbResultWrap" style="display:none">
      <div class="card">
        <div class="row" style="justify-content:space-between;align-items:flex-start;gap:10px">
          <div>
            <div style="font-size:17px;font-weight:700" id="pbResTitle">Report</div>
            <div class="sub" id="pbResSub">--</div>
          </div>
          <div class="row">
            <span class="pill ok" id="pbResSource">--</span>
            <button class="btn ghost sm" onclick="copyPlaybookReport()">📋 Copy Markdown</button>
            <button class="btn ghost sm" onclick="downloadPlaybookReport()">⬇️ Download .md</button>
          </div>
        </div>
      </div>

      <div class="kpis" id="pbKpis"></div>
      <div id="pbTables"></div>

      <div class="card">
        <h2>Institutional Research Memo</h2>
        <div class="pb-report" id="pbReportBody"></div>
      </div>

      <div class="card">
        <h2>Follow-Up Discussion with Institutional Analyst (Multi-Turn)</h2>
        <div class="chat-box" id="pbChatBox" style="min-height:130px;max-height:300px">
          <div class="msg ai">Report generated. Ask any follow-up question below to stress-test assumptions, adjust sizing, or dig deeper into the numbers.</div>
        </div>
        <div class="row" id="pbFollowChips" style="margin-bottom:10px"></div>
        <div class="row">
          <div style="flex:1"><input id="pbFollowInput" placeholder="Ask a follow-up question on this report..." style="margin:0" onkeydown="if(event.key==='Enter') sendPlaybookFollowUp()" /></div>
          <button class="btn" id="pbFollowBtn" onclick="sendPlaybookFollowUp()">Send</button>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 6: SETTINGS & CONNECTIONS (v26 SEARCHABLE CONFIGURATION STUDIO) -->
  <section id="tab-settings" class="tab">
    <div class="search-bar">
      <input id="settingsSearch" type="search" placeholder="🔍 Search any setting in plain English (e.g. Telegram, capital, stop-loss, Kite, AI, OpenAI, Claude, tax)..." oninput="filterSettings(this.value)" />
      <button class="btn ghost sm" id="advToggleBtn" onclick="toggleAllAdvancedSettings()" data-tip="Switch between Simple View (essential settings only) and All Settings (expands every advanced section).">⚙️ Show All</button>
      <button class="btn ghost sm" onclick="clearSettingsSearch()">Clear</button>
    </div>
    <div class="settings-quickbar">
      <span class="sq-label">Quick find:</span>
      <button class="chip" onclick="quickFindSetting('capital')">💰 Capital</button>
      <button class="chip" onclick="quickFindSetting('Kite')">🔐 Kite Session</button>
      <button class="chip" onclick="quickFindSetting('strategy')">📈 Strategy</button>
      <button class="chip" onclick="quickFindSetting('stop')">🛑 Stop-Loss</button>
      <button class="chip" onclick="quickFindSetting('risk')">🛡️ Risk Limits</button>
      <button class="chip" onclick="quickFindSetting('Telegram')">📲 Telegram</button>
      <button class="chip" onclick="quickFindSetting('AI Analyst')">🧠 AI Model</button>
      <button class="chip" onclick="quickFindSetting('Watchlist')">📋 Watchlist</button>
      <button class="chip" onclick="quickFindSetting('STCG')">🧾 Tax / STCG</button>
      <button class="chip" onclick="quickFindSetting('VIX')">🌊 VIX Brake</button>
    </div>
    <div class="search-meta" id="settingsSearchMeta">
      <span id="settingsSearchCount">0 matching settings</span>
      <button class="btn ghost sm" onclick="clearSettingsSearch()">✕ Clear Search</button>
    </div>
    <div class="settings-hint-strip" id="settingsHintStrip">
      <span>✨ <b>Simple View is active</b> — showing everyday essentials first. Technical &amp; advanced options are neatly tucked into collapsible sections below.</span>
      <button class="btn ghost sm" onclick="toggleAllAdvancedSettings()">Expand Advanced ↓</button>
    </div>
    <div class="subtabs" id="settingsSubtabs">
      <button class="subtab-btn active" onclick="openSettingsTab('st-broker', this)">🏦 Mode, Capital &amp; Broker</button>
      <button class="subtab-btn" onclick="openSettingsTab('st-strategy', this)">📈 Strategy, Rotation &amp; Exits</button>
      <button class="subtab-btn" onclick="openSettingsTab('st-risk', this)">🛡️ Risk, SEBI Caps &amp; Taxes</button>
      <button class="subtab-btn" onclick="openSettingsTab('st-connect', this)">🔌 Telegram, AI, NSE MCP &amp; Watchlist</button>
    </div>

    <!-- SUB-TAB 1: MODE, CAPITAL & BROKER -->
    <div id="st-broker" class="stab active">
      <div class="card">
        <h2>Execution Mode &amp; Capital Allocation</h2>
        <div class="lock-box">
          <b>Safety Lock:</b> In <code>PAPER_ONLY</code> mode, zero real orders ever leave this machine. Even in <code>LIVE</code> mode, real broker orders require <b>Dry Run = OFF</b> and (when armed) environment variable <code>ALLOW_LIVE_ORDERS=YES</code>.
        </div>
        <div class="fgrid">
          <div class="field">
            <label>Trading Mode</label>
            <select id="cfg_mode">
              <option value="PAPER_ONLY">PAPER_ONLY — Virtual Simulation (Safe)</option>
              <option value="LIVE">LIVE — Dual-Key Gated Real Broker Orders</option>
            </select>
            <div class="hint">Switch to LIVE only after verifying Zerodha Kite credentials and static IP.</div>
          </div>
          <div class="field">
            <label>Initial Active Capital (₹ INR)</label>
            <input id="cfg_cap_initial" type="number" min="10000" step="10000" />
            <div class="hint">Dedicated active trading capital used for position sizing (e.g. ₹5,00,000).</div>
          </div>
          <div class="field">
            <label>NSE Product Type</label>
            <select id="cfg_cap_product">
              <option value="CNC">CNC — Cash &amp; Carry (Delivery / Swing)</option>
              <option value="MIS">MIS — Margin Intraday Square-off</option>
            </select>
            <div class="hint">CNC is required for multi-day factor rotation &amp; swing holding.</div>
          </div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h2>Live Broker Safeguards (Zerodha Kite)</h2>
          <div class="fgrid">
            <div class="field">
              <label>Broker Adapter</label>
              <select id="cfg_live_broker">
                <option value="kite">Zerodha Kite Connect (kite)</option>
              </select>
              <div class="hint">Active live execution adapter.</div>
            </div>
            <div class="field">
              <label>Max Single Live Order Cap (₹ INR)</label>
              <input id="cfg_live_max_order" type="number" min="1000" step="5000" />
              <div class="hint">Hard rupee sanity cap per individual live order.</div>
            </div>
            <div class="field">
              <label>API Key Env Variable Name</label>
              <input id="cfg_live_apikey_env" type="text" />
              <div class="hint">Default: <code>KITE_API_KEY</code>.</div>
            </div>
            <div class="field">
              <label>Access Token Env Variable Name</label>
              <input id="cfg_live_token_env" type="text" />
              <div class="hint">Default: <code>KITE_ACCESS_TOKEN</code>.</div>
            </div>
          </div>
          <label class="chk-row"><input type="checkbox" id="cfg_live_dry_run"><div><div class="chk-title">Live Dry-Run Mode (Simulate Orders)</div><div class="hint">Keep ON to test LIVE pipeline without sending orders to Zerodha.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_live_arming"><div><div class="chk-title">Require ALLOW_LIVE_ORDERS=YES Env Arming</div><div class="hint">Dual-key protection against accidental live firing.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_live_gtt"><div><div class="chk-title">Auto-Place Broker GTT SL-LIMIT Stops</div><div class="hint">Immediately arms a broker-side stop-loss after every filled buy.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_live_static_ip"><div><div class="chk-title">Static IP Whitelisted with Broker (SEBI Rule)</div><div class="hint">Enable only after whitelisting your static IP in Kite Developer Console.</div></div></label>
        </div>

        <div class="card">
          <h2>Zerodha Kite Daily Session (Private 0600 Storage)</h2>
          <div class="row" style="margin-bottom:10px">
            <span class="pill" id="kiteStatusPill">Kite Session: Checking...</span>
          </div>
          <div class="field">
            <label>Kite API Key</label>
            <input id="kiteApiKey" type="password" placeholder="Paste Kite API Key..." />
            <div class="hint">Only the last 4 characters are kept in metadata; never written to config.yaml.</div>
          </div>
          <div class="field">
            <label>Today's Kite Access Token</label>
            <input id="kiteAccessToken" type="password" placeholder="Paste today's access_token..." />
            <div class="hint">Zerodha tokens expire daily at 06:00 IST. Stored outside the repository with <code>0600</code> permissions in your OS-native secure app data directory.</div>
          </div>
          <div class="field">
            <label>Zerodha Client / User ID (Optional)</label>
            <input id="kiteUserId" type="text" placeholder="e.g. AB1234" />
          </div>
          <button class="btn" onclick="saveKiteSessionUI()">🔐 Save Daily Kite Session</button>
        </div>
      </div>

      <div class="card">
        <h2>Core-Satellite Allocation &amp; Idle Cash Yield</h2>
        <label class="chk-row"><input type="checkbox" id="cfg_cs_enabled"><div><div class="chk-title">Enable Core-Satellite Split</div><div class="hint">OFF = 100% dedicated active capital (recommended if you manage long-term NIFTYBEES separately).</div></div></label>
        <div class="fgrid">
          <div class="field">
            <label>Benchmark / Core ETF Symbol</label>
            <input id="cfg_cs_symbol" autocomplete="off" type="text" />
            <div class="hint">Used for EMA200 market regime filter (default <code>NIFTYBEES.NS</code>).</div>
          </div>
          <div class="field">
            <label>Core Allocation (%)</label>
            <input id="cfg_cs_alloc" type="number" min="0" max="95" step="5" />
            <div class="hint">Only applied when Core-Satellite Split is enabled.</div>
          </div>
          <div class="field">
            <label>Idle Cash Liquid Yield (% p.a.)</label>
            <input id="cfg_cs_yield" type="number" min="0" max="15" step="0.1" />
            <div class="hint">Annualized LIQUIDBEES / TREPS yield credited to idle cash in backtests.</div>
          </div>
        </div>
        <label class="chk-row"><input type="checkbox" id="cfg_cs_tg_enabled"><div><div class="chk-title">Enable Core Trend Guard</div><div class="hint">Steps Core ETF to cash when below its EMA (OFF = tax-optimal LTCG compounding).</div></div></label>
        <div class="fgrid">
          <div class="field">
            <label>Core Trend Guard EMA Period (bars)</label>
            <input id="cfg_cs_tg_ema" type="number" min="20" max="300" step="1" />
          </div>
          <div class="field">
            <label>Core Trend Guard Hysteresis Band (%)</label>
            <input id="cfg_cs_tg_hyst" type="number" min="0" max="10" step="0.1" />
            <div class="hint">Buffer band around EMA to avoid whipsaw churn.</div>
          </div>
        </div>
      </div>
    </div>

    <!-- SUB-TAB 2: STRATEGY, ROTATION & EXITS -->
    <div id="st-strategy" class="stab">
      <div class="card">
        <h2>Active Strategy &amp; Factor Rotation Parameters</h2>
        <div class="fgrid">
          <div class="field">
            <label>Active Trading Strategy</label>
            <select id="cfg_strat_active">
              <option value="dual_factor_ensemble">dual_factor_ensemble — 50% Momentum + 50% Low-Vol (Default)</option>
              <option value="monthly_momentum">monthly_momentum — Pure Monthly Momentum</option>
              <option value="low_vol_trend">low_vol_trend — Smooth Low-Volatility Trend</option>
              <option value="auto_regime">auto_regime — Legacy ADX Auto-Regime Swing</option>
              <option value="ema_rsi_trend">ema_rsi_trend — Legacy EMA+RSI Trend Swing</option>
              <option value="bb_mean_reversion">bb_mean_reversion — Legacy Bollinger Mean Reversion</option>
            </select>
            <div class="hint">Dual-Factor Ensemble delivered the highest risk-adjusted post-tax 5Y return.</div>
          </div>
          <div class="field">
            <label>Minimum Market Breadth (%)</label>
            <input id="cfg_strat_breadth" type="number" min="0" max="100" step="1" />
            <div class="hint">Pause new long entries if fewer than this % of watchlist stocks are above slow EMA.</div>
          </div>
        </div>
        <div class="fgrid">
          <div class="field"><label>Rotation Top-N Leaders (per sleeve)</label><input id="cfg_rot_topn" type="number" min="1" max="20" step="1" /><div class="hint">Number of top-ranked stocks held per factor sleeve.</div></div>
          <div class="field"><label>Hysteresis Hold Buffer (Rank)</label><input id="cfg_rot_buf" type="number" min="1" max="30" step="1" /><div class="hint">Keep an existing holding until its rank falls outside Top-K (slashes STCG &amp; churn).</div></div>
          <div class="field"><label>Rebalance Interval (Trading Bars)</label><input id="cfg_rot_rebal" type="number" min="1" max="126" step="1" /><div class="hint">21 bars ≈ 1 monthly NSE rebalance cycle.</div></div>
          <div class="field"><label>Benchmark Regime Filter EMA (Bars)</label><input id="cfg_rot_ema" type="number" min="20" max="300" step="1" /><div class="hint">Step to 100% cash when NIFTYBEES closes below this EMA (default 200).</div></div>
          <div class="field"><label>Momentum Catastrophe Stop (%)</label><input id="cfg_rot_mom_sl" type="number" min="2" max="50" step="0.5" /><div class="hint">Wide broker GTT catastrophe stop for Momentum sleeve.</div></div>
          <div class="field"><label>Low-Vol Catastrophe Stop (%)</label><input id="cfg_rot_lv_sl" type="number" min="2" max="50" step="0.5" /><div class="hint">Catastrophe GTT stop for Low-Vol Trend sleeve.</div></div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h2>India VIX Volatility Regime Brake</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_vix_en"><div><div class="chk-title">Enable India VIX Brake</div><div class="hint">Automatically scales down or halts new entries during volatility spikes.</div></div></label>
          <div class="fgrid">
            <div class="field"><label>VIX Symbol</label><input id="cfg_vix_sym" type="text" /><div class="hint">Default <code>^INDIAVIX</code>.</div></div>
            <div class="field"><label>Caution Threshold (0.5x Size)</label><input id="cfg_vix_caut" type="number" min="5" max="80" step="0.5" /><div class="hint">Halve new-trade risk when VIX ≥ this level.</div></div>
            <div class="field"><label>Halt Threshold (0.0x Pause)</label><input id="cfg_vix_halt" type="number" min="8" max="100" step="0.5" /><div class="hint">Pause all new active entries when VIX ≥ this level.</div></div>
          </div>
        </div>

        <div class="card">
          <h2>Relative Strength (RS) Leader Filter</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_rs_en"><div><div class="chk-title">Enable Cross-Sectional RS Filter</div><div class="hint">Restricts swing entries to top-ranked 3M/6M momentum leaders.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_rs_vol"><div><div class="chk-title">Volatility-Adjusted (Sharpe-Momentum)</div><div class="hint">Divides RS by 63-day annualized volatility to favor smooth trends.</div></div></label>
          <div class="fgrid">
            <div class="field"><label>RS Top-N Cutoff</label><input id="cfg_rs_topn" type="number" min="1" max="50" step="1" /><div class="hint">Only enter signals ranked inside Top-N.</div></div>
            <div class="field"><label>Minimum Blended RS Score</label><input id="cfg_rs_min" type="number" step="0.1" /><div class="hint">0.0 requires positive blended 3M/6M return.</div></div>
          </div>
        </div>
      </div>

      <div class="card">
        <h2>Position Exits, Trailing Stops &amp; Cooldown</h2>
        <div class="fgrid">
          <div class="field"><label>Breakeven Trigger (R-multiple)</label><input id="cfg_ex_be_r" type="number" min="0.2" max="10" step="0.05" /><div class="hint">Move stop to breakeven once profit hits +R (e.g. 1.0R).</div></div>
          <div class="field"><label>Breakeven Net Buffer (%)</label><input id="cfg_ex_be_buf" type="number" min="0" max="5" step="0.02" /><div class="hint">Covers STT + brokerage + stamp duty (+0.32% CNC).</div></div>
          <div class="field"><label>Trailing Stop Trigger (R-multiple)</label><input id="cfg_ex_tr_r" type="number" min="0.3" max="10" step="0.05" /><div class="hint">Activate ATR trailing stop at this R profit.</div></div>
          <div class="field"><label>Trailing Stop Distance (× ATR)</label><input id="cfg_ex_tr_atr" type="number" min="0.5" max="6" step="0.05" /><div class="hint">Trail N × ATR below highest high since entry.</div></div>
          <div class="field"><label>Max Hold Time-Stop (Bars)</label><input id="cfg_ex_max_hold" type="number" min="1" max="365" step="1" /><div class="hint">Free stagnant capital after N trading bars.</div></div>
          <div class="field"><label>Post-Stop Cooldown (Bars)</label><input id="cfg_ex_cool" type="number" min="0" max="60" step="1" /><div class="hint">Wait N bars before re-entering a stopped-out ticker.</div></div>
        </div>
        <label class="chk-row"><input type="checkbox" id="cfg_ex_tb"><div><div class="chk-title">Exit Immediately on EMA Trend Breakdown</div><div class="hint">If ON, exits early when price breaks below fast/slow EMA before hitting stop.</div></div></label>

        <details class="adv">
          <summary>⚙️ Advanced: Legacy Swing Tuning (EMA-RSI Trend, Bollinger Mean Reversion &amp; ADX Regime)</summary>
          <div class="sub" style="margin-bottom:8px"><b>EMA-RSI Trend Parameters</b></div>
          <div class="fgrid">
            <div class="field"><label>Fast EMA</label><input id="cfg_er_fast" type="number" min="2" max="100" /></div>
            <div class="field"><label>Slow EMA</label><input id="cfg_er_slow" type="number" min="5" max="200" /></div>
            <div class="field"><label>Long EMA</label><input id="cfg_er_long" type="number" min="20" max="400" /></div>
            <div class="field"><label>RSI Period</label><input id="cfg_er_rsip" type="number" min="2" max="50" /></div>
            <div class="field"><label>RSI Entry Min</label><input id="cfg_er_rmin" type="number" step="0.5" /></div>
            <div class="field"><label>RSI Entry Max</label><input id="cfg_er_rmax" type="number" step="0.5" /></div>
            <div class="field"><label>ATR Period</label><input id="cfg_er_atrp" type="number" min="2" max="50" /></div>
            <div class="field"><label>ATR Stop Mult</label><input id="cfg_er_atrm" type="number" step="0.1" /></div>
            <div class="field"><label>Target R:R Ratio</label><input id="cfg_er_rr" type="number" step="0.1" /></div>
            <div class="field"><label>Min Volume Ratio</label><input id="cfg_er_vol" type="number" step="0.05" /></div>
            <div class="field"><label>Min EMA Separation (%)</label><input id="cfg_er_sep" type="number" step="0.1" /></div>
            <div class="field"><label>Min Slow Slope 20b (%)</label><input id="cfg_er_slope" type="number" step="0.1" /></div>
            <div class="field"><label>Max Extension (× ATR)</label><input id="cfg_er_ext" type="number" step="0.1" /></div>
          </div>
          <label class="chk-row"><input type="checkbox" id="cfg_er_reqlong"><div><div class="chk-title">Require Long EMA Secular Uptrend (Close &gt; Long EMA)</div></div></label>

          <div class="sub" style="margin:12px 0 8px"><b>Bollinger Mean Reversion &amp; ADX Regime Parameters</b></div>
          <div class="fgrid">
            <div class="field"><label>BB Period</label><input id="cfg_bb_per" type="number" min="5" max="100" /></div>
            <div class="field"><label>BB Std Dev</label><input id="cfg_bb_std" type="number" step="0.1" /></div>
            <div class="field"><label>BB RSI Period</label><input id="cfg_bb_rsip" type="number" min="2" max="50" /></div>
            <div class="field"><label>BB RSI Oversold</label><input id="cfg_bb_rsio" type="number" step="0.5" /></div>
            <div class="field"><label>BB ATR Period</label><input id="cfg_bb_atrp" type="number" min="2" max="50" /></div>
            <div class="field"><label>Min Stop (× ATR)</label><input id="cfg_bb_minsl" type="number" step="0.1" /></div>
            <div class="field"><label>Max Stop (× ATR)</label><input id="cfg_bb_maxsl" type="number" step="0.1" /></div>
            <div class="field"><label>BB Min R:R Ratio</label><input id="cfg_bb_rr" type="number" step="0.1" /></div>
            <div class="field"><label>Max Below Slow EMA (%)</label><input id="cfg_bb_maxb" type="number" step="0.1" /></div>
            <div class="field"><label>Min Slow Slope 20b (%)</label><input id="cfg_bb_slope" type="number" step="0.1" /></div>
            <div class="field"><label>Regime ADX Period</label><input id="cfg_reg_adxp" type="number" min="2" max="50" /></div>
            <div class="field"><label>Trending ADX Threshold</label><input id="cfg_reg_adxt" type="number" step="0.5" /></div>
          </div>
        </details>
      </div>
    </div>

    <!-- SUB-TAB 3: RISK, SEBI CAPS, TAXES & DATA -->
    <div id="st-risk" class="stab">
      <div class="card">
        <h2>Risk Engine &amp; SEBI Compliance Limits</h2>
        <div class="lock-box">
          🔒 <b>SEBI / NSE Circular NSE/MSD/67753 Lock:</b> <code>allow_market_orders</code> is permanently locked to <b>FALSE (LIMIT orders only)</b> and <code>max_orders_per_second</code> is hard-capped at <b>≤ 9 OPS</b> (below SEBI's 10 OPS retail threshold).
        </div>
        <div class="fgrid">
          <div class="field"><label>Max Risk Per Trade (% Equity)</label><input id="cfg_rk_trade" type="number" min="0.1" max="10" step="0.05" /><div class="hint">Stop-loss risk budget per single entry.</div></div>
          <div class="field"><label>Max Total Portfolio Heat (%)</label><input id="cfg_rk_heat" type="number" min="0.5" max="25" step="0.25" /><div class="hint">Combined open stop-loss risk across all holdings.</div></div>
          <div class="field"><label>Max 63-Day Pairwise Correlation</label><input id="cfg_rk_corr" type="number" min="0.1" max="1.0" step="0.05" /><div class="hint">Blocks adding stocks too correlated to open positions.</div></div>
          <div class="field"><label>Max Single Position Weight (%)</label><input id="cfg_rk_pospct" type="number" min="5" max="50" step="1" /><div class="hint">Max equity allocated to any single stock (22% supports 5-stock sleeve).</div></div>
          <div class="field"><label>Max Concurrent Open Positions</label><input id="cfg_rk_maxpos" type="number" min="1" max="30" step="1" /></div>
          <div class="field"><label>Max Positions Per Sector</label><input id="cfg_rk_maxsec" type="number" min="1" max="10" step="1" /><div class="hint">Prevents over-concentration in a single sector.</div></div>
          <div class="field"><label>Daily Max Loss Kill-Switch (%)</label><input id="cfg_rk_daily" type="number" min="0.5" max="15" step="0.25" /><div class="hint">Halts all new buys for the day if realized loss hits this %.</div></div>
          <div class="field"><label>Max Portfolio Drawdown Breaker (%)</label><input id="cfg_rk_dd" type="number" min="2" max="40" step="0.5" /><div class="hint">Hard circuit breaker from peak equity.</div></div>
          <div class="field"><label>Max Orders / Second (SEBI Cap 1–9)</label><input id="cfg_rk_ops" type="number" min="1" max="9" step="1" /><div class="hint">Sliding-window rate limiter strictly below SEBI's 10 OPS limit.</div></div>
          <div class="field"><label>Market Orders Allowed (SEBI Locked)</label><input type="text" value="FALSE — LIMIT ORDERS ONLY (LOCKED)" disabled style="opacity:.75;color:#fde68a" /><div class="hint">Cannot be enabled; enforced server-side.</div></div>
          <div class="field"><label>Simulated Slippage (bps)</label><input id="cfg_rk_slip" type="number" min="0" max="100" step="1" /><div class="hint">5 bps = 0.05% per fill.</div></div>
          <div class="field"><label>LIMIT Queue Fill Buffer (bps)</label><input id="cfg_rk_lbuf" type="number" min="0" max="100" step="1" /><div class="hint">Requires price to penetrate LIMIT by N bps in simulation.</div></div>
          <div class="field"><label>Split/Bonus Anomaly Guard Drop (%)</label><input id="cfg_rk_split" type="number" min="15" max="80" step="1" /><div class="hint">Holds position for manual review on sudden overnight corporate-action drop.</div></div>
          <div class="field"><label>Minimum Reward-to-Risk Ratio</label><input id="cfg_rk_minrr" type="number" min="1.0" max="10" step="0.1" /><div class="hint">Rejects setups below this R:R ratio.</div></div>
          <div class="field"><label>Pending LIMIT Order TTL (Bars)</label><input id="cfg_rk_ttl" type="number" min="1" max="20" step="1" /><div class="hint">Auto-cancels unfilled LIMIT orders after N bars.</div></div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h2>Earnings Blackout Guard</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_eb_en"><div><div class="chk-title">Block New Entries Before Quarterly Results</div><div class="hint">Prevents holding fresh swing entries directly into earnings gap risk.</div></div></label>
          <div class="fgrid">
            <div class="field"><label>Blackout Window (Days Before)</label><input id="cfg_eb_days" type="number" min="0" max="30" step="1" /></div>
            <div class="field"><label>Earnings Cache File</label><input id="cfg_eb_cache" type="text" /></div>
          </div>
          <div class="field">
            <label>Manual Earnings Date Overrides (one per line: <code>SYMBOL=YYYY-MM-DD</code>)</label>
            <textarea id="cfg_eb_manual" rows="3" placeholder="INFY.NS=2027-01-14&#10;TCS.NS=2027-01-10"></textarea>
          </div>
        </div>

        <div class="card">
          <h2>Indian Equity Tax Rates (Post-Tax Analytics)</h2>
          <div class="fgrid">
            <div class="field"><label>STCG Tax Rate (&lt;365 days, %)</label><input id="cfg_tax_stcg" type="number" min="0" max="50" step="0.5" /><div class="hint">Current Indian equity STCG rate: 20.0%.</div></div>
            <div class="field"><label>LTCG Tax Rate (≥365 days, %)</label><input id="cfg_tax_ltcg" type="number" min="0" max="50" step="0.5" /><div class="hint">Current Indian equity LTCG rate: 12.5%.</div></div>
            <div class="field"><label>Annual LTCG Exemption (₹ INR)</label><input id="cfg_tax_ex" type="number" min="0" step="5000" /><div class="hint">₹1,25,000 per Indian financial year.</div></div>
            <div class="field"><label>Liquid Yield Slab Tax (%)</label><input id="cfg_tax_liq" type="number" min="0" max="50" step="1" /><div class="hint">Marginal tax slab applied to LIQUIDBEES/TREPS interest.</div></div>
          </div>
        </div>
      </div>

      <div class="card">
        <h2>NSE Session Policy, Market Data &amp; File Paths</h2>
        <label class="chk-row"><input type="checkbox" id="cfg_sess_ist"><div><div class="chk-title">Enforce NSE IST Market Session Policy</div><div class="hint">Blocks chaotic 09:15–09:30 IST open entries and enforces 15:10 IST MIS square-off.</div></div></label>
        <div class="fgrid">
          <div class="field"><label>Extra NSE Holidays (comma-separated YYYY-MM-DD)</label><input id="cfg_sess_hols" type="text" placeholder="2026-10-02, 2026-11-08" /></div>
          <div class="field"><label>Data Provider</label><select id="cfg_data_prov"><option value="yfinance">Yahoo Chart v8 HTTP (thread-safe, optional yfinance fallback)</option></select></div>
          <div class="field"><label>Candle Interval</label><select id="cfg_data_int"><option value="1d">1d (Daily Swing / Rotation)</option><option value="15m">15m (Intraday)</option><option value="5m">5m (Fast Intraday)</option></select></div>
          <div class="field"><label>History Lookback (Days)</label><input id="cfg_data_lb" type="number" min="60" max="2000" step="15" /></div>
          <div class="field"><label>Market Data Cache Dir</label><input id="cfg_data_cache" type="text" /></div>
        </div>
        <details class="adv">
          <summary>📁 Advanced: Local State &amp; Log File Paths</summary>
          <div class="fgrid">
            <div class="field"><label>Portfolio State File</label><input id="cfg_p_state" type="text" /></div>
            <div class="field"><label>Trades JSONL Log</label><input id="cfg_p_trades" type="text" /></div>
            <div class="field"><label>Signals JSONL Log</label><input id="cfg_p_signals" type="text" /></div>
            <div class="field"><label>Equity Curve CSV</label><input id="cfg_p_eq" type="text" /></div>
            <div class="field"><label>Process Lock File</label><input id="cfg_p_lock" type="text" /></div>
            <div class="field"><label>Reports Directory</label><input id="cfg_p_rep" type="text" /></div>
          </div>
        </details>
      </div>
    </div>

    <!-- SUB-TAB 4: TELEGRAM, AI, NSE MCP & WATCHLIST -->
    <div id="st-connect" class="stab">
      <div class="grid2">
        <div class="card">
          <h2>Telegram Mobile Copilot</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_tg_en"><div><div class="chk-title">Enable 2-Way Telegram Bot</div><div class="hint">Outbound HTTPS polling; zero inbound ports required.</div></div></label>
          <div class="fgrid">
            <div class="field"><label>Bot Token Env Name</label><input id="cfg_tg_tok_env" type="text" /></div>
            <div class="field"><label>Chat ID Env Name</label><input id="cfg_tg_cid_env" type="text" /></div>
          </div>
          <div class="field"><label>Bot Token (from @BotFather)</label><input id="tgToken" type="password" placeholder="Paste Bot Token..." /></div>
          <div class="field"><label>Your Numeric Chat ID (from @userinfobot)</label><input id="tgChatId" type="text" placeholder="e.g. 987654321" /></div>
          <div class="row">
            <button class="btn" onclick="saveTelegram()">Save &amp; Test Ping</button>
            <button class="btn ghost" onclick="postAction('/api/action/telegram-test')">Send Test Ping</button>
          </div>
          <div class="hint" style="margin-top:6px">Stored privately (<code>0600</code>) outside the repository in your OS-native secure app data directory.</div>
        </div>

        <div class="card">
          <h2>Market-Hours Advisor Daemon &amp; Alerts</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_adv_only"><div><div class="chk-title">Advisory-Only Mode (Human Approval Required)</div><div class="hint">Pushes P0/P1/P2 calls without auto-firing trades.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_adv_onetap"><div><div class="chk-title">Show Telegram One-Tap [✅ Stage LIMIT] Button</div><div class="hint">Adds interactive approval buttons on Buy Call cards.</div></div></label>
          <div class="fgrid">
            <div class="field"><label>Live Price Poll (sec)</label><input id="cfg_adv_ppoll" type="number" min="15" max="3600" /></div>
            <div class="field"><label>News Sentinel Poll (sec)</label><input id="cfg_adv_npoll" type="number" min="30" max="7200" /></div>
            <div class="field"><label>Signal Eval Poll (sec)</label><input id="cfg_adv_spoll" type="number" min="60" max="14400" /></div>
            <div class="field"><label>P0 Stop Proximity Alert (%)</label><input id="cfg_adv_stopp" type="number" min="0.2" max="15" step="0.1" /><div class="hint">Urgent alert when LTP is within N% of GTT stop.</div></div>
            <div class="field"><label>P0 Intraday Sharp Drop (%)</label><input id="cfg_adv_drop" type="number" min="0.5" max="20" step="0.1" /><div class="hint">Urgent alert when a holding falls ≥ N% intraday.</div></div>
            <div class="field"><label>Advisor State File</label><input id="cfg_adv_sfile" type="text" /></div>
          </div>
          <label class="chk-row"><input type="checkbox" id="cfg_notif_en"><div><div class="chk-title">Enable Notifications</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_notif_mac"><div><div class="chk-title">Send macOS Desktop Alerts</div></div></label>
          <div class="field"><label>Optional Webhook URL (Slack / Discord)</label><input id="cfg_notif_hook" type="text" placeholder="https://..." /></div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h2>AI Analyst (Local AI Server or Cloud LLM API)</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_llm_en"><div><div class="chk-title">Enable AI Analyst Due-Diligence &amp; Veto Gate</div><div class="hint">Connect a private Local AI Server (ports 1234/1235) or a cloud API (OpenAI, Anthropic Claude, xAI Grok, Google Gemini, or Custom OpenAI-compatible).</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_llm_fo"><div><div class="chk-title">Fail-Open if AI Provider is Unreachable</div><div class="hint">Falls back safely to deterministic quant engine instead of blocking.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_llm_news"><div><div class="chk-title">Fetch Live Headlines for Catalyst Vetting</div></div></label>
          <div class="fgrid">
            <div class="field">
              <label>AI Provider</label>
              <select id="cfg_llm_provider" onchange="onLlmProviderChange()">
                <option value="local">Local AI Server (Private on this Mac)</option>
                <option value="openai">OpenAI (ChatGPT / GPT-4o / o3-mini)</option>
                <option value="anthropic">Anthropic Claude (Claude Sonnet / Haiku)</option>
                <option value="xai">xAI Grok (Grok 3 / Grok 2)</option>
                <option value="gemini">Google Gemini (Gemini 2.5 Flash / Pro)</option>
                <option value="custom">Custom OpenAI-Compatible (OpenRouter, Together, etc.)</option>
              </select>
              <div class="hint">Switching provider auto-fills its API endpoint and recommended model presets.</div>
            </div>
            <div class="field"><label>API Base URL</label><input id="cfg_llm_url" type="text" /><div class="hint" id="cfg_llm_url_hint">Local default: <code>http://localhost:1234/v1</code> (auto-checks 1235 too).</div></div>
            <div class="field">
              <label id="cfg_llm_model_sel_lbl">Available Models</label>
              <select id="cfg_llm_model_sel" onchange="syncLlmModelFromSelect()"></select>
              <div class="hint" id="cfg_llm_model_sel_hint">Live model list or curated provider presets.</div>
            </div>
            <div class="field"><label>Model Identifier (or Custom ID)</label><input id="cfg_llm_model" type="text" /><div class="hint" id="cfg_llm_model_hint">Use <code>local-model</code> for local auto-detect, or enter any model ID (e.g. <code>gpt-4o-mini</code>, <code>claude-sonnet-4-20250514</code>, <code>grok-3-mini</code>).</div></div>
            <div class="field">
              <label>Reasoning Effort (if supported by model)</label>
              <select id="cfg_llm_effort">
                <option value="default">Model Default (Auto)</option>
                <option value="off">Off / None (Fastest)</option>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High (Deep Analysis)</option>
              </select>
              <div class="hint">Sent as <code>reasoning_effort</code>; gracefully skipped for non-reasoning models.</div>
            </div>
            <div class="field" id="cfg_llm_ctx_wrap">
              <label>Local Load Context Length (tokens)</label>
              <select id="cfg_llm_ctx">
                <option value="16384">16,384 (Low RAM)</option>
                <option value="32768">32,768 (Balanced Default)</option>
                <option value="65536">65,536 (Long Research)</option>
                <option value="131072">131,072 (Max Context)</option>
              </select>
              <div class="hint">Used when loading a model onto your Local AI Server.</div>
            </div>
            <div class="field"><label>Request Timeout (sec)</label><input id="cfg_llm_to" type="number" min="3" max="180" step="1" /></div>
            <div class="field"><label>Temperature</label><input id="cfg_llm_temp" type="number" min="0" max="1" step="0.05" /></div>
          </div>
          <div class="row" id="cfg_llm_local_btns" style="margin-top:4px;margin-bottom:8px">
            <button class="btn green sm" id="cfgLoadModelBtn" onclick="loadSelectedModelFromSettings(this)">⚡ Load Selected Model Now</button>
            <button class="btn ghost sm" onclick="loadLlmModelsUI(true)">↻ Refresh Model List</button>
            <button class="btn ghost sm" onclick="unloadActiveLlmUI(this)">⏹ Unload Active Model</button>
          </div>
          <div class="row" style="margin-top:6px;align-items:flex-end">
            <div class="field" style="flex:1;margin-bottom:0">
              <label><span id="llmTokLabel">AI Provider API Key (Private 0600 Storage — Per Provider)</span> <span class="pill warn" id="llmTokBadge" style="margin-left:6px;font-size:10px;padding:2px 7px">Not Set</span></label>
              <input id="llmApiToken" type="password" placeholder="Paste API key for the selected provider..." autocomplete="off" />
              <div class="hint" id="llmTokHint">Stored privately (<code>0600</code>) per provider outside the repository in your OS-native secure app data directory — never written to <code>config.yaml</code>.</div>
            </div>
            <button class="btn sm" id="saveLlmTokBtn" onclick="saveLlmTokenUI(this)">🔐 Save Key</button>
          </div>
          <div class="row" style="margin-top:10px">
            <button class="btn ghost sm" id="probeLlmBtn" onclick="probeLocalLLM(this)">🩺 Test AI Connection</button>
          </div>
          <div id="llmProbeOut" style="display:none;margin-top:8px"></div>
        </div>

        <div class="card">
          <h2>Official NSE India MCP Servers (Free, No-Auth)</h2>
          <label class="chk-row"><input type="checkbox" id="cfg_mcp_en"><div><div class="chk-title">Enable Official NSE India MCP Integration</div><div class="hint">Connects to official NSE Bhavcopy &amp; CM-Market Streamable HTTP MCP endpoints.</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_mcp_lq"><div><div class="chk-title">Use for Near-Live Quote Fallback (when Kite isn't armed)</div></div></label>
          <label class="chk-row"><input type="checkbox" id="cfg_mcp_br"><div><div class="chk-title">Use for Official Market Breadth &amp; Top Movers</div></div></label>
          <div class="fgrid">
            <div class="field"><label>NSE Bhavcopy MCP URL</label><input id="cfg_mcp_burl" type="text" /></div>
            <div class="field"><label>NSE CM-Market Live MCP URL</label><input id="cfg_mcp_lurl" type="text" /></div>
            <div class="field"><label>MCP Request Timeout (sec)</label><input id="cfg_mcp_to" type="number" min="2" max="60" step="1" /></div>
          </div>
          <button class="btn ghost sm" onclick="runQuick('/api/nse-mcp/status', 'mcpProbeOut')">🩺 Probe Official NSE MCP Endpoints</button>
          <pre id="mcpProbeOut" style="display:none;margin-top:8px"></pre>
        </div>
      </div>

      <div class="card">
        <h2>Visual Watchlist &amp; Sector Editor (<span id="wlCountBadge">0</span> Stocks)</h2>
        <div class="row" style="margin-bottom:10px">
          <div style="width:200px"><input id="wlAddSym" autocomplete="off" placeholder="Type ticker (e.g. TRENT, HAL)" style="margin:0" /></div>
          <div style="width:190px"><input id="wlAddSec" autocomplete="off" placeholder="Sector (auto-fills on pick)" style="margin:0" /></div>
          <button class="btn sm" onclick="addWatchlistRow()">➕ Add Ticker</button>
          <button class="btn green sm" onclick="saveWatchlistUI()">💾 Save Watchlist</button>
        </div>
        <div style="max-height:260px;overflow-y:auto;border:1px solid var(--border);border-radius:10px">
          <table>
            <thead><tr><th>NSE Symbol</th><th>Sector</th><th style="width:90px">Action</th></tr></thead>
            <tbody id="wlTableBody"></tbody>
          </table>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h2>Tickertape Screener CSV Import</h2>
          <div class="sub" style="margin-bottom:10px">Upload an exported Tickertape CSV to bulk-expand your watchlist without editing YAML.</div>
          <input type="file" id="ttFile" accept=".csv" />
          <button class="btn ghost" onclick="uploadTickertape()">Import CSV into Watchlist</button>
          <pre id="ttOut" style="display:none;margin-top:10px"></pre>
        </div>

        <div class="card">
          <h2>Live Advisor Daemon Logs</h2>
          <pre id="daemonLog">Daemon not started yet.</pre>
        </div>
      </div>
    </div>

    <!-- STICKY SAVE BAR FOR ALL CONFIG.YAML SETTINGS -->
    <div class="save-bar">
      <div class="dirty-dot" id="dirtyStatus">✓ All settings saved (auto-backup to <code>config.yaml.bak</code>)</div>
      <div class="row">
        <button class="btn ghost sm" onclick="resetSafeDefaultsUI(this)">🛡️ Reset Safe Defaults</button>
        <button class="btn ghost sm" onclick="loadFullSettings(true)">↺ Reload</button>
        <button class="btn green" id="saveAllBtn" onclick="saveFullSettingsUI(this)">💾 Save All Configuration</button>
      </div>
    </div>
    <div id="settingsErrBox" style="display:none"></div>
  </section>
</main>
<div class="toast" id="toast"></div>
<div class="global-tip" id="globalTip" role="tooltip" aria-hidden="true"></div>
<div class="modal-backdrop" id="modifyPosModal" onclick="if(event.target===this) closeModals()">
  <div class="modal-box">
    <div class="modal-hdr">
      <h3 id="modPosTitle">✏️ Edit Stop-Loss &amp; Target</h3>
      <button class="btn ghost sm" style="padding:3px 8px" onclick="closeModals()">✕</button>
    </div>
    <div class="sub" id="modPosMeta" style="margin-bottom:12px">--</div>
    <div class="fgrid" style="grid-template-columns:1fr 1fr;gap:10px">
      <div class="field"><label>Stop-Loss (₹)</label><input id="modPosSl" type="number" step="0.05" oninput="updateModifyPreview()" /></div>
      <div class="field"><label>Target Price (₹)</label><input id="modPosTp" type="number" step="0.05" oninput="updateModifyPreview()" /></div>
    </div>
    <div class="modal-preview" id="modPosPreview">Adjust your safety stop-loss or profit target (rounded to ₹0.05 NSE tick).</div>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost sm" onclick="closeModals()">Cancel</button>
      <button class="btn sm" id="modPosSaveBtn" onclick="confirmModifyPosUI(this)">💾 Save Levels</button>
    </div>
  </div>
</div>
<div class="modal-backdrop" id="closePosModal" onclick="if(event.target===this) closeModals()">
  <div class="modal-box">
    <div class="modal-hdr">
      <h3 id="clsPosTitle">🚪 Close Position</h3>
      <button class="btn ghost sm" style="padding:3px 8px" onclick="closeModals()">✕</button>
    </div>
    <div class="sub" id="clsPosMeta" style="margin-bottom:10px">--</div>
    <div class="qty-presets">
      <button class="btn ghost sm" onclick="setCloseQtyPct(0.25)">25%</button>
      <button class="btn ghost sm" onclick="setCloseQtyPct(0.5)">50%</button>
      <button class="btn ghost sm" onclick="setCloseQtyPct(0.75)">75%</button>
      <button class="btn sm" onclick="setCloseQtyPct(1.0)">100% Full</button>
    </div>
    <div class="field">
      <label>Shares to Close</label>
      <input id="clsPosQty" type="number" min="1" step="1" oninput="updateClosePreview()" />
    </div>
    <div class="modal-preview" id="clsPosPreview">--</div>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost sm" onclick="closeModals()">Cancel</button>
      <button class="btn red sm" id="clsPosConfirmBtn" onclick="confirmClosePosUI(this)">Confirm Close</button>
    </div>
  </div>
</div>

<div class="modal-backdrop" id="agentConnectModal" role="dialog" aria-modal="true" aria-labelledby="agentConnectTitle" onclick="if(event.target===this) closeModals()">
  <div class="modal-box agent-modal-box">
    <div class="modal-hdr">
      <h3 id="agentConnectTitle">🤖 Connect AI Agents (MCP &amp; OpenAPI 3.1)</h3>
      <button class="btn ghost sm" onclick="closeModals()">✕</button>
    </div>
    <div class="agent-meta-row" id="agentConnectMeta">
      <span>Loading live agent harness endpoints...</span>
    </div>
    <div class="agent-ep-grid" id="agentConnectEndpoints"></div>
    <div class="agent-tabs" id="agentConnectTabs"></div>
    <div id="agentConnectBody"></div>
    <div class="agent-safety-box" id="agentConnectSafety" style="display:none"></div>
  </div>
</div>

<div class="consent-backdrop" id="sebiConsentModal" role="dialog" aria-modal="true" aria-labelledby="sebiConsentTitle">
  <div class="consent-box">
    <div class="consent-badge">⚖️ Regulatory, SEBI &amp; Privacy Notice</div>
    <h2 id="sebiConsentTitle">Before You Continue</h2>
    <p class="consent-sub">Please review and accept these terms to use this local paper-trading and market research workbench. You must agree below to proceed.</p>
    <div class="consent-points">
      <div><span>📚</span><span><strong>Educational &amp; Paper-Trading Only:</strong> This open-source tool is strictly for learning, research, and simulated paper trading. Neither this software nor its author(s) are SEBI-registered Investment Advisers (IA), Research Analysts (RA), or exchange-empaneled Algo Providers.</span></div>
      <div><span>⚠️</span><span><strong>No Advice or Guaranteed Returns:</strong> Signals, scanners, Order Blocks, tax estimates, and AI-generated notes are not financial, investment, or tax advice. AI models can make mistakes — always verify figures against primary NSE/BSE filings and consult a SEBI-registered professional before risking real money.</span></div>
      <div><span>🛡️</span><span><strong>SEBI Retail Algo Compliance (`LIVE` Mode):</strong> Ships in <code>PAPER_ONLY</code> with <code>dry_run: true</code> and LIMIT-only guards. If you independently enable optional <code>LIVE</code> broker execution, you are solely responsible for static IP whitelisting, daily OAuth/2FA login, broker approvals, and any required exchange registration.</span></div>
      <div><span>🔒</span><span><strong>Local-First Privacy:</strong> Zero telemetry or author servers. Secrets and holdings stay on your machine (<code>0600</code> outside the repo) unless you opt into external APIs (e.g., Cloud AI providers, Tickertape MCP, Kite Connect, or Telegram).</span></div>
    </div>
    <div class="consent-checks">
      <label class="consent-check" for="sebiAgreeCheck">
        <input type="checkbox" id="sebiAgreeCheck" onchange="updateComplianceContinueBtn()" />
        <span><strong>I have read and agree</strong> to the Regulatory Disclaimer (<code>DISCLAIMER.md</code>) and Privacy Policy (<code>PRIVACY.md</code>), and understand this is not SEBI-registered advice.</span>
      </label>
      <label class="consent-check opt" for="sebiDontShowCheck">
        <input type="checkbox" id="sebiDontShowCheck" />
        <span>Do not show this popup on future launches (remember my preference in this browser)</span>
      </label>
    </div>
    <div class="consent-actions">
      <span style="font-size:11.5px;color:var(--muted)">You can review or change this preference anytime from the sidebar footer.</span>
      <button class="btn blue" id="sebiAgreeBtn" onclick="acceptComplianceModal()" disabled>I Understand &amp; Agree — Continue</button>
    </div>
  </div>
</div>

<script>
let CURRENT_STATE = {};
let CURRENT_DD_SYMBOL = '';
let SETTINGS_LOADED = false;
let SETTINGS_DIRTY = false;
let WL_DRAFT = [];
const TAB_TITLES = {
  overview:'Overview & Portfolio',
  portfolio:'Complete Portfolio & Daily Advisory (Tickertape MCP)',
  decision:'Ticker Investment Decision Room',
  compare:'Head-to-Head Stock Showdown',
  scanner:'Trade Opportunities & Scanner',
  playbooks:'Institutional Research Playbooks',
  settings:'Settings & Connections',
  help:'Help & Learn — Stock Market 101 & FAQs'
};

function escHtml(s){
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

function renderMarkdown(raw){
  let s = escHtml(raw || '');
  s = s.replace(/^###\\s+(.+)$/gm, '<h4>$1</h4>');
  s = s.replace(/^##\\s+(.+)$/gm, '<h3>$1</h3>');
  s = s.replace(/^#\\s+(.+)$/gm, '<h3>$1</h3>');
  s = s.replace(/\\*\\*(.+?)\\*\\*/g, '<b>$1</b>');
  s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
  const lines = s.split(/\\r?\\n/);
  let out = [], inUl = false, inOl = false, inTbl = false;
  const closeLists = () => {
    if(inUl){ out.push('</ul>'); inUl = false; }
    if(inOl){ out.push('</ol>'); inOl = false; }
  };
  const closeTbl = () => {
    if(inTbl){ out.push('</tbody></table></div>'); inTbl = false; }
  };
  for(let i = 0; i < lines.length; i++){
    const ln = lines[i];
    const trimLn = ln.trim();
    if(trimLn.startsWith('|') && trimLn.endsWith('|') && trimLn.length > 2){
      closeLists();
      const cells = trimLn.slice(1, -1).split('|').map(c => c.trim());
      if(cells.every(c => /^:?-{2,}:?$/.test(c))){ continue; }
      if(!inTbl){
        out.push('<div class="pb-table-wrap"><table><thead><tr>' + cells.map(c => '<th>' + c + '</th>').join('') + '</tr></thead><tbody>');
        inTbl = true;
      } else {
        out.push('<tr>' + cells.map(c => '<td>' + c + '</td>').join('') + '</tr>');
      }
      continue;
    }
    closeTbl();
    const mUl = ln.match(/^\\s*[-•*]\\s+(.+)$/);
    const mOl = ln.match(/^\\s*\\d+\\.\\s+(.+)$/);
    if(mUl){
      if(inOl){ out.push('</ol>'); inOl = false; }
      if(!inUl){ out.push('<ul>'); inUl = true; }
      out.push('<li>' + mUl[1] + '</li>');
    } else if(mOl){
      if(inUl){ out.push('</ul>'); inUl = false; }
      if(!inOl){ out.push('<ol>'); inOl = true; }
      out.push('<li>' + mOl[1] + '</li>');
    } else {
      closeLists();
      out.push(ln);
    }
  }
  closeLists();
  closeTbl();
  return out.join('\\n').replace(/\\n<ul>/g,'<ul>').replace(/<\\/ul>\\n/g,'</ul>').replace(/\\n<ol>/g,'<ol>').replace(/<\\/ol>\\n/g,'</ol>');
}

function toast(msg){
  const t=document.getElementById('toast');
  t.textContent=msg; t.style.display='block';
  clearTimeout(window._toastTimer);
  window._toastTimer=setTimeout(()=>t.style.display='none',4000);
}

async function withBusy(btn, label, fn){
  if(!btn) return fn();
  const prev = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spin"></span>${label}`;
  try{ return await fn(); } finally { btn.disabled = false; btn.innerHTML = prev; }
}

async function apiFetch(url, opts={}){
  const cfg = Object.assign({headers:{'Content-Type':'application/json'}}, opts);
  const res = await fetch(url, cfg);
  let data = {};
  try{ data = await res.json(); } catch(e){ data = {ok:false, error:'Invalid JSON response (HTTP '+res.status+')'}; }
  if(!res.ok && data.ok !== false) data.ok = false;
  if(!res.ok && !data.error && !data.message) data.error = 'HTTP '+res.status;
  return data;
}

function renderErrorCard(el, title, detail, retryCode, fixCode=''){
  el.style.display = 'block';
  el.innerHTML = `<div class="err-card">
    <div class="err-title">⚠️ ${escHtml(title)}</div>
    <div>${escHtml(detail)}</div>
    <div class="err-actions">
      ${retryCode ? `<button class="btn sm" onclick="${retryCode}">↻ Retry</button>` : ''}
      ${fixCode ? `<button class="btn ghost sm" onclick="${fixCode}">⚙️ Fix in Settings</button>` : ''}
      <button class="btn ghost sm" onclick="this.closest('.err-card').parentElement.style.display='none'">Dismiss</button>
    </div>
  </div>`;
}

const PAGE_CATEGORY_META = {
  'overview:positions': { title: 'Trading Desk — Positions & Tools', cat: 'Active Trading', cls: 'trade' },
  'overview:watchdogs': { title: 'Trading Desk — Watchdogs & Quick Dive', cat: 'Active Trading', cls: 'trade' },
  'scanner:opportunities': { title: 'Intraday & Swing Opportunities', cat: 'Active Trading', cls: 'trade' },
  'scanner:orderblocks': { title: 'Order Blocks, Volume Profile & Flow', cat: 'Active Trading', cls: 'trade' },
  'scanner:desk': { title: 'Institutional 9-Agent Paper Desk (SSRN Quant)', cat: 'Active Trading', cls: 'trade' },
  'scanner:backtest': { title: 'Strategy Rebalance & Backtest', cat: 'Active Trading', cls: 'trade' },
  'scanner:longterm': { title: 'Long-Term Compounders Scanner', cat: 'Long-Term Investing', cls: 'invest' },
  'decision': { title: 'Chart & Ticker Decision Room', cat: 'Active Trading', cls: 'trade' },
  'portfolio': { title: 'Portfolio Advisory & Tax X-Ray', cat: 'Long-Term Investing', cls: 'invest' },
  'compare': { title: 'Head-to-Head Stock Compare', cat: 'Long-Term Investing', cls: 'invest' },
  'playbooks': { title: 'Institutional Research Playbooks', cat: 'Long-Term Investing', cls: 'invest' },
  'settings:st-broker': { title: 'Settings — Mode, Capital & Broker', cat: 'System & Setup', cls: 'sys' },
  'settings:st-strategy': { title: 'Settings — Strategy & Exits', cat: 'System & Setup', cls: 'sys' },
  'settings:st-risk': { title: 'Settings — Risk, SEBI & Taxes', cat: 'System & Setup', cls: 'sys' },
  'settings:st-connect': { title: 'Settings — Telegram, AI & Watchlist', cat: 'System & Setup', cls: 'sys' },
  'help': { title: 'Help & Learn — Stock Market 101 & FAQs', cat: 'Learn & Support', cls: 'sys' },
};

function setPageHeader(key, fallback){
  const el = document.getElementById('pageTitle');
  if(!el) return;
  const meta = PAGE_CATEGORY_META[key];
  if(meta){
    el.innerHTML = `${escHtml(meta.title)} <span class="page-cat-tag ${meta.cls}">${escHtml(meta.cat)}</span>`;
  } else {
    el.textContent = fallback || TAB_TITLES[key] || key;
  }
}

function applyOverviewSubView(sub){
  const v = sub || 'positions';
  document.querySelectorAll('#tab-overview [data-ov-view]').forEach(el=>{
    el.classList.toggle('subview-hidden', el.dataset.ovView !== v);
  });
}

function applyScannerSubView(sub){
  const v = (sub === 'backtest') ? 'backtest' : ((sub === 'orderblocks') ? 'orderblocks' : ((sub === 'desk') ? 'desk' : 'opportunities'));
  document.querySelectorAll('#tab-scanner [data-sc-view]').forEach(el=>{
    el.classList.toggle('subview-hidden', el.dataset.scView !== v);
  });
  if(sub === 'longterm' && typeof selectHorizonTab === 'function'){
    selectHorizonTab('long_term');
  } else if(sub === 'opportunities' && typeof selectHorizonTab === 'function'){
    selectHorizonTab('intraday');
  }
}

function toggleNavGroup(ev, tabName){
  if(ev){ ev.stopPropagation(); ev.preventDefault(); }
  const grp = document.getElementById('ng-' + tabName);
  if(!grp) return;
  const isOpen = grp.classList.toggle('open');
  const btn = grp.querySelector(':scope > .nav-btn');
  if(btn) btn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
}

function openSubView(tabName, subKey, clickedBtn, toggleGroup=false){
  const grp = document.getElementById('ng-' + tabName);
  if(grp){
    const grpBtn = grp.querySelector(':scope > .nav-btn');
    if(toggleGroup && grp.classList.contains('open') && document.getElementById('tab-' + tabName)?.classList.contains('active')){
      const isOpen = grp.classList.toggle('open');
      if(grpBtn) grpBtn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      return;
    }
    grp.classList.add('open');
    if(grpBtn) grpBtn.setAttribute('aria-expanded', 'true');
  }
  document.querySelectorAll('.tab').forEach(el=>el.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(el=>el.classList.remove('active'));
  document.querySelectorAll('.nav-sub-btn').forEach(el=>el.classList.remove('active'));

  const sec = document.getElementById('tab-' + tabName);
  if(sec) sec.classList.add('active');

  if(subKey === 'longterm'){
    const ltBtn = document.querySelector('.nav-btn[data-tab="longterm"]');
    if(ltBtn) ltBtn.classList.add('active');
  } else {
    const parentBtn = document.querySelector(`.nav-btn[data-tab="${tabName}"]`);
    if(parentBtn) parentBtn.classList.add('active');
    const subBtn = document.querySelector(`.nav-sub-btn[data-sub="${tabName}:${subKey}"]`);
    if(subBtn) subBtn.classList.add('active');
  }

  if(tabName === 'overview') applyOverviewSubView(subKey);
  if(tabName === 'scanner') applyScannerSubView(subKey);
  if(tabName === 'settings'){
    loadFullSettings(false);
    const map = {'st-broker':0, 'st-strategy':1, 'st-risk':2, 'st-connect':3};
    const btns = document.querySelectorAll('#settingsSubtabs .subtab-btn');
    if(subKey && map[subKey] !== undefined && btns[map[subKey]]){
      openSettingsTab(subKey, btns[map[subKey]]);
    }
  }
  setPageHeader(`${tabName}:${subKey}`, TAB_TITLES[tabName] || tabName);
}

function openTab(name, btn){
  if(name === 'overview'){ openSubView('overview', 'positions', btn); return; }
  if(name === 'scanner'){ openSubView('scanner', 'opportunities', btn); return; }
  if(name === 'settings'){ openSubView('settings', 'st-broker', btn); return; }
  document.querySelectorAll('.tab').forEach(el=>el.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(el=>el.classList.remove('active'));
  document.querySelectorAll('.nav-sub-btn').forEach(el=>el.classList.remove('active'));
  document.getElementById('tab-'+name).classList.add('active');
  const navBtn = btn || document.querySelector(`.nav-btn[data-tab="${name}"]`);
  if(navBtn) navBtn.classList.add('active');
  setPageHeader(name, TAB_TITLES[name] || name);
  if(name==='playbooks') initPlaybooksUI();
  if(name==='portfolio') initPortfolioAdvisoryUI();
  if(name==='help') initHelpCenterUI();
}

function jumpToSettings(subtabId, focusId){
  openTab('settings');
  const map = {'st-broker':0, 'st-strategy':1, 'st-risk':2, 'st-connect':3};
  const btns = document.querySelectorAll('#settingsSubtabs .subtab-btn');
  if(subtabId && map[subtabId] !== undefined) openSettingsTab(subtabId, btns[map[subtabId]]);
  if(focusId){
    setTimeout(()=>{ const f=document.getElementById(focusId); if(f){ f.scrollIntoView({behavior:'smooth', block:'center'}); f.focus(); } }, 180);
  }
}

function jumpToDeepDive(sym){
  document.getElementById('ddSymbol').value = sym.replace('.NS','');
  openTab('decision');
  startDeepDive();
}

function getTickerMeta(sym){
  const clean = String(sym || '').toUpperCase().replace('.NS', '');
  const cat = CURRENT_STATE.ticker_catalog || [];
  return cat.find(x => x.symbol === clean) || {symbol:clean, ns_symbol:clean+'.NS', name:clean, sector:''};
}

function renderWatchlistPills(){
  const q = (document.getElementById('wlFilterInput')?.value || '').trim().toLowerCase();
  const all = CURRENT_STATE.watchlist || [];
  const filtered = q ? all.filter(s => {
    const m = getTickerMeta(s);
    return s.toLowerCase().includes(q) || (m.name||'').toLowerCase().includes(q) || (m.sector||'').toLowerCase().includes(q);
  }) : all;
  const shown = filtered.slice(0, q ? 30 : 20);
  const pillHtml = shown.length
    ? shown.map(s => {
        const m = getTickerMeta(s);
        const tip = m.name && m.name !== m.symbol ? `${m.name}${m.sector ? ' · ' + m.sector : ''}` : s;
        const safeSym = escHtml(s);
        const safeShort = escHtml(String(s).replace('.NS',''));
        return `<span class="chip" title="${escHtml(tip)}" onclick="jumpToDeepDive('${safeSym}')">${safeShort}</span>`;
      }).join('')
      + (filtered.length > shown.length ? `<span class="sub" style="padding:4px 6px">+${filtered.length - shown.length} more (type to search)</span>` : '')
    : '<span class="sub">No matching tickers in watchlist — pick from the dropdown suggestions to analyze any NSE stock.</span>';
  document.getElementById('watchlistPills').innerHTML = pillHtml;
  document.getElementById('ddQuickPills').innerHTML = all.slice(0, 12).map(s => {
    const m = getTickerMeta(s);
    const tip = m.name && m.name !== m.symbol ? `${m.name}${m.sector ? ' · ' + m.sector : ''}` : s;
    const safeShort = escHtml(String(s).replace('.NS',''));
    return `<span class="chip" title="${escHtml(tip)}" onclick="document.getElementById('ddSymbol').value='${safeShort}';startDeepDive()">${safeShort}</span>`;
  }).join('');
}

async function refreshState(btn){
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/state');
      if(d.error) throw new Error(d.error);
      CURRENT_STATE = d;
      document.getElementById('connBanner').style.display = 'none';
      document.getElementById('sessionLine').textContent = `NSE Session: ${d.session_phase} (${d.ist_time})`;
      document.getElementById('sideSession').textContent = `Session: ${d.session_phase}`;
      document.getElementById('sideStrategy').textContent = `Strategy: ${d.active_strategy}`;

      const mb=document.getElementById('modeBadge');
      mb.textContent=d.mode+(d.live_dry_run?' (DRY_RUN)':'');
      mb.className='pill clickable '+(d.mode==='LIVE'&&!d.live_dry_run?'warn':'ok');

      const db=document.getElementById('daemonBadge');
      db.textContent=d.daemon_running?'Advisor Daemon: ON':'Advisor Daemon: OFF';
      db.className='pill clickable '+(d.daemon_running?'ok':'off');

      const dText = d.daemon_running ? '■ Stop Market Advisor' : '▶ Start Market Advisor';
      const dCls = d.daemon_running ? 'red' : 'green';
      const sdb=document.getElementById('sideDaemonBtn'); sdb.textContent=dText; sdb.className='btn sm '+dCls;
      const mdb=document.getElementById('mainDaemonBtn'); if(mdb){ mdb.textContent=dText; mdb.className='btn sm '+dCls; }

      const tb=document.getElementById('tgBadge');
      tb.textContent=d.telegram_configured?'Telegram: Ready':'Telegram: Not Set';
      tb.className='pill clickable '+(d.telegram_configured?'ok':'warn');

      const lb=document.getElementById('llmBadge');
      const provLabel = d.lm_provider_label || 'Local AI';
      const provShort = d.lm_provider === 'anthropic' ? 'Claude' : (d.lm_provider === 'openai' ? 'OpenAI' : (d.lm_provider === 'xai' ? 'Grok' : (d.lm_provider === 'gemini' ? 'Gemini' : (d.lm_provider === 'custom' ? 'Custom AI' : 'Local'))));
      const shortModel = d.lm_active_model ? (d.lm_active_model.length > 22 ? d.lm_active_model.slice(0,22)+'…' : d.lm_active_model) : 'Online';
      const effTag = (d.lm_reasoning_effort && d.lm_reasoning_effort !== 'default') ? (' · ' + d.lm_reasoning_effort) : '';
      if(d.lm_studio_reachable){
        lb.textContent='AI Analyst: '+provShort+' · '+shortModel+effTag;
        lb.className='pill clickable ok';
        lb.title='Connected to '+provLabel+' ('+(d.lm_active_model||'default')+') — Click to switch model or effort';
      } else if(d.lm_auth_required){
        lb.textContent='AI Analyst: Key Required';
        lb.className='pill clickable warn';
        lb.title=provLabel+' requires an API key (HTTP 401). Click to add your key in Settings.';
      } else {
        lb.textContent='AI Analyst: Offline';
        lb.className='pill clickable warn';
        lb.title='Click to configure or test AI Analyst ('+provLabel+')';
      }
      const ltb=document.getElementById('llmTokBadge');
      if(ltb){
        ltb.textContent=d.lm_token_configured ? 'Key Saved (0600)' : 'Not Set';
        ltb.className='pill '+(d.lm_token_configured ? 'ok' : 'warn');
      }

      document.getElementById('cashKpi').textContent='₹'+Number(d.available_cash_inr).toLocaleString('en-IN',{maximumFractionDigits:0});
      document.getElementById('posCountKpi').textContent=d.open_positions_count;
      const totUnrl = Number(d.total_unrealized_pnl_inr || 0);
      const unrlTxt = d.open_positions_count > 0
        ? `Est. P&L: ${totUnrl >= 0 ? '+' : '-'}₹${Math.abs(totUnrl).toLocaleString('en-IN',{maximumFractionDigits:0})} • Pending: ${d.pending_orders_count}`
        : `Pending LIMITs: ${d.pending_orders_count}`;
      document.getElementById('pendSub').textContent = unrlTxt;
      document.getElementById('stratKpi').textContent=d.active_strategy;
      if(d.daemon_log_tail) document.getElementById('daemonLog').textContent=d.daemon_log_tail;

      const sumPill = document.getElementById('posSummaryPill');
      if(sumPill){
        sumPill.textContent = `${d.open_positions_count} Open • ${d.pending_orders_count} Pending`;
        sumPill.className = 'pill ' + (d.open_positions_count > 0 ? 'ok' : (d.pending_orders_count > 0 ? 'warn' : 'info'));
      }

      renderWatchlistPills();

      const isLiveExec = (d.mode === 'LIVE' && !d.live_dry_run);
      const tbod = document.getElementById('posBody');
      const posSource = d.positions_enriched || d.positions || {};
      const entries = Object.entries(posSource);
      if(entries.length){
        tbod.innerHTML = entries.map(([s,p])=>{
          const qty = Number(p.quantity) || 0;
          const entry = Number(p.entry_price) || 0;
          const lastP = Number(p.last_price != null ? p.last_price : entry);
          const stop = Number(p.stop_loss) || 0;
          const target = Number(p.target_price) || 0;
          const unrlInr = Number(p.unrealized_pnl_inr != null ? p.unrealized_pnl_inr : (lastP - entry) * qty);
          const unrlPct = Number(p.unrealized_pnl_pct != null ? p.unrealized_pnl_pct : (entry > 0 ? ((lastP - entry) / entry) * 100 : 0));
          const stopDist = Number(p.stop_distance_pct != null ? p.stop_distance_pct : (lastP > 0 && stop > 0 ? ((lastP - stop) / lastP) * 100 : 0));
          const tgtDist = Number(p.target_distance_pct != null ? p.target_distance_pct : (lastP > 0 && target > 0 ? ((target - lastP) / lastP) * 100 : 0));
          const barsHeld = Number(p.bars_held || 0);
          const strat = String(p.strategy_name || '').replace(/_/g, ' ');
          const pnlCls = unrlInr >= 0 ? 'pnl-pos' : 'pnl-neg';
          const pnlSign = unrlInr >= 0 ? '+' : '-';
          const pnlLine = p.price_source === 'entry'
            ? `<div class="pos-sub">Cached price pending</div>`
            : `<div class="pos-sub ${pnlCls}">${pnlSign}₹${Math.abs(unrlInr).toLocaleString('en-IN',{maximumFractionDigits:0})} (${unrlPct >= 0 ? '+' : ''}${unrlPct.toFixed(1)}%)</div>`;
          const statusLbl = p.status_label || (p.stop_stage === 'TRAILING' ? 'Profit Locked (Trailing)' : (p.stop_stage === 'BREAKEVEN' ? 'Risk-Free (Breakeven)' : 'Protected (Initial Stop)'));
          const statusTone = p.status_tone || (p.split_review_required ? 'warn' : (p.stop_stage === 'INITIAL' || !p.stop_stage ? 'info' : 'ok'));
          const statusIcon = statusTone === 'warn' ? '⚠️' : (statusTone === 'ok' ? '✅' : '🛡️');
          const safeSym = escHtml(s);
          const editBtn = isLiveExec
            ? ''
            : `<button class="btn ghost sm" onclick="openModifyPosModal('${safeSym}')" data-tip="Adjust your Stop-Loss or Target price for this paper position.">✏️ SL/TP</button>`;
          const closeBtn = isLiveExec
            ? `<button class="btn ghost sm" disabled data-tip="In LIVE execution mode, close real holdings directly inside Zerodha Kite.">🔒 Live</button>`
            : `<button class="btn danger-ghost sm" onclick="openClosePosModal('${safeSym}')" data-tip="Close part (25%/50%) or all of this paper position and return cash to Available Cash.">🚪 Close</button>`;
          return `<tr>
            <td><b>${safeSym}</b><div class="pos-sub">${barsHeld}d held${strat ? ' • ' + escHtml(strat) : ''}</div></td>
            <td class="num">${qty}</td>
            <td class="num">₹${entry.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})}</td>
            <td class="num"><b>₹${lastP.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})}</b>${pnlLine}</td>
            <td class="num">₹${stop.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})}<div class="pos-sub">${stopDist.toFixed(1)}% cushion</div></td>
            <td class="num">${target > 0 ? '₹' + target.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2}) + `<div class="pos-sub">${tgtDist >= 0 ? '+' : ''}${tgtDist.toFixed(1)}% to goal</div>` : '—'}</td>
            <td><span class="pill ${statusTone}">${statusIcon} ${escHtml(statusLbl)}</span></td>
            <td><div class="row" style="gap:5px;flex-wrap:nowrap"><button class="btn ghost sm" onclick="jumpToDeepDive('${safeSym}')" data-tip="Open interactive NSE chart, fundamentals, technicals, and AI Q&amp;A for this stock.">📈 Chart &amp; Dive</button>${editBtn}${closeBtn}</div></td>
          </tr>`;
        }).join('');
      } else {
        tbod.innerHTML = '<tr><td colspan="8" class="sub">No open positions yet. Click <b>🚀 Scan All 4 Horizons</b> or <b>⚡ Run Paper Step</b> to find setups.</td></tr>';
      }

      const pendWrap = document.getElementById('pendingOrdersWrap');
      const pendBody = document.getElementById('pendingBody');
      const pendCountNote = document.getElementById('pendingCountNote');
      const pendEntries = Object.entries(d.pending_orders || {});
      if(pendWrap && pendBody){
        if(pendEntries.length){
          pendWrap.style.display = 'block';
          if(pendCountNote) pendCountNote.textContent = `${pendEntries.length} waiting for fill`;
          pendBody.innerHTML = pendEntries.map(([s,o])=>{
            const safeSym = escHtml(s);
            const qty = Number(o.quantity) || 0;
            const lim = Number(o.limit_price) || 0;
            const stop = Number(o.stop_loss) || 0;
            const tgt = Number(o.target_price) || 0;
            const rem = Number(o.bars_remaining != null ? o.bars_remaining : 0);
            return `<tr>
              <td><b>${safeSym}</b><div class="pos-sub">${escHtml(String(o.strategy_name || '').replace(/_/g,' '))}</div></td>
              <td class="num">${qty}</td>
              <td class="num"><b>₹${lim.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})}</b></td>
              <td class="num">₹${stop.toFixed(2)} / ₹${tgt.toFixed(2)}</td>
              <td><span class="pill warn">⏳ Waiting • ${rem}d left</span></td>
              <td><button class="btn danger-ghost sm" onclick="cancelPendingOrderUI('${safeSym}', ${qty}, ${lim.toFixed(2)}, this)" data-tip="Cancel this queued buy order and free up the reserved cash.">✕ Cancel</button></td>
            </tr>`;
          }).join('');
        } else {
          pendWrap.style.display = 'none';
          pendBody.innerHTML = '';
        }
      }
      refreshWatchdogs();
    }catch(err){
      document.getElementById('connBannerMsg').textContent = 'Cannot reach local AgentTradeHarness server (' + (err.message || err) + ').';
      document.getElementById('connBanner').style.display = 'flex';
    }
  };
  return btn ? withBusy(btn, 'Refreshing...', run) : run();
}

function scrollToPositions(){
  const overviewTab = document.getElementById('tab-overview');
  if(overviewTab && !overviewTab.classList.contains('active')){
    openTab('overview', document.querySelector('.nav-btn[data-tab="overview"]'));
  }
  const el = document.getElementById('positionsCard');
  if(!el) return;
  el.scrollIntoView({behavior:'smooth', block:'center'});
  el.classList.remove('flash-focus');
  void el.offsetWidth;
  el.classList.add('flash-focus');
}

let ACTIVE_MODAL_POS = null;

function closeModals(){
  ['modifyPosModal','closePosModal','agentConnectModal'].forEach(id=>{
    const el = document.getElementById(id);
    if(el) el.classList.remove('open');
  });
  ACTIVE_MODAL_POS = null;
}

document.addEventListener('keydown', ev=>{
  if(ev.key === 'Escape'){
    const m = document.getElementById('agentConnectModal');
    if(m && m.classList.contains('open')) closeModals();
  }
});

let AGENT_CONNECT_DATA = null;
let AGENT_CONNECT_TAB = 'claude_desktop_and_claude_code';
let AGENT_COPY_SLOTS = [];

function registerAgentCopySlot(text){
  AGENT_COPY_SLOTS.push(String(text || ''));
  return AGENT_COPY_SLOTS.length - 1;
}

async function copyAgentSlot(idx, btn){
  const txt = AGENT_COPY_SLOTS[idx] || '';
  if(!txt) return;
  try {
    if(navigator.clipboard && navigator.clipboard.writeText){
      await navigator.clipboard.writeText(txt);
    } else {
      const ta = document.createElement('textarea');
      ta.value = txt;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    if(btn){
      const prev = btn.textContent;
      btn.textContent = '✓ Copied';
      setTimeout(()=>{ btn.textContent = prev; }, 1600);
    }
    toast('Copied to clipboard');
  } catch(e){
    toast('Copy failed — select and copy manually');
  }
}

async function openAgentConnectModal(){
  const modal = document.getElementById('agentConnectModal');
  if(!modal) return;
  modal.classList.add('open');
  const meta = document.getElementById('agentConnectMeta');
  const epGrid = document.getElementById('agentConnectEndpoints');
  const tabsEl = document.getElementById('agentConnectTabs');
  const bodyEl = document.getElementById('agentConnectBody');
  const safetyEl = document.getElementById('agentConnectSafety');
  meta.innerHTML = '<span>Fetching live endpoints from <code>/api/agent/connect</code>...</span>';
  epGrid.innerHTML = '';
  tabsEl.innerHTML = '';
  bodyEl.innerHTML = '';
  safetyEl.style.display = 'none';
  try {
    const data = await apiFetch('/api/agent/connect');
    if(!data || !data.ok) throw new Error((data && data.error) || 'Failed to load agent guide');
    AGENT_CONNECT_DATA = data;
    renderAgentConnectModal();
  } catch(err){
    meta.innerHTML = '<span style="color:var(--red-text)">Could not load agent connection guide: ' + escHtml(err.message || err) + '</span>';
  }
}

function renderAgentConnectModal(){
  const data = AGENT_CONNECT_DATA;
  if(!data) return;
  AGENT_COPY_SLOTS = [];
  const meta = document.getElementById('agentConnectMeta');
  const epGrid = document.getElementById('agentConnectEndpoints');
  const tabsEl = document.getElementById('agentConnectTabs');
  const safetyEl = document.getElementById('agentConnectSafety');
  const srv = data.server || {};
  meta.innerHTML =
    '<span class="agent-pill-tag">⚡ ' + escHtml(srv.name || 'agent-trade-harness') + ' v' + escHtml(srv.version || '22.0.0') + '</span>' +
    '<span class="agent-pill-tag">🧰 ' + escHtml(String(data.tool_count || 0)) + ' Tools</span>' +
    '<span class="agent-pill-tag">🔌 MCP Streamable HTTP + stdio + OpenAPI 3.1</span>';

  const eps = data.endpoints || {};
  const epItems = [
    ['MCP Streamable HTTP', eps.mcp_streamable_http],
    ['OpenAPI 3.1 Schema', eps.openapi_3_1_schema],
    ['Universal Tool Call', eps.universal_tool_call],
  ].filter(x => x[1]);
  epGrid.innerHTML = epItems.map(([label, val])=>{
    const slot = registerAgentCopySlot(val);
    return '<div class="agent-ep-row">' +
      '<span class="agent-ep-label">' + escHtml(label) + '</span>' +
      '<span class="agent-ep-val" title="' + escHtml(val) + '">' + escHtml(val) + '</span>' +
      '<button class="btn ghost sm" onclick="copyAgentSlot(' + slot + ', this)">Copy</button>' +
      '</div>';
  }).join('');

  const tabDefs = [
    ['claude_desktop_and_claude_code', 'Claude'],
    ['gemini_cli', 'Gemini CLI'],
    ['chatgpt_custom_connector_or_gpt_actions', 'ChatGPT'],
    ['grok_and_openai_compatible_function_calling', 'Grok / REST'],
    ['cursor_windsurf_and_lm_studio', 'Cursor / LM Studio'],
  ];
  tabsEl.innerHTML = tabDefs.map(([key, label])=>{
    const active = key === AGENT_CONNECT_TAB ? ' active' : '';
    return '<button class="agent-tab-btn' + active + '" data-client="' + escHtml(key) + '" onclick="selectAgentConnectClient(this.dataset.client)">' + escHtml(label) + '</button>';
  }).join('');

  renderAgentConnectClientBody();

  const locks = Array.isArray(data.safety_guarantees) ? data.safety_guarantees : [];
  const firstCall = data.first_call_for_any_agent || '';
  if(locks.length || firstCall){
    safetyEl.style.display = 'block';
    safetyEl.innerHTML =
      '<strong>🛡️ SEBI &amp; Paper-Trading Safety Guarantees</strong>' +
      (firstCall ? '<div style="margin-top:4px;font-size:11.5px;color:var(--muted)"><strong>First call for any agent:</strong> ' + escHtml(firstCall) + '</div>' : '') +
      '<ul>' + locks.map(x => '<li>' + escHtml(x) + '</li>').join('') + '</ul>' +
      '<div class="agent-warn-note">⚠️ Keep this server bound to localhost only; never expose it publicly without authentication.</div>';
  }
}

function selectAgentConnectClient(key){
  AGENT_CONNECT_TAB = key;
  renderAgentConnectModal();
}

function renderAgentConnectClientBody(){
  const bodyEl = document.getElementById('agentConnectBody');
  const clients = (AGENT_CONNECT_DATA && AGENT_CONNECT_DATA.clients) || {};
  const cfg = clients[AGENT_CONNECT_TAB] || {};
  const blocks = [];
  const addBlock = (title, value)=>{
    if(value === undefined || value === null || value === '') return;
    const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
    const slot = registerAgentCopySlot(text);
    blocks.push(
      '<div class="agent-snip-block">' +
        '<div class="agent-snip-hdr"><span>' + escHtml(title) + '</span>' +
        '<button class="btn ghost sm" onclick="copyAgentSlot(' + slot + ', this)">Copy</button></div>' +
        '<pre class="agent-code-pre">' + escHtml(text) + '</pre>' +
      '</div>'
    );
  };
  if(cfg.recommended_transport){
    blocks.push('<div class="sub" style="margin-bottom:10px"><strong>Recommended transport:</strong> ' + escHtml(cfg.recommended_transport) + '</div>');
  }
  if(AGENT_CONNECT_TAB === 'claude_desktop_and_claude_code'){
    addBlock('Claude Code CLI (Streamable HTTP — Recommended)', cfg.claude_code_cli_http);
    addBlock('Claude Code CLI (stdio)', cfg.claude_code_cli_stdio);
    addBlock('Claude Desktop (claude_desktop_config.json)', cfg.claude_desktop_config_json);
  } else if(AGENT_CONNECT_TAB === 'gemini_cli'){
    addBlock('Gemini CLI Command', cfg.cli_add_command);
    addBlock('Gemini CLI (~/.gemini/settings.json)', cfg.settings_json_snippet);
  } else if(AGENT_CONNECT_TAB === 'chatgpt_custom_connector_or_gpt_actions'){
    addBlock('ChatGPT MCP Connector URL', cfg.mcp_url);
    addBlock('Custom GPT OpenAPI 3.1 Schema URL', cfg.openapi_schema_url);
    if(cfg.note) blocks.push('<div class="sub">' + escHtml(cfg.note) + '</div>');
  } else if(AGENT_CONNECT_TAB === 'grok_and_openai_compatible_function_calling'){
    addBlock('OpenAPI 3.1 Schema URL', cfg.openapi_schema_url);
    addBlock('Universal Tool Call Endpoint (POST)', cfg.universal_call_url);
  } else if(AGENT_CONNECT_TAB === 'cursor_windsurf_and_lm_studio'){
    addBlock('MCP JSON Snippet (Cursor / Windsurf / LM Studio)', cfg.mcp_json_snippet);
  }
  bodyEl.innerHTML = blocks.join('') || '<div class="sub">No connection snippet available for this client.</div>';
}

function openModifyPosModal(symbol){
  const pos = (CURRENT_STATE.positions_enriched || CURRENT_STATE.positions || {})[symbol];
  if(!pos){ toast('Position not found'); return; }
  ACTIVE_MODAL_POS = {symbol, ...pos};
  document.getElementById('modPosTitle').textContent = `✏️ Edit SL / Target — ${symbol}`;
  const entry = Number(pos.entry_price || 0);
  const lastP = Number(pos.last_price != null ? pos.last_price : entry);
  document.getElementById('modPosMeta').textContent = `Holding ${pos.quantity} shares • Avg Buy ₹${entry.toFixed(2)} • Last ₹${lastP.toFixed(2)}`;
  document.getElementById('modPosSl').value = Number(pos.stop_loss || 0).toFixed(2);
  document.getElementById('modPosTp').value = Number(pos.target_price || 0).toFixed(2);
  updateModifyPreview();
  document.getElementById('modifyPosModal').classList.add('open');
}

function updateModifyPreview(){
  if(!ACTIVE_MODAL_POS) return;
  const sl = Number(document.getElementById('modPosSl').value);
  const tp = Number(document.getElementById('modPosTp').value);
  const entry = Number(ACTIVE_MODAL_POS.entry_price || 0);
  const qty = Number(ACTIVE_MODAL_POS.quantity || 0);
  const prev = document.getElementById('modPosPreview');
  if(!(sl > 0) || !(tp > 0)){ prev.textContent = 'Enter positive prices for both Stop-Loss and Target.'; return; }
  if(sl >= tp){ prev.innerHTML = '<span style="color:var(--red-text)">⚠️ Stop-Loss must be lower than Target Price.</span>'; return; }
  const risk = (entry - sl) * qty;
  const reward = (tp - entry) * qty;
  const rr = risk > 0 ? (reward / risk).toFixed(2) + 'R' : 'Risk-Free / Profit Locked';
  const stage = sl > entry ? 'Profit Locked (Trailing)' : (sl >= entry ? 'Risk-Free (Breakeven)' : 'Protected (Initial Stop)');
  prev.innerHTML = `New Status: <b>${stage}</b><br>Max Risk vs Entry: <b>${risk > 0 ? '-₹'+risk.toLocaleString('en-IN',{maximumFractionDigits:0}) : '+₹'+Math.abs(risk).toLocaleString('en-IN',{maximumFractionDigits:0})+' locked'}</b> • Target Gain: <b>+₹${Math.max(0,reward).toLocaleString('en-IN',{maximumFractionDigits:0})}</b> (${rr})`;
}

async function confirmModifyPosUI(btn){
  if(!ACTIVE_MODAL_POS) return;
  const sl = Number(document.getElementById('modPosSl').value);
  const tp = Number(document.getElementById('modPosTp').value);
  if(!(sl > 0) || !(tp > 0) || sl >= tp){ toast('Stop-Loss must be positive and below Target'); return; }
  const sym = ACTIVE_MODAL_POS.symbol;
  const res = await postAction('/api/positions/modify', {symbol: sym, stop_loss: sl, target_price: tp}, btn);
  if(res && res.ok){
    closeModals();
    if(NSEChart && NSEChart.symbol && NSEChart.symbol.replace('.NS','') === sym.replace('.NS','')){
      loadNseChart(NSEChart.symbol, NSEChart.tf);
    }
  }
}

function openClosePosModal(symbol){
  const pos = (CURRENT_STATE.positions_enriched || CURRENT_STATE.positions || {})[symbol];
  if(!pos){ toast('Position not found'); return; }
  ACTIVE_MODAL_POS = {symbol, ...pos};
  const qty = Number(pos.quantity || 0);
  const entry = Number(pos.entry_price || 0);
  const lastP = Number(pos.last_price != null ? pos.last_price : entry);
  document.getElementById('clsPosTitle').textContent = `🚪 Close Position — ${symbol}`;
  document.getElementById('clsPosMeta').textContent = `Holding ${qty} shares • Avg Buy ₹${entry.toFixed(2)} • Est. Exit ₹${lastP.toFixed(2)}`;
  const inp = document.getElementById('clsPosQty');
  inp.max = qty;
  inp.value = qty;
  updateClosePreview();
  document.getElementById('closePosModal').classList.add('open');
}

function setCloseQtyPct(pct){
  if(!ACTIVE_MODAL_POS) return;
  const total = Number(ACTIVE_MODAL_POS.quantity || 1);
  const q = Math.max(1, Math.min(total, Math.round(total * pct)));
  document.getElementById('clsPosQty').value = q;
  updateClosePreview();
}

function updateClosePreview(){
  if(!ACTIVE_MODAL_POS) return;
  const total = Number(ACTIVE_MODAL_POS.quantity || 0);
  const q = Math.max(0, Math.min(total, parseInt(document.getElementById('clsPosQty').value || '0', 10) || 0));
  const entry = Number(ACTIVE_MODAL_POS.entry_price || 0);
  const lastP = Number(ACTIVE_MODAL_POS.last_price != null ? ACTIVE_MODAL_POS.last_price : entry);
  const proceeds = q * lastP;
  const grossPnl = (lastP - entry) * q;
  const rem = total - q;
  const sign = grossPnl >= 0 ? '+' : '-';
  const cls = grossPnl >= 0 ? 'pnl-pos' : 'pnl-neg';
  document.getElementById('clsPosPreview').innerHTML = `Closing <b>${q} of ${total}</b> shares (${rem > 0 ? rem + ' will remain open' : 'full exit'})<br>Est. Proceeds: <b>₹${proceeds.toLocaleString('en-IN',{maximumFractionDigits:0})}</b> • Est. Gross P&amp;L: <span class="${cls}">${sign}₹${Math.abs(grossPnl).toLocaleString('en-IN',{maximumFractionDigits:0})}</span>`;
}

async function confirmClosePosUI(btn){
  if(!ACTIVE_MODAL_POS) return;
  const total = Number(ACTIVE_MODAL_POS.quantity || 0);
  const q = parseInt(document.getElementById('clsPosQty').value || '0', 10) || 0;
  if(q < 1 || q > total){ toast(`Enter quantity between 1 and ${total}`); return; }
  const sym = ACTIVE_MODAL_POS.symbol;
  const res = await postAction('/api/positions/close', {symbol: sym, qty: q}, btn);
  if(res && res.ok){
    closeModals();
    if(NSEChart && NSEChart.symbol && NSEChart.symbol.replace('.NS','') === sym.replace('.NS','')){
      loadNseChart(NSEChart.symbol, NSEChart.tf);
    }
  }
}

/* OpenTick-Inspired Zero-Dependency HTML5 Canvas Candlestick Chart Engine */
const NSEChart = {
  symbol: '',
  tf: '1d',
  candles: [],
  position: null,
  pendingOrder: null,
  ind: { ema: true, bb: false, trend: true, rsi: true },
  viewStart: 0,
  viewCount: 85,
  hoverIdx: -1,
  hoverX: -1,
  hoverY: -1,
  dragging: false,
  dragX: 0,
  dragStart: 0,
  replayActive: false,
  replayEnd: 0,
  replayTimer: null,
  replaySpeed: 1,
  bound: false,

  visibleData(){
    const total = this.replayActive ? Math.max(10, Math.min(this.replayEnd, this.candles.length)) : this.candles.length;
    return this.candles.slice(0, total);
  },

  setData(d){
    this.stopReplayTimer();
    this.symbol = d.symbol || '';
    this.tf = d.tf || '1d';
    this.candles = Array.isArray(d.candles) ? d.candles : [];
    this.position = d.position || null;
    this.pendingOrder = d.pending_order || null;
    this.replayActive = false;
    this.replayEnd = this.candles.length;
    const rb = document.getElementById('chartReplayBar');
    if(rb) rb.classList.remove('open');
    const rt = document.getElementById('cReplayToggle');
    if(rt) rt.classList.remove('on');
    this.resetView();
    this.bindEvents();
    this.render();
  },

  resetView(){
    const data = this.visibleData();
    this.viewCount = Math.min(data.length || 60, 85);
    this.viewStart = Math.max(0, data.length - this.viewCount);
    this.render();
  },

  zoom(factor){
    const data = this.visibleData();
    if(!data.length) return;
    const oldCount = this.viewCount;
    const newCount = Math.max(18, Math.min(data.length, Math.round(oldCount * factor)));
    const rightEdge = this.viewStart + oldCount;
    this.viewCount = newCount;
    this.viewStart = Math.max(0, Math.min(data.length - newCount, rightEdge - newCount));
    this.render();
  },

  toggleReplay(force){
    if(!this.candles.length) return;
    const next = typeof force === 'boolean' ? force : !this.replayActive;
    this.stopReplayTimer();
    this.replayActive = next;
    const rb = document.getElementById('chartReplayBar');
    const rt = document.getElementById('cReplayToggle');
    if(next){
      this.replayEnd = Math.max(20, Math.floor(this.candles.length * 0.65));
      if(rb) rb.classList.add('open');
      if(rt) rt.classList.add('on');
      this.viewCount = Math.min(this.replayEnd, 70);
      this.viewStart = Math.max(0, this.replayEnd - this.viewCount);
    } else {
      this.replayEnd = this.candles.length;
      if(rb) rb.classList.remove('open');
      if(rt) rt.classList.remove('on');
      this.resetView();
    }
    this.updateReplayUI();
    this.render();
  },

  stopReplayTimer(){
    if(this.replayTimer){ clearInterval(this.replayTimer); this.replayTimer = null; }
    const pb = document.getElementById('replayPlayBtn');
    if(pb) pb.textContent = '▶ Play';
  },

  toggleReplayPlay(){
    if(!this.replayActive) return;
    if(this.replayTimer){ this.stopReplayTimer(); return; }
    const pb = document.getElementById('replayPlayBtn');
    if(pb) pb.textContent = '⏸ Pause';
    const ms = Math.max(120, Math.round(650 / this.replaySpeed));
    this.replayTimer = setInterval(()=>{
      if(this.replayEnd >= this.candles.length){ this.stopReplayTimer(); return; }
      this.stepReplay(1);
    }, ms);
  },

  stepReplay(n){
    if(!this.replayActive) return;
    this.replayEnd = Math.max(15, Math.min(this.candles.length, this.replayEnd + n));
    this.viewStart = Math.max(0, this.replayEnd - this.viewCount);
    this.updateReplayUI();
    this.render();
  },

  cycleReplaySpeed(){
    const speeds = [1, 2, 5];
    const idx = (speeds.indexOf(this.replaySpeed) + 1) % speeds.length;
    this.replaySpeed = speeds[idx];
    const sb = document.getElementById('replaySpeedBtn');
    if(sb) sb.textContent = this.replaySpeed + '×';
    if(this.replayTimer){ this.stopReplayTimer(); this.toggleReplayPlay(); }
  },

  updateReplayUI(){
    const lbl = document.getElementById('replayPosLabel');
    if(lbl) lbl.textContent = `Bar ${this.replayEnd} / ${this.candles.length}`;
  },

  bindEvents(){
    if(this.bound) return;
    const cv = document.getElementById('nseChartCanvas');
    if(!cv) return;
    this.bound = true;
    cv.addEventListener('wheel', e=>{
      e.preventDefault();
      this.zoom(e.deltaY > 0 ? 1.15 : 0.85);
    }, {passive:false});
    const updateHover = e=>{
      const r = cv.getBoundingClientRect();
      const x = e.clientX - r.left;
      const y = e.clientY - r.top;
      const plotW = Math.max(1, r.width - 82);
      const data = this.visibleData();
      if(!data.length) return;
      this.hoverX = x;
      this.hoverY = y;
      const rel = Math.max(0, Math.min(0.999, (x - 10) / plotW));
      const idx = this.viewStart + Math.floor(rel * this.viewCount);
      this.hoverIdx = Math.max(0, Math.min(data.length - 1, idx));
      this.render();
    };
    cv.addEventListener('mousedown', e=>{
      this.dragging = true;
      this.dragX = e.clientX;
      this.dragStart = this.viewStart;
      updateHover(e);
    });
    window.addEventListener('mouseup', ()=>{ this.dragging = false; });
    const onMove = e=>{
      const r = cv.getBoundingClientRect();
      const plotW = Math.max(1, r.width - 82);
      const data = this.visibleData();
      if(this.dragging && data.length){
        const dx = e.clientX - this.dragX;
        const barsShift = Math.round((-dx / plotW) * this.viewCount);
        this.viewStart = Math.max(0, Math.min(Math.max(0, data.length - this.viewCount), this.dragStart + barsShift));
        this.render();
        return;
      }
      updateHover(e);
    };
    cv.addEventListener('mousemove', onMove);
    cv.addEventListener('pointermove', onMove);
    cv.addEventListener('mouseleave', ()=>{
      this.hoverIdx = -1;
      this.hoverX = -1;
      this.hoverY = -1;
      this.render();
    });
    window.addEventListener('resize', ()=>{ if(this.candles.length) this.render(); });
  },

  render(){
    const cv = document.getElementById('nseChartCanvas');
    if(!cv) return;
    const rect = cv.getBoundingClientRect();
    if(rect.width < 40 || rect.height < 40) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(rect.width * dpr);
    cv.height = Math.round(rect.height * dpr);
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const cs = getComputedStyle(document.documentElement);
    const colBg = cs.getPropertyValue('--surface').trim() || '#0f0f12';
    const colBorder = cs.getPropertyValue('--border').trim() || '#27272c';
    const colMuted = cs.getPropertyValue('--muted').trim() || '#9a9aa6';
    const colText = cs.getPropertyValue('--text-strong').trim() || '#ffffff';
    const colUp = cs.getPropertyValue('--green').trim() || '#22c55e';
    const colDn = cs.getPropertyValue('--red').trim() || '#ef4444';
    const colBlue = cs.getPropertyValue('--blue').trim() || '#3b82f6';
    const colAmber = cs.getPropertyValue('--amber').trim() || '#f59e0b';
    const colIndigo = cs.getPropertyValue('--indigo').trim() || '#6366f1';

    const W = rect.width, H = rect.height;
    ctx.fillStyle = colBg;
    ctx.fillRect(0, 0, W, H);

    const allData = this.visibleData();
    if(!allData.length){
      ctx.fillStyle = colMuted;
      ctx.font = '13px system-ui, sans-serif';
      ctx.fillText('No candle data available for this timeframe.', 20, 40);
      return;
    }

    const start = Math.max(0, Math.min(this.viewStart, Math.max(0, allData.length - this.viewCount)));
    const slice = allData.slice(start, start + this.viewCount);
    const padL = 10, padR = 72, padT = 14, padB = 22;
    const showRsi = this.ind.rsi;
    const rsiH = showRsi ? 78 : 0;
    const gapH = showRsi ? 12 : 0;
    const mainH = H - padT - padB - rsiH - gapH;
    const plotW = W - padL - padR;

    let minP = Infinity, maxP = -Infinity, maxV = 0;
    slice.forEach(c=>{
      if(c.l != null && c.l < minP) minP = c.l;
      if(c.h != null && c.h > maxP) maxP = c.h;
      if(this.ind.bb){
        if(c.bb_lo != null && c.bb_lo < minP) minP = c.bb_lo;
        if(c.bb_up != null && c.bb_up > maxP) maxP = c.bb_up;
      }
      if(c.v > maxV) maxV = c.v;
    });
    if(this.position){
      [this.position.entry_price, this.position.stop_loss, this.position.target_price].forEach(lv=>{
        const v = Number(lv);
        if(v > 0){ minP = Math.min(minP, v); maxP = Math.max(maxP, v); }
      });
    }
    const padRange = Math.max(0.5, (maxP - minP) * 0.08);
    minP -= padRange; maxP += padRange;
    const yOf = p => padT + (1 - (p - minP) / Math.max(1e-6, maxP - minP)) * mainH;
    const stepX = plotW / Math.max(1, slice.length);
    const xOf = i => padL + (i + 0.5) * stepX;

    // Horizontal grid + Y-axis labels
    ctx.strokeStyle = colBorder;
    ctx.lineWidth = 0.6;
    ctx.font = '11px system-ui, sans-serif';
    ctx.fillStyle = colMuted;
    for(let g = 0; g <= 4; g++){
      const p = minP + ((maxP - minP) * g) / 4;
      const y = Math.round(yOf(p)) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
      ctx.fillText('₹' + p.toFixed(1), W - padR + 6, y + 4);
    }

    // Bollinger Bands shaded envelope
    if(this.ind.bb){
      ctx.beginPath();
      let started = false;
      slice.forEach((c, i)=>{ if(c.bb_up != null){ const x = xOf(i), y = yOf(c.bb_up); if(!started){ ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y); }});
      for(let i = slice.length - 1; i >= 0; i--){ const c = slice[i]; if(c.bb_lo != null) ctx.lineTo(xOf(i), yOf(c.bb_lo)); }
      ctx.closePath();
      ctx.fillStyle = 'rgba(99,102,241,0.10)';
      ctx.fill();
    }

    // Volume bars (bottom 18% of main pane)
    const volH = mainH * 0.18;
    slice.forEach((c, i)=>{
      if(!maxV || !c.v) return;
      const h = (c.v / maxV) * volH;
      const bw = Math.max(1.5, stepX * 0.62);
      ctx.fillStyle = (c.c >= c.o) ? 'rgba(34,197,94,0.22)' : 'rgba(239,68,68,0.22)';
      ctx.fillRect(xOf(i) - bw / 2, padT + mainH - h, bw, h);
    });

    // Candlesticks
    const bodyW = Math.max(2, Math.min(14, stepX * 0.64));
    slice.forEach((c, i)=>{
      if(c.o == null || c.c == null || c.h == null || c.l == null) return;
      const x = xOf(i);
      const isUp = c.c >= c.o;
      const col = isUp ? colUp : colDn;
      ctx.strokeStyle = col;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(x, yOf(c.h));
      ctx.lineTo(x, yOf(c.l));
      ctx.stroke();
      const y1 = yOf(Math.max(c.o, c.c));
      const y2 = yOf(Math.min(c.o, c.c));
      ctx.fillStyle = col;
      ctx.fillRect(x - bodyW / 2, y1, bodyW, Math.max(1.5, y2 - y1));
    });

    // Line overlays helper
    const drawLine = (key, color, dash=[])=>{
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.setLineDash(dash);
      ctx.beginPath();
      let started = false;
      slice.forEach((c, i)=>{
        const v = c[key];
        if(v != null){
          const x = xOf(i), y = yOf(v);
          if(!started){ ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
      ctx.restore();
    };
    if(this.ind.ema){ drawLine('ema20', colBlue); drawLine('ema50', colAmber); }
    if(this.ind.trend){ drawLine(this.tf === '1d' ? 'sma200' : 'vwap', colIndigo, [4, 3]); }
    if(this.ind.bb){ drawLine('bb_up', 'rgba(99,102,241,0.55)', [3, 3]); drawLine('bb_lo', 'rgba(99,102,241,0.55)', [3, 3]); }

    // Open Position / Pending Order horizontal levels
    const drawPriceLevel = (price, label, color)=>{
      const p = Number(price);
      if(!(p > 0)) return;
      const y = yOf(p);
      if(y < padT || y > padT + mainH) return;
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.3;
      ctx.setLineDash([5, 4]);
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = color;
      ctx.fillRect(W - padR + 2, y - 9, padR - 4, 18);
      ctx.fillStyle = '#ffffff';
      ctx.font = 'bold 10px system-ui, sans-serif';
      ctx.fillText(label + ' ' + p.toFixed(0), W - padR + 5, y + 3.5);
      ctx.restore();
    };
    if(this.position){
      drawPriceLevel(this.position.entry_price, 'BUY', colBlue);
      drawPriceLevel(this.position.stop_loss, 'SL', colDn);
      drawPriceLevel(this.position.target_price, 'TP', colUp);
    } else if(this.pendingOrder){
      drawPriceLevel(this.pendingOrder.limit_price, 'LIM', colAmber);
      drawPriceLevel(this.pendingOrder.stop_loss, 'SL', colDn);
      drawPriceLevel(this.pendingOrder.target_price, 'TP', colUp);
    }

    // RSI 14 sub-pane
    if(showRsi){
      const rTop = padT + mainH + gapH;
      ctx.strokeStyle = colBorder;
      ctx.lineWidth = 0.8;
      ctx.beginPath(); ctx.moveTo(padL, rTop); ctx.lineTo(W - padR, rTop); ctx.stroke();
      const yRsi = v => rTop + (1 - Math.max(0, Math.min(100, v)) / 100) * rsiH;
      [70, 30].forEach(lv=>{
        const y = yRsi(lv);
        ctx.save();
        ctx.strokeStyle = colBorder;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = colMuted;
        ctx.font = '10px system-ui, sans-serif';
        ctx.fillText(String(lv), W - padR + 6, y + 3);
      });
      ctx.strokeStyle = colIndigo;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      let started = false;
      slice.forEach((c, i)=>{
        if(c.rsi != null){
          const x = xOf(i), y = yRsi(c.rsi);
          if(!started){ ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
      ctx.fillStyle = colMuted;
      ctx.font = 'bold 10px system-ui, sans-serif';
      ctx.fillText('RSI(14)', padL + 4, rTop + 12);
    }

    // X-axis time labels
    ctx.fillStyle = colMuted;
    ctx.font = '10.5px system-ui, sans-serif';
    const xTicks = Math.min(6, slice.length);
    for(let k = 0; k < xTicks; k++){
      const idx = Math.floor((k * (slice.length - 1)) / Math.max(1, xTicks - 1));
      const lbl = String(slice[idx].t || '').slice(this.tf === '1d' ? 2 : 5);
      ctx.fillText(lbl, Math.max(padL, xOf(idx) - 22), H - 6);
    }

    // Crosshair, Axis Pills & Floating Plot-Area Tooltip
    const isHovering = (this.hoverIdx >= start && this.hoverIdx < start + slice.length);
    const inspectIdx = isHovering ? (this.hoverIdx - start) : (slice.length - 1);
    const bar = slice[inspectIdx];
    if(bar){
      if(isHovering){
        const hx = xOf(inspectIdx);
        const closeY = yOf(Number(bar.c || 0));
        const hy = (this.hoverY >= padT && this.hoverY <= H - padB) ? this.hoverY : closeY;
        const colTipBg = cs.getPropertyValue('--popover-bg').trim() || '#18181c';
        const colTipBorder = cs.getPropertyValue('--border-strong').trim() || '#3b3b44';

        // Vertical & horizontal dashed crosshair
        ctx.save();
        ctx.strokeStyle = colMuted;
        ctx.lineWidth = 0.85;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(hx, padT); ctx.lineTo(hx, H - padB); ctx.stroke();
        if(hy >= padT && hy <= padT + mainH){
          ctx.beginPath(); ctx.moveTo(padL, hy); ctx.lineTo(W - padR, hy); ctx.stroke();
        } else if(showRsi && hy >= padT + mainH + gapH && hy <= H - padB){
          ctx.beginPath(); ctx.moveTo(padL, hy); ctx.lineTo(W - padR, hy); ctx.stroke();
        }
        ctx.restore();

        // Highlight dot on candle close
        ctx.save();
        ctx.fillStyle = (bar.c >= bar.o) ? colUp : colDn;
        ctx.beginPath();
        ctx.arc(hx, closeY, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = colBg;
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.restore();

        // Right Y-axis price / RSI pill at cursor height
        ctx.save();
        if(hy >= padT && hy <= padT + mainH){
          const hoverPrice = maxP - ((hy - padT) / Math.max(1, mainH)) * (maxP - minP);
          ctx.fillStyle = colBlue;
          ctx.fillRect(W - padR + 2, hy - 9, padR - 4, 18);
          ctx.fillStyle = '#ffffff';
          ctx.font = 'bold 10px ui-monospace, Menlo, monospace';
          ctx.fillText('₹' + hoverPrice.toFixed(1), W - padR + 5, hy + 3.5);
        } else if(showRsi && hy >= padT + mainH + gapH && hy <= H - padB){
          const rTop = padT + mainH + gapH;
          const hoverRsi = Math.max(0, Math.min(100, (1 - (hy - rTop) / Math.max(1, rsiH)) * 100));
          ctx.fillStyle = colIndigo;
          ctx.fillRect(W - padR + 2, hy - 9, padR - 4, 18);
          ctx.fillStyle = '#ffffff';
          ctx.font = 'bold 10px ui-monospace, Menlo, monospace';
          ctx.fillText('RSI ' + hoverRsi.toFixed(0), W - padR + 5, hy + 3.5);
        }

        // Bottom X-axis date/time pill
        const timeTxt = String(bar.t || '');
        ctx.font = 'bold 10px ui-monospace, Menlo, monospace';
        const tw = Math.max(54, ctx.measureText(timeTxt).width + 12);
        const tx = Math.max(padL, Math.min(W - padR - tw, hx - tw / 2));
        ctx.fillStyle = colTipBg;
        ctx.fillRect(tx, H - padB + 2, tw, 18);
        ctx.strokeStyle = colTipBorder;
        ctx.lineWidth = 1;
        ctx.strokeRect(tx, H - padB + 2, tw, 18);
        ctx.fillStyle = colText;
        ctx.fillText(timeTxt, tx + 6, H - padB + 14);

        // Floating rich OHLCV + Indicator tooltip card inside plot area
        const chgVal = (bar.c != null && bar.o != null && bar.o > 0) ? ((bar.c - bar.o) / bar.o) * 100 : 0;
        const rows = [
          { k: 'Open', v: '₹' + Number(bar.o || 0).toFixed(2), c: colText },
          { k: 'High', v: '₹' + Number(bar.h || 0).toFixed(2), c: colText },
          { k: 'Low', v: '₹' + Number(bar.l || 0).toFixed(2), c: colText },
          { k: 'Close', v: '₹' + Number(bar.c || 0).toFixed(2) + ` (${chgVal>=0?'+':''}${chgVal.toFixed(2)}%)`, c: chgVal >= 0 ? colUp : colDn },
          { k: 'Vol', v: Number(bar.v || 0).toLocaleString('en-IN'), c: colText },
        ];
        if(this.ind.ema && bar.ema20 != null) rows.push({ k: 'EMA 20', v: '₹' + bar.ema20.toFixed(1), c: colBlue });
        if(this.ind.ema && bar.ema50 != null) rows.push({ k: 'EMA 50', v: '₹' + bar.ema50.toFixed(1), c: colAmber });
        if(this.ind.trend){
          if(this.tf === '1d' && bar.sma200 != null) rows.push({ k: 'SMA 200', v: '₹' + bar.sma200.toFixed(1), c: colIndigo });
          if(this.tf !== '1d' && bar.vwap != null) rows.push({ k: 'VWAP', v: '₹' + bar.vwap.toFixed(1), c: colIndigo });
        }
        if(this.ind.rsi && bar.rsi != null) rows.push({ k: 'RSI 14', v: bar.rsi.toFixed(1), c: colIndigo });

        const boxW = 196;
        const rowH = 16;
        const boxH = 30 + rows.length * rowH + 8;
        let bx = hx + 16;
        if(bx + boxW > W - padR - 8) bx = hx - boxW - 16;
        bx = Math.max(padL + 6, bx);
        let by = Math.min(Math.max(padT + 8, hy - boxH / 2), Math.max(padT + 8, padT + mainH - boxH - 6));

        // Rounded tooltip card with drop shadow
        ctx.shadowColor = 'rgba(0,0,0,0.38)';
        ctx.shadowBlur = 14;
        ctx.shadowOffsetY = 4;
        ctx.fillStyle = colTipBg;
        ctx.beginPath();
        if(ctx.roundRect) ctx.roundRect(bx, by, boxW, boxH, 9);
        else ctx.rect(bx, by, boxW, boxH);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
        ctx.strokeStyle = colTipBorder;
        ctx.lineWidth = 1;
        ctx.stroke();

        // Tooltip header
        ctx.fillStyle = colText;
        ctx.font = 'bold 11.5px -apple-system, BlinkMacSystemFont, sans-serif';
        ctx.fillText(`${this.symbol.replace('.NS','')} • ${timeTxt}`, bx + 10, by + 18);
        ctx.strokeStyle = colBorder;
        ctx.beginPath(); ctx.moveTo(bx + 8, by + 24); ctx.lineTo(bx + boxW - 8, by + 24); ctx.stroke();

        // Tooltip rows
        rows.forEach((row, ri)=>{
          const ry = by + 39 + ri * rowH;
          ctx.fillStyle = colMuted;
          ctx.font = '11px -apple-system, BlinkMacSystemFont, sans-serif';
          ctx.textAlign = 'left';
          ctx.fillText(row.k, bx + 10, ry);
          ctx.fillStyle = row.c;
          ctx.font = '600 11px ui-monospace, Menlo, monospace';
          ctx.textAlign = 'right';
          ctx.fillText(row.v, bx + boxW - 10, ry);
        });
        ctx.textAlign = 'left';
        ctx.restore();
      }
      const chg = (bar.c != null && bar.o != null && bar.o > 0) ? ((bar.c - bar.o) / bar.o) * 100 : 0;
      const chgCol = chg >= 0 ? 'var(--green-text)' : 'var(--red-text)';
      const trendLbl = this.tf === '1d'
        ? (bar.sma200 != null ? `<span>SMA200 <b>₹${bar.sma200.toFixed(1)}</b></span>` : '')
        : (bar.vwap != null ? `<span>VWAP <b>₹${bar.vwap.toFixed(1)}</b></span>` : '');
      const ohlcEl = document.getElementById('chartOhlcBar');
      if(ohlcEl){
        ohlcEl.innerHTML = `<span><b>${escHtml(this.symbol)}</b> (${escHtml(this.tf.toUpperCase())})</span>`
          + `<span>${escHtml(bar.t)}</span>`
          + `<span>O <b>₹${Number(bar.o||0).toFixed(2)}</b></span>`
          + `<span>H <b>₹${Number(bar.h||0).toFixed(2)}</b></span>`
          + `<span>L <b>₹${Number(bar.l||0).toFixed(2)}</b></span>`
          + `<span>C <b style="color:${chgCol}">₹${Number(bar.c||0).toFixed(2)} (${chg>=0?'+':''}${chg.toFixed(2)}%)</b></span>`
          + `<span>Vol <b>${Number(bar.v||0).toLocaleString('en-IN')}</b></span>`
          + (bar.ema20 != null ? `<span>EMA20 <b>₹${bar.ema20.toFixed(1)}</b></span>` : '')
          + trendLbl
          + (bar.rsi != null ? `<span>RSI <b>${bar.rsi.toFixed(1)}</b></span>` : '');
      }
    }
  }
};

async function loadNseChart(symbol, tf='1d'){
  const sym = String(symbol || '').trim();
  if(!sym) return;
  const card = document.getElementById('ddChartCard');
  if(card) card.style.display = 'block';
  const titleEl = document.getElementById('ddChartTitle');
  if(titleEl) titleEl.textContent = `📈 Interactive NSE Chart — ${sym.toUpperCase().replace('.NS','')} (${tf.toUpperCase()})`;
  ['1d','15m','5m'].forEach(t=>{
    const el = document.getElementById('ctf_' + t);
    if(el) el.classList.toggle('on', t === tf);
  });
  const ohlc = document.getElementById('chartOhlcBar');
  if(ohlc) ohlc.textContent = `Loading ${tf.toUpperCase()} candles for ${sym.toUpperCase()}...`;
  try{
    const d = await apiFetch(`/api/candles?symbol=${encodeURIComponent(sym)}&tf=${encodeURIComponent(tf)}&limit=180`);
    if(!d.ok){
      if(ohlc) ohlc.textContent = d.error || 'Could not load candles.';
      return;
    }
    NSEChart.setData(d);
  }catch(err){
    if(ohlc) ohlc.textContent = 'Chart load error: ' + (err.message || err);
  }
}

function switchChartTf(tf){
  const sym = NSEChart.symbol || CURRENT_DD_SYMBOL || document.getElementById('ddSymbol')?.value?.trim();
  if(sym) loadNseChart(sym, tf);
}

function toggleChartInd(key){
  NSEChart.ind[key] = !NSEChart.ind[key];
  const btn = document.getElementById('cind_' + key);
  if(btn) btn.classList.toggle('on', !!NSEChart.ind[key]);
  NSEChart.render();
}

async function cancelPendingOrderUI(symbol, qty, limitPrice, btn){
  const ok = confirm(`Cancel pending BUY LIMIT for ${symbol} (${qty} shares @ ₹${Number(limitPrice).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})})?\\n\\nReserved cash will be freed immediately.`);
  if(!ok) return;
  await postAction('/api/orders/cancel', {symbol}, btn);
}

/* System-Default Light / Dark Theme Switcher */
function getSavedTheme(){
  try{ return localStorage.getItem('nse_advisor_theme') || 'auto'; }catch(e){ return 'auto'; }
}
function applyTheme(mode){
  const m = (mode === 'light' || mode === 'dark') ? mode : 'auto';
  try{ localStorage.setItem('nse_advisor_theme', m); }catch(e){}
  if(m === 'auto'){
    delete document.documentElement.dataset.theme;
  } else {
    document.documentElement.dataset.theme = m;
  }
  const btn = document.getElementById('themeToggleBtn');
  if(btn){
    const sysLight = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches;
    if(m === 'auto') btn.textContent = sysLight ? '🌗 Auto (Light)' : '🌗 Auto (Dark)';
    else if(m === 'light') btn.textContent = '☀️ Light';
    else btn.textContent = '🌙 Dark';
  }
  if(typeof NSEChart !== 'undefined' && NSEChart.candles && NSEChart.candles.length){
    requestAnimationFrame(()=>NSEChart.render());
  }
}
function cycleTheme(){
  const cur = getSavedTheme();
  const next = cur === 'auto' ? 'light' : (cur === 'light' ? 'dark' : 'auto');
  applyTheme(next);
  toast(next === 'auto' ? 'Theme set to Auto (follows Mac system appearance)' : `Theme switched to ${next === 'light' ? 'Light' : 'Dark'} mode`);
}
(function initThemeAndTips(){
  applyTheme(getSavedTheme());
  if(window.matchMedia){
    const mq = window.matchMedia('(prefers-color-scheme: light)');
    const onMq = ()=>{ if(getSavedTheme() === 'auto') applyTheme('auto'); };
    if(mq.addEventListener) mq.addEventListener('change', onMq);
  }
  const tipEl = document.getElementById('globalTip');
  if(!tipEl) return;
  let activeTarget = null;
  function showTip(el){
    const txt = el && el.getAttribute ? el.getAttribute('data-tip') : '';
    if(!txt) return;
    activeTarget = el;
    tipEl.textContent = txt;
    tipEl.classList.add('show');
    tipEl.setAttribute('aria-hidden', 'false');
    const r = el.getBoundingClientRect();
    const tw = tipEl.offsetWidth || 250;
    const th = tipEl.offsetHeight || 60;
    let left = r.left + (r.width / 2) - (tw / 2);
    left = Math.max(12, Math.min(left, window.innerWidth - tw - 12));
    let top = r.top - th - 10;
    if(top < 12) top = r.bottom + 10;
    tipEl.style.left = left + 'px';
    tipEl.style.top = top + 'px';
  }
  function hideTip(){
    activeTarget = null;
    tipEl.classList.remove('show');
    tipEl.setAttribute('aria-hidden', 'true');
  }
  document.addEventListener('mouseover', e=>{
    const t = e.target && e.target.closest ? e.target.closest('[data-tip]') : null;
    if(t) showTip(t); else if(activeTarget) hideTip();
  });
  document.addEventListener('focusin', e=>{
    const t = e.target && e.target.closest ? e.target.closest('[data-tip]') : null;
    if(t) showTip(t);
  });
  document.addEventListener('focusout', e=>{
    if(activeTarget && e.target === activeTarget) hideTip();
  });
  document.addEventListener('click', e=>{
    const t = e.target && e.target.closest ? e.target.closest('.help-tip[data-tip]') : null;
    if(t){
      if(activeTarget === t && tipEl.classList.contains('show')) hideTip();
      else showTip(t);
    } else if(activeTarget){
      hideTip();
    }
  });
  window.addEventListener('scroll', hideTip, true);
})();

/* Automatic Browser Reload when Local Server Restarts on Code Edit */
(function startHotReloadWatcher(){
  let bootId = null;
  let reloading = false;
  async function pollVersion(){
    if(reloading) return;
    try{
      const r = await fetch('/api/version', {cache:'no-store'});
      if(!r.ok) return;
      const d = await r.json();
      if(!d || !d.boot_id) return;
      if(bootId === null){
        bootId = d.boot_id;
      } else if(d.boot_id !== bootId){
        reloading = true;
        toast('🔄 Code updated — refreshing UI...');
        setTimeout(()=>window.location.reload(), 350);
      }
    }catch(e){
      /* Brief connection drop during server restart — next poll will catch new boot_id */
    }
  }
  pollVersion();
  setInterval(pollVersion, 2500);
})();

async function refreshWatchdogs(){
  try{
    const d = await apiFetch('/api/watchdogs/list',{method:'POST',body:'{}'});
    const rules = d.rules || [];
    const tb = document.getElementById('wdBody');
    if(!tb) return;
    tb.innerHTML = rules.length ? rules.map(w=>`<tr><td><b>${escHtml(w.symbol)}</b></td><td>${escHtml(String(w.metric||'').toUpperCase())} ${escHtml(w.operator)} <b>${escHtml(w.threshold)}</b></td><td class="sub">${escHtml(w.note||'—')}</td><td><span class="pill ${w.triggered?'warn':'ok'}">${w.triggered?'TRIGGERED':'ACTIVE'}</span></td><td><button class="btn ghost sm" onclick="deleteWatchdog('${escHtml(w.id)}')">Remove</button></td></tr>`).join('') : '<tr><td colspan="5" class="sub">No custom watchdogs configured yet.</td></tr>';
  }catch(e){}
}

async function addWatchdog(){
  const symbol = (document.getElementById('wdSym').value||'').trim();
  const metric = document.getElementById('wdMetric').value;
  const operator = document.getElementById('wdOp').value;
  const threshold = Number(document.getElementById('wdThr').value);
  const note = (document.getElementById('wdNote').value||'').trim();
  if(!symbol || !threshold){ toast('Enter ticker and numeric threshold'); return; }
  await postAction('/api/watchdogs/add', {symbol, metric, operator, threshold, note});
  document.getElementById('wdSym').value=''; document.getElementById('wdThr').value=''; document.getElementById('wdNote').value='';
}

async function deleteWatchdog(id){ await postAction('/api/watchdogs/delete', {id}); }

async function toggleDaemon(btn){
  await postAction(CURRENT_STATE.daemon_running ? '/api/daemon/stop' : '/api/daemon/start', {}, btn);
}

async function postAction(url, body={}, btn=null){
  const run = async ()=>{
    try{
      const d = await apiFetch(url,{method:'POST',body:JSON.stringify(body)});
      toast(d.message||d.error||(d.ok?'Done':'Action failed'));
      refreshState();
      return d;
    }catch(err){
      toast('Request failed: ' + (err.message || err));
      return {ok:false, error:String(err)};
    }
  };
  return btn ? withBusy(btn, 'Working...', run) : run();
}

async function runOverviewTool(url, title, btn){
  const panel = document.getElementById('quickPanel');
  panel.style.display = 'block';
  panel.innerHTML = `<div class="sub"><span class="spin"></span>Running ${escHtml(title)}...</div>`;
  window._lastOverviewTool = {url, title};
  const exec = async ()=>{
    try{
      const d = await apiFetch(url, {method:'POST', body:'{}'});
      if(d.ok === false) throw new Error(d.error || d.message || 'Tool failed');
      let bodyHtml = '';
      if(url === '/api/portfolio/xray'){
        bodyHtml = `<div class="mini-kpis">
          <div class="mini-kpi"><div class="mk-l">Total Equity</div><div class="mk-v num">₹${Number(d.total_equity_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</div></div>
          <div class="mini-kpi"><div class="mk-l">Invested</div><div class="mk-v num">₹${Number(d.invested_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</div></div>
          <div class="mini-kpi"><div class="mk-l">Unrealized P&amp;L</div><div class="mk-v num">₹${Number(d.unrealized_pnl_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</div></div>
          <div class="mini-kpi"><div class="mk-l">STCG / LTCG Positions</div><div class="mk-v num">${d.stcg_count ?? 0} / ${d.ltcg_count ?? 0}</div></div>
        </div>`;
        const ir = d.institutional_risk;
        if(ir){
          const bw = ir.bridgewater || {};
          const br = ir.blackrock || {};
          const hedges = (bw.top_hedges || []).map(h=>`<li>${escHtml(h)}</li>`).join('');
          bodyHtml += `<div class="xray-inst-box">
            <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
              <b>🛡️ Auto-Applied Macro Stress Risk &amp; Strategic Allocation Overlay</b>
              <div class="row">
                <button class="btn ghost sm" onclick="jumpToPlaybook('bridgewater_risk', '')">🛡️ Full Macro Stress Test</button>
                <button class="btn ghost sm" onclick="jumpToPlaybook('blackrock_portfolio', '')">🏦 Strategic Allocation Policy</button>
              </div>
            </div>
            <div class="mini-kpis">
              <div class="mini-kpi"><div class="mk-l">Nifty -25% Stress DD</div><div class="mk-v num" style="color:var(--red)">${bw.recession_stress_dd_pct ?? '—'}% (₹${Number(bw.recession_stress_dd_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})})</div></div>
              <div class="mini-kpi"><div class="mk-l">USD / Export Hedge</div><div class="mk-v num">${bw.export_usd_hedge_pct ?? 0}%</div></div>
              <div class="mini-kpi"><div class="mk-l">Rate-Sensitive Exp.</div><div class="mk-v num">${bw.rate_sensitive_pct ?? 0}%</div></div>
              <div class="mini-kpi"><div class="mk-l">Strategic Allocation Balance</div><div class="mk-v num">${br.equity_pct ?? 0}% Eq / ${br.cash_pct ?? 0}% Cash</div></div>
            </div>
            <div class="sub" style="margin-top:8px"><b>Allocation Status:</b> ${escHtml(br.allocation_status || '—')} • <b>Rebalance Rule:</b> ${escHtml(br.rebalance_rule || '—')}</div>
            ${hedges ? `<ul style="margin:6px 0 0 18px;font-size:12.5px;color:var(--soft-text)">${hedges}</ul>` : ''}
          </div>`;
        }
      } else if(url === '/api/nse-mcp/breadth'){
        const br = d.breadth?.data || d.breadth || {};
        const okTxt = d.breadth?.ok === false ? (d.breadth.error || 'Official NSE MCP unreachable') : '';
        if(okTxt){
          bodyHtml = `<div class="err-card"><div class="err-title">⚠️ NSE Official MCP Warning</div><div>${escHtml(okTxt)}</div></div>`;
        } else {
          bodyHtml = `<div class="mini-kpis">
            <div class="mini-kpi"><div class="mk-l">Advances</div><div class="mk-v num" style="color:var(--green)">${br.advances ?? br.Advances ?? '—'}</div></div>
            <div class="mini-kpi"><div class="mk-l">Declines</div><div class="mk-v num" style="color:var(--red)">${br.declines ?? br.Declines ?? '—'}</div></div>
            <div class="mini-kpi"><div class="mk-l">Unchanged</div><div class="mk-v num">${br.unchanged ?? br.Unchanged ?? '—'}</div></div>
            <div class="mini-kpi"><div class="mk-l">A/D Ratio</div><div class="mk-v num">${br.ad_ratio ?? br.advanceDeclineRatio ?? '—'}</div></div>
          </div>`;
        }
      } else {
        bodyHtml = `<pre>${escHtml(d.output || JSON.stringify(d, null, 2))}</pre>`;
      }
      const rawJson = (url === '/api/portfolio/xray' || url === '/api/nse-mcp/breadth')
        ? `<details class="adv" style="margin-top:8px"><summary>View Raw Output JSON</summary><pre>${escHtml(JSON.stringify(d, null, 2))}</pre></details>` : '';
      panel.innerHTML = `<div class="res-head"><b>${escHtml(title)}</b><div class="row">
        <button class="btn ghost sm" onclick="runOverviewTool('${url}','${title.replace(/'/g,"\\\\'")}')">↻ Retry</button>
        <button class="btn ghost sm" onclick="document.getElementById('quickPanel').style.display='none'">✕ Close</button>
      </div></div>${bodyHtml}${rawJson}`;
      refreshState();
    }catch(err){
      renderErrorCard(panel, title + ' failed', err.message || String(err), `runOverviewTool('${url}','${title.replace(/'/g,"\\\\'")}')`);
    }
  };
  return btn ? withBusy(btn, 'Running...', exec) : exec();
}

async function runQuick(url, outId){
  const el=document.getElementById(outId); el.style.display='block';
  el.textContent='Running...';
  try{
    const d = await apiFetch(url,{method:'POST',body:'{}'});
    el.textContent = d.output || JSON.stringify(d, null, 2);
    refreshState();
  }catch(err){
    el.textContent = 'Error: ' + (err.message || err);
  }
}

function appendMsg(role, text, opts={}){
  const box=document.getElementById('ddChatBox');
  const div=document.createElement('div');
  const isErr = opts.isError || /unavailable|Connection refused|timed out|HTTP 500/i.test(text);
  div.className='msg ' + role + (isErr && role==='ai' ? ' err' : '');
  if(role === 'ai'){
    div.innerHTML = renderMarkdown(text);
    if(isErr){
      const actions = document.createElement('div');
      actions.className = 'err-actions';
      const retryBtn = document.createElement('button');
      retryBtn.className = 'btn sm';
      retryBtn.textContent = '↻ Retry';
      retryBtn.onclick = ()=> opts.retryFn ? opts.retryFn() : startDeepDive();
      const fixBtn = document.createElement('button');
      fixBtn.className = 'btn ghost sm';
      fixBtn.textContent = '⚙️ Check AI Analyst Settings';
      fixBtn.onclick = ()=> jumpToSettings('st-connect', 'cfg_llm_provider');
      actions.appendChild(retryBtn);
      actions.appendChild(fixBtn);
      div.appendChild(actions);
    }
  } else {
    div.textContent = text;
  }
  box.appendChild(div);
  box.scrollTop=box.scrollHeight;
  return div;
}

async function startDeepDive(btn){
  const sym = document.getElementById('ddSymbol').value.trim();
  if(!sym){ toast('Enter or click a ticker first'); return; }
  CURRENT_DD_SYMBOL = sym;
  loadNseChart(sym, NSEChart.tf || '1d');
  document.getElementById('ddChatBox').innerHTML = '';
  appendMsg('user', `Run full investment deep dive on ${sym.toUpperCase()} — profitability, valuation, technicals, red flags, and verdict.`);
  const thinking = appendMsg('ai', 'Fetching live NSE price mechanics, fundamentals, news & running AI Analyst...');
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/research/deepdive', {method:'POST', body:JSON.stringify({symbol:sym, reset:true})});
      thinking.remove();
      if(!d.ok){
        appendMsg('ai', d.error || 'Error loading ticker', {isError:true, retryFn:()=>startDeepDive()});
        return;
      }
      renderDeepDiveHeader(d.packet);
      appendMsg('ai', d.reply, {retryFn:()=>startDeepDive()});
    }catch(err){
      thinking.remove();
      appendMsg('ai', 'Deep dive request failed: ' + (err.message || err), {isError:true, retryFn:()=>startDeepDive()});
    }
  };
  return withBusy(btn || document.getElementById('ddRunBtn'), 'Analyzing...', run);
}

function renderDeepDiveHeader(pkt){
  document.getElementById('ddMetricsWrap').style.display='block';
  const m = pkt.mechanics || {}; const f = pkt.fundamentals || {};
  const fundUnavail = f.source === 'unavailable';
  const naHint = fundUnavail ? 'Fundamentals unavailable' : 'Not reported';
  const profSub = [
    f.roce_pct!=null ? `ROCE: ${Number(f.roce_pct).toFixed(1)}%` : '',
    f.revenue_growth_pct!=null ? `Rev Gr: ${f.revenue_growth_pct}%` : ''
  ].filter(Boolean).join(' · ') || naHint;
  const tiles = [
    ['LTP', m.ltp!=null ? '₹'+Number(m.ltp).toFixed(2) : 'N/A', m.day_change_pct!=null ? `${m.day_change_pct>=0?'+':''}${m.day_change_pct}% today` : ''],
    ['3M Momentum', m.rs_63d_pct!=null ? `${m.rs_63d_pct>=0?'+':''}${m.rs_63d_pct}%` : 'N/A', m.rsi14!=null ? `RSI14: ${m.rsi14} | RVOL ${m.rvol}x` : ''],
    ['Valuation (P/E)', f.trailing_pe!=null ? `${Number(f.trailing_pe).toFixed(1)}x` : 'N/A', f.price_to_book!=null ? `P/B: ${Number(f.price_to_book).toFixed(1)}x${f.dividend_yield_pct!=null?' · Div '+f.dividend_yield_pct+'%':''}` : naHint],
    ['Profitability (ROE)', f.roe_pct!=null ? `${Number(f.roe_pct).toFixed(1)}%` : 'N/A', profSub],
    ['Debt / Equity', f.debt_to_equity!=null ? `${Number(f.debt_to_equity).toFixed(2)}` : 'N/A', f.sector && f.sector!=='Unknown' ? f.sector : naHint]
  ];
  document.getElementById('ddMetricTiles').innerHTML = tiles.map(([k,v,s])=>`<div class="card" style="margin:0"><div class="sub">${k}</div><div class="kpi-val num" style="font-size:21px">${v}</div><div class="sub">${s}</div></div>`).join('');
  const gf = (pkt.flags?.green_flags||[]).map(x=>`<span class="flag-g">✓ ${escHtml(x)}</span>`).join('');
  const rf = (pkt.flags?.red_flags||[]).map(x=>`<span class="flag-r">⚠ ${escHtml(x)}</span>`).join('');
  document.getElementById('ddFlags').innerHTML = (gf + rf) || '<span class="sub">No major flags triggered.</span>';
  const srcTag = f.source && f.source!=='unavailable' ? ` • Fundamentals: ${f.source}` : '';
  document.getElementById('ddMetaLine').textContent = `Earnings: ${pkt.earnings?.note || 'N/A'} • Portfolio Correlation: ${pkt.portfolio_fit?.max_corr_with_open ?? 'N/A'}${srcTag}`;
  const inst = pkt.institutional;
  const instCard = document.getElementById('ddAutoInstCard');
  if(inst && instCard){
    instCard.style.display = 'block';
    const conv = Number(inst.conviction_score ?? 5);
    const convPill = document.getElementById('ddConvictionPill');
    convPill.className = 'pill ' + (conv >= 7.0 ? 'ok' : (conv <= 4.5 ? 'off' : 'warn'));
    convPill.textContent = `Conviction ${conv.toFixed(1)}/10 • ${inst.conviction_label || 'Neutral'}`;
    const dcf = inst.dcf || {};
    const cit = inst.citadel || {};
    const jpm = inst.jpmorgan || {};
    const ren = inst.renaissance || {};
    const gs = inst.goldman || {};
    const dcfUp = dcf.upside_pct != null ? `${dcf.upside_pct >= 0 ? '+' : ''}${Number(dcf.upside_pct).toFixed(1)}%` : 'N/A';
    const dcfCls = dcf.verdict === 'UNDERVALUED' ? 'ok' : (dcf.verdict === 'OVERVALUED' ? 'off' : 'warn');
    const citCls = /BUY/i.test(cit.rating||'') ? 'ok' : (/SELL/i.test(cit.rating||'') ? 'off' : 'warn');
    const jpmCls = jpm.blackout ? 'off' : 'ok';
    const gsRisk = gs.risk_score != null ? `${gs.risk_score}/10` : 'N/A';
    const gsCls = (gs.risk_score||5) <= 4 ? 'ok' : ((gs.risk_score||5) >= 7 ? 'off' : 'warn');
    document.getElementById('ddAutoInstGrid').innerHTML = [
      `<div class="auto-inst-card" onclick="jumpToPlaybook('morgan_dcf', CURRENT_DD_SYMBOL)">
        <div class="auto-inst-head"><span>💰 Intrinsic DCF Model</span><span class="pill ${dcfCls}">${escHtml(dcf.verdict || 'N/A')}</span></div>
        <div class="auto-inst-val num">${dcf.intrinsic_value != null ? '₹' + Number(dcf.intrinsic_value).toLocaleString('en-IN',{maximumFractionDigits:0}) : 'N/A'} <span style="font-size:12.5px;font-weight:500">(${dcfUp})</span></div>
        <div class="auto-inst-sub">WACC ${dcf.wacc_pct ?? '—'}% • Beta ${dcf.beta ?? '—'}</div>
      </div>`,
      `<div class="auto-inst-card" onclick="jumpToPlaybook('citadel_technical', CURRENT_DD_SYMBOL)">
        <div class="auto-inst-head"><span>📐 Systematic Quant Technicals</span><span class="pill ${citCls}">${escHtml(cit.rating || 'N/A')}</span></div>
        <div class="auto-inst-val num">R:R ${cit.rr_ratio ?? '—'}x • ${escHtml(cit.daily_trend || '—')}</div>
        <div class="auto-inst-sub">Entry ₹${cit.entry ?? '—'} • SL ₹${cit.stop_loss ?? '—'} • Tgt ₹${cit.target ?? '—'}</div>
      </div>`,
      `<div class="auto-inst-card" onclick="jumpToPlaybook('jpmorgan_earnings', CURRENT_DD_SYMBOL)">
        <div class="auto-inst-head"><span>📅 Pre-Earnings Catalyst</span><span class="pill ${jpmCls}">${jpm.blackout ? 'BLACKOUT' : 'CLEAR'}</span></div>
        <div class="auto-inst-val">${escHtml(jpm.best_play || 'Normal Execution')}</div>
        <div class="auto-inst-sub">Implied ±${jpm.implied_move_pct ?? '—'}% • ${escHtml(jpm.note || 'No near earnings')}</div>
      </div>`,
      `<div class="auto-inst-card" onclick="jumpToPlaybook('renaissance_patterns', CURRENT_DD_SYMBOL)">
        <div class="auto-inst-head"><span>🧬 Quant &amp; Risk Score</span><span class="pill ${gsCls}">Risk ${gsRisk}</span></div>
        <div class="auto-inst-val">${escHtml(gs.moat || 'Moderate')} Moat • ${escHtml(ren.regime_edge || 'Neutral')}</div>
        <div class="auto-inst-sub">Sharpe ${ren.sharpe ?? '—'} • Best: ${escHtml(ren.best_month || '—')} • Vol Spikes (63d): ${ren.unusual_vol_days_63d ?? 0}</div>
      </div>`
    ].join('');
  } else if(instCard){
    instCard.style.display = 'none';
  }
}

function compareCurrentTicker(){
  const sym = (CURRENT_DD_SYMBOL || document.getElementById('ddSymbol').value || '').trim().toUpperCase().replace('.NS','');
  if(!sym) return;
  document.getElementById('cmpInput').value = sym + ', INFY, RELIANCE';
  openTab('compare');
  runCompare();
}

function prefillWatchdogFromDD(){
  const sym = (CURRENT_DD_SYMBOL || document.getElementById('ddSymbol').value || '').trim().toUpperCase().replace('.NS','');
  openTab('overview');
  document.getElementById('wdSym').value = sym;
  document.getElementById('wdThr').focus();
  toast('Prefilled ' + sym + ' — enter your alert threshold and click Add Watchdog');
}

async function sendFollowUp(preset){
  const inp = document.getElementById('ddFollowInput');
  const q = preset || inp.value.trim();
  if(!q) return;
  const sym = CURRENT_DD_SYMBOL || document.getElementById('ddSymbol').value.trim();
  if(!sym){ toast('Pick a ticker first'); return; }
  if(!preset) inp.value='';
  appendMsg('user', q);
  const thinking = appendMsg('ai', 'Thinking with AI Analyst...');
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/research/deepdive', {method:'POST', body:JSON.stringify({symbol:sym, message:q, reset:false})});
      thinking.remove();
      appendMsg('ai', d.reply || d.error || 'No response', {isError:!d.ok, retryFn:()=>sendFollowUp(q)});
    }catch(err){
      thinking.remove();
      appendMsg('ai', 'Follow-up failed: ' + (err.message || err), {isError:true, retryFn:()=>sendFollowUp(q)});
    }
  };
  return withBusy(document.getElementById('ddSendBtn'), 'Sending...', run);
}

function clearDeepDiveChat(){
  document.getElementById('ddChatBox').innerHTML = '<div class="msg ai">Conversation cleared. Pick a ticker and run a fresh deep dive.</div>';
}

async function runCompare(btn){
  const raw = document.getElementById('cmpInput').value.trim();
  if(!raw){ toast('Enter 2 to 4 tickers separated by commas'); return; }
  const card = document.getElementById('cmpResultsCard'); card.style.display='block';
  document.getElementById('cmpTable').innerHTML = '<tr><td class="sub"><span class="spin"></span>Comparing live metrics...</td></tr>';
  document.getElementById('cmpVerdict').innerHTML = '<span class="sub">Analyzing with AI Analyst...</span>';
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/research/compare', {method:'POST', body:JSON.stringify({symbols:raw})});
      if(!d.ok){
        renderErrorCard(document.getElementById('cmpVerdict'), 'Comparison failed', d.error || 'Could not compare tickers', 'runCompare()');
        document.getElementById('cmpTable').innerHTML = '';
        return;
      }
      const head = '<thead><tr><th>Ticker</th><th>LTP ₹</th><th>3M RS</th><th>P/E</th><th>ROE %</th><th>DCF Verdict</th><th>Moat</th><th>Systematic Quant</th><th>Risk</th><th>Conviction</th><th></th></tr></thead>';
      const body = '<tbody>' + (d.rows||[]).map(x=>{
        const rsColor = x.rs_63d_pct!=null ? (x.rs_63d_pct>=0?'var(--green)':'var(--red)') : 'inherit';
        const dcfCls = x.dcf_verdict==='UNDERVALUED'?'ok':(x.dcf_verdict==='OVERVALUED'?'off':'warn');
        const dcfTxt = x.dcf_verdict ? `${x.dcf_verdict}${x.dcf_upside_pct!=null?' ('+(x.dcf_upside_pct>=0?'+':'')+x.dcf_upside_pct+'%)':''}` : '—';
        const citCls = /BUY/i.test(x.citadel_rating||'')?'ok':(/SELL/i.test(x.citadel_rating||'')?'off':'warn');
        const conv = x.conviction_score!=null ? Number(x.conviction_score) : null;
        const convCls = conv!=null ? (conv>=7?'ok':(conv<=4.5?'off':'warn')) : 'warn';
        return `<tr><td><b>${escHtml(x.symbol)}</b>${x.symbol===d.leader?' 🏆':''}</td><td class="num">${x.ltp??'—'}</td><td class="num" style="color:${rsColor}">${x.rs_63d_pct!=null?(x.rs_63d_pct>=0?'+':'')+x.rs_63d_pct+'%':'—'}</td><td class="num">${x.trailing_pe??'—'}</td><td class="num">${x.roe_pct??'—'}</td><td><span class="pill ${dcfCls}">${escHtml(dcfTxt)}</span></td><td>${escHtml(x.moat||'—')}</td><td><span class="pill ${citCls}">${escHtml(x.citadel_rating||'—')}</span></td><td class="num">${x.risk_score!=null?x.risk_score+'/10':'—'}</td><td><span class="pill ${convCls}">${conv!=null?conv.toFixed(1)+'/10':'—'}</span></td><td><button class="btn ghost sm" onclick="jumpToDeepDive('${escHtml(x.symbol)}')">Deep Dive</button></td></tr>`;
      }).join('') + '</tbody>';
      document.getElementById('cmpTable').innerHTML = head + body;
      const vBox = document.getElementById('cmpVerdict');
      vBox.innerHTML = renderMarkdown(d.verdict || '');
      if(/unavailable|Connection refused/i.test(d.verdict||'')){
        vBox.innerHTML += `<div class="err-actions"><button class="btn sm" onclick="runCompare()">↻ Retry Verdict</button><button class="btn ghost sm" onclick="jumpToSettings('st-connect','cfg_llm_provider')">⚙️ Check AI Analyst</button></div>`;
      }
    }catch(err){
      renderErrorCard(document.getElementById('cmpVerdict'), 'Comparison request failed', err.message || String(err), 'runCompare()');
    }
  };
  return withBusy(btn || document.getElementById('cmpBtn'), 'Comparing...', run);
}

async function runVisualScan(btn){
  const rLine = document.getElementById('scanRegimeLine');
  rLine.className = 'regime-bar';
  rLine.innerHTML = '<span class="spin"></span>Scanning NSE universe for factor leaders...';
  document.getElementById('scanCards').innerHTML = '';
  document.getElementById('scanSellsWrap').style.display = 'none';
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/scan/visual', {method:'POST', body:'{}'});
      if(!d.ok) throw new Error(d.error || 'Scan failed');
      rLine.className = 'regime-bar ' + (d.risk_on ? 'on' : 'off');
      rLine.textContent = `${d.risk_on ? '🟢 RISK-ON' : '🟡 DEFENSIVE'} • ${d.strategy} • ${d.regime_note} • Buy Calls: ${(d.buy_signals||[]).length} • Rebalance Sells: ${(d.sell_symbols||[]).length}`;
      const sells = d.sell_symbols || [];
      if(sells.length){
        const sw = document.getElementById('scanSellsWrap');
        sw.style.display = 'block';
        sw.innerHTML = '<div class="sub" style="margin-bottom:6px"><b>Rebalance Exits Suggested:</b></div><div class="row">'
          + sells.map(s=>`<span class="flag-r">SELL ${escHtml(s)}</span>`).join('') + '</div>';
      }
      const html = (d.buy_signals||[]).map(s=>{
        const inst = s.institutional || null;
        let badgesHtml = '';
        if(inst){
          const conv = Number(inst.conviction_score ?? 5);
          const convCls = conv >= 7 ? 'ok' : (conv <= 4.5 ? 'off' : 'warn');
          const dcf = inst.dcf || {};
          const dcfCls = dcf.verdict==='UNDERVALUED'?'ok':(dcf.verdict==='OVERVALUED'?'off':'warn');
          const dcfUp = dcf.upside_pct!=null ? ` ${dcf.upside_pct>=0?'+':''}${Number(dcf.upside_pct).toFixed(0)}%` : '';
          const cit = inst.citadel || {};
          const citCls = /BUY/i.test(cit.rating||'')?'ok':(/SELL/i.test(cit.rating||'')?'off':'warn');
          const gs = inst.goldman || {};
          const gsCls = (gs.risk_score||5)<=4?'ok':((gs.risk_score||5)>=7?'off':'warn');
          const jpm = inst.jpmorgan || {};
          const jpmCls = jpm.blackout ? 'off' : 'ok';
          badgesHtml = `<div class="inst-badges">
            <span class="inst-badge ${convCls}">🏛️ Conviction ${conv.toFixed(1)}/10</span>
            <span class="inst-badge ${dcfCls}">DCF: ${escHtml(dcf.verdict||'N/A')}${dcfUp}</span>
            <span class="inst-badge ${citCls}">Systematic Quant: ${escHtml(cit.rating||'N/A')}${cit.rr_ratio!=null?' ('+cit.rr_ratio+'x)':''}</span>
            <span class="inst-badge ${gsCls}">${escHtml(gs.moat||'Mod')} Moat • Risk ${gs.risk_score??'—'}/10</span>
            <span class="inst-badge ${jpmCls}">${jpm.blackout?'⚠️ Earnings Blackout':'✓ Earnings Clear'}</span>
          </div>`;
        }
        return `<div class="card" style="margin:0"><div class="row" style="justify-content:space-between"><b>${escHtml(s.symbol)}</b><span class="pill ok">BUY LIMIT</span></div><div class="kpi-val num" style="font-size:20px;margin:8px 0">₹${Number(s.limit_price).toFixed(2)}</div><div class="sub">SL: ₹${Number(s.stop_loss).toFixed(2)} • Target: ₹${Number(s.target_price).toFixed(2)}</div>${badgesHtml}<div class="sub" style="margin:6px 0 12px">${escHtml(s.rationale)}</div><div class="row"><button class="btn green sm" onclick="stageVisualSignal('${escHtml(s.symbol)}', this)">✅ Stage LIMIT</button><button class="btn ghost sm" onclick="jumpToDeepDive('${escHtml(s.symbol)}')">🧠 Deep Dive</button></div></div>`;
      }).join('');
      document.getElementById('scanCards').innerHTML = html || '<div class="card"><div class="sub">No new buy calls right now (either fully invested, regime defensive, or no leaders triggered).</div></div>';
    }catch(err){
      renderErrorCard(document.getElementById('scanCards'), 'Factor scan failed', err.message || String(err), 'runVisualScan()');
      rLine.textContent = 'Scan encountered an error.';
    }
  };
  return withBusy(btn || document.getElementById('scanBtn'), 'Scanning...', run);
}

let MH_LAST_DATA = null;
let MH_ACTIVE_HORIZON = 'intraday';

function selectHorizonTab(h){
  MH_ACTIVE_HORIZON = h;
  ['intraday','short_term','medium_term','long_term'].forEach(k=>{
    const el = document.getElementById('mhTab_' + k);
    if(!el) return;
    if(k === h){ el.className = 'btn sm'; } else { el.className = 'btn ghost sm'; }
  });
  renderMultiHorizonCards();
}

function renderMultiHorizonCards(){
  const wrap = document.getElementById('mhCards');
  if(!MH_LAST_DATA){ wrap.innerHTML = ''; return; }
  const rows = (MH_LAST_DATA.horizons && MH_LAST_DATA.horizons[MH_ACTIVE_HORIZON]) || [];
  if(!rows.length){
    const mg = MH_LAST_DATA.market_guard || {};
    const note = mg.vix_halted ? 'New entries halted by India VIX Guard (' + mg.india_vix + ').' : 'No high-conviction setups passed all institutional guardrails in this horizon right now.';
    wrap.innerHTML = `<div class="card"><div class="sub">${escHtml(note)}</div></div>`;
    return;
  }
  wrap.innerHTML = rows.map(x=>{
    const confCls = (x.confidence_pct||0) >= 75 ? 'ok' : ((x.confidence_pct||0) >= 62 ? 'warn' : 'off');
    const prodCls = x.product_type === 'MIS' ? 'warn' : 'ok';
    const gBadges = (x.guardrails||[]).map(g=>`<span class="inst-badge ${g.ok?'ok':'off'}">${g.ok?'✓':'✗'} ${escHtml(g.label)}</span>`).join('');
    const extraMeta = x.horizon === 'intraday'
      ? `VWAP ₹${Number(x.vwap||0).toFixed(2)} • ORB Hi ₹${Number(x.orb_high||0).toFixed(2)} • Vol ${Number(x.vol_ratio||0).toFixed(1)}x`
      : (x.horizon === 'long_term'
        ? `Conviction ${Number(x.conviction_score||0).toFixed(1)}/10 • ${escHtml(x.moat||'Mod')} Moat • Risk ${x.risk_score??'—'}/10`
        : `R:R ${Number(x.rr_ratio||0).toFixed(2)}x • ATR ₹${Number(x.atr||0).toFixed(2)}`);
    return `<div class="card" style="margin:0">
      <div class="row" style="justify-content:space-between">
        <div><b>${escHtml(x.symbol)}</b> <span class="sub" style="margin-left:6px">${escHtml(x.setup_type||'')}</span></div>
        <div class="row" style="gap:6px"><span class="pill ${prodCls}">${escHtml(x.product_type||'CNC')} LIMIT</span><span class="pill ${confCls}">${Number(x.confidence_pct||0)}%</span></div>
      </div>
      <div class="kpi-val num" style="font-size:20px;margin:8px 0">₹${Number(x.limit_price||0).toFixed(2)}</div>
      <div class="sub">SL: ₹${Number(x.stop_loss||0).toFixed(2)} • Target: ₹${Number(x.target_price||0).toFixed(2)} • R:R ${Number(x.rr_ratio||0).toFixed(2)}x</div>
      <div class="sub" style="margin-top:4px;color:var(--accent-text)">${extraMeta}</div>
      <div class="inst-badges" style="margin-top:8px">${gBadges}</div>
      <div class="sub" style="margin:8px 0 12px">${escHtml(x.rationale||'')}</div>
      <div class="row">
        <button class="btn green sm" onclick="stageVisualSignal('${escHtml(x.symbol)}', this)">✅ Stage LIMIT</button>
        <button class="btn ghost sm" onclick="jumpToDeepDive('${escHtml(x.symbol)}')">🧠 Deep Dive</button>
      </div>
    </div>`;
  }).join('');
}

async function runMultiHorizonScan(btn){
  const bar = document.getElementById('mhRegimeBar');
  bar.className = 'regime-bar';
  bar.innerHTML = '<span class="spin"></span>Scanning dynamic NSE universe across Intraday (5m/15m), Short, Medium &amp; Long-Term horizons...';
  document.getElementById('mhCards').innerHTML = '';
  const universe_mode = document.getElementById('mhUniverse').value;
  const intraday_interval = document.getElementById('mhIntraInterval').value;
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/scan/opportunities', {method:'POST', body: JSON.stringify({universe_mode, intraday_interval})});
      if(!d.ok) throw new Error(d.error || 'Multi-horizon scan failed');
      MH_LAST_DATA = d;
      const u = d.universe || {};
      const mg = d.market_guard || {};
      const cnt = d.counts || {};
      ['intraday','short_term','medium_term','long_term'].forEach(k=>{
        const el = document.getElementById('mhCnt_' + k);
        if(el) el.textContent = '(' + (cnt[k] || 0) + ')';
      });
      bar.className = 'regime-bar ' + (mg.vix_halted ? 'off' : (mg.risk_on ? 'on' : 'off'));
      const vixTxt = mg.india_vix != null ? `India VIX ${mg.india_vix}${mg.vix_halted?' (HALTED)':''}` : 'VIX N/A';
      bar.textContent = `Scanned ${u.scanned_daily||0}/${u.total_symbols||0} NSE stocks (+${u.live_movers_added||0} live movers) • Breadth ${mg.breadth_pct||0}% • ${vixTxt} • ${mg.regime_note||''}`;
      if(!(cnt[MH_ACTIVE_HORIZON] > 0)){
        const firstHit = ['intraday','short_term','medium_term','long_term'].find(k => (cnt[k]||0) > 0);
        if(firstHit) MH_ACTIVE_HORIZON = firstHit;
      }
      selectHorizonTab(MH_ACTIVE_HORIZON);
    }catch(err){
      renderErrorCard(document.getElementById('mhCards'), 'Multi-horizon scan failed', err.message || String(err), 'runMultiHorizonScan()');
      bar.textContent = 'Multi-horizon scan encountered an error.';
    }
  };
  return withBusy(btn || document.getElementById('mhScanBtn'), 'Scanning NSE...', run);
}

async function runBacktestUI(btn){
  const card = document.getElementById('btCard');
  const out = document.getElementById('btOut');
  card.style.display = 'block';
  out.textContent = 'Running full multi-year backtest...';
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/action/backtest', {method:'POST', body:'{}'});
      if(!d.ok) throw new Error(d.output || d.error || 'Backtest failed');
      out.textContent = d.output || JSON.stringify(d, null, 2);
    }catch(err){
      out.innerHTML = '';
      renderErrorCard(out, 'Backtest failed', err.message || String(err), 'runBacktestUI()');
    }
  };
  return withBusy(btn || document.getElementById('btBtn'), 'Running Backtest...', run);
}

async function stageVisualSignal(sym, btn){
  await postAction('/api/scan/stage', {symbol: sym}, btn);
}

function markSettingsDirty(dirty){
  SETTINGS_DIRTY = dirty;
  const el = document.getElementById('dirtyStatus');
  if(!el) return;
  if(dirty){
    el.className = 'dirty-dot dirty';
    el.innerHTML = '● Unsaved changes — click <b>Save All Configuration</b> to apply';
  } else {
    el.className = 'dirty-dot';
    el.innerHTML = '✓ All settings saved (auto-backup to <code>config.yaml.bak</code>)';
  }
}

let SETTINGS_SHOW_ALL = false;

function initSettingsDeclutter(){
  if(document.body.dataset.settingsDecluttered === '1') return;
  document.body.dataset.settingsDecluttered = '1';
  const advRules = [
    { stab: 'st-broker', match: 'Live Broker Safeguards', title: '🛡️ Advanced: Live Broker Safeguards (Zerodha Kite)', desc: 'GTT auto-stops, static IP SEBI flag, single order cap, and env variable names.' },
    { stab: 'st-broker', match: 'Core-Satellite Allocation', title: '🧩 Advanced: Core-Satellite Split & Idle Cash Yield', desc: 'Optional NIFTYBEES core sleeve, trend guard EMA, and LIQUIDBEES yield.' },
    { stab: 'st-strategy', match: 'India VIX Volatility', title: '🌊 Advanced: India VIX Volatility Regime Brake', desc: 'Automatically cut position sizes or pause new buys when market fear spikes.' },
    { stab: 'st-strategy', match: 'Relative Strength', title: '💪 Advanced: Relative Strength (RS) Leader Filter', desc: 'Require stocks to outperform NIFTYBEES before generating entries.' },
    { stab: 'st-risk', match: 'Indian Equity Tax Rates', title: '🧾 Advanced: Indian Equity Tax Rates (STCG / LTCG)', desc: 'Post-tax reporting assumptions used in backtests and Portfolio X-Ray.' },
    { stab: 'st-risk', match: 'NSE Session Policy', title: '🗂️ Advanced: Market Data, Session & File Paths', desc: 'Local cache directories, state JSON paths, and NSE holiday/session rules.' },
    { stab: 'st-connect', match: 'Market-Hours Advisor Daemon', title: '⏱️ Advanced: Advisor Daemon Poll Intervals & Desktop Alerts', desc: 'Polling cadence in seconds, P0 alert thresholds, macOS alerts, and webhook URL.' },
    { stab: 'st-connect', match: 'Official NSE India MCP', title: '🇮🇳 Advanced: Official NSE India MCP Servers', desc: 'Free no-auth market breadth & India VIX endpoints.' },
    { stab: 'st-connect', match: 'Visual Watchlist & Sector', title: '📋 Watchlist & Sector Editor', desc: 'Add or remove tracked NSE stocks and assign sector tags.' },
    { stab: 'st-connect', match: 'Tickertape Screener CSV', title: '📥 Advanced: Tickertape Screener CSV Import', desc: 'Bulk-import filtered stock ideas from a Tickertape export.' },
    { stab: 'st-connect', match: 'Live Advisor Daemon Logs', title: '📜 Diagnostics: Live Advisor Daemon Logs', desc: 'Read-only runtime log output for troubleshooting.' },
  ];

  ['st-broker','st-strategy','st-risk','st-connect'].forEach(sid=>{
    const container = document.getElementById(sid);
    if(!container) return;
    const advBucket = [];
    Array.from(container.querySelectorAll('.card')).forEach(card=>{
      const h2 = card.querySelector('h2');
      const hText = h2 ? h2.textContent.trim() : '';
      const rule = advRules.find(r => r.stab === sid && hText.includes(r.match));
      if(!rule) return;
      const count = card.querySelectorAll('input, select, textarea').length;
      const det = document.createElement('details');
      det.className = 'adv-card';
      det.dataset.advGroup = '1';
      const sum = document.createElement('summary');
      sum.innerHTML = `<div class="adv-sum-left"><div class="adv-sum-title"><span class="adv-chev">▶</span>${rule.title}</div><div class="adv-sum-desc">${rule.desc}</div></div><div class="adv-sum-right"><span class="pill">${count ? count + ' settings' : 'View'}</span></div>`;
      det.appendChild(sum);
      const placeholder = document.createElement('div');
      card.parentNode.insertBefore(placeholder, card);
      det.appendChild(card);
      placeholder.replaceWith(det);
      advBucket.push(det);
    });
    if(advBucket.length){
      const div = document.createElement('div');
      div.className = 'settings-divider';
      div.textContent = `Advanced & Optional (${advBucket.length} sections)`;
      container.appendChild(div);
      advBucket.forEach(det => container.appendChild(det));
      container.querySelectorAll('.grid2').forEach(g=>{
        if(g.children.length === 1) g.classList.add('settings-grid-solo');
        else if(g.children.length === 0) g.remove();
      });
    }
  });
}

function toggleAllAdvancedSettings(force){
  SETTINGS_SHOW_ALL = (typeof force === 'boolean') ? force : !SETTINGS_SHOW_ALL;
  document.querySelectorAll('#tab-settings details.adv-card').forEach(d=>{
    d.open = SETTINGS_SHOW_ALL;
  });
  const btn = document.getElementById('advToggleBtn');
  if(btn) btn.textContent = SETTINGS_SHOW_ALL ? '✨ Simple View' : '⚙️ Show All';
  const strip = document.getElementById('settingsHintStrip');
  if(strip){
    strip.innerHTML = SETTINGS_SHOW_ALL
      ? `<span>⚙️ <b>Showing all settings</b> — every advanced and developer section is expanded.</span><button class="btn ghost sm" onclick="toggleAllAdvancedSettings(false)">Switch to Simple View ↑</button>`
      : `<span>✨ <b>Simple View is active</b> — showing everyday essentials first. Technical &amp; advanced options are neatly tucked into collapsible sections below.</span><button class="btn ghost sm" onclick="toggleAllAdvancedSettings(true)">Expand Advanced ↓</button>`;
  }
}

function quickFindSetting(term){
  const inp = document.getElementById('settingsSearch');
  if(!inp) return;
  inp.value = term;
  filterSettings(term);
  inp.scrollIntoView({behavior:'smooth', block:'center'});
}

function clearSettingsSearch(){
  const inp = document.getElementById('settingsSearch');
  if(inp) inp.value = '';
  filterSettings('');
}

function filterSettings(raw){
  const q = (raw || '').trim().toLowerCase();
  const subtabsBar = document.getElementById('settingsSubtabs');
  const meta = document.getElementById('settingsSearchMeta');
  const metaCount = document.getElementById('settingsSearchCount');
  const strip = document.getElementById('settingsHintStrip');
  const stabs = document.querySelectorAll('#tab-settings .stab');

  document.querySelectorAll('#tab-settings .search-hit').forEach(el=>el.classList.remove('search-hit'));

  if(!q){
    subtabsBar.style.display = 'flex';
    if(meta) meta.classList.remove('open');
    if(strip) strip.style.display = 'flex';
    stabs.forEach(s=>{
      s.style.display = '';
      s.querySelectorAll('.settings-divider').forEach(d=>d.style.display='');
      s.querySelectorAll('.card').forEach(c=>c.style.display='');
      s.querySelectorAll('details.adv-card').forEach(det=>{
        det.style.display = '';
        det.open = SETTINGS_SHOW_ALL;
      });
    });
    return;
  }

  subtabsBar.style.display = 'none';
  if(strip) strip.style.display = 'none';
  let hitCards = 0;
  let hitFields = 0;

  stabs.forEach(s=>{
    let anyCard = false;
    s.querySelectorAll('.settings-divider').forEach(d=>d.style.display='none');
    s.querySelectorAll('.card').forEach(c=>{
      const det = c.closest('details.adv-card');
      const sumText = det ? (det.querySelector('summary')?.textContent || '') : '';
      const match = (c.textContent + ' ' + sumText).toLowerCase().includes(q);
      c.style.display = match ? '' : 'none';
      if(det){
        det.style.display = match ? '' : 'none';
        if(match) det.open = true;
      }
      if(match){
        anyCard = true;
        hitCards++;
        c.querySelectorAll('.field, .chk-row').forEach(f=>{
          if(f.textContent.toLowerCase().includes(q)){
            f.classList.add('search-hit');
            hitFields++;
          }
        });
      }
    });
    s.style.display = anyCard ? 'block' : 'none';
  });

  if(meta && metaCount){
    meta.classList.add('open');
    metaCount.textContent = hitCards
      ? `Found ${hitFields || hitCards} matching setting${(hitFields || hitCards)===1?'':'s'} across ${hitCards} section${hitCards===1?'':'s'} for "${raw.trim()}"`
      : `No settings found matching "${raw.trim()}"`;
  }
}

function openSettingsTab(id, btn){
  document.querySelectorAll('.stab').forEach(el=>el.classList.remove('active'));
  document.querySelectorAll('.subtab-btn').forEach(el=>el.classList.remove('active'));
  const target = document.getElementById(id);
  if(target) target.classList.add('active');
  if(btn) btn.classList.add('active');
  document.querySelectorAll('#ng-settings .nav-sub-btn').forEach(b=>{
    b.classList.toggle('active', b.dataset.sub === ('settings:' + id));
  });
  setPageHeader('settings:' + id, 'Settings & Connections');
}

function setV(id, val){ const el=document.getElementById(id); if(el && val!==undefined && val!==null) el.value=val; }
function setC(id, val){ const el=document.getElementById(id); if(el) el.checked=Boolean(val); }
function getV(id){ const el=document.getElementById(id); return el ? el.value : ''; }
function getN(id, fallback=0){ const v=Number(getV(id)); return Number.isFinite(v) ? v : fallback; }
function getI(id, fallback=0){ const v=parseInt(getV(id), 10); return Number.isFinite(v) ? v : fallback; }
function getC(id){ const el=document.getElementById(id); return el ? Boolean(el.checked) : false; }

function renderWatchlistTable(){
  document.getElementById('wlCountBadge').textContent = WL_DRAFT.length;
  const tb = document.getElementById('wlTableBody');
  tb.innerHTML = WL_DRAFT.length ? WL_DRAFT.map((item, idx)=>`<tr>
    <td><b>${escHtml(item.symbol)}</b></td>
    <td><input value="${escHtml(item.sector||'Other')}" style="margin:0;padding:5px 8px" onchange="WL_DRAFT[${idx}].sector=this.value.trim()||'Other'" /></td>
    <td><button class="btn ghost sm" onclick="removeWatchlistRow(${idx})">Remove</button></td>
  </tr>`).join('') : '<tr><td colspan="3" class="sub">No stocks in watchlist.</td></tr>';
}

function addWatchlistRow(){
  let sym = getV('wlAddSym').trim().toUpperCase();
  const sec = getV('wlAddSec').trim() || 'Other';
  if(!sym){ toast('Enter a ticker symbol'); return; }
  if(!sym.endsWith('.NS') && !sym.startsWith('^')) sym += '.NS';
  if(WL_DRAFT.some(x=>x.symbol===sym)){ toast(sym+' is already in watchlist'); return; }
  WL_DRAFT.push({symbol:sym, sector:sec});
  setV('wlAddSym',''); setV('wlAddSec','');
  renderWatchlistTable();
}

function removeWatchlistRow(idx){ WL_DRAFT.splice(idx, 1); renderWatchlistTable(); }

async function saveWatchlistUI(){
  const d = await postAction('/api/settings/watchlist', {items: WL_DRAFT});
  if(d.ok) loadFullSettings(true);
}

const LLM_PROVIDER_PRESETS = {
  local: {
    label: 'Local AI Server',
    base_url: 'http://localhost:1234/v1',
    default_model: 'local-model',
    is_cloud: false,
    presets: [],
    key_label: 'Local AI Server API Token (Optional — Private 0600 Storage)',
    key_placeholder: 'Paste Local AI Server API token (optional; only needed on HTTP 401)...',
    url_hint: 'Local default: <code>http://localhost:1234/v1</code> (auto-checks port 1235 too).'
  },
  openai: {
    label: 'OpenAI',
    base_url: 'https://api.openai.com/v1',
    default_model: 'gpt-4o-mini',
    is_cloud: true,
    presets: ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini', 'gpt-4.1', 'o3-mini'],
    key_label: 'OpenAI API Key (Private 0600 Storage — or OPENAI_API_KEY env)',
    key_placeholder: 'Paste OpenAI API key (sk-...)...',
    url_hint: 'Official OpenAI endpoint: <code>https://api.openai.com/v1</code>.'
  },
  anthropic: {
    label: 'Anthropic Claude',
    base_url: 'https://api.anthropic.com/v1',
    default_model: 'claude-sonnet-4-20250514',
    is_cloud: true,
    presets: ['claude-sonnet-4-20250514', 'claude-3-5-sonnet-latest', 'claude-3-5-haiku-latest'],
    key_label: 'Anthropic API Key (Private 0600 Storage — or ANTHROPIC_API_KEY env)',
    key_placeholder: 'Paste Anthropic API key (sk-ant-...)...',
    url_hint: 'Official Anthropic Messages API: <code>https://api.anthropic.com/v1</code> (native /messages adapter).'
  },
  xai: {
    label: 'xAI Grok',
    base_url: 'https://api.x.ai/v1',
    default_model: 'grok-3-mini',
    is_cloud: true,
    presets: ['grok-3-mini', 'grok-3', 'grok-2-latest'],
    key_label: 'xAI Grok API Key (Private 0600 Storage — or XAI_API_KEY env)',
    key_placeholder: 'Paste xAI API key (xai-...)...',
    url_hint: 'Official xAI Grok endpoint: <code>https://api.x.ai/v1</code>.'
  },
  gemini: {
    label: 'Google Gemini',
    base_url: 'https://generativelanguage.googleapis.com/v1beta/openai',
    default_model: 'gemini-2.5-flash',
    is_cloud: true,
    presets: ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-2.0-flash'],
    key_label: 'Google Gemini API Key (Private 0600 Storage — or GEMINI_API_KEY env)',
    key_placeholder: 'Paste Google AI Studio / Gemini API key (AIza...)...',
    url_hint: 'Official Gemini OpenAI-compatible endpoint: <code>https://generativelanguage.googleapis.com/v1beta/openai</code>.'
  },
  custom: {
    label: 'Custom OpenAI-Compatible',
    base_url: 'https://openrouter.ai/api/v1',
    default_model: '',
    is_cloud: true,
    presets: [],
    key_label: 'Custom Provider API Key (Private 0600 Storage — or CUSTOM_LLM_API_KEY env)',
    key_placeholder: 'Paste your custom endpoint API key...',
    url_hint: 'Any OpenAI-compatible base URL (OpenRouter, Together, Groq, DeepSeek, etc.).'
  }
};

function inferProviderFromUrl(url){
  const u = String(url || '').toLowerCase();
  if(!u || u.includes('localhost') || u.includes('127.0.0.1') || u.includes('0.0.0.0')) return 'local';
  if(u.includes('api.openai.com')) return 'openai';
  if(u.includes('api.anthropic.com')) return 'anthropic';
  if(u.includes('api.x.ai')) return 'xai';
  if(u.includes('generativelanguage.googleapis.com')) return 'gemini';
  return 'custom';
}

function updateLlmProviderUI(provider, resetFields=false){
  const p = LLM_PROVIDER_PRESETS[provider] ? provider : 'local';
  const meta = LLM_PROVIDER_PRESETS[p];
  const isCloud = Boolean(meta.is_cloud);
  if(resetFields){
    setV('cfg_llm_url', meta.base_url);
    if(meta.default_model) setV('cfg_llm_model', meta.default_model);
    else if(p === 'custom') setV('cfg_llm_model', '');
  }
  const urlHint = document.getElementById('cfg_llm_url_hint');
  if(urlHint) urlHint.innerHTML = meta.url_hint;
  const tokLbl = document.getElementById('llmTokLabel');
  if(tokLbl) tokLbl.textContent = meta.key_label;
  const tokInp = document.getElementById('llmApiToken');
  if(tokInp) tokInp.placeholder = meta.key_placeholder;
  const localBtns = document.getElementById('cfg_llm_local_btns');
  if(localBtns) localBtns.style.display = isCloud ? 'none' : 'flex';
  const ctxWrap = document.getElementById('cfg_llm_ctx_wrap');
  if(ctxWrap) ctxWrap.style.display = isCloud ? 'none' : 'flex';
  const selLbl = document.getElementById('cfg_llm_model_sel_lbl');
  if(selLbl) selLbl.textContent = isCloud ? (meta.label + ' Model Presets') : 'Installed Local Models';
  if(isCloud && meta.presets.length){
    const presetObjs = meta.presets.map(id => ({id, state: id === getV('cfg_llm_model') ? 'loaded' : 'available', quantization: 'cloud', is_embedding: false}));
    populateLlmSelects(presetObjs, getV('cfg_llm_model') || meta.default_model, meta.default_model, true);
  }
}

function onLlmProviderChange(){
  const p = getV('cfg_llm_provider') || 'local';
  updateLlmProviderUI(p, true);
  markSettingsDirty(true);
}

async function saveLlmTokenUI(btn){
  const tok = getV('llmApiToken').trim();
  const provider = getV('cfg_llm_provider') || 'local';
  if(!tok){ toast('Paste your API key first', false); return; }
  const d = await postAction('/api/settings/llm-token', {api_token: tok, provider}, btn || document.getElementById('saveLlmTokBtn'));
  if(d.ok){
    setV('llmApiToken', '');
    await probeLocalLLM();
    refreshState();
  }
}

async function saveKiteSessionUI(){
  const d = await postAction('/api/settings/kite', {
    api_key: getV('kiteApiKey').trim(),
    access_token: getV('kiteAccessToken').trim(),
    user_id: getV('kiteUserId').trim()
  });
  if(d.ok){ setV('kiteApiKey',''); setV('kiteAccessToken',''); loadFullSettings(true); }
}

let LLM_MODELS_CACHE = null;

function closeLlmPopover(){
  const p = document.getElementById('llmPopover');
  if(p) p.classList.remove('open');
}

function toggleLlmPopover(ev){
  if(ev) ev.stopPropagation();
  const p = document.getElementById('llmPopover');
  if(!p) return;
  const opening = !p.classList.contains('open');
  p.classList.toggle('open', opening);
  if(opening) loadLlmModelsUI(true);
}

document.addEventListener('click', () => closeLlmPopover());

function populateLlmSelects(models, configuredModel, activeModel, isCloud=false){
  const buildOpts = (sel) => {
    if(!sel) return;
    sel.innerHTML = '';
    if(!isCloud){
      const autoOpt = document.createElement('option');
      autoOpt.value = 'local-model';
      autoOpt.textContent = 'Auto — Active Loaded Model' + (activeModel ? ' (' + activeModel + ')' : '');
      sel.appendChild(autoOpt);
    }
    (models || []).filter(m => !m.is_embedding).forEach(m => {
      const o = document.createElement('option');
      o.value = m.id;
      const st = isCloud ? (m.state === 'loaded' ? '● ' : '☁️ ') : (m.state === 'loaded' ? '● LOADED · ' : '○ ');
      const q = (!isCloud && m.quantization) ? ' [' + m.quantization + ']' : '';
      o.textContent = st + m.id + q;
      sel.appendChild(o);
    });
    const wanted = configuredModel || (isCloud ? (activeModel || (models[0]?.id || '')) : 'local-model');
    if(wanted && [...sel.options].some(o => o.value === wanted)){
      sel.value = wanted;
    } else if(wanted && wanted !== 'local-model'){
      const custom = document.createElement('option');
      custom.value = wanted;
      custom.textContent = wanted + ' (configured)';
      sel.appendChild(custom);
      sel.value = wanted;
    }
  };
  buildOpts(document.getElementById('popLlmModel'));
  buildOpts(document.getElementById('cfg_llm_model_sel'));
}

function syncLlmModelFromSelect(){
  const v = getV('cfg_llm_model_sel');
  if(v){ setV('cfg_llm_model', v); markSettingsDirty(true); }
}

async function loadLlmModelsUI(force=false){
  if(LLM_MODELS_CACHE && !force) return LLM_MODELS_CACHE;
  const st = document.getElementById('llmPopStatus');
  if(st) st.textContent = 'Fetching available AI models...';
  try{
    const d = await apiFetch('/api/llm/models');
    LLM_MODELS_CACHE = d;
    const isCloud = Boolean(d.is_cloud);
    const provLabel = d.provider_label || 'Local AI Server';
    const popUnload = document.getElementById('popUnloadBtn');
    if(popUnload) popUnload.style.display = isCloud ? 'none' : '';
    const popCtxWrap = document.getElementById('popLlmCtxWrap');
    if(popCtxWrap) popCtxWrap.style.display = isCloud ? 'none' : '';
    const popApply = document.getElementById('popApplyBtn');
    if(popApply) popApply.textContent = isCloud ? '✓ Apply Model' : '⚡ Apply & Load';
    const popLbl = document.getElementById('popLlmModelLabel');
    if(popLbl) popLbl.textContent = provLabel + ' Model';

    if(d.ok){
      const loaded = (d.models || []).filter(m => m.state === 'loaded' && !m.is_embedding).map(m => m.id);
      if(st) st.innerHTML = isCloud
        ? `Provider: <b>${escHtml(provLabel)}</b> · Active: <b>${escHtml(d.active_model || d.configured_model || 'default')}</b>`
        : `Connected to <b>${escHtml(d.base_url)}</b> · Loaded: <b>${escHtml(loaded.join(', ') || 'None')}</b>`;
      populateLlmSelects(d.models || [], d.configured_model, d.active_model, isCloud);
      setV('popLlmEffort', d.reasoning_effort || 'default');
      setV('popLlmCtx', String(d.context_length || 32768));
    } else {
      populateLlmSelects(d.models || [], d.configured_model || (isCloud ? d.active_model : 'local-model'), d.active_model || '', isCloud);
      if(st) st.innerHTML = d.auth_required
        ? `<span style="color:#f59e0b">API key required — add your ${escHtml(provLabel)} key in Settings.</span>`
        : `<span style="color:#f59e0b">${escHtml(d.error || 'AI provider unreachable')}</span>`;
    }
    return d;
  }catch(err){
    if(st) st.textContent = 'Error loading models: ' + (err.message || err);
    return {ok:false};
  }
}

async function applyQuickLlmUI(btn){
  const model = getV('popLlmModel') || 'local-model';
  const effort = getV('popLlmEffort') || 'default';
  const ctx = parseInt(getV('popLlmCtx') || '32768', 10);
  const isCloud = Boolean(LLM_MODELS_CACHE && LLM_MODELS_CACHE.is_cloud);
  const msg = document.getElementById('llmPopMsg');
  msg.style.display = 'block';
  msg.innerHTML = isCloud
    ? '<div class="sub"><span class="spin"></span>Saving selected cloud model...</div>'
    : '<div class="sub"><span class="spin"></span>Applying &amp; loading model on Local AI Server...</div>';
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/llm/select', {
        method:'POST',
        body:JSON.stringify({model, reasoning_effort: effort, context_length: ctx, load_now: !isCloud && model !== 'local-model'})
      });
      if(d.ok){
        msg.innerHTML = `<div class="flag-g" style="display:block;padding:8px 10px">✓ ${escHtml(d.message || 'Model updated')}</div>`;
        setV('cfg_llm_model', model); setV('cfg_llm_effort', effort); setV('cfg_llm_ctx', String(ctx));
        await loadLlmModelsUI(true);
        refreshState();
      } else {
        renderErrorCard(msg, 'Could not apply model', d.error || d.message || 'Load failed', 'applyQuickLlmUI()');
      }
    }catch(err){
      renderErrorCard(msg, 'Model switch failed', err.message || String(err), 'applyQuickLlmUI()');
    }
  };
  return withBusy(btn || document.getElementById('popApplyBtn'), 'Applying...', run);
}

async function loadSelectedModelFromSettings(btn){
  const model = getV('cfg_llm_model').trim() || getV('cfg_llm_model_sel') || 'local-model';
  const effort = getV('cfg_llm_effort') || 'default';
  const ctx = parseInt(getV('cfg_llm_ctx') || '32768', 10);
  const box = document.getElementById('llmProbeOut');
  box.style.display = 'block';
  box.innerHTML = '<div class="sub"><span class="spin"></span>Saving &amp; loading selected model into Local AI Server...</div>';
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/llm/select', {
        method:'POST',
        body:JSON.stringify({model, reasoning_effort: effort, context_length: ctx, load_now: model !== 'local-model'})
      });
      if(d.ok){
        box.innerHTML = `<div class="flag-g" style="display:block;padding:9px 12px">✓ ${escHtml(d.message || 'Model loaded')}</div>`;
        await loadLlmModelsUI(true);
        refreshState();
      } else {
        renderErrorCard(box, 'Model load failed', d.error || d.message || 'Failed to load model', 'loadSelectedModelFromSettings()');
      }
    }catch(err){
      renderErrorCard(box, 'Model load failed', err.message || String(err), 'loadSelectedModelFromSettings()');
    }
  };
  return withBusy(btn || document.getElementById('cfgLoadModelBtn'), 'Loading...', run);
}

async function unloadActiveLlmUI(btn){
  const d = await postAction('/api/llm/unload', {}, btn);
  if(d.ok){ await loadLlmModelsUI(true); refreshState(); }
}

async function probeLocalLLM(btn){
  const box = document.getElementById('llmProbeOut');
  const provider = getV('cfg_llm_provider') || 'local';
  const provLabel = (LLM_PROVIDER_PRESETS[provider] || LLM_PROVIDER_PRESETS.local).label;
  box.style.display = 'block';
  box.innerHTML = `<div class="sub"><span class="spin"></span>Testing ${escHtml(provLabel)} connection...</div>`;
  const run = async ()=>{
    try{
      const d = await apiFetch('/api/llm/probe', {
        method:'POST',
        body:JSON.stringify({provider, base_url:getV('cfg_llm_url').trim(), model:getV('cfg_llm_model').trim()})
      });
      if(d.ok){
        box.innerHTML = `<div class="flag-g" style="display:block;padding:9px 12px">✓ Connected to <b>${escHtml(d.provider_label || provLabel)}</b> (${escHtml(d.base_url)}) — Active Model: <b>${escHtml(d.active_model)}</b>${d.fallback_used ? ' (auto-detected port!)' : ''}</div>`;
        if(d.fallback_used){ setV('cfg_llm_url', d.base_url); markSettingsDirty(true); }
        refreshState();
      } else if(d.auth_required){
        renderErrorCard(box, `${d.provider_label || provLabel} Requires an API Key (HTTP 401)`, (d.error || 'Unauthorized') + ' — Paste your API key above and click Save Key, then retry.', 'probeLocalLLM()');
      } else {
        const hint = d.is_cloud
          ? ' — Verify your internet connection, Base URL, and API key.'
          : ' — Make sure your Local AI Server is running on port 1234 or 1235.';
        renderErrorCard(box, `${d.provider_label || provLabel} Unreachable`, (d.error || 'Connection refused') + hint, 'probeLocalLLM()');
      }
    }catch(err){
      renderErrorCard(box, 'Connection test failed', err.message || String(err), 'probeLocalLLM()');
    }
  };
  return withBusy(btn || document.getElementById('probeLlmBtn'), 'Testing...', run);
}

async function resetSafeDefaultsUI(btn){
  if(!confirm('Reset trading, strategy, and risk parameters to tested safe defaults? (Your Watchlist, Kite session, and Telegram credentials will be kept.)')) return;
  const d = await postAction('/api/settings/reset-defaults', {}, btn);
  if(d.ok) loadFullSettings(true);
}

async function loadFullSettings(force=false){
  if(SETTINGS_LOADED && !force) return;
  try{
    const d = await apiFetch('/api/settings/full');
    if(!d.ok){
      renderErrorCard(document.getElementById('settingsErrBox'), 'Failed to load configuration', d.error || 'Could not read config.yaml', 'loadFullSettings(true)');
      return;
    }
    document.getElementById('settingsErrBox').style.display = 'none';
    const c = d.config || {};
    const live = c.live || {}, cap = c.capital || {}, cs = c.core_satellite || {}, tg = cs.trend_guard || {};
    const st = c.strategy || {}, rot = st.rotation || {}, vx = st.vix_guard || {}, rs = st.rs_ranking || {};
    const er = st.ema_rsi_trend || {}, bb = st.bb_mean_reversion || {}, reg = st.regime || {}, ex = st.exits || {};
    const rk = c.risk || {}, eb = rk.earnings_blackout || {}, tx = c.tax || {}, ss = c.session || {}, dt = c.data || {};
    const tgc = c.telegram || {}, adv = c.advisor || {}, nf = c.notifications || {}, llm = c.llm_brain || {}, mcp = c.nse_official_mcp || {}, p = c.paths || {};

    setV('cfg_mode', c.mode || 'PAPER_ONLY');
    setV('cfg_cap_initial', cap.initial_inr ?? 500000);
    setV('cfg_cap_product', cap.product_type || 'CNC');
    setV('cfg_live_broker', live.broker || 'kite');
    setV('cfg_live_max_order', live.max_single_order_inr ?? 100000);
    setV('cfg_live_apikey_env', live.api_key_env || 'KITE_API_KEY');
    setV('cfg_live_token_env', live.access_token_env || 'KITE_ACCESS_TOKEN');
    setC('cfg_live_dry_run', live.dry_run !== false);
    setC('cfg_live_arming', live.require_env_arming !== false);
    setC('cfg_live_gtt', live.enable_gtt_stops !== false);
    setC('cfg_live_static_ip', Boolean(live.static_ip_verified));

    const kp = document.getElementById('kiteStatusPill');
    if(kp){
      kp.textContent = d.meta?.kite_session_valid_today ? `Kite Session: Valid Today (${d.meta.kite_user_id || '••••'+d.meta.kite_api_key_last4})` : 'Kite Session: Not Set / Expired';
      kp.className = 'pill ' + (d.meta?.kite_session_valid_today ? 'ok' : 'warn');
    }

    setC('cfg_cs_enabled', Boolean(cs.enabled));
    setV('cfg_cs_symbol', cs.core_symbol || 'NIFTYBEES.NS');
    setV('cfg_cs_alloc', cs.core_allocation_pct ?? 60);
    setV('cfg_cs_yield', cs.liquid_yield_pct ?? 6.5);
    setC('cfg_cs_tg_enabled', Boolean(tg.enabled));
    setV('cfg_cs_tg_ema', tg.ema_period ?? 100);
    setV('cfg_cs_tg_hyst', tg.hysteresis_pct ?? 1.0);

    setV('cfg_strat_active', st.active || 'dual_factor_ensemble');
    setV('cfg_strat_breadth', st.min_breadth_pct ?? 40);
    setV('cfg_rot_topn', rot.top_n ?? 5);
    setV('cfg_rot_buf', rot.hold_buffer ?? 10);
    setV('cfg_rot_rebal', rot.rebalance_interval_bars ?? 21);
    setV('cfg_rot_ema', rot.regime_ema ?? 200);
    setV('cfg_rot_mom_sl', rot.momentum_catastrophe_stop_pct ?? 20);
    setV('cfg_rot_lv_sl', rot.low_vol_catastrophe_stop_pct ?? 15);

    setC('cfg_vix_en', vx.enabled !== false);
    setV('cfg_vix_sym', vx.symbol || '^INDIAVIX');
    setV('cfg_vix_caut', vx.caution_vix ?? 20);
    setV('cfg_vix_halt', vx.halt_vix ?? 26);

    setC('cfg_rs_en', rs.enabled !== false);
    setC('cfg_rs_vol', rs.vol_adjusted !== false);
    setV('cfg_rs_topn', rs.top_n ?? 8);
    setV('cfg_rs_min', rs.min_rs_score ?? 0);

    setV('cfg_ex_be_r', ex.breakeven_trigger_r ?? 1.0);
    setV('cfg_ex_be_buf', ex.breakeven_buffer_pct ?? 0.32);
    setV('cfg_ex_tr_r', ex.trailing_trigger_r ?? 1.35);
    setV('cfg_ex_tr_atr', ex.trailing_atr_mult ?? 1.55);
    setV('cfg_ex_max_hold', ex.max_hold_bars ?? 28);
    setV('cfg_ex_cool', ex.stop_cooldown_bars ?? 5);
    setC('cfg_ex_tb', Boolean(ex.trend_breakdown_exit));

    setV('cfg_er_fast', er.fast_ema ?? 20); setV('cfg_er_slow', er.slow_ema ?? 50); setV('cfg_er_long', er.long_ema ?? 100);
    setC('cfg_er_reqlong', er.require_long_ema !== false);
    setV('cfg_er_rsip', er.rsi_period ?? 14); setV('cfg_er_rmin', er.rsi_entry_min ?? 48); setV('cfg_er_rmax', er.rsi_entry_max ?? 65);
    setV('cfg_er_atrp', er.atr_period ?? 14); setV('cfg_er_atrm', er.atr_stop_mult ?? 2.0); setV('cfg_er_rr', er.rr_ratio ?? 2.6);
    setV('cfg_er_vol', er.min_volume_ratio ?? 0.85); setV('cfg_er_sep', er.min_ema_sep_pct ?? 0.5); setV('cfg_er_slope', er.min_slow_slope_20_pct ?? 0.8); setV('cfg_er_ext', er.max_extension_atr ?? 1.3);

    setV('cfg_bb_per', bb.bb_period ?? 20); setV('cfg_bb_std', bb.bb_std ?? 2.0); setV('cfg_bb_rsip', bb.rsi_period ?? 14); setV('cfg_bb_rsio', bb.rsi_oversold ?? 36);
    setV('cfg_bb_atrp', bb.atr_period ?? 14); setV('cfg_bb_minsl', bb.min_stop_atr_mult ?? 1.0); setV('cfg_bb_maxsl', bb.max_stop_atr_mult ?? 1.5);
    setV('cfg_bb_rr', bb.min_rr_ratio ?? 1.5); setV('cfg_bb_maxb', bb.max_below_slow_ema_pct ?? 5.0); setV('cfg_bb_slope', bb.min_slow_slope_20_pct ?? -1.5);
    setV('cfg_reg_adxp', reg.adx_period ?? 14); setV('cfg_reg_adxt', reg.trending_adx_threshold ?? 20);

    setV('cfg_rk_trade', rk.max_risk_per_trade_pct ?? 1.25); setV('cfg_rk_heat', rk.max_portfolio_heat_pct ?? 4.0);
    setV('cfg_rk_corr', rk.max_correlation ?? 0.75); setV('cfg_rk_pospct', rk.max_position_pct ?? 22.0);
    setV('cfg_rk_maxpos', rk.max_open_positions ?? 6); setV('cfg_rk_maxsec', rk.max_positions_per_sector ?? 2);
    setV('cfg_rk_daily', rk.daily_max_loss_pct ?? 2.5); setV('cfg_rk_dd', rk.max_portfolio_drawdown_pct ?? 10.0);
    setV('cfg_rk_ops', rk.max_orders_per_second ?? 5); setV('cfg_rk_slip', rk.slippage_bps ?? 5.0);
    setV('cfg_rk_lbuf', rk.limit_fill_buffer_bps ?? 10.0); setV('cfg_rk_split', rk.split_anomaly_drop_pct ?? 40.0);
    setV('cfg_rk_minrr', rk.min_rr_ratio ?? 1.5); setV('cfg_rk_ttl', rk.pending_order_ttl_bars ?? 2);

    setC('cfg_eb_en', eb.enabled !== false); setV('cfg_eb_days', eb.days_before ?? 4); setV('cfg_eb_cache', eb.cache_file || 'data/earnings_cache.json');
    setV('cfg_eb_manual', Object.entries(eb.manual_dates || {}).map(([k,v])=>`${k}=${v}`).join('\\n'));

    setV('cfg_tax_stcg', tx.stcg_rate_pct ?? 20.0); setV('cfg_tax_ltcg', tx.ltcg_rate_pct ?? 12.5);
    setV('cfg_tax_ex', tx.ltcg_annual_exemption_inr ?? 125000); setV('cfg_tax_liq', tx.liquid_yield_tax_pct ?? 30.0);

    setC('cfg_sess_ist', ss.enforce_ist_policy !== false);
    setV('cfg_sess_hols', (ss.holidays || []).join(', '));
    setV('cfg_data_prov', dt.provider || 'yfinance'); setV('cfg_data_int', dt.interval || '1d');
    setV('cfg_data_lb', dt.lookback_days ?? 365); setV('cfg_data_cache', dt.cache_dir || 'data/cache');

    setV('cfg_p_state', p.state_file || 'state/portfolio.json'); setV('cfg_p_trades', p.trades_log || 'logs/trades.jsonl');
    setV('cfg_p_signals', p.signals_log || 'logs/signals.jsonl'); setV('cfg_p_eq', p.equity_curve_csv || 'logs/equity_curve.csv');
    setV('cfg_p_lock', p.lock_file || 'state/pilot.lock'); setV('cfg_p_rep', p.reports_dir || 'reports');

    setC('cfg_tg_en', tgc.enabled !== false); setV('cfg_tg_tok_env', tgc.bot_token_env || 'TELEGRAM_BOT_TOKEN'); setV('cfg_tg_cid_env', tgc.chat_id_env || 'TELEGRAM_CHAT_ID');
    setC('cfg_adv_only', adv.advisory_only !== false); setC('cfg_adv_onetap', adv.allow_one_tap_stage !== false);
    setV('cfg_adv_ppoll', adv.price_poll_sec ?? 60); setV('cfg_adv_npoll', adv.news_poll_sec ?? 300); setV('cfg_adv_spoll', adv.signal_poll_sec ?? 900);
    setV('cfg_adv_stopp', adv.stop_proximity_pct ?? 1.5); setV('cfg_adv_drop', adv.sharp_drop_pct ?? 3.0); setV('cfg_adv_sfile', adv.state_file || 'state/advisor_state.json');
    setC('cfg_notif_en', nf.enabled !== false); setC('cfg_notif_mac', nf.macos_desktop !== false); setV('cfg_notif_hook', nf.webhook_url || '');

    const llmProv = llm.provider || inferProviderFromUrl(llm.base_url);
    setV('cfg_llm_provider', llmProv);
    setC('cfg_llm_en', llm.enabled !== false); setC('cfg_llm_fo', llm.fail_open !== false); setC('cfg_llm_news', llm.fetch_live_news !== false);
    setV('cfg_llm_url', llm.base_url || (LLM_PROVIDER_PRESETS[llmProv]?.base_url || 'http://localhost:1234/v1')); setV('cfg_llm_model', llm.model || (LLM_PROVIDER_PRESETS[llmProv]?.default_model || 'local-model'));
    setV('cfg_llm_effort', llm.reasoning_effort || 'default'); setV('cfg_llm_ctx', String(llm.context_length ?? 32768));
    setV('cfg_llm_to', llm.timeout_sec ?? 35.0); setV('cfg_llm_temp', llm.temperature ?? 0.1);
    updateLlmProviderUI(llmProv, false);
    loadLlmModelsUI(true);

    setC('cfg_mcp_en', mcp.enabled !== false); setC('cfg_mcp_lq', mcp.use_for_live_quotes !== false); setC('cfg_mcp_br', mcp.use_for_breadth !== false);
    setV('cfg_mcp_burl', mcp.bhavcopy_url || 'https://mcp.nseindia.in/bhavcopy/cm/mcp');
    setV('cfg_mcp_lurl', mcp.live_url || 'https://mcp.nseindia.in/cmmkt/mcp');
    setV('cfg_mcp_to', mcp.timeout_sec ?? 10);

    const secs = c.sectors || {};
    WL_DRAFT = (c.watchlist || []).map(sym => ({symbol: sym, sector: secs[sym] || 'Other'}));
    renderWatchlistTable();
    SETTINGS_LOADED = true;
    markSettingsDirty(false);
  }catch(err){
    renderErrorCard(document.getElementById('settingsErrBox'), 'Failed to load configuration', err.message || String(err), 'loadFullSettings(true)');
  }
}

document.getElementById('tab-settings').addEventListener('input', e => {
  if(e.target && e.target.id && e.target.id.startsWith('cfg_')) markSettingsDirty(true);
});
document.getElementById('tab-settings').addEventListener('change', e => {
  if(e.target && e.target.id && e.target.id.startsWith('cfg_')) markSettingsDirty(true);
});

async function saveFullSettingsUI(btn){
  const manualDates = {};
  getV('cfg_eb_manual').split(/\\r?\\n/).forEach(line => {
    const t = line.trim();
    if(!t || !t.includes('=')) return;
    const [k, v] = t.split('=', 2);
    if(k.trim() && v.trim()) manualDates[k.trim().toUpperCase()] = v.trim();
  });
  const hols = getV('cfg_sess_hols').split(/[,\\s]+/).map(x=>x.trim()).filter(Boolean);

  const payload = {
    mode: getV('cfg_mode'),
    capital: { initial_inr: getN('cfg_cap_initial', 500000), product_type: getV('cfg_cap_product') },
    live: {
      broker: getV('cfg_live_broker'), dry_run: getC('cfg_live_dry_run'), require_env_arming: getC('cfg_live_arming'),
      max_single_order_inr: getN('cfg_live_max_order', 100000), enable_gtt_stops: getC('cfg_live_gtt'),
      static_ip_verified: getC('cfg_live_static_ip'), api_key_env: getV('cfg_live_apikey_env').trim(), access_token_env: getV('cfg_live_token_env').trim()
    },
    core_satellite: {
      enabled: getC('cfg_cs_enabled'), core_symbol: getV('cfg_cs_symbol').trim(), core_allocation_pct: getN('cfg_cs_alloc', 60),
      liquid_yield_pct: getN('cfg_cs_yield', 6.5),
      trend_guard: { enabled: getC('cfg_cs_tg_enabled'), ema_period: getI('cfg_cs_tg_ema', 100), hysteresis_pct: getN('cfg_cs_tg_hyst', 1.0) }
    },
    strategy: {
      active: getV('cfg_strat_active'), min_breadth_pct: getN('cfg_strat_breadth', 40),
      rotation: {
        top_n: getI('cfg_rot_topn', 5), hold_buffer: getI('cfg_rot_buf', 10), rebalance_interval_bars: getI('cfg_rot_rebal', 21),
        regime_ema: getI('cfg_rot_ema', 200), momentum_catastrophe_stop_pct: getN('cfg_rot_mom_sl', 20), low_vol_catastrophe_stop_pct: getN('cfg_rot_lv_sl', 15)
      },
      vix_guard: { enabled: getC('cfg_vix_en'), symbol: getV('cfg_vix_sym').trim(), caution_vix: getN('cfg_vix_caut', 20), halt_vix: getN('cfg_vix_halt', 26) },
      rs_ranking: { enabled: getC('cfg_rs_en'), top_n: getI('cfg_rs_topn', 8), min_rs_score: getN('cfg_rs_min', 0), vol_adjusted: getC('cfg_rs_vol') },
      exits: {
        breakeven_trigger_r: getN('cfg_ex_be_r', 1.0), breakeven_buffer_pct: getN('cfg_ex_be_buf', 0.32),
        trailing_trigger_r: getN('cfg_ex_tr_r', 1.35), trailing_atr_mult: getN('cfg_ex_tr_atr', 1.55),
        max_hold_bars: getI('cfg_ex_max_hold', 28), trend_breakdown_exit: getC('cfg_ex_tb'), stop_cooldown_bars: getI('cfg_ex_cool', 5)
      },
      ema_rsi_trend: {
        fast_ema: getI('cfg_er_fast', 20), slow_ema: getI('cfg_er_slow', 50), long_ema: getI('cfg_er_long', 100),
        require_long_ema: getC('cfg_er_reqlong'), rsi_period: getI('cfg_er_rsip', 14), rsi_entry_min: getN('cfg_er_rmin', 48),
        rsi_entry_max: getN('cfg_er_rmax', 65), atr_period: getI('cfg_er_atrp', 14), atr_stop_mult: getN('cfg_er_atrm', 2.0),
        rr_ratio: getN('cfg_er_rr', 2.6), min_volume_ratio: getN('cfg_er_vol', 0.85), min_ema_sep_pct: getN('cfg_er_sep', 0.5),
        min_slow_slope_20_pct: getN('cfg_er_slope', 0.8), max_extension_atr: getN('cfg_er_ext', 1.3)
      },
      bb_mean_reversion: {
        bb_period: getI('cfg_bb_per', 20), bb_std: getN('cfg_bb_std', 2.0), rsi_period: getI('cfg_bb_rsip', 14),
        rsi_oversold: getN('cfg_bb_rsio', 36), atr_period: getI('cfg_bb_atrp', 14), min_stop_atr_mult: getN('cfg_bb_minsl', 1.0),
        max_stop_atr_mult: getN('cfg_bb_maxsl', 1.5), min_rr_ratio: getN('cfg_bb_rr', 1.5),
        max_below_slow_ema_pct: getN('cfg_bb_maxb', 5.0), min_slow_slope_20_pct: getN('cfg_bb_slope', -1.5)
      },
      regime: { adx_period: getI('cfg_reg_adxp', 14), trending_adx_threshold: getN('cfg_reg_adxt', 20) }
    },
    risk: {
      max_risk_per_trade_pct: getN('cfg_rk_trade', 1.25), max_portfolio_heat_pct: getN('cfg_rk_heat', 4.0),
      max_correlation: getN('cfg_rk_corr', 0.75), max_position_pct: getN('cfg_rk_pospct', 22.0),
      max_open_positions: getI('cfg_rk_maxpos', 6), max_positions_per_sector: getI('cfg_rk_maxsec', 2),
      daily_max_loss_pct: getN('cfg_rk_daily', 2.5), max_portfolio_drawdown_pct: getN('cfg_rk_dd', 10.0),
      max_orders_per_second: getI('cfg_rk_ops', 5), allow_market_orders: false,
      slippage_bps: getN('cfg_rk_slip', 5.0), limit_fill_buffer_bps: getN('cfg_rk_lbuf', 10.0),
      split_anomaly_drop_pct: getN('cfg_rk_split', 40.0), min_rr_ratio: getN('cfg_rk_minrr', 1.5),
      pending_order_ttl_bars: getI('cfg_rk_ttl', 2),
      earnings_blackout: { enabled: getC('cfg_eb_en'), days_before: getI('cfg_eb_days', 4), cache_file: getV('cfg_eb_cache').trim(), manual_dates: manualDates }
    },
    tax: {
      stcg_rate_pct: getN('cfg_tax_stcg', 20.0), ltcg_rate_pct: getN('cfg_tax_ltcg', 12.5),
      ltcg_annual_exemption_inr: getN('cfg_tax_ex', 125000), liquid_yield_tax_pct: getN('cfg_tax_liq', 30.0)
    },
    session: { enforce_ist_policy: getC('cfg_sess_ist'), holidays: hols },
    data: { provider: getV('cfg_data_prov'), interval: getV('cfg_data_int'), lookback_days: getI('cfg_data_lb', 365), cache_dir: getV('cfg_data_cache').trim() },
    telegram: { enabled: getC('cfg_tg_en'), bot_token_env: getV('cfg_tg_tok_env').trim(), chat_id_env: getV('cfg_tg_cid_env').trim() },
    advisor: {
      advisory_only: getC('cfg_adv_only'), allow_one_tap_stage: getC('cfg_adv_onetap'),
      price_poll_sec: getI('cfg_adv_ppoll', 60), news_poll_sec: getI('cfg_adv_npoll', 300), signal_poll_sec: getI('cfg_adv_spoll', 900),
      stop_proximity_pct: getN('cfg_adv_stopp', 1.5), sharp_drop_pct: getN('cfg_adv_drop', 3.0), state_file: getV('cfg_adv_sfile').trim()
    },
    notifications: { enabled: getC('cfg_notif_en'), macos_desktop: getC('cfg_notif_mac'), webhook_url: getV('cfg_notif_hook').trim() },
    llm_brain: {
      provider: getV('cfg_llm_provider') || 'local',
      enabled: getC('cfg_llm_en'), base_url: getV('cfg_llm_url').trim(), model: getV('cfg_llm_model').trim(),
      reasoning_effort: getV('cfg_llm_effort') || 'default', context_length: getI('cfg_llm_ctx', 32768),
      timeout_sec: getN('cfg_llm_to', 35.0), temperature: getN('cfg_llm_temp', 0.1),
      fail_open: getC('cfg_llm_fo'), fetch_live_news: getC('cfg_llm_news')
    },
    nse_official_mcp: {
      enabled: getC('cfg_mcp_en'), bhavcopy_url: getV('cfg_mcp_burl').trim(), live_url: getV('cfg_mcp_lurl').trim(),
      timeout_sec: getI('cfg_mcp_to', 10), use_for_live_quotes: getC('cfg_mcp_lq'), use_for_breadth: getC('cfg_mcp_br')
    },
    paths: {
      state_file: getV('cfg_p_state').trim(), trades_log: getV('cfg_p_trades').trim(), signals_log: getV('cfg_p_signals').trim(),
      equity_curve_csv: getV('cfg_p_eq').trim(), lock_file: getV('cfg_p_lock').trim(), reports_dir: getV('cfg_p_rep').trim()
    }
  };
  const d = await postAction('/api/settings/full', {config: payload}, btn || document.getElementById('saveAllBtn'));
  if(d.ok){
    document.getElementById('settingsErrBox').style.display = 'none';
    loadFullSettings(true);
  } else {
    renderErrorCard(document.getElementById('settingsErrBox'), 'Validation / Save Error', d.message || d.error || 'Could not save settings', 'saveFullSettingsUI()');
  }
}

async function saveTelegram(){
  await postAction('/api/settings/telegram',{
    bot_token:document.getElementById('tgToken').value.trim(),
    chat_id:document.getElementById('tgChatId').value.trim()
  });
  document.getElementById('tgToken').value='';
}

async function uploadTickertape(){
  const inp = document.getElementById('ttFile');
  if(!inp.files || !inp.files[0]){ toast('Choose a Tickertape CSV file first'); return; }
  const text = await inp.files[0].text();
  const d = await apiFetch('/api/settings/tickertape', {method:'POST', body:JSON.stringify({csv_text:text})});
  const out = document.getElementById('ttOut'); out.style.display='block'; out.textContent = JSON.stringify(d, null, 2);
  toast(d.ok ? 'Watchlist updated from Tickertape CSV!' : (d.error || 'Import failed'));
  refreshState();
  if(d.ok) loadFullSettings(true);
}

// === Universal Type-Ahead Suggestion Engine (Tickers & Sectors) ===
function localSearchTickers(query, excludeSet, limit=10){
  const qRaw = String(query || '').trim();
  const qUp = qRaw.toUpperCase().replace('.NS', '');
  const qLo = qRaw.toLowerCase();
  const cat = CURRENT_STATE.ticker_catalog || [];
  const excl = excludeSet || new Set();
  if(!qRaw){
    return cat.filter(it => !excl.has(it.symbol)).slice(0, limit);
  }
  const scored = [];
  for(const it of cat){
    if(excl.has(it.symbol)) continue;
    const symU = it.symbol.toUpperCase();
    const nameL = (it.name || '').toLowerCase();
    const secL = (it.sector || '').toLowerCase();
    const wlBonus = it.in_watchlist ? 0 : 10;
    if(symU === qUp) scored.push([0 + wlBonus, it]);
    else if(symU.startsWith(qUp)) scored.push([1 + wlBonus, it]);
    else if(nameL.startsWith(qLo)) scored.push([2 + wlBonus, it]);
    else if(symU.includes(qUp)) scored.push([3 + wlBonus, it]);
    else if(nameL.includes(qLo)) scored.push([4 + wlBonus, it]);
    else if(secL.includes(qLo)) scored.push([6 + wlBonus, it]);
  }
  scored.sort((a,b) => a[0]-b[0] || a[1].symbol.length-b[1].symbol.length || a[1].symbol.localeCompare(b[1].symbol));
  return scored.slice(0, limit).map(x => x[1]);
}

function getAllSectors(){
  const base = ['Auto','Aviation','Banking','Capital Goods','Chemicals','Consumer Durables','Consumer Tech','Defence','Energy','ETF','Finance','FMCG','Healthcare','Infrastructure','IT','Metals','Pharma','Realty','Retail','Telecom'];
  const set = new Set(base);
  (CURRENT_STATE.ticker_catalog || []).forEach(it => { if(it.sector && !it.sector.includes('Screener')) set.add(it.sector); });
  (WL_DRAFT || []).forEach(it => { if(it.sector) set.add(it.sector); });
  return [...set].sort((a,b)=>a.localeCompare(b));
}

function attachSuggestionDropdown(inputEl, opts={}){
  if(!inputEl || inputEl.dataset.acBound) return;
  inputEl.dataset.acBound = '1';
  const menu = document.createElement('div');
  menu.className = 'ac-menu';
  document.body.appendChild(menu);

  let items = [];
  let activeIdx = -1;
  let debounceTimer = null;
  let reqSeq = 0;
  let suppressNextInput = false;

  const getActiveQueryAndExclude = () => {
    const v = inputEl.value || '';
    if(!opts.multi) return {q: v.trim(), exclude: new Set()};
    const parts = v.split(',');
    const cur = (parts[parts.length - 1] || '').trim();
    const excl = new Set(parts.slice(0, -1).map(p => p.trim().toUpperCase().replace('.NS','')).filter(Boolean));
    return {q: cur, exclude: excl};
  };

  const closeMenu = () => {
    clearTimeout(debounceTimer);
    reqSeq++;
    menu.classList.remove('open');
    activeIdx = -1;
  };

  const positionMenu = () => {
    const r = inputEl.getBoundingClientRect();
    if(r.width === 0 && r.height === 0){ closeMenu(); return; }
    const w = Math.max(r.width, opts.minWidth || 320);
    const left = Math.min(r.left, Math.max(8, window.innerWidth - w - 12));
    const spaceBelow = window.innerHeight - r.bottom - 12;
    menu.style.width = w + 'px';
    menu.style.left = left + 'px';
    if(spaceBelow < 180 && r.top > 220){
      menu.style.top = 'auto';
      menu.style.bottom = (window.innerHeight - r.top + 4) + 'px';
    } else {
      menu.style.bottom = 'auto';
      menu.style.top = (r.bottom + 4) + 'px';
    }
  };

  const pickItem = (it) => {
    if(opts.mode === 'sector'){
      if(opts.multi){
        const parts = (inputEl.value || '').split(',');
        parts[parts.length - 1] = ' ' + it.symbol;
        const cleaned = parts.map(p => p.trim()).filter(Boolean);
        inputEl.value = cleaned.join(', ') + (cleaned.length < 5 ? ', ' : '');
      } else {
        inputEl.value = it.symbol;
      }
    } else {
      const val = opts.appendNS ? it.ns_symbol : it.symbol;
      if(opts.multi){
        const parts = (inputEl.value || '').split(',');
        parts[parts.length - 1] = ' ' + val;
        const cleaned = parts.map(p => p.trim()).filter(Boolean);
        inputEl.value = cleaned.join(', ') + (cleaned.length < 4 ? ', ' : '');
      } else {
        inputEl.value = val;
      }
    }
    closeMenu();
    suppressNextInput = true;
    inputEl.dispatchEvent(new Event('input', {bubbles:true}));
    suppressNextInput = false;
    if(typeof opts.onSelect === 'function') opts.onSelect(it);
  };

  const renderMenu = (list) => {
    items = list || [];
    if(!items.length){ closeMenu(); return; }
    activeIdx = 0;
    menu.innerHTML = items.map((it, i) => `
      <div class="ac-item${i===0?' active':''}" data-idx="${i}">
        <div class="ac-left">
          <span class="ac-sym">${escHtml(it.symbol)}${it.in_watchlist ? ' <span class="ac-star" title="In your watchlist">★</span>' : ''}</span>
          <span class="ac-name">${escHtml(it.name && it.name !== it.symbol ? it.name : '')}</span>
        </div>
        ${it.sector ? `<span class="ac-sec${it.remote?' remote':''}">${escHtml(it.sector)}</span>` : ''}
      </div>
    `).join('');
    menu.querySelectorAll('.ac-item').forEach(el => {
      el.addEventListener('mousedown', ev => {
        ev.preventDefault();
        const idx = parseInt(el.dataset.idx, 10);
        if(items[idx]) pickItem(items[idx]);
      });
    });
    positionMenu();
    menu.classList.add('open');
  };

  const updateSuggestions = (allowEmpty=true) => {
    const {q, exclude} = getActiveQueryAndExclude();
    if(!q && !allowEmpty){ closeMenu(); return; }
    if(opts.mode === 'sector'){
      const qLo = q.toLowerCase();
      const secs = getAllSectors()
        .filter(s => !qLo || s.toLowerCase().includes(qLo))
        .slice(0, 10)
        .map(s => ({symbol: s, name: '', sector: 'Sector'}));
      renderMenu(secs);
      return;
    }
    const local = localSearchTickers(q, exclude, 10);
    renderMenu(local);
    clearTimeout(debounceTimer);
    if(q.length >= 2){
      const mySeq = ++reqSeq;
      debounceTimer = setTimeout(async () => {
        try{
          const d = await apiFetch('/api/ticker/search?q=' + encodeURIComponent(q));
          if(mySeq !== reqSeq || document.activeElement !== inputEl) return;
          if(d.ok && Array.isArray(d.results) && d.results.length){
            const merged = d.results.filter(it => !exclude.has(it.symbol)).slice(0, 10);
            if(merged.length) renderMenu(merged);
          }
        }catch(e){}
      }, 200);
    }
  };

  inputEl.addEventListener('focus', () => {
    if(opts.openOnFocus !== false) updateSuggestions(true);
  });
  inputEl.addEventListener('input', () => {
    if(suppressNextInput) return;
    updateSuggestions(true);
  });
  inputEl.addEventListener('blur', () => setTimeout(closeMenu, 140));
  inputEl.addEventListener('keydown', ev => {
    const isOpen = menu.classList.contains('open') && items.length > 0;
    if(ev.key === 'ArrowDown'){
      if(!isOpen){ updateSuggestions(true); return; }
      ev.preventDefault();
      activeIdx = (activeIdx + 1) % items.length;
      menu.querySelectorAll('.ac-item').forEach((el, i) => el.classList.toggle('active', i === activeIdx));
      menu.querySelector('.ac-item.active')?.scrollIntoView({block:'nearest'});
    } else if(ev.key === 'ArrowUp'){
      if(!isOpen) return;
      ev.preventDefault();
      activeIdx = (activeIdx - 1 + items.length) % items.length;
      menu.querySelectorAll('.ac-item').forEach((el, i) => el.classList.toggle('active', i === activeIdx));
      menu.querySelector('.ac-item.active')?.scrollIntoView({block:'nearest'});
    } else if(ev.key === 'Tab' && isOpen && activeIdx >= 0){
      ev.preventDefault();
      pickItem(items[activeIdx]);
    } else if(ev.key === 'Enter'){
      if(isOpen && activeIdx >= 0){
        ev.preventDefault();
        pickItem(items[activeIdx]);
      } else if(typeof opts.onEnterClosed === 'function'){
        ev.preventDefault();
        opts.onEnterClosed();
      }
    } else if(ev.key === 'Escape' && isOpen){
      ev.preventDefault();
      closeMenu();
    }
  });
  window.addEventListener('scroll', () => { if(menu.classList.contains('open')) positionMenu(); }, true);
  window.addEventListener('resize', () => { if(menu.classList.contains('open')) positionMenu(); });
}

function initAllTickerSuggestions(){
  attachSuggestionDropdown(document.getElementById('ddSymbol'), {
    onEnterClosed: () => startDeepDive()
  });
  attachSuggestionDropdown(document.getElementById('obTickerInput'), {
    onSelect: () => {
      const inp = document.getElementById('obTickerInput');
      if(inp) inp.dataset.userEdited = '1';
      runOrderBlockInspect();
    },
    onEnterClosed: () => runOrderBlockInspect()
  });
  attachSuggestionDropdown(document.getElementById('deskTickerInput'), {
    onSelect: () => runDeskTickerAudit(),
    onEnterClosed: () => runDeskTickerAudit()
  });
  attachSuggestionDropdown(document.getElementById('cmpInput'), {
    multi: true,
    openOnFocus: false,
    onEnterClosed: () => runCompare()
  });
  attachSuggestionDropdown(document.getElementById('wdSym'), {
    onSelect: () => { const t = document.getElementById('wdThr'); if(t) t.focus(); }
  });
  attachSuggestionDropdown(document.getElementById('wlFilterInput'), {
    openOnFocus: false,
    onSelect: (it) => {
      const el = document.getElementById('wlFilterInput');
      if(el) el.value = '';
      renderWatchlistPills();
      jumpToDeepDive(it.ns_symbol);
    }
  });
  attachSuggestionDropdown(document.getElementById('wlAddSym'), {
    onSelect: (it) => {
      const secEl = document.getElementById('wlAddSec');
      if(secEl && it.sector && !it.sector.includes('Screener')) secEl.value = it.sector;
    },
    onEnterClosed: () => addWatchlistRow()
  });
  attachSuggestionDropdown(document.getElementById('wlAddSec'), {
    mode: 'sector',
    minWidth: 220,
    onEnterClosed: () => addWatchlistRow()
  });
  attachSuggestionDropdown(document.getElementById('cfg_cs_symbol'), {
    appendNS: true,
    onSelect: () => markSettingsDirty(true)
  });
}

// === Institutional Research Playbooks (01-09) ===
let PB_CATALOG = [];
let PB_ACTIVE_ID = '';
let PB_LAST_RESULT = null;

async function initPlaybooksUI(){
  if(PB_CATALOG.length) return;
  try{
    const d = await apiFetch('/api/playbooks/catalog');
    if(!d.ok) throw new Error(d.error || 'Could not load playbooks catalog');
    PB_CATALOG = d.playbooks || [];
    renderPlaybookGrid();
    if(PB_CATALOG.length && !PB_ACTIVE_ID){
      selectPlaybook(PB_CATALOG[0].id);
    }
  }catch(err){
    document.getElementById('pbSelectorGrid').innerHTML = `<div class="err-card">Failed to load playbooks: ${escHtml(err.message || err)}</div>`;
  }
}

function renderPlaybookGrid(){
  const grid = document.getElementById('pbSelectorGrid');
  if(!grid) return;
  grid.innerHTML = PB_CATALOG.map(pb => `
    <div class="pb-card${pb.id===PB_ACTIVE_ID?' active':''}" data-pb="${escHtml(pb.id)}" onclick="selectPlaybook('${escHtml(pb.id)}')">
      <div class="pb-top">
        <span class="pb-num">${escHtml(pb.number)} ${pb.icon || ''}</span>
        <span class="pb-firm">${escHtml(pb.firm)}</span>
      </div>
      <div class="pb-title">${escHtml(pb.title)}</div>
      <div class="pb-sub">${escHtml(pb.subtitle)}</div>
    </div>
  `).join('');
}

function selectPlaybook(pbId, prefillOverrides={}){
  const pb = PB_CATALOG.find(x => x.id === pbId);
  if(!pb) return;
  PB_ACTIVE_ID = pb.id;
  renderPlaybookGrid();
  document.getElementById('pbActiveTitle').textContent = `${pb.number}. ${pb.icon || ''} ${pb.title}`;
  document.getElementById('pbActiveSub').textContent = pb.subtitle;
  document.getElementById('pbActiveFirm').textContent = pb.firm;
  document.getElementById('pbErrBox').style.display = 'none';
  const prefillBtn = document.getElementById('pbPrefillPosBtn');
  if(prefillBtn) prefillBtn.style.display = pb.id === 'bridgewater_risk' ? 'inline-block' : 'none';

  const wrap = document.getElementById('pbFormFields');
  wrap.innerHTML = (pb.fields || []).map(f => {
    const id = 'pb_f_' + f.key;
    const val = (prefillOverrides && prefillOverrides[f.key] !== undefined) ? prefillOverrides[f.key] : (f.default ?? '');
    const fullStyle = f.type === 'textarea' ? ' style="grid-column:1/-1"' : '';
    let ctrl = '';
    if(f.type === 'select'){
      const opts = (f.options || []).map(o => `<option value="${escHtml(o)}"${String(o)===String(val)?' selected':''}>${escHtml(o)}</option>`).join('');
      ctrl = `<select id="${id}">${opts}</select>`;
    } else if(f.type === 'textarea'){
      ctrl = `<textarea id="${id}" rows="2" placeholder="${escHtml(f.placeholder || '')}">${escHtml(val)}</textarea>`;
    } else {
      const itype = f.type === 'number' ? 'number' : 'text';
      ctrl = `<input id="${id}" type="${itype}" autocomplete="off" value="${escHtml(val)}" placeholder="${escHtml(f.placeholder || '')}" />`;
    }
    return `<div class="field"${fullStyle}><label for="${id}">${escHtml(f.label)}</label>${ctrl}</div>`;
  }).join('');

  (pb.fields || []).forEach(f => {
    const el = document.getElementById('pb_f_' + f.key);
    if(!el) return;
    if(f.type === 'ticker'){
      attachSuggestionDropdown(el, { onEnterClosed: () => runActivePlaybook() });
    } else if(f.type === 'sector'){
      attachSuggestionDropdown(el, { mode: 'sector', minWidth: 240, onEnterClosed: () => runActivePlaybook() });
    } else if(f.type === 'sector_multi'){
      attachSuggestionDropdown(el, { mode: 'sector', multi: true, minWidth: 240, openOnFocus: true });
    }
  });
}

function resetActivePlaybookForm(){
  if(PB_ACTIVE_ID) selectPlaybook(PB_ACTIVE_ID);
}

let LAST_TT_HOLDINGS = [];
let LAST_TT_TOTAL_INR = 0;

function buildSyncedHoldingsPrefill(){
  if(LAST_TT_HOLDINGS && LAST_TT_HOLDINGS.length){
    let tot = 0;
    const vals = LAST_TT_HOLDINGS.map(h => {
      const v = Number(h.current_value_inr || h.invested_inr || 0);
      tot += v;
      return [String(h.symbol || h.nse_symbol || '').replace('.NS',''), v];
    }).filter(([s, v]) => s && v > 0);
    if(tot > 0 && vals.length){
      return {
        holdings_text: vals.map(([s, v]) => `${s}:${((v/tot)*100).toFixed(1)}`).join(', '),
        total_value_inr: Math.round(tot),
        count: vals.length,
        source: 'synced Tickertape portfolio'
      };
    }
  }
  const pos = CURRENT_STATE.positions || {};
  const entries = Object.entries(pos);
  if(entries.length){
    let tot = 0;
    const vals = entries.map(([s, p]) => { const v = Number(p.quantity||0) * Number(p.entry_price||0); tot += v; return [s.replace('.NS',''), v]; }).filter(([s, v]) => s && v > 0);
    if(tot > 0 && vals.length){
      return {
        holdings_text: vals.map(([s, v]) => `${s}:${((v/tot)*100).toFixed(1)}`).join(', '),
        total_value_inr: Math.round(tot),
        count: vals.length,
        source: 'live open positions'
      };
    }
  }
  return null;
}

async function prefillMacroStressPositions(){
  if(!LAST_TT_HOLDINGS || !LAST_TT_HOLDINGS.length){
    try{
      const rep = await apiFetch('/api/portfolio/daily-advisory', {method:'POST', body:JSON.stringify({cached_only:true})});
      if(rep && rep.ok && Array.isArray(rep.indian_equities) && rep.indian_equities.length){
        LAST_TT_HOLDINGS = rep.indian_equities;
        LAST_TT_TOTAL_INR = Number((rep.summary||{}).total_current_inr || 0);
      }
    }catch(e){}
  }
  const pf = buildSyncedHoldingsPrefill();
  if(!pf){ toast('No synced Tickertape portfolio or open positions found — leaving blank uses sample watchlist.'); return; }
  setV('pb_f_holdings_text', pf.holdings_text);
  setV('pb_f_total_value_inr', pf.total_value_inr);
  toast(`Prefilled ${pf.count} holdings from your ${pf.source}!`);
}

let TT_INIT_DONE = false;

window.addEventListener('message', (ev) => {
  if(!ev || ev.origin !== window.location.origin) return;
  if(ev.data && ev.data.type === 'tickertape_connected'){
    toast('Tickertape MCP connected! Syncing complete portfolio...');
    refreshTickertapeStatus().then(() => syncTickertapePortfolio());
  }
});

async function initPortfolioAdvisoryUI(){
  await refreshTickertapeStatus();
  if(!TT_INIT_DONE){
    TT_INIT_DONE = true;
    try{
      const rep = await apiFetch('/api/portfolio/daily-advisory', {method:'POST', body:JSON.stringify({cached_only:true})});
      if(rep && rep.ok && rep.indian_equities){
        renderPortfolioAdvisory(rep);
      }
    }catch(_e){}
  }
}

async function refreshTickertapeStatus(){
  try{
    const st = await apiFetch('/api/tickertape/status');
    const pill = document.getElementById('ttStatusPill');
    const meta = document.getElementById('ttMetaLine');
    const disc = document.getElementById('ttDisconnectBtn');
    if(st.connected){
      pill.className = 'pill ok';
      pill.textContent = 'Tickertape MCP: Connected';
      if(disc) disc.style.display = 'inline-flex';
      const toolsTxt = (st.discovered_tools||[]).length ? ` • Tools: ${(st.discovered_tools||[]).length}` : '';
      const syncTxt = st.last_synced_at ? ` • Last sync: ${st.last_synced_at.slice(0,19).replace('T',' ')} UTC (${st.holdings_count} holdings)` : ' • Click Sync Complete Portfolio to pull holdings.';
      meta.textContent = `Connected via OAuth 2.1 (read-only: ${st.scope})${toolsTxt}${syncTxt}`;
    } else {
      pill.className = 'pill warn';
      pill.textContent = st.has_portfolio_snapshot ? `Snapshot Loaded (${st.holdings_count} holdings)` : 'Tickertape MCP: Not Connected';
      if(disc) disc.style.display = 'none';
      meta.textContent = st.has_portfolio_snapshot
        ? `Using saved ${st.portfolio_source} snapshot (${st.holdings_count} holdings). Connect Tickertape MCP for 1-click live sync.`
        : 'Click Connect Tickertape MCP to sign in on Tickertape (read-only portfolio scope) or paste a holdings CSV below.';
    }
    return st;
  }catch(err){
    toast('Could not check Tickertape status: ' + err.message);
  }
}

async function connectTickertapeMCP(btn){
  const run = async () => {
    const d = await apiFetch('/api/tickertape/oauth/start', {method:'POST', body:'{}'});
    if(!d.ok || !d.auth_url){
      toast(d.error || 'Failed to start Tickertape OAuth');
      return;
    }
    const w = window.open(d.auth_url, 'tickertape_oauth', 'width=540,height=720');
    if(!w){
      window.location.href = d.auth_url;
    } else {
      toast('Complete sign-in & consent in the Tickertape popup window.');
    }
  };
  return withBusy(btn || document.getElementById('ttConnectBtn'), 'Connecting...', run);
}

async function disconnectTickertapeMCP(){
  await apiFetch('/api/tickertape/disconnect', {method:'POST', body:'{}'});
  toast('Disconnected Tickertape MCP session.');
  await refreshTickertapeStatus();
}

async function syncTickertapePortfolio(btn){
  const run = async () => {
    const d = await apiFetch('/api/tickertape/sync', {method:'POST', body:'{}'});
    if(!d.ok){
      toast(d.error || 'Tickertape sync failed');
      return;
    }
    toast(`Synced ${d.totals?.holdings_count ?? 0} holdings from Tickertape MCP! Running deep advisory...`);
    await refreshTickertapeStatus();
    await runDailyPortfolioAdvisory();
  };
  return withBusy(btn || document.getElementById('ttSyncBtn'), 'Syncing...', run);
}

async function importHoldingsCSV(btn){
  const csv = (document.getElementById('ttCsvInput').value || '').trim();
  if(!csv){ toast('Paste a holdings CSV first.'); return; }
  const run = async () => {
    const d = await apiFetch('/api/tickertape/import-csv', {method:'POST', body:JSON.stringify({csv_text: csv})});
    if(!d.ok){ toast(d.error || 'CSV import failed'); return; }
    toast(`Imported ${d.totals?.holdings_count ?? 0} holdings! Running deep institutional advisory...`);
    await refreshTickertapeStatus();
    await runDailyPortfolioAdvisory();
  };
  return withBusy(btn, 'Importing...', run);
}

async function runDailyPortfolioAdvisory(btn){
  const run = async () => {
    const rep = await apiFetch('/api/portfolio/daily-advisory', {method:'POST', body:JSON.stringify({cached_only:false})});
    if(!rep.ok){
      toast(rep.error || 'Daily advisory failed');
      return;
    }
    renderPortfolioAdvisory(rep);
    toast('Daily Portfolio Advisory updated!');
  };
  return withBusy(btn || document.getElementById('ttAnalyzeBtn'), 'Analyzing Portfolio...', run);
}

async function sendPortfolioAdvisoryTelegram(btn){
  const run = async () => {
    const d = await apiFetch('/api/portfolio/daily-advisory/telegram', {method:'POST', body:'{}'});
    toast(d.message || (d.ok ? 'Daily brief sent to Telegram!' : 'Telegram send failed'));
  };
  return withBusy(btn || document.getElementById('ttTgBtn'), 'Sending...', run);
}

function renderPortfolioAdvisory(rep){
  const wrap = document.getElementById('ttAdvisoryWrap');
  if(!wrap) return;
  wrap.style.display = 'block';
  const tot = rep.totals || {};
  LAST_TT_HOLDINGS = rep.indian_equities || [];
  LAST_TT_TOTAL_INR = Number(tot.total_current_inr || 0);
  const pnl = Number(tot.total_pnl_inr || 0);
  const pnlPct = Number(tot.total_pnl_pct || 0);
  const pnlColor = pnl >= 0 ? 'var(--green)' : 'var(--red)';
  const hs = Number(rep.health_score || 5);
  const allocTxt = Object.entries(tot.asset_allocation || {}).map(([k,v]) => `${k} ${v}%`).join(' · ') || 'Complete Portfolio';
  const kpis = [
    ['Complete Portfolio Value', '₹' + Number(tot.total_current_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0}), allocTxt],
    ['Total Invested', '₹' + Number(tot.total_invested_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0}), `${tot.holdings_count ?? 0} total holdings`],
    ['Overall P&L', `<span style="color:${pnlColor}">${pnl>=0?'+':''}₹${Math.abs(pnl).toLocaleString('en-IN',{maximumFractionDigits:0})}</span>`, `${pnlPct>=0?'+':''}${pnlPct.toFixed(1)}% overall`],
    ['Portfolio Health', `${hs.toFixed(1)} / 10`, rep.overall_status || '—']
  ];
  document.getElementById('ttOverviewKpis').innerHTML = kpis.map(([k,v,s])=>`<div class="card" style="margin:0"><div class="sub">${k}</div><div class="kpi-val num" style="font-size:21px">${v}</div><div class="sub">${s}</div></div>`).join('');

  // Macro Stress + Strategic Allocation Risk Overlay
  const ir = rep.institutional_risk;
  const irCard = document.getElementById('ttInstRiskCard');
  if(ir && irCard){
    irCard.style.display = 'block';
    const bw = ir.bridgewater || {};
    const br = ir.blackrock || {};
    const hedges = (bw.top_hedges || []).map(h=>`<li>${escHtml(h)}</li>`).join('');
    document.getElementById('ttInstRiskBody').innerHTML = `<div class="mini-kpis">
      <div class="mini-kpi"><div class="mk-l">Nifty -25% Stress DD</div><div class="mk-v num" style="color:var(--red)">${bw.recession_stress_dd_pct ?? 0}% (₹${Number(bw.recession_stress_dd_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})})</div></div>
      <div class="mini-kpi"><div class="mk-l">USD / Export Hedge</div><div class="mk-v num">${bw.export_usd_hedge_pct ?? 0}%</div></div>
      <div class="mini-kpi"><div class="mk-l">Rate-Sensitive Exp.</div><div class="mk-v num">${bw.rate_sensitive_pct ?? 0}%</div></div>
      <div class="mini-kpi"><div class="mk-l">Buy-More / Risk Watch</div><div class="mk-v num">${(rep.buy_more_opportunities||[]).length} / ${(rep.trim_risk_watchlist||[]).length}</div></div>
    </div>
    <div class="sub" style="margin-top:8px"><b>Strategic Allocation Rule:</b> ${escHtml(br.rebalance_rule || '—')}</div>
    ${hedges ? `<ul style="margin:6px 0 0 18px;font-size:12.5px;color:var(--soft-text)">${hedges}</ul>` : ''}`;
  }

  // Buy-More & News Catalyst Cards
  const bm = rep.buy_more_opportunities || [];
  document.getElementById('ttBuyMoreCount').textContent = `${bm.length} high-value / news call${bm.length===1?'':'s'}`;
  if(bm.length){
    document.getElementById('ttBuyMoreGrid').innerHTML = bm.map(x=>{
      const dcfTxt = x.dcf_upside_pct!=null ? `${x.dcf_upside_pct>=0?'+':''}${Number(x.dcf_upside_pct).toFixed(1)}%` : 'N/A';
      const hl = x.news && x.news.top_headline ? `<div class="auto-inst-sub" style="color:var(--accent-text)">📰 ${escHtml(x.news.top_headline)}</div>` : '';
      return `<div class="auto-inst-card" onclick="jumpToDeepDive('${escHtml(x.symbol)}')">
        <div class="auto-inst-head"><b>${escHtml(x.symbol)} • ₹${Number(x.ltp||0).toFixed(1)}</b><span class="pill ok">${escHtml(x.action_label)}</span></div>
        <div class="auto-inst-val">Conv ${Number(x.conviction_score||0).toFixed(1)}/10 • DCF ${dcfTxt}</div>
        <div class="auto-inst-sub">Add Zone: ${escHtml(x.suggested_add_zone||'—')} • Systematic Quant ${escHtml(x.citadel_rating||'—')} • ${escHtml(x.moat||'—')} Moat</div>
        <div class="auto-inst-sub">${escHtml(x.advisory_reason||'')}</div>
        ${hl}
      </div>`;
    }).join('');
  } else {
    document.getElementById('ttBuyMoreGrid').innerHTML = '<div class="sub">No holdings currently trigger a high-value or news-catalyst Buy More signal. Hold dry powder for staggered LIMIT dips.</div>';
  }

  // Daily Brief
  document.getElementById('ttBriefTimestamp').textContent = rep.generated_at ? `Updated ${rep.generated_at.slice(0,19).replace('T',' ')} UTC` : '';
  document.getElementById('ttDailyBriefBody').innerHTML = renderMarkdown(rep.daily_brief_md || '');

  // Indian Equities Institutional Matrix
  const eqs = rep.indian_equities || [];
  document.getElementById('ttEqCount').textContent = `${eqs.length} NSE stock${eqs.length===1?'':'s'}`;
  const head = '<thead><tr><th>Ticker</th><th>Qty</th><th>Avg / LTP ₹</th><th>P&amp;L %</th><th>Wt %</th><th>DCF Verdict</th><th>Systematic Quant</th><th>Moat / Risk</th><th>Conv</th><th>News</th><th>Daily Action</th><th></th></tr></thead>';
  const body = '<tbody>' + eqs.map(x=>{
    const pCol = (x.pnl_pct||0) >= 0 ? 'var(--green)' : 'var(--red)';
    const dcfCls = x.dcf_verdict==='UNDERVALUED'?'ok':(x.dcf_verdict==='OVERVALUED'?'off':'warn');
    const dcfTxt = `${x.dcf_verdict||'N/A'}${x.dcf_upside_pct!=null?' ('+(x.dcf_upside_pct>=0?'+':'')+Number(x.dcf_upside_pct).toFixed(0)+'%)':''}`;
    const citCls = /BUY/i.test(x.citadel_rating||'')?'ok':(/SELL/i.test(x.citadel_rating||'')?'off':'warn');
    const actCls = x.action_code && x.action_code.startsWith('BUY_MORE') ? 'ok' : (x.action_code==='TRIM_RISK'||x.action_code==='BLACKOUT' ? 'off' : 'warn');
    const nSent = x.news?.sentiment || 'NONE';
    const nCls = nSent==='POSITIVE'?'ok':(nSent==='NEGATIVE'?'off':'warn');
    const nTip = x.news?.top_headline ? escHtml(x.news.top_headline) : 'No fresh headlines';
    return `<tr>
      <td><b>${escHtml(x.symbol)}</b><div class="sub" style="font-size:11px">${escHtml(x.sector||'')}</div></td>
      <td class="num">${x.qty}</td>
      <td class="num">₹${x.avg_price} / <b>₹${x.ltp}</b></td>
      <td class="num" style="color:${pCol}">${(x.pnl_pct||0)>=0?'+':''}${x.pnl_pct}%</td>
      <td class="num">${x.weight_pct}%</td>
      <td><span class="pill ${dcfCls}">${escHtml(dcfTxt)}</span></td>
      <td><span class="pill ${citCls}">${escHtml(x.citadel_rating||'—')}</span></td>
      <td>${escHtml(x.moat||'—')} • ${x.risk_score}/10</td>
      <td class="num"><b>${Number(x.conviction_score||0).toFixed(1)}</b></td>
      <td title="${nTip}"><span class="pill ${nCls}">${escHtml(nSent)}</span></td>
      <td><span class="pill ${actCls}">${escHtml(x.action_label||'HOLD')}</span></td>
      <td><button class="btn ghost sm" onclick="jumpToDeepDive('${escHtml(x.symbol)}')">Deep Dive</button></td>
    </tr>`;
  }).join('') + '</tbody>';
  document.getElementById('ttEqTable').innerHTML = head + body;

  // Mutual Funds, US Equities & Gold
  const mfs = rep.mutual_funds || [];
  const uss = rep.us_equities || [];
  const gds = rep.gold_other || [];
  const othCard = document.getElementById('ttOtherAssetsCard');
  if(mfs.length || uss.length || gds.length){
    othCard.style.display = 'block';
    let othHtml = '';
    if(mfs.length){
      othHtml += '<div class="sub" style="margin:4px 0 6px"><b>Mutual Funds</b></div><table><thead><tr><th>Scheme</th><th>Invested ₹</th><th>Current ₹</th><th>P&amp;L %</th></tr></thead><tbody>'
        + mfs.map(m=>`<tr><td>${escHtml(m.name)}</td><td class="num">₹${Number(m.invested_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</td><td class="num">₹${Number(m.current_value_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</td><td class="num">${m.pnl_pct>=0?'+':''}${m.pnl_pct}%</td></tr>`).join('')
        + '</tbody></table>';
    }
    if(uss.length){
      othHtml += '<div class="sub" style="margin:10px 0 6px"><b>US Equities</b></div><table><thead><tr><th>Ticker</th><th>Qty</th><th>Current ₹</th><th>P&amp;L %</th></tr></thead><tbody>'
        + uss.map(u=>`<tr><td><b>${escHtml(u.symbol)}</b> ${escHtml(u.name||'')}</td><td class="num">${u.qty}</td><td class="num">₹${Number(u.current_value_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</td><td class="num">${u.pnl_pct>=0?'+':''}${u.pnl_pct}%</td></tr>`).join('')
        + '</tbody></table>';
    }
    if(gds.length){
      othHtml += '<div class="sub" style="margin:10px 0 6px"><b>Gold &amp; Other</b></div><table><thead><tr><th>Asset</th><th>Invested ₹</th><th>Current ₹</th><th>P&amp;L %</th></tr></thead><tbody>'
        + gds.map(g=>`<tr><td>${escHtml(g.name)}</td><td class="num">₹${Number(g.invested_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</td><td class="num">₹${Number(g.current_value_inr||0).toLocaleString('en-IN',{maximumFractionDigits:0})}</td><td class="num">${g.pnl_pct>=0?'+':''}${g.pnl_pct}%</td></tr>`).join('')
        + '</tbody></table>';
    }
    document.getElementById('ttOtherAssetsBody').innerHTML = othHtml;
  } else {
    othCard.style.display = 'none';
  }
}

async function jumpToPlaybook(pbId, sym){
  openTab('playbooks');
  await initPlaybooksUI();
  const clean = String(sym || '').trim().toUpperCase().replace('.NS', '');
  let overrides = clean ? {symbol: clean} : {};
  if(pbId === 'bridgewater_risk'){
    const pf = buildSyncedHoldingsPrefill();
    if(pf) overrides = {holdings_text: pf.holdings_text, total_value_inr: pf.total_value_inr};
  } else if(pbId === 'blackrock_portfolio' && LAST_TT_TOTAL_INR > 0){
    overrides = {savings_inr: Math.round(LAST_TT_TOTAL_INR)};
  }
  selectPlaybook(pbId, overrides);
  runActivePlaybook();
}

async function runActivePlaybook(btn){
  const pb = PB_CATALOG.find(x => x.id === PB_ACTIVE_ID);
  if(!pb){ toast('Select a playbook first'); return; }
  const params = {};
  (pb.fields || []).forEach(f => {
    const el = document.getElementById('pb_f_' + f.key);
    if(el) params[f.key] = el.value;
  });
  const errBox = document.getElementById('pbErrBox');
  errBox.style.display = 'none';
  const run = async () => {
    try{
      const d = await apiFetch('/api/playbooks/run', {
        method: 'POST',
        body: JSON.stringify({playbook_id: pb.id, params})
      });
      if(!d.ok){
        renderErrorCard(errBox, pb.title + ' failed', d.error || 'Could not execute playbook', 'runActivePlaybook()');
        return;
      }
      PB_LAST_RESULT = d;
      renderPlaybookResult(d);
    }catch(err){
      renderErrorCard(errBox, 'Playbook request failed', err.message || String(err), 'runActivePlaybook()');
    }
  };
  return withBusy(btn || document.getElementById('pbRunBtn'), 'Generating Institutional Memo...', run);
}

function renderPlaybookResult(d){
  const wrap = document.getElementById('pbResultWrap');
  wrap.style.display = 'block';
  if(d.playbook_id === 'bridgewater_risk'){
    if(d.resolved_holdings_text){
      const hEl = document.getElementById('pb_f_holdings_text');
      if(hEl && !hEl.value.trim()) hEl.value = d.resolved_holdings_text;
    }
    if(d.resolved_total_value_inr){
      const vEl = document.getElementById('pb_f_total_value_inr');
      if(vEl && (!vEl.value || Number(vEl.value) === 500000)) vEl.value = Math.round(Number(d.resolved_total_value_inr));
    }
  }
  document.getElementById('pbResTitle').textContent = d.title || 'Institutional Report';
  document.getElementById('pbResSub').textContent = `${d.subtitle || ''} • Generated ${d.generated_at || ''}`;
  const srcEl = document.getElementById('pbResSource');
  if(d.source === 'bionic_llm' || d.source === 'ai_analyst'){
    srcEl.textContent = '⚡ AI Analyst + Live NSE Quant';
    srcEl.className = 'pill ok';
  } else {
    srcEl.textContent = '📊 Live NSE Quant Engine';
    srcEl.className = 'pill warn';
  }

  document.getElementById('pbKpis').innerHTML = (d.headline_kpis || []).map(k => {
    const tCls = k.tone === 'ok' ? 'pb-kpi-ok' : (k.tone === 'off' ? 'pb-kpi-off' : (k.tone === 'warn' ? 'pb-kpi-warn' : ''));
    return `<div class="card" style="margin:0"><div class="sub">${escHtml(k.label)}</div><div class="kpi-val num ${tCls}" style="font-size:20px">${escHtml(k.value)}</div><div class="sub">${escHtml(k.sub || '')}</div></div>`;
  }).join('');

  document.getElementById('pbTables').innerHTML = (d.tables || []).map(t => {
    const thead = '<thead><tr>' + (t.columns || []).map(c => `<th>${escHtml(c)}</th>`).join('') + '</tr></thead>';
    const tbody = '<tbody>' + (t.rows || []).map(r => '<tr>' + r.map((c, idx) => `<td${idx>0?' class="num"':''}>${idx===0?'<b>'+escHtml(c)+'</b>':escHtml(c)}</td>`).join('') + '</tr>').join('') + '</tbody>';
    return `<div class="card"><h2>${escHtml(t.title || 'Data Table')}</h2><div class="pb-table-wrap"><table>${thead}${tbody}</table></div></div>`;
  }).join('');

  document.getElementById('pbReportBody').innerHTML = renderMarkdown(d.report_markdown || '');
  document.getElementById('pbChatBox').innerHTML = `<div class="msg ai">Institutional memo ready for <b>${escHtml(d.title || '')}</b>. Click a quick prompt below or type any follow-up question to drill into scenarios, sizing, or risks.</div>`;
  document.getElementById('pbFollowChips').innerHTML = (d.follow_up_prompts || []).map(p =>
    `<span class="chip" onclick="sendPlaybookFollowUp('${escHtml(p).replace(/'/g,"&#39;")}')">${escHtml(p)}</span>`
  ).join('');
  wrap.scrollIntoView({behavior:'smooth', block:'start'});
}

function buildPlaybookExportMarkdown(d){
  let md = `# ${d.title || 'Institutional Research Report'}\\n_${d.subtitle || ''}_ (${d.generated_at || ''})\\n\\n`;
  if(d.headline_kpis && d.headline_kpis.length){
    md += '## Headline Metrics\\n' + d.headline_kpis.map(k => `- **${k.label}:** ${k.value} (${k.sub || ''})`).join('\\n') + '\\n\\n';
  }
  (d.tables || []).forEach(t => {
    md += `## ${t.title}\\n| ${(t.columns||[]).join(' | ')} |\\n| ${(t.columns||[]).map(()=>'---').join(' | ')} |\\n`;
    (t.rows || []).forEach(r => { md += `| ${r.join(' | ')} |\\n`; });
    md += '\\n';
  });
  md += '## Institutional Memo\\n' + (d.report_markdown || '') + '\\n';
  return md;
}

async function copyPlaybookReport(){
  if(!PB_LAST_RESULT){ toast('Run a playbook first'); return; }
  const md = buildPlaybookExportMarkdown(PB_LAST_RESULT);
  try{
    await navigator.clipboard.writeText(md);
    toast('Copied full Markdown report to clipboard!');
  }catch(e){
    toast('Clipboard copy blocked — use Download .md instead.');
  }
}

function downloadPlaybookReport(){
  if(!PB_LAST_RESULT){ toast('Run a playbook first'); return; }
  const md = buildPlaybookExportMarkdown(PB_LAST_RESULT);
  const blob = new Blob([md], {type:'text/markdown;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `${PB_LAST_RESULT.playbook_id || 'playbook'}_report.md`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  toast('Downloaded Markdown report!');
}

function appendPbMsg(role, text, isErr=false){
  const box = document.getElementById('pbChatBox');
  const div = document.createElement('div');
  div.className = 'msg ' + role + (isErr && role==='ai' ? ' err' : '');
  if(role === 'ai') div.innerHTML = renderMarkdown(text);
  else div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

async function sendPlaybookFollowUp(preset){
  const inp = document.getElementById('pbFollowInput');
  const q = (preset || inp.value || '').trim();
  if(!q) return;
  if(!PB_ACTIVE_ID || !PB_LAST_RESULT){ toast('Run a playbook first'); return; }
  if(!preset) inp.value = '';
  appendPbMsg('user', q);
  const thinking = appendPbMsg('ai', 'Analyzing follow-up with institutional context...');
  const run = async () => {
    try{
      const d = await apiFetch('/api/playbooks/followup', {
        method: 'POST',
        body: JSON.stringify({playbook_id: PB_ACTIVE_ID, message: q})
      });
      thinking.remove();
      appendPbMsg('ai', d.reply || d.error || 'No response', !d.ok);
    }catch(err){
      thinking.remove();
      appendPbMsg('ai', 'Follow-up failed: ' + (err.message || err), true);
    }
  };
  return withBusy(document.getElementById('pbFollowBtn'), 'Sending...', run);
}

const SEBI_CONSENT_PREF_KEY = 'nse_advisor_disclaimer_skip_v1';

function setAppInert(isInert){
  const aside = document.querySelector('aside');
  const main = document.querySelector('main');
  if(aside) aside.inert = !!isInert;
  if(main) main.inert = !!isInert;
  document.body.style.overflow = isInert ? 'hidden' : '';
}

function updateComplianceContinueBtn(){
  const agree = document.getElementById('sebiAgreeCheck');
  const btn = document.getElementById('sebiAgreeBtn');
  if(btn) btn.disabled = !(agree && agree.checked);
}

function openComplianceModal(manualReview=false){
  const modal = document.getElementById('sebiConsentModal');
  if(!modal) return;
  let savedSkip = false;
  try{ savedSkip = localStorage.getItem(SEBI_CONSENT_PREF_KEY) === '1'; }catch(e){}
  const agree = document.getElementById('sebiAgreeCheck');
  const dontShow = document.getElementById('sebiDontShowCheck');
  if(agree) agree.checked = !!manualReview && savedSkip;
  if(dontShow) dontShow.checked = savedSkip;
  updateComplianceContinueBtn();
  modal.classList.add('open');
  setAppInert(true);
  if(agree) agree.focus();
}

function acceptComplianceModal(){
  const agree = document.getElementById('sebiAgreeCheck');
  if(!agree || !agree.checked) return;
  const dontShow = document.getElementById('sebiDontShowCheck');
  try{
    if(dontShow && dontShow.checked){
      localStorage.setItem(SEBI_CONSENT_PREF_KEY, '1');
    } else {
      localStorage.removeItem(SEBI_CONSENT_PREF_KEY);
    }
  }catch(e){}
  const modal = document.getElementById('sebiConsentModal');
  if(modal) modal.classList.remove('open');
  setAppInert(false);
}

function initComplianceGate(){
  let skip = false;
  try{ skip = localStorage.getItem(SEBI_CONSENT_PREF_KEY) === '1'; }catch(e){}
  if(!skip){
    openComplianceModal(false);
  }
}

initAllTickerSuggestions();
initSettingsDeclutter();
applyOverviewSubView('positions');
setPageHeader('overview:positions');
initComplianceGate();
refreshState(); setInterval(()=>refreshState(), 20000);
</script>
</body>
</html>
"""

HTML_UI = (
    HTML_UI
    .replace("</style>", HELP_CSS + "\n" + OB_CSS + "\n" + DESK_CSS + "\n</style>", 1)
    .replace("<!-- __OB_PANEL_SLOT__ -->", OB_PANEL_HTML, 1)
    .replace("<!-- __DESK_PANEL_SLOT__ -->", DESK_PANEL_HTML, 1)
    .replace("</main>", HELP_TAB_HTML + "\n</main>", 1)
    .replace("initAllTickerSuggestions();", HELP_JS + "\n" + OB_JS + "\n" + DESK_JS + "\ninitAllTickerSuggestions();", 1)
)


class ControlCenterController:
    """Manages local config, Telegram credentials, advisor daemon lifecycle, deep-dive chat, and compare."""

    def __init__(self, config_path: Path, offline_demo: bool = False):
        self.config_path = config_path.resolve()
        self.base_dir = self.config_path.parent
        self.offline_demo = offline_demo
        self._daemon_proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.Lock()
        self.daemon_log_path = self.base_dir / "logs/advisor_daemon.log"
        self._dd_sessions: Dict[str, Dict[str, Any]] = {}
        self._last_scan_signals: Dict[str, Dict[str, Any]] = {}
        self._playbook_sessions: Dict[str, Dict[str, Any]] = {}
        self.boot_id = uuid.uuid4().hex[:12]

    def load_cfg(self) -> Dict[str, Any]:
        return yaml.safe_load(self.config_path.read_text(encoding="utf-8"))

    def is_daemon_running(self) -> bool:
        return self._daemon_proc is not None and self._daemon_proc.poll() is None

    def _build_brain(self, cfg: Dict[str, Any]) -> LocalLLMBrain:
        llm_cfg = dict(cfg.get("llm_brain", {}))
        if self.offline_demo:
            llm_cfg["enabled"] = False
        return LocalLLMBrain(llm_cfg, base_dir=self.base_dir)

    def _fetch_data(
        self,
        cfg: Dict[str, Any],
        extra_symbols: Optional[List[str]] = None,
        lookback_days: Optional[int] = None,
    ) -> Dict[str, Any]:
        syms = list(cfg["watchlist"])
        core_sym = str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS"))
        if core_sym and core_sym not in syms:
            syms.append(core_sym)
        for s in (extra_symbols or []):
            ns = normalize_nse_symbol(s)
            if ns and ns not in syms:
                syms.append(ns)
        provider = MarketDataProvider(
            self.base_dir / cfg["data"]["cache_dir"],
            offline_demo=self.offline_demo,
            offline_regime="bull",
        )
        lb = int(lookback_days) if lookback_days is not None else int(cfg["data"]["lookback_days"])
        return provider.fetch_watchlist(
            syms, lookback_days=lb, interval=cfg["data"]["interval"]
        )

    def _get_cached_last_price(self, cfg: Dict[str, Any], symbol: str) -> Optional[float]:
        """Fast O(1) local CSV cache lookup for a ticker's latest Close price (zero network calls)."""
        cache_dir = self.base_dir / str(cfg.get("data", {}).get("cache_dir", "data/cache"))
        if not cache_dir.exists():
            return None
        safe = symbol.replace(".", "_").replace("^", "IDX_")
        candidates = [
            cache_dir / f"{safe}_1d.csv",
            cache_dir / f"{safe}_15m.csv",
            cache_dir / f"{safe}_5m.csv",
        ]
        for path in candidates:
            if not path.exists():
                continue
            try:
                with path.open("r", encoding="utf-8", errors="replace") as fh:
                    header_line = fh.readline()
                    if not header_line:
                        continue
                    headers = [h.strip().lower() for h in next(csv.reader([header_line]))]
                    close_idx = headers.index("close") if "close" in headers else -1
                    if close_idx < 0:
                        continue
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 4096))
                    tail_lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
                for raw_line in reversed(tail_lines):
                    row = next(csv.reader([raw_line]))
                    if len(row) > close_idx:
                        try:
                            val = float(row[close_idx])
                            if val > 0:
                                return round(val, 2)
                        except ValueError:
                            continue
            except Exception:
                continue
        return None

    def _enrich_positions(self, cfg: Dict[str, Any], positions: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        enriched: Dict[str, Dict[str, Any]] = {}
        for sym, pos in (positions or {}).items():
            qty = int(pos.get("quantity", 0) or 0)
            entry = float(pos.get("entry_price", 0.0) or 0.0)
            stop = float(pos.get("stop_loss", 0.0) or 0.0)
            target = float(pos.get("target_price", 0.0) or 0.0)
            cached = self._get_cached_last_price(cfg, sym)
            last_price = cached if cached is not None else entry
            price_source = "cache" if cached is not None else "entry"
            invested = round(entry * qty, 2)
            market_val = round(last_price * qty, 2)
            unrl_inr = round((last_price - entry) * qty, 2)
            unrl_pct = round(((last_price - entry) / entry) * 100.0, 2) if entry > 0 else 0.0
            stop_dist_pct = round(((last_price - stop) / last_price) * 100.0, 2) if (last_price > 0 and stop > 0) else 0.0
            target_dist_pct = round(((target - last_price) / last_price) * 100.0, 2) if (last_price > 0 and target > 0) else 0.0

            stage = str(pos.get("stop_stage", "INITIAL") or "INITIAL").upper()
            if pos.get("split_review_required"):
                status_label, status_tone = "Split Check Needed", "warn"
            elif stage == "TRAILING":
                status_label, status_tone = "Profit Locked (Trailing)", "ok"
            elif stage == "BREAKEVEN":
                status_label, status_tone = "Risk-Free (Breakeven)", "ok"
            else:
                status_label, status_tone = "Protected (Initial Stop)", "info"

            enriched[sym] = {
                **pos,
                "last_price": round(last_price, 2),
                "price_source": price_source,
                "invested_inr": invested,
                "market_value_inr": market_val,
                "unrealized_pnl_inr": unrl_inr,
                "unrealized_pnl_pct": unrl_pct,
                "stop_distance_pct": stop_dist_pct,
                "target_distance_pct": target_dist_pct,
                "status_label": status_label,
                "status_tone": status_tone,
            }
        return enriched

    def get_state_snapshot(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        sess = get_nse_session_status(
            extra_holidays=cfg.get("session", {}).get("holidays"),
            product_type=str(cfg["capital"].get("product_type", "CNC")),
        )
        tok, cid = load_telegram_credentials(cfg, self.base_dir)
        llm_cfg = cfg.get("llm_brain") or {}
        lm_provider = infer_llm_provider(llm_cfg)
        lm_provider_meta = LLM_PROVIDERS.get(lm_provider, LLM_PROVIDERS["local"])
        lm_provider_label = str(lm_provider_meta.get("label", "Local AI Server"))
        lm_is_cloud = bool(lm_provider_meta.get("is_cloud", False))
        lm_ok = False
        lm_auth_required = False
        lm_active_model = ""
        lm_token_configured = bool(load_llm_api_token(llm_cfg, base_dir=self.base_dir, provider=lm_provider))
        if not self.offline_demo:
            probe = self._build_brain(cfg).probe_connection(timeout=1.5)
            lm_ok = bool(probe.get("ok"))
            lm_auth_required = bool(probe.get("auth_required"))
            lm_active_model = str(probe.get("active_model", ""))

        log_tail = ""
        if self.daemon_log_path.exists():
            lines = self.daemon_log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-25:])

        raw_positions = broker.state.get("positions", {})
        positions_enriched = self._enrich_positions(cfg, raw_positions)
        total_unrealized_pnl = round(sum(float(p.get("unrealized_pnl_inr", 0.0)) for p in positions_enriched.values()), 2)
        pending_orders = broker.state.get("pending_orders", {})

        return {
            "boot_id": self.boot_id,
            "base_dir": str(self.base_dir),
            "mode": mode,
            "live_dry_run": bool(cfg.get("live", {}).get("dry_run", True)),
            "active_strategy": str(cfg.get("strategy", {}).get("active", "dual_factor_ensemble")),
            "allow_one_tap_stage": bool(cfg.get("advisor", {}).get("allow_one_tap_stage", True)),
            "llm_enabled": bool(cfg.get("llm_brain", {}).get("enabled", True)),
            "watchlist": list(cfg.get("watchlist", [])),
            "ticker_catalog": get_ticker_directory(watchlist=cfg.get("watchlist", []), sectors=cfg.get("sectors", {})),
            "session_phase": sess.phase,
            "ist_time": sess.ist_timestamp,
            "available_cash_inr": broker.available_cash_for_new_orders(),
            "open_positions_count": len(raw_positions),
            "pending_orders_count": len(pending_orders),
            "positions": raw_positions,
            "positions_enriched": positions_enriched,
            "total_unrealized_pnl_inr": total_unrealized_pnl,
            "pending_orders": pending_orders,
            "daemon_running": self.is_daemon_running(),
            "daemon_pid": self._daemon_proc.pid if self.is_daemon_running() else None,
            "daemon_log_tail": log_tail,
            "telegram_configured": bool(tok and cid),
            "lm_provider": lm_provider,
            "lm_provider_label": lm_provider_label,
            "lm_is_cloud": lm_is_cloud,
            "lm_studio_reachable": lm_ok,
            "lm_auth_required": lm_auth_required,
            "lm_token_configured": lm_token_configured,
            "lm_active_model": lm_active_model,
            "lm_reasoning_effort": str(cfg.get("llm_brain", {}).get("reasoning_effort", "default")),
            "lm_context_length": int(cfg.get("llm_brain", {}).get("context_length", 32768)),
        }

    def start_daemon(self) -> Dict[str, Any]:
        with self._lock:
            if self.is_daemon_running():
                return {"ok": True, "message": f"Advisor Daemon already running (PID {self._daemon_proc.pid})."}
            self.daemon_log_path.parent.mkdir(parents=True, exist_ok=True)
            cmd = [sys.executable, "-m", "src.pilot_runner", "--config", str(self.config_path), "advisor-daemon"]
            if self.offline_demo:
                cmd.append("--offline-demo")
            if platform.system() == "Darwin" and Path("/usr/bin/caffeinate").exists():
                cmd = ["/usr/bin/caffeinate", "-i", *cmd]
            with open(self.daemon_log_path, "a", encoding="utf-8") as log_f:
                self._daemon_proc = subprocess.Popen(
                    cmd, cwd=str(self.base_dir), stdout=log_f, stderr=subprocess.STDOUT, text=True
                )
            return {"ok": True, "pid": self._daemon_proc.pid, "message": f"Advisor Daemon started (PID {self._daemon_proc.pid})."}

    def stop_daemon(self) -> Dict[str, Any]:
        with self._lock:
            if not self.is_daemon_running():
                return {"ok": True, "message": "Advisor Daemon is already stopped."}
            assert self._daemon_proc is not None
            self._daemon_proc.terminate()
            try:
                self._daemon_proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self._daemon_proc.kill()
            self._daemon_proc = None
            return {"ok": True, "message": "Advisor Daemon stopped."}

    def save_telegram(self, bot_token: str, chat_id: str) -> Dict[str, Any]:
        if not bot_token or not chat_id:
            return {"ok": False, "message": "Both Bot Token and Chat ID are required."}
        save_telegram_credentials(self.base_dir, bot_token=bot_token, chat_id=chat_id)
        if self.offline_demo:
            return {"ok": True, "message": "Telegram credentials saved privately (0600) in OS secure data folder."}
        ok = TelegramBotClient(bot_token, chat_id).send_message("✅ <b>AgentTradeHarness connected!</b> Live alerts & Q&A are active.")
        return {"ok": ok, "message": "Saved & test ping sent to Telegram!" if ok else "Saved, but Telegram ping failed (verify token/chat_id)."}

    def save_strategy(self, active_strategy: str, allow_one_tap: bool, llm_enabled: bool) -> Dict[str, Any]:
        allowed = {"dual_factor_ensemble", "monthly_momentum", "low_vol_trend", "auto_regime", "ema_rsi_trend", "bb_mean_reversion"}
        if active_strategy not in allowed:
            return {"ok": False, "message": f"Unsupported strategy: {active_strategy}"}
        cfg = self.load_cfg()
        self.config_path.with_suffix(".yaml.bak").write_text(self.config_path.read_text(encoding="utf-8"), encoding="utf-8")
        cfg.setdefault("strategy", {})["active"] = active_strategy
        cfg.setdefault("advisor", {})["allow_one_tap_stage"] = bool(allow_one_tap)
        cfg.setdefault("llm_brain", {})["enabled"] = bool(llm_enabled)
        self.config_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        return {"ok": True, "message": f"Saved! Active strategy is now {active_strategy}."}

    def _backup_and_write_cfg(self, cfg: Dict[str, Any]) -> None:
        self.config_path.with_suffix(".yaml.bak").write_text(self.config_path.read_text(encoding="utf-8"), encoding="utf-8")
        self.config_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    def get_full_settings(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        kite_file = resolve_kite_session_path(self.base_dir)
        kite_valid = bool(load_cached_kite_token(kite_file))
        kite_meta = safe_read_json(kite_file, default={})
        if not isinstance(kite_meta, dict):
            kite_meta = {}
        tok, cid = load_telegram_credentials(cfg, self.base_dir)
        return {
            "ok": True,
            "config": cfg,
            "meta": {
                "kite_session_valid_today": kite_valid,
                "kite_user_id": str(kite_meta.get("user_id", "")),
                "kite_api_key_last4": str(kite_meta.get("api_key_last4", "")),
                "telegram_configured": bool(tok and cid),
                "secure_data_dir": str(get_secure_data_dir()),
                "sebi_locked_fields": ["risk.allow_market_orders"],
            },
        }

    def save_full_settings(self, incoming: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(incoming, dict):
            return {"ok": False, "message": "Invalid configuration payload."}
        cfg = self.load_cfg()

        def _deep_merge(dst: Dict[str, Any], src: Dict[str, Any]) -> Dict[str, Any]:
            for k, v in src.items():
                if isinstance(v, dict) and isinstance(dst.get(k), dict) and k != "manual_dates":
                    _deep_merge(dst[k], v)
                else:
                    dst[k] = v
            return dst

        _deep_merge(cfg, incoming)

        # Strict validation & SEBI compliance locks
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        if mode not in {"PAPER_ONLY", "PAPER", "LIVE"}:
            return {"ok": False, "message": f"Invalid mode: {mode}"}
        cfg["mode"] = mode

        cap = cfg.setdefault("capital", {})
        if float(cap.get("initial_inr", 0)) < 10000:
            return {"ok": False, "message": "Initial capital must be at least ₹10,000."}
        if str(cap.get("product_type", "CNC")).upper() not in {"CNC", "MIS"}:
            return {"ok": False, "message": "Product type must be CNC or MIS."}
        cap["product_type"] = str(cap["product_type"]).upper()

        st = cfg.setdefault("strategy", {})
        allowed_strats = {"dual_factor_ensemble", "monthly_momentum", "low_vol_trend", "auto_regime", "ema_rsi_trend", "bb_mean_reversion"}
        if str(st.get("active", "")) not in allowed_strats:
            return {"ok": False, "message": f"Unsupported strategy: {st.get('active')}"}

        rot = st.setdefault("rotation", {})
        if int(rot.get("hold_buffer", 10)) < int(rot.get("top_n", 5)):
            return {"ok": False, "message": "Rotation hold_buffer must be >= top_n."}

        vx = st.setdefault("vix_guard", {})
        if float(vx.get("halt_vix", 26)) <= float(vx.get("caution_vix", 20)):
            return {"ok": False, "message": "VIX halt threshold must be greater than caution threshold."}

        rk = cfg.setdefault("risk", {})
        ops = int(rk.get("max_orders_per_second", 5))
        if ops < 1 or ops > 9:
            return {"ok": False, "message": "max_orders_per_second must be between 1 and 9 (SEBI < 10 OPS retail cap)."}
        rk["max_orders_per_second"] = ops
        # Permanent SEBI / NSE circular NSE/MSD/67753 lock: LIMIT orders only
        rk["allow_market_orders"] = False
        if float(rk.get("min_rr_ratio", 1.5)) < 1.0:
            return {"ok": False, "message": "Minimum reward-to-risk ratio must be >= 1.0."}

        # Security validation: restrict configurable URLs to http/https schemes
        url_checks = [
            ("notifications.webhook_url", cfg.get("notifications", {}).get("webhook_url", "")),
            ("llm_brain.base_url", cfg.get("llm_brain", {}).get("base_url", "")),
            ("nse_official_mcp.bhavcopy_url", cfg.get("nse_official_mcp", {}).get("bhavcopy_url", "")),
            ("nse_official_mcp.live_url", cfg.get("nse_official_mcp", {}).get("live_url", "")),
        ]
        for field_name, raw_url in url_checks:
            u = str(raw_url or "").strip()
            if u:
                parsed_u = urllib.parse.urlparse(u)
                if parsed_u.scheme not in ("http", "https") or not parsed_u.netloc:
                    return {"ok": False, "message": f"Invalid URL for {field_name}: only http/https URLs are allowed."}

        # Security validation: keep configurable file/dir paths inside project workspace
        base_resolved = self.base_dir.resolve()
        path_checks: List[tuple[str, Any]] = []
        for k, v in (cfg.get("paths") or {}).items():
            path_checks.append((f"paths.{k}", v))
        path_checks.append(("advisor.state_file", (cfg.get("advisor") or {}).get("state_file", "")))
        path_checks.append(("data.cache_dir", (cfg.get("data") or {}).get("cache_dir", "")))
        path_checks.append(("risk.earnings_blackout.cache_file", ((cfg.get("risk") or {}).get("earnings_blackout") or {}).get("cache_file", "")))
        for field_name, raw_p in path_checks:
            p_str = str(raw_p or "").strip()
            if p_str:
                cand = Path(p_str)
                resolved = cand.resolve() if cand.is_absolute() else (base_resolved / cand).resolve()
                if resolved != base_resolved and base_resolved not in resolved.parents:
                    return {"ok": False, "message": f"Invalid path for {field_name}: path must stay inside the project workspace."}

        self._backup_and_write_cfg(cfg)
        return {"ok": True, "message": "All settings validated and saved (backup written to config.yaml.bak)."}

    def save_llm_token(self, api_token: str, provider: str = "") -> Dict[str, Any]:
        if not api_token.strip():
            return {"ok": False, "message": "API key cannot be empty."}
        cfg = self.load_cfg()
        prov = (provider or "").strip().lower() or infer_llm_provider(cfg.get("llm_brain"))
        if prov not in LLM_PROVIDERS:
            prov = "custom"
        label = str(LLM_PROVIDERS[prov].get("label", "AI Provider"))
        tok_file = resolve_llm_token_path(self.base_dir)
        save_llm_api_token(tok_file, api_token.strip(), provider=prov)
        return {"ok": True, "provider": prov, "message": f"{label} API key saved privately (0600) in your OS secure data folder."}

    def save_kite_credentials(self, api_key: str, access_token: str, user_id: str = "") -> Dict[str, Any]:
        if not api_key.strip() or not access_token.strip():
            return {"ok": False, "message": "Both Kite API Key and today's Access Token are required."}
        sess_file = resolve_kite_session_path(self.base_dir)
        save_kite_session(sess_file, api_key=api_key.strip(), access_token=access_token.strip(), user_id=user_id.strip())
        return {"ok": True, "message": "Zerodha Kite daily session saved privately (0600) in your OS secure data folder."}

    def list_local_llm_models(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        llm_cfg = dict(cfg.get("llm_brain", {}))
        prov = infer_llm_provider(llm_cfg)
        meta = LLM_PROVIDERS.get(prov, LLM_PROVIDERS["local"])
        configured = str(llm_cfg.get("model", meta.get("default_model", "local-model")))
        effort = str(llm_cfg.get("reasoning_effort", "default"))
        ctx = int(llm_cfg.get("context_length", 32768) or 32768)
        if self.offline_demo:
            return {
                "ok": True,
                "provider": prov,
                "provider_label": str(meta.get("label", "Local AI Server")),
                "is_cloud": bool(meta.get("is_cloud", False)),
                "base_url": llm_cfg.get("base_url", meta.get("base_url", "http://localhost:1234/v1")),
                "active_model": "offline-demo-model",
                "configured_model": configured,
                "reasoning_effort": effort,
                "context_length": ctx,
                "models": [{"id": "offline-demo-model", "state": "loaded", "quantization": "4bit", "arch": "demo", "type": "llm", "max_context_length": 32768, "is_embedding": False}],
            }
        res = LocalLLMBrain(llm_cfg, base_dir=self.base_dir).list_models_detailed(timeout=3.0)
        res["configured_model"] = configured
        res["reasoning_effort"] = effort
        res["context_length"] = ctx
        return res

    def select_local_llm(
        self,
        model: str = "local-model",
        reasoning_effort: str = "default",
        context_length: int = 32768,
        load_now: bool = True,
    ) -> Dict[str, Any]:
        cfg = self.load_cfg()
        llm_cfg = cfg.setdefault("llm_brain", {})
        prov = infer_llm_provider(llm_cfg)
        is_cloud = bool(LLM_PROVIDERS.get(prov, LLM_PROVIDERS["local"]).get("is_cloud", False))
        clean_model = (model or "local-model").strip() or "local-model"
        clean_effort = (reasoning_effort or "default").strip().lower()
        if clean_effort not in ("default", "off", "low", "medium", "high"):
            clean_effort = "default"
        clean_ctx = max(4096, min(1048576, int(context_length or 32768)))
        llm_cfg["model"] = clean_model
        llm_cfg["reasoning_effort"] = clean_effort
        llm_cfg["context_length"] = clean_ctx
        self._backup_and_write_cfg(cfg)

        if self.offline_demo or is_cloud or not load_now or clean_model.lower() in ("local-model", "default", "auto"):
            return {
                "ok": True,
                "model": clean_model,
                "reasoning_effort": clean_effort,
                "context_length": clean_ctx,
                "message": f"Saved model={clean_model}, effort={clean_effort}.",
            }
        res = LocalLLMBrain(llm_cfg, base_dir=self.base_dir).load_model(
            clean_model, context_length=clean_ctx, unload_others=True, timeout=60.0
        )
        if res.get("ok"):
            unloaded = res.get("unloaded") or []
            extra = f" (unloaded {', '.join(unloaded)})" if unloaded else ""
            res["message"] = f"Loaded {clean_model} (effort: {clean_effort}, ctx: {clean_ctx}){extra}."
            return res
        return {
            "ok": False,
            "model": clean_model,
            "reasoning_effort": clean_effort,
            "error": res.get("error", "Failed to load model"),
            "message": f"Settings saved, but loading {clean_model} failed: {res.get('error', 'unknown error')}",
        }

    def unload_local_llm(self, model_id: str = "") -> Dict[str, Any]:
        if self.offline_demo:
            return {"ok": True, "message": "Offline demo mode: no local model to unload."}
        cfg = self.load_cfg()
        brain = LocalLLMBrain(cfg.get("llm_brain", {}), base_dir=self.base_dir)
        if brain.is_cloud:
            return {"ok": True, "message": f"{brain.provider_label} models run in the cloud — nothing to unload locally."}
        target = model_id.strip()
        if not target:
            info = brain.list_models_detailed(timeout=3.0)
            loaded = [m["id"] for m in info.get("models", []) if m.get("state") == "loaded" and not m.get("is_embedding")]
            if not loaded:
                return {"ok": True, "message": "No active chat model is currently loaded in RAM."}
            target = loaded[0]
        res = brain.unload_model(target)
        if res.get("ok"):
            return {"ok": True, "unloaded": target, "message": f"Unloaded {target} from local RAM."}
        return {"ok": False, "message": res.get("error", "Failed to unload model")}

    def probe_local_llm(self, base_url: str = "", model: str = "", provider: str = "") -> Dict[str, Any]:
        cfg = self.load_cfg()
        llm_cfg = dict(cfg.get("llm_brain", {}))
        if provider.strip():
            llm_cfg["provider"] = provider.strip().lower()
        if base_url.strip():
            llm_cfg["base_url"] = base_url.strip()
        if model.strip():
            llm_cfg["model"] = model.strip()
        prov = infer_llm_provider(llm_cfg)
        meta = LLM_PROVIDERS.get(prov, LLM_PROVIDERS["local"])
        if self.offline_demo:
            return {
                "ok": True,
                "provider": prov,
                "provider_label": str(meta.get("label", "Local AI Server")),
                "is_cloud": bool(meta.get("is_cloud", False)),
                "base_url": llm_cfg.get("base_url", meta.get("base_url", "http://localhost:1234/v1")),
                "active_model": "offline-demo-model",
                "models": ["offline-demo-model"],
                "fallback_used": False,
            }
        return LocalLLMBrain(llm_cfg, base_dir=self.base_dir).probe_connection(timeout=3.0)

    def reset_safe_defaults(self) -> Dict[str, Any]:
        """Reset mode, strategy, risk, and safety gates to tested safe defaults while keeping Watchlist & credentials."""
        cfg = self.load_cfg()
        cfg["mode"] = "PAPER_ONLY"
        cfg.setdefault("live", {}).update({"dry_run": True, "require_env_arming": True, "enable_gtt_stops": True})
        cfg.setdefault("core_satellite", {})["enabled"] = False
        st = cfg.setdefault("strategy", {})
        st["active"] = "dual_factor_ensemble"
        st["min_breadth_pct"] = 40.0
        st.setdefault("rotation", {}).update({"top_n": 5, "hold_buffer": 10, "rebalance_interval_bars": 21, "regime_ema": 200, "momentum_catastrophe_stop_pct": 20.0, "low_vol_catastrophe_stop_pct": 15.0})
        st.setdefault("vix_guard", {}).update({"enabled": True, "caution_vix": 20.0, "halt_vix": 26.0})
        cfg.setdefault("risk", {}).update({
            "max_risk_per_trade_pct": 1.25, "max_portfolio_heat_pct": 4.0, "max_correlation": 0.75,
            "max_position_pct": 22.0, "max_open_positions": 6, "max_positions_per_sector": 2,
            "daily_max_loss_pct": 2.5, "max_portfolio_drawdown_pct": 10.0,
            "max_orders_per_second": 5, "allow_market_orders": False, "min_rr_ratio": 1.5,
        })
        self._backup_and_write_cfg(cfg)
        return {"ok": True, "message": "Reset trading & risk settings to tested safe defaults (Watchlist & credentials preserved)."}

    def save_watchlist(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(items, list) or not items:
            return {"ok": False, "message": "Watchlist must contain at least 1 valid NSE symbol."}
        wl: List[str] = []
        sectors: Dict[str, str] = {}
        seen = set()
        for row in items:
            sym = normalize_nse_symbol(str(row.get("symbol", "")))
            if not sym or sym in seen:
                continue
            seen.add(sym)
            wl.append(sym)
            sectors[sym] = str(row.get("sector", "Other")).strip() or "Other"
        if not wl:
            return {"ok": False, "message": "No valid NSE symbols found in watchlist."}
        cfg = self.load_cfg()
        cfg["watchlist"] = wl
        cfg["sectors"] = sectors
        self._backup_and_write_cfg(cfg)
        return {"ok": True, "count": len(wl), "message": f"Watchlist saved ({len(wl)} symbols & sectors)."}

    def import_tickertape_csv_text(self, csv_text: str) -> Dict[str, Any]:
        if not csv_text.strip():
            return {"ok": False, "error": "CSV file is empty."}
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as tf:
            tf.write(csv_text)
            tmp_p = Path(tf.name)
        try:
            res = preview_or_apply_tickertape_import(tmp_p, self.config_path, apply=True)
            return {"ok": True, **res}
        finally:
            tmp_p.unlink(missing_ok=True)

    def run_cli_action(self, subcmd: str) -> Dict[str, Any]:
        cmd = [sys.executable, "-m", "src.pilot_runner", "--config", str(self.config_path), subcmd]
        if self.offline_demo and subcmd in ("scan", "paper-step", "backtest"):
            cmd.extend(["--offline-demo", "--regime", "bull"])
        try:
            proc = subprocess.run(cmd, cwd=str(self.base_dir), capture_output=True, text=True, timeout=240, check=False)
            return {"ok": proc.returncode == 0, "output": (proc.stdout + "\n" + proc.stderr).strip()}
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": f"'{subcmd}' timed out after 240s (check if Yahoo Finance is slow or your AI provider is still responding).",
            }

    def run_deepdive(self, raw_symbol: str, message: str = "", reset: bool = False) -> Dict[str, Any]:
        sym = normalize_nse_symbol(raw_symbol)
        if not sym:
            return {"ok": False, "error": "Please enter a valid NSE ticker symbol."}
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        brain = self._build_brain(cfg)

        sess = self._dd_sessions.get(sym)
        if reset or sess is None:
            data = self._fetch_data(cfg, extra_symbols=[sym])
            eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
            ecal = EarningsCalendar(
                cache_file=self.base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
                blackout_days=int(eb_cfg.get("days_before", 4)),
                manual_overrides=eb_cfg.get("manual_dates"),
                offline=self.offline_demo,
            )
            pkt = build_deepdive_packet(sym, data, broker.state.get("positions", {}), ecal=ecal, offline=self.offline_demo)
            sess = {"packet": pkt, "history": []}
            self._dd_sessions[sym] = sess

        prompt = message.strip() or (
            f"Give me a complete investment decision brief on {sym}: future profitability outlook, valuation & "
            "technical entry quality, top red flags/risks, and a clear Accumulate / Wait / Avoid verdict."
        )
        reply = run_deepdive_turn(sess["packet"], prompt, sess["history"], brain)
        sess["history"].append({"role": "user", "content": prompt})
        sess["history"].append({"role": "assistant", "content": reply})
        return {"ok": True, "symbol": sym, "packet": sess["packet"], "reply": reply}

    def run_compare(self, raw_symbols_str: str) -> Dict[str, Any]:
        raw_list = [s.strip() for s in re.split(r"[,;\s]+", raw_symbols_str) if s.strip()]
        if len(raw_list) < 2:
            return {"ok": False, "error": "Provide at least 2 tickers separated by commas (e.g. INFY, TCS)."}
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        data = self._fetch_data(cfg, extra_symbols=raw_list)
        eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
        ecal = EarningsCalendar(
            cache_file=self.base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
            blackout_days=int(eb_cfg.get("days_before", 4)),
            manual_overrides=eb_cfg.get("manual_dates"),
            offline=self.offline_demo,
        )
        res = compare_tickers(raw_list, data, broker.state.get("positions", {}), ecal, self._build_brain(cfg), offline=self.offline_demo)
        return {"ok": True, **res}

    def run_visual_scan(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        data = self._fetch_data(cfg)
        plan = build_rotation_rebalance_plan(data, cfg, broker.state.get("positions", {}))
        self._last_scan_signals = {sig.symbol: {"signal": sig.to_dict(), "weight": plan["target_weights"].get(sig.symbol, 0.10)} for sig in plan["buy_signals"]}
        enriched_buys = []
        if plan["buy_signals"]:
            try:
                from concurrent.futures import ThreadPoolExecutor
                from src.institutional_research import compute_auto_stock_intelligence
                from src.ticker_research import fetch_fundamentals
                eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
                ecal = EarningsCalendar(
                    cache_file=self.base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
                    blackout_days=int(eb_cfg.get("days_before", 4)),
                )
                nifty_df = data.get("^NSEI")
                open_pos = broker.state.get("positions", {})
                def _enrich_one(sig_obj):
                    sd = sig_obj.to_dict()
                    try:
                        fund = fetch_fundamentals(sig_obj.symbol, offline=self.offline_demo)
                        eb_blk, _eb_days, eb_note = ecal.check_blackout(sig_obj.symbol)
                        sd["institutional"] = compute_auto_stock_intelligence(
                            sig_obj.symbol,
                            data.get(sig_obj.symbol),
                            fund,
                            nifty_df=nifty_df,
                            earnings_info={"blackout": eb_blk, "note": eb_note},
                            open_positions=open_pos,
                        )
                    except Exception:
                        pass
                    return sd
                with ThreadPoolExecutor(max_workers=4) as pool:
                    enriched_buys = list(pool.map(_enrich_one, plan["buy_signals"]))
            except Exception:
                enriched_buys = [s.to_dict() for s in plan["buy_signals"]]
        return {
            "ok": True,
            "strategy": plan["strategy"],
            "risk_on": plan["risk_on"],
            "regime_note": plan["regime_note"],
            "sell_symbols": plan["sell_symbols"],
            "buy_signals": enriched_buys,
        }

    def run_multi_horizon_scan(
        self,
        universe_mode: str = "dynamic",
        intraday_interval: str = "5m",
        horizons: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from src.opportunity_scanner import scan_multi_horizon_opportunities

        cfg = self.load_cfg()
        mode = universe_mode if universe_mode in ("dynamic", "nse_broad", "watchlist") else "dynamic"
        iv = intraday_interval if intraday_interval in ("5m", "15m") else "5m"
        res = scan_multi_horizon_opportunities(
            cfg=cfg,
            base_dir=self.base_dir,
            universe_mode=mode,
            horizons=horizons,
            intraday_interval=iv,
            offline=self.offline_demo,
        )
        stageable = res.pop("stageable_signals", {}) or {}
        if stageable:
            self._last_scan_signals.update(stageable)
        return res

    def stage_visual_signal(self, symbol: str) -> Dict[str, Any]:
        item = self._last_scan_signals.get(symbol)
        if not item:
            return {"ok": False, "message": f"Run Scan first before staging {symbol}."}
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        sig = TradeSignal(**{k: v for k, v in item["signal"].items() if k != "reward_to_risk"})
        eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
        ecal = EarningsCalendar(
            cache_file=self.base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
            blackout_days=int(eb_cfg.get("days_before", 4)),
            manual_overrides=eb_cfg.get("manual_dates"),
            offline=self.offline_demo,
        )
        is_blk, _, eb_note = ecal.check_blackout(sig.symbol)
        if is_blk:
            return {"ok": False, "message": f"Blocked by earnings blackout: {eb_note}"}

        lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
        with acquire_state_lock(lock_path):
            broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
            open_syms = set(broker.state["positions"].keys()) | set(broker.state["pending_orders"].keys())
            rm = RiskManager(cfg["risk"], sector_map=cfg.get("sectors", {}))
            avail = broker.available_cash_for_new_orders()
            dec = rm.evaluate(
                signal=sig,
                equity_inr=max(avail, float(cfg["capital"]["initial_inr"])),
                peak_equity_inr=broker.state["peak_equity_inr"],
                available_cash_inr=avail,
                open_symbols=open_syms,
                daily_realized_pnl_inr=broker.state["daily_realized_pnl_inr"],
                enforce_rate_limit=False,
                target_weight_pct=float(item["weight"]) * 100.0,
            )
            if not dec.approved:
                return {"ok": False, "message": f"RiskManager rejected: {dec.reason}"}
            live_note = "PAPER_ONLY"
            if mode == "LIVE":
                adapter = create_broker_adapter(cfg, self.base_dir)
                tag = make_client_order_id(sig.symbol, "BUY", str(sig.timestamp)[:10], "ui")
                ord_res = adapter.place_limit_order(sig.symbol, "BUY", dec.quantity, round_nse_tick(sig.limit_price), tag, broker.product_type)
                live_note = f"LIVE:{ord_res.status}"
            broker.stage_pending_limit_buy(sig, dec.quantity)
        return {"ok": True, "message": f"Staged BUY LIMIT {sig.symbol} x{dec.quantity} @ ₹{sig.limit_price:,.2f} ({live_note})."}

    def get_candles(self, symbol: str, tf: str = "1d", limit: int = 180) -> Dict[str, Any]:
        """Return NSE OHLCV candles + server-computed technical indicators + open position levels for the interactive chart."""
        sym = normalize_nse_symbol(symbol) if symbol else ""
        if not sym:
            return {"ok": False, "error": "Symbol is required."}
        tf_clean = str(tf or "1d").strip().lower()
        if tf_clean not in ("1d", "15m", "5m"):
            tf_clean = "1d"
        lim = max(30, min(int(limit or 180), 400))
        cfg = self.load_cfg()
        data_cfg = cfg.get("data", {})
        provider = MarketDataProvider(
            cache_dir=self.base_dir / str(data_cfg.get("cache_dir", "data/cache")),
            offline_demo=self.offline_demo,
        )
        try:
            if tf_clean == "1d":
                df = provider.fetch_history(sym, lookback_days=max(lim + 120, 320), interval="1d")
            else:
                df = provider.fetch_history(sym, lookback_days=7 if tf_clean == "5m" else 15, interval=tf_clean)
        except Exception as exc:
            return {"ok": False, "error": f"Could not fetch {tf_clean} candles for {sym}: {exc}"}
        if df is None or df.empty:
            return {"ok": False, "error": f"No {tf_clean} candle data available for {sym}."}

        close = df["Close"].astype(float)
        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        vol = df["Volume"].astype(float).fillna(0.0)

        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()
        sma200 = close.rolling(window=200, min_periods=50).mean()
        bb_mid = close.rolling(window=20, min_periods=10).mean()
        bb_std = close.rolling(window=20, min_periods=10).std()
        bb_up = bb_mid + 2.0 * bb_std
        bb_lo = bb_mid - 2.0 * bb_std

        delta = close.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        rs = gain / loss.replace(0.0, float("nan"))
        rsi14 = (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

        # Daily session VWAP for intraday timeframes
        vwap_series = None
        if tf_clean in ("5m", "15m"):
            tp = (high + low + close) / 3.0
            day_key = [str(ts)[:10] for ts in df.index]
            tp_v = (tp * vol).groupby(day_key).cumsum()
            cum_v = vol.groupby(day_key).cumsum().replace(0.0, float("nan"))
            vwap_series = tp_v / cum_v

        tail_df = df.tail(lim)
        idx_slice = tail_df.index

        def _num(val: Any) -> Optional[float]:
            try:
                f = float(val)
                return round(f, 2) if math.isfinite(f) else None
            except Exception:
                return None

        candles: List[Dict[str, Any]] = []
        for ts in idx_slice:
            row = tail_df.loc[ts]
            if hasattr(row, "iloc") and getattr(row, "ndim", 1) > 1:
                row = row.iloc[-1]
            ts_str = str(ts)[:16] if tf_clean in ("5m", "15m") else str(ts)[:10]
            candles.append({
                "t": ts_str,
                "o": _num(row["Open"]),
                "h": _num(row["High"]),
                "l": _num(row["Low"]),
                "c": _num(row["Close"]),
                "v": int(float(row["Volume"]) or 0),
                "ema20": _num(ema20.loc[ts] if not hasattr(ema20.loc[ts], "iloc") else ema20.loc[ts].iloc[-1]),
                "ema50": _num(ema50.loc[ts] if not hasattr(ema50.loc[ts], "iloc") else ema50.loc[ts].iloc[-1]),
                "sma200": _num(sma200.loc[ts] if not hasattr(sma200.loc[ts], "iloc") else sma200.loc[ts].iloc[-1]),
                "vwap": _num(vwap_series.loc[ts] if (vwap_series is not None and not hasattr(vwap_series.loc[ts], "iloc")) else (vwap_series.loc[ts].iloc[-1] if vwap_series is not None else None)),
                "bb_up": _num(bb_up.loc[ts] if not hasattr(bb_up.loc[ts], "iloc") else bb_up.loc[ts].iloc[-1]),
                "bb_lo": _num(bb_lo.loc[ts] if not hasattr(bb_lo.loc[ts], "iloc") else bb_lo.loc[ts].iloc[-1]),
                "rsi": _num(rsi14.loc[ts] if not hasattr(rsi14.loc[ts], "iloc") else rsi14.loc[ts].iloc[-1]),
            })

        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        pos = broker.state.get("positions", {}).get(sym)
        pend = broker.state.get("pending_orders", {}).get(sym)
        return {
            "ok": True,
            "symbol": sym,
            "tf": tf_clean,
            "count": len(candles),
            "candles": candles,
            "position": pos,
            "pending_order": pend,
        }

    def close_paper_position(self, symbol: str, quantity: Optional[int] = None) -> Dict[str, Any]:
        sym = normalize_nse_symbol(symbol) if symbol else ""
        if not sym:
            return {"ok": False, "error": "Symbol is required."}
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        live_dry_run = bool(cfg.get("live", {}).get("dry_run", True))
        if mode == "LIVE" and not live_dry_run:
            return {
                "ok": False,
                "error": "Manual dashboard close is disabled in LIVE execution mode. Close live holdings directly in your broker terminal.",
            }
        lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
        with acquire_state_lock(lock_path):
            broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
            positions = broker.state.get("positions", {})
            if sym not in positions:
                if symbol in positions:
                    sym = symbol
                else:
                    return {"ok": False, "error": f"No open position found for {sym}."}
            pos = positions[sym]
            total_qty = int(pos.get("quantity", 0) or 0)
            req_qty = total_qty if quantity is None else int(quantity)
            if req_qty <= 0 or req_qty > total_qty:
                return {"ok": False, "error": f"Quantity must be between 1 and {total_qty}."}
            exit_price = self._get_cached_last_price(cfg, sym) or float(pos.get("entry_price", 0.0))
            ts = datetime.now(timezone.utc).isoformat()
            if req_qty < total_qty:
                ev = broker.partial_close_position(sym, req_qty, float(exit_price), ts, reason="MANUAL_DASHBOARD_PARTIAL_CLOSE")
            else:
                ev = broker.force_close_position(sym, float(exit_price), ts, reason="MANUAL_DASHBOARD_CLOSE")
        if not ev:
            return {"ok": False, "error": f"Could not close {sym}."}
        net_pnl = float(ev.get("net_pnl_inr", 0.0))
        sign = "+" if net_pnl >= 0 else ""
        is_partial = bool(ev.get("partial", False))
        rem_qty = int(ev.get("remaining_quantity", 0) or 0)
        verb = f"Partially closed {req_qty} of {total_qty} shares of {sym} ({rem_qty} remaining)" if is_partial else f"Closed {sym}"
        return {
            "ok": True,
            "symbol": sym,
            "partial": is_partial,
            "closed_quantity": req_qty,
            "remaining_quantity": rem_qty,
            "exit_price": float(ev.get("exit_price", exit_price)),
            "net_pnl_inr": round(net_pnl, 2),
            "message": f"{verb} @ ₹{float(ev.get('exit_price', exit_price)):,.2f} (Net P&L: {sign}₹{net_pnl:,.2f}).",
        }

    def modify_paper_position(
        self,
        symbol: str,
        stop_loss: Optional[float] = None,
        target_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        sym = normalize_nse_symbol(symbol) if symbol else ""
        if not sym:
            return {"ok": False, "error": "Symbol is required."}
        if stop_loss is None and target_price is None:
            return {"ok": False, "error": "Provide a new Stop-Loss or Target Price."}
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        live_dry_run = bool(cfg.get("live", {}).get("dry_run", True))
        if mode == "LIVE" and not live_dry_run:
            return {
                "ok": False,
                "error": "Modifying SL/TP from the dashboard is disabled in LIVE execution mode. Update GTT orders in your broker terminal.",
            }

        def _validate_price(val: Optional[float], label: str) -> Optional[float]:
            if val is None or val == "":
                return None
            f = float(val)
            if not math.isfinite(f) or f <= 0 or f > 10_000_000:
                raise ValueError(f"{label} must be a positive finite price.")
            return round_nse_tick(f)

        try:
            new_sl = _validate_price(stop_loss, "Stop-Loss")
            new_tp = _validate_price(target_price, "Target Price")
        except (TypeError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

        lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
        with acquire_state_lock(lock_path):
            broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
            positions = broker.state.get("positions", {})
            if sym not in positions:
                if symbol in positions:
                    sym = symbol
                else:
                    return {"ok": False, "error": f"No open position found for {sym}."}
            cur = positions[sym]
            eff_sl = new_sl if new_sl is not None else float(cur.get("stop_loss", 0.0))
            eff_tp = new_tp if new_tp is not None else float(cur.get("target_price", 0.0))
            if eff_tp > 0 and eff_sl >= eff_tp:
                return {"ok": False, "error": "Stop-Loss must be lower than Target Price."}
            updated = broker.modify_position_levels(sym, stop_loss=new_sl, target_price=new_tp)
        if not updated:
            return {"ok": False, "error": f"Could not update {sym}."}
        return {
            "ok": True,
            "symbol": sym,
            "position": updated,
            "message": f"Updated {sym}: Stop-Loss ₹{float(updated['stop_loss']):,.2f} • Target ₹{float(updated['target_price']):,.2f} ({updated.get('stop_stage','INITIAL')}).",
        }

    def cancel_pending_order(self, symbol: str) -> Dict[str, Any]:
        sym = normalize_nse_symbol(symbol) if symbol else ""
        if not sym:
            return {"ok": False, "error": "Symbol is required."}
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
        with acquire_state_lock(lock_path):
            broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
            pending = broker.state.get("pending_orders", {})
            if sym not in pending:
                if symbol in pending:
                    sym = symbol
                else:
                    return {"ok": False, "error": f"No pending LIMIT order found for {sym}."}
            removed = pending.pop(sym)
            broker._save_state()
        qty = int(removed.get("quantity", 0) or 0)
        lim = float(removed.get("limit_price", 0.0) or 0.0)
        return {
            "ok": True,
            "symbol": sym,
            "message": f"Cancelled pending BUY LIMIT for {sym} (x{qty} @ ₹{lim:,.2f}). Reserved cash released.",
        }

    def run_nse_mcp_breadth(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        c = NSEOfficialMCPClient(cfg)
        return {"ok": True, "breadth": c.get_market_breadth(), "movers": c.get_live_movers(top_n=5)}

    def run_nse_mcp_status(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        return {"ok": True, **NSEOfficialMCPClient(cfg).probe_health()}

    def run_portfolio_xray(self) -> Dict[str, Any]:
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        data = self._fetch_data(cfg)
        return {"ok": True, **compute_portfolio_xray(broker.state.get("positions", {}), data, cfg.get("sectors", {}), broker.available_cash_for_new_orders(), core_symbol=str(cfg.get("core_satellite", {}).get("core_symbol", "NIFTYBEES.NS")))}

    def manage_watchdogs(self, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        store = WatchdogStore(self.base_dir / "state/watchdogs.json")
        if action == "list":
            return {"ok": True, "rules": store.load()}
        if action == "add":
            rule = store.add_rule(str(payload["symbol"]), str(payload.get("metric", "price")), str(payload.get("operator", "<=")), float(payload["threshold"]), str(payload.get("note", "")))
            return {"ok": True, "rule": rule, "message": f"Watchdog added for {rule['symbol']}"}
        if action == "delete":
            removed = store.remove_rule(str(payload.get("id", "")))
            return {"ok": removed, "message": "Removed watchdog." if removed else "Watchdog ID not found."}
        return {"ok": False, "error": "Unknown watchdog action"}

    def search_tickers(self, query: str) -> Dict[str, Any]:
        cfg = self.load_cfg()
        results = search_nse_tickers(
            query,
            watchlist=cfg.get("watchlist", []),
            sectors=cfg.get("sectors", {}),
            include_remote=not self.offline_demo,
            limit=12,
        )
        return {"ok": True, "query": query, "results": results}

    def ask_advisor(self, query: str) -> Dict[str, Any]:
        return self.run_deepdive(query, reset=True) if len(query.split()) == 1 else self.run_deepdive("NIFTYBEES.NS", message=query, reset=True)

    def ask_help(self, query: str) -> Dict[str, Any]:
        cfg = self.load_cfg()
        return answer_help_question(query, cfg=cfg, base_dir=self.base_dir, use_llm=True)

    def analyze_order_blocks(self, symbol: str, interval: str = "15m", include_edge: bool = True) -> Dict[str, Any]:
        cfg = self.load_cfg()
        cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
        provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
        return analyze_ticker_order_blocks(symbol, provider, interval=interval, include_edge=include_edge)

    def scan_order_blocks(self, interval: str = "15m") -> Dict[str, Any]:
        cfg = self.load_cfg()
        cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
        provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
        wl = list((cfg.get("universe") or {}).get("watchlist") or [])
        if not wl:
            wl = ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS", "SBIN.NS", "BHARTIARTL.NS", "LT.NS", "ITC.NS", "M&M.NS"]
        return scan_order_blocks_funnel(wl, provider, interval=interval, max_symbols=18)

    def audit_institutional_desk(self, symbol: str) -> Dict[str, Any]:
        cfg = self.load_cfg()
        cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
        provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
        return audit_ticker_institutional_desk(symbol, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo)

    def scan_institutional_desk_ui(self, max_symbols: int = 16) -> Dict[str, Any]:
        cfg = self.load_cfg()
        cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
        provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
        wl = list(cfg.get("watchlist") or (cfg.get("universe") or {}).get("watchlist") or [])
        return scan_institutional_desk(wl, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo, max_symbols=max(4, min(int(max_symbols or 16), 30)))

    def stage_desk_paper_order_ui(self, symbol: str) -> Dict[str, Any]:
        cfg = self.load_cfg()
        cache_dir = self.base_dir / str((cfg.get("data") or {}).get("cache_dir", "data/cache"))
        provider = MarketDataProvider(cache_dir, offline_demo=self.offline_demo, offline_regime="bull")
        lock_path = self.base_dir / cfg["paths"].get("lock_file", "state/pilot.lock")
        with acquire_state_lock(lock_path):
            return stage_desk_paper_order(symbol, cfg=cfg, base_dir=self.base_dir, provider=provider, offline_demo=self.offline_demo)

    def _tt_client(self):
        from src.tickertape_mcp import TickertapeMCPClient
        return TickertapeMCPClient(self.base_dir)

    def get_tickertape_status(self) -> Dict[str, Any]:
        return {"ok": True, **self._tt_client().get_status()}

    def start_tickertape_oauth(self, redirect_uri: str) -> Dict[str, Any]:
        return self._tt_client().start_oauth_flow(redirect_uri)

    def complete_tickertape_oauth(self, code: str, state: str) -> Dict[str, Any]:
        return self._tt_client().complete_oauth_callback(code, state)

    def disconnect_tickertape(self) -> Dict[str, Any]:
        self._tt_client().disconnect()
        return {"ok": True, "message": "Tickertape MCP disconnected."}

    def sync_tickertape_portfolio(self) -> Dict[str, Any]:
        return self._tt_client().fetch_complete_portfolio()

    def import_portfolio_holdings_csv(self, csv_text: str) -> Dict[str, Any]:
        from src.tickertape_mcp import parse_holdings_csv_text
        snap = parse_holdings_csv_text(csv_text)
        self._tt_client().save_portfolio_snapshot(snap)
        return snap

    def run_daily_portfolio_advisory(self, cached_only: bool = False) -> Dict[str, Any]:
        from src.portfolio_advisory import analyze_complete_portfolio, resolve_daily_advisory_path
        cached_path = resolve_daily_advisory_path(self.base_dir)
        if cached_only:
            cached = safe_read_json(cached_path, default=None)
            if isinstance(cached, dict) and cached.get("ok"):
                return cached
            return {"ok": False, "error": "No cached daily portfolio advisory yet."}
        snap = self._tt_client().load_portfolio_snapshot()
        if not snap:
            return {"ok": False, "error": "No portfolio synced yet. Connect Tickertape MCP & click Sync Complete Portfolio, or import a holdings CSV."}
        cfg = self.load_cfg()
        brain = self._build_brain(cfg)
        return analyze_complete_portfolio(snap, cfg, self.base_dir, brain=brain, offline=self.offline_demo)

    def send_daily_portfolio_advisory_telegram(self) -> Dict[str, Any]:
        from src.portfolio_advisory import format_telegram_daily_brief, resolve_daily_advisory_path
        cached_path = resolve_daily_advisory_path(self.base_dir)
        rep = safe_read_json(cached_path, default=None)
        if not isinstance(rep, dict) or not rep.get("ok"):
            rep = self.run_daily_portfolio_advisory(cached_only=False)
            if not rep.get("ok"):
                return rep
        cfg = self.load_cfg()
        tok, cid = load_telegram_credentials(cfg, self.base_dir)
        if not tok or not cid:
            return {"ok": False, "message": "Telegram is not configured yet. Set it up in Settings & Connections."}
        msg = format_telegram_daily_brief(rep)
        if self.offline_demo:
            return {"ok": True, "message": "Offline demo: formatted Telegram Daily Brief ready.", "preview": msg}
        ok = TelegramBotClient(tok, cid).send_message(msg)
        return {"ok": ok, "message": "Daily Portfolio Advisory sent to Telegram!" if ok else "Failed to send Telegram message."}

    def get_playbook_catalog(self) -> Dict[str, Any]:
        return {"ok": True, "playbooks": PLAYBOOK_CATALOG}

    def run_playbook_ui(self, playbook_id: str, params: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self.load_cfg()
        mode = str(cfg.get("mode", "PAPER_ONLY")).upper()
        broker = PaperBroker({**cfg, "mode": "PAPER_ONLY"} if mode == "LIVE" else cfg, self.base_dir)
        eb_cfg = cfg.get("risk", {}).get("earnings_blackout", {})
        ecal = EarningsCalendar(
            cache_file=self.base_dir / str(eb_cfg.get("cache_file", "data/earnings_cache.json")),
            blackout_days=int(eb_cfg.get("days_before", 4)),
            manual_overrides=eb_cfg.get("manual_dates"),
            offline=self.offline_demo,
        )
        brain = self._build_brain(cfg)

        def _fetch_for_pb(syms: List[str], lb_days: int) -> Dict[str, Any]:
            clean_syms: List[str] = []
            for s in (syms or []):
                ns = normalize_nse_symbol(s)
                if ns and ns not in clean_syms:
                    clean_syms.append(ns)
            if not clean_syms:
                return self._fetch_data(cfg, lookback_days=lb_days)
            provider = MarketDataProvider(
                self.base_dir / cfg["data"]["cache_dir"],
                offline_demo=self.offline_demo,
                offline_regime="bull",
            )
            return provider.fetch_watchlist(
                clean_syms, lookback_days=int(lb_days), interval=cfg["data"]["interval"]
            )

        synced_portfolio = self._tt_client().load_portfolio_snapshot()
        res = run_playbook(
            playbook_id=playbook_id,
            params=params or {},
            cfg=cfg,
            open_positions=broker.state.get("positions", {}),
            ecal=ecal,
            fetch_data_fn=_fetch_for_pb,
            brain=brain,
            offline=self.offline_demo,
            synced_portfolio=synced_portfolio,
        )
        if res.get("ok"):
            self._playbook_sessions[playbook_id] = {
                "title": res.get("title", playbook_id),
                "context_packet": res.get("context_packet", {}),
                "report_markdown": res.get("report_markdown", ""),
                "history": [],
            }
        return res

    def run_playbook_followup_ui(self, playbook_id: str, message: str) -> Dict[str, Any]:
        sess = self._playbook_sessions.get(playbook_id)
        if not sess:
            return {"ok": False, "error": "Run this playbook first before asking follow-up questions."}
        q = (message or "").strip()
        if not q:
            return {"ok": False, "error": "Enter a follow-up question."}
        cfg = self.load_cfg()
        reply = run_playbook_followup(sess, q, self._build_brain(cfg))
        sess["history"].append({"role": "user", "content": q})
        sess["history"].append({"role": "assistant", "content": reply})
        return {"ok": True, "reply": reply}


def make_dashboard_server(
    config_path: Path,
    host: str = "127.0.0.1",
    port: int = 8585,
    offline_demo: bool = False,
) -> tuple[ThreadingHTTPServer, ControlCenterController]:
    ctrl = ControlCenterController(config_path, offline_demo=offline_demo)

    MAX_JSON_BODY_BYTES = 2 * 1024 * 1024
    ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

    class _BadRequestError(ValueError):
        pass

    class _PayloadTooLargeError(ValueError):
        pass

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def _send_security_headers(self, is_api: bool = False) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            if is_api:
                self.send_header("Cache-Control", "no-store")

        def _is_valid_host(self) -> bool:
            host_hdr = (self.headers.get("Host") or "").strip()
            if not host_hdr:
                return True
            try:
                parsed = urllib.parse.urlsplit(f"http://{host_hdr}")
                return (parsed.hostname or "").lower() in ALLOWED_LOCAL_HOSTS
            except Exception:
                return False

        def _is_valid_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip()
            referer = (self.headers.get("Referer") or "").strip()
            hdr = origin or referer
            if not hdr:
                return True
            try:
                parsed = urllib.parse.urlsplit(hdr)
                if parsed.scheme != "http":
                    return False
                if (parsed.hostname or "").lower() not in ALLOWED_LOCAL_HOSTS:
                    return False
                if parsed.port is not None and parsed.port != self.server.server_port:
                    return False
                return True
            except Exception:
                return False

        def _send_json(self, obj: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(obj, indent=2, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._send_security_headers(is_api=True)
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Dict[str, Any]:
            raw_len = (self.headers.get("Content-Length") or "0").strip()
            try:
                n = int(raw_len)
            except ValueError as exc:
                raise _BadRequestError("Invalid Content-Length header.") from exc
            if n < 0:
                raise _BadRequestError("Negative Content-Length header.")
            if n > MAX_JSON_BODY_BYTES:
                raise _PayloadTooLargeError("Request payload exceeds 2 MB limit.")
            if n == 0:
                return {}
            try:
                parsed = json.loads(self.rfile.read(n).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise _BadRequestError(f"Malformed JSON body: {exc}") from exc
            if not isinstance(parsed, dict):
                raise _BadRequestError("JSON body must be an object.")
            return parsed

        def do_GET(self) -> None:
            if not self._is_valid_host():
                self._send_json({"ok": False, "error": "Forbidden Host header."}, 403)
                return
            if self.path == "/" or self.path.startswith("/?"):
                body = HTML_UI.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store, max-age=0")
                self.send_header("Content-Length", str(len(body)))
                self._send_security_headers(is_api=False)
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/api/version":
                self._send_json({"ok": True, "boot_id": ctrl.boot_id})
            elif self.path.startswith("/api/candles"):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                sym = (qs.get("symbol") or [""])[0]
                tf = (qs.get("tf") or ["1d"])[0]
                try:
                    lim = int((qs.get("limit") or ["180"])[0])
                except ValueError:
                    lim = 180
                self._send_json(ctrl.get_candles(sym, tf=tf, limit=lim))
            elif self.path == "/api/state":
                self._send_json(ctrl.get_state_snapshot())
            elif self.path == "/api/settings/full":
                self._send_json(ctrl.get_full_settings())
            elif self.path == "/api/llm/models":
                self._send_json(ctrl.list_local_llm_models())
            elif self.path == "/api/tickertape/status":
                self._send_json(ctrl.get_tickertape_status())
            elif self.path.startswith("/api/tickertape/oauth/callback"):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                err = (qs.get("error") or [""])[0]
                code = (qs.get("code") or [""])[0]
                st = (qs.get("state") or [""])[0]
                if err:
                    res = {"ok": False, "error": f"Tickertape authorization declined: {err}"}
                else:
                    res = ctrl.complete_tickertape_oauth(code, st)
                ok_js = "if(window.opener){window.opener.postMessage({type:'tickertape_connected'}, window.location.origin);} setTimeout(()=>window.close(), 1200);" if res.get("ok") else ""
                title_txt = html.escape("✅ Tickertape MCP Connected!" if res.get("ok") else "⚠️ Tickertape MCP Connection Failed", quote=True)
                detail_txt = html.escape(str(res.get("message") or res.get("error") or ""), quote=True)
                html_cb = f"<!doctype html><html><body style='background:#0b1120;color:#e2e8f0;font-family:system-ui;padding:32px;text-align:center'><h2>{title_txt}</h2><p>{detail_txt}</p><p style='color:#94a3b8'>You can close this window and return to AgentTradeHarness.</p><script>{ok_js}</script></body></html>".encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_cb)))
                self._send_security_headers(is_api=True)
                self.end_headers()
                self.wfile.write(html_cb)
            elif self.path == "/api/playbooks/catalog":
                self._send_json(ctrl.get_playbook_catalog())
            elif self.path.startswith("/api/ticker/search"):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                q = (qs.get("q") or [""])[0]
                self._send_json(ctrl.search_tickers(q))
            elif self.path == "/api/agent/schema":
                from src.mcp_server import PROMPT_DEFINITIONS, RESOURCE_DEFINITIONS, SERVER_INFO, TOOL_DEFINITIONS
                self._send_json({"server": SERVER_INFO, "tools": TOOL_DEFINITIONS, "resources": RESOURCE_DEFINITIONS, "prompts": PROMPT_DEFINITIONS})
            elif self.path == "/api/agent/openapi.json":
                from src.mcp_server import build_openapi_spec
                base_url = f"http://127.0.0.1:{self.server.server_port}"
                self._send_json(build_openapi_spec(base_url=base_url))
            elif self.path == "/api/agent/connect":
                from src.mcp_server import build_agent_connection_guides
                base_url = f"http://127.0.0.1:{self.server.server_port}"
                self._send_json(build_agent_connection_guides(base_url=base_url, project_dir=str(ctrl.base_dir)))
            else:
                self._send_json({"error": "Not found"}, 404)

        def do_POST(self) -> None:
            if not self._is_valid_host():
                self._send_json({"ok": False, "error": "Forbidden Host header."}, 403)
                return
            if not self._is_valid_origin():
                self._send_json({"ok": False, "error": "Forbidden cross-origin POST request."}, 403)
                return
            try:
                data = self._read_json()
                if self.path == "/api/daemon/start":
                    self._send_json(ctrl.start_daemon())
                elif self.path == "/api/daemon/stop":
                    self._send_json(ctrl.stop_daemon())
                elif self.path == "/api/settings/telegram":
                    self._send_json(ctrl.save_telegram(str(data.get("bot_token", "")), str(data.get("chat_id", ""))))
                elif self.path == "/api/settings/strategy":
                    self._send_json(ctrl.save_strategy(str(data.get("active_strategy", "dual_factor_ensemble")), bool(data.get("allow_one_tap_stage", True)), bool(data.get("llm_enabled", True))))
                elif self.path == "/api/settings/tickertape":
                    self._send_json(ctrl.import_tickertape_csv_text(str(data.get("csv_text", ""))))
                elif self.path == "/api/settings/full":
                    self._send_json(ctrl.save_full_settings(data.get("config", data)))
                elif self.path == "/api/settings/kite":
                    self._send_json(ctrl.save_kite_credentials(str(data.get("api_key", "")), str(data.get("access_token", "")), str(data.get("user_id", ""))))
                elif self.path == "/api/settings/watchlist":
                    self._send_json(ctrl.save_watchlist(list(data.get("items", []))))
                elif self.path == "/api/settings/reset-defaults":
                    self._send_json(ctrl.reset_safe_defaults())
                elif self.path == "/api/settings/llm-token":
                    self._send_json(ctrl.save_llm_token(str(data.get("api_token", "")), provider=str(data.get("provider", ""))))
                elif self.path == "/api/llm/select":
                    self._send_json(
                        ctrl.select_local_llm(
                            model=str(data.get("model", "local-model")),
                            reasoning_effort=str(data.get("reasoning_effort", "default")),
                            context_length=int(data.get("context_length", 32768) or 32768),
                            load_now=bool(data.get("load_now", True)),
                        )
                    )
                elif self.path == "/api/llm/unload":
                    self._send_json(ctrl.unload_local_llm(str(data.get("model", ""))))
                elif self.path == "/api/llm/probe":
                    self._send_json(ctrl.probe_local_llm(str(data.get("base_url", "")), str(data.get("model", "")), provider=str(data.get("provider", ""))))
                elif self.path == "/api/research/deepdive":
                    self._send_json(ctrl.run_deepdive(str(data.get("symbol", "")), str(data.get("message", "")), bool(data.get("reset", False))))
                elif self.path == "/api/research/compare":
                    self._send_json(ctrl.run_compare(str(data.get("symbols", ""))))
                elif self.path == "/api/scan/visual":
                    self._send_json(ctrl.run_visual_scan())
                elif self.path == "/api/scan/opportunities":
                    self._send_json(
                        ctrl.run_multi_horizon_scan(
                            universe_mode=str(data.get("universe_mode", "dynamic")),
                            intraday_interval=str(data.get("intraday_interval", "5m")),
                            horizons=data.get("horizons") if isinstance(data.get("horizons"), list) else None,
                        )
                    )
                elif self.path == "/api/scan/stage":
                    self._send_json(ctrl.stage_visual_signal(str(data.get("symbol", ""))))
                elif self.path == "/api/positions/close":
                    raw_qty = data.get("qty", data.get("quantity"))
                    qty_val = int(raw_qty) if raw_qty not in (None, "") else None
                    self._send_json(ctrl.close_paper_position(str(data.get("symbol", "")), quantity=qty_val))
                elif self.path == "/api/positions/modify":
                    self._send_json(
                        ctrl.modify_paper_position(
                            str(data.get("symbol", "")),
                            stop_loss=data.get("stop_loss", data.get("sl")),
                            target_price=data.get("target_price", data.get("tp")),
                        )
                    )
                elif self.path == "/api/orders/cancel":
                    self._send_json(ctrl.cancel_pending_order(str(data.get("symbol", ""))))
                elif self.path in ("/api/action/scan", "/api/action/paper-step", "/api/action/telegram-test", "/api/action/reconcile", "/api/action/backtest"):
                    self._send_json(ctrl.run_cli_action(self.path.rsplit("/", 1)[-1]))
                elif self.path == "/api/nse-mcp/breadth":
                    self._send_json(ctrl.run_nse_mcp_breadth())
                elif self.path == "/api/nse-mcp/status":
                    self._send_json(ctrl.run_nse_mcp_status())
                elif self.path == "/api/portfolio/xray":
                    self._send_json(ctrl.run_portfolio_xray())
                elif self.path == "/api/watchdogs/list":
                    self._send_json(ctrl.manage_watchdogs("list", data))
                elif self.path == "/api/watchdogs/add":
                    self._send_json(ctrl.manage_watchdogs("add", data))
                elif self.path == "/api/watchdogs/delete":
                    self._send_json(ctrl.manage_watchdogs("delete", data))
                elif self.path == "/api/advisor/ask":
                    self._send_json(ctrl.ask_advisor(str(data.get("query", ""))))
                elif self.path == "/api/help/ask":
                    self._send_json(ctrl.ask_help(str(data.get("query", ""))))
                elif self.path == "/api/orderblocks/analyze":
                    self._send_json(ctrl.analyze_order_blocks(str(data.get("symbol", "")), interval=str(data.get("interval", "15m")), include_edge=bool(data.get("include_edge", True))))
                elif self.path == "/api/orderblocks/scan":
                    self._send_json(ctrl.scan_order_blocks(interval=str(data.get("interval", "15m"))))
                elif self.path == "/api/desk/audit":
                    self._send_json(ctrl.audit_institutional_desk(str(data.get("symbol", ""))))
                elif self.path == "/api/desk/scan":
                    self._send_json(ctrl.scan_institutional_desk_ui(max_symbols=int(data.get("max_symbols", 16) or 16)))
                elif self.path == "/api/desk/stage_paper":
                    self._send_json(ctrl.stage_desk_paper_order_ui(str(data.get("symbol", ""))))
                elif self.path == "/mcp":
                    from src.mcp_server import NSEMCPServer
                    mcp_srv = NSEMCPServer(ctrl.config_path, offline_demo=ctrl.offline_demo)
                    resp = mcp_srv.handle_jsonrpc(data)
                    self._send_json(resp if resp is not None else {"ok": True})
                elif self.path == "/api/agent/call":
                    from src.mcp_server import NSEMCPServer
                    mcp_srv = NSEMCPServer(ctrl.config_path, offline_demo=ctrl.offline_demo)
                    tname = str(data.get("tool") or data.get("name") or "").strip()
                    targs = dict(data.get("arguments") or data.get("args") or {})
                    self._send_json({"ok": True, "tool": tname, "result": mcp_srv.call_tool(tname, targs)})
                elif self.path.startswith("/api/agent/call/"):
                    from src.mcp_server import NSEMCPServer
                    mcp_srv = NSEMCPServer(ctrl.config_path, offline_demo=ctrl.offline_demo)
                    tname = self.path[len("/api/agent/call/"):].split("?", 1)[0].strip()
                    self._send_json({"ok": True, "tool": tname, "result": mcp_srv.call_tool(tname, dict(data or {}))})
                elif self.path == "/api/tickertape/oauth/start":
                    redir = f"http://127.0.0.1:{self.server.server_port}/api/tickertape/oauth/callback"
                    self._send_json(ctrl.start_tickertape_oauth(redir))
                elif self.path == "/api/tickertape/disconnect":
                    self._send_json(ctrl.disconnect_tickertape())
                elif self.path == "/api/tickertape/sync":
                    self._send_json(ctrl.sync_tickertape_portfolio())
                elif self.path == "/api/tickertape/import-csv":
                    self._send_json(ctrl.import_portfolio_holdings_csv(str(data.get("csv_text", ""))))
                elif self.path == "/api/portfolio/daily-advisory":
                    self._send_json(ctrl.run_daily_portfolio_advisory(cached_only=bool(data.get("cached_only", False))))
                elif self.path == "/api/portfolio/daily-advisory/telegram":
                    self._send_json(ctrl.send_daily_portfolio_advisory_telegram())
                elif self.path == "/api/playbooks/run":
                    self._send_json(ctrl.run_playbook_ui(str(data.get("playbook_id", "")), dict(data.get("params") or {})))
                elif self.path == "/api/playbooks/followup":
                    self._send_json(ctrl.run_playbook_followup_ui(str(data.get("playbook_id", "")), str(data.get("message", ""))))
                else:
                    self._send_json({"error": "Not found"}, 404)
            except _PayloadTooLargeError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 413)
            except _BadRequestError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)

    if isinstance(ThreadingHTTPServer, type):
        ThreadingHTTPServer.allow_reuse_address = True
        ThreadingHTTPServer.daemon_threads = True
    return ThreadingHTTPServer((host, port), _Handler), ctrl


def _snapshot_src_mtimes(watch_dir: Path) -> Dict[str, float]:
    """Return {filepath: mtime} for all Python source files under watch_dir."""
    mtimes: Dict[str, float] = {}
    if not watch_dir.exists():
        return mtimes
    for p in watch_dir.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        try:
            mtimes[str(p)] = p.stat().st_mtime
        except OSError:
            continue
    return mtimes


def _detect_changed_files(prev: Dict[str, float], curr: Dict[str, float]) -> List[str]:
    changed: List[str] = []
    for path, mtime in curr.items():
        if prev.get(path) != mtime:
            changed.append(Path(path).name)
    for path in prev:
        if path not in curr:
            changed.append(Path(path).name)
    return sorted(set(changed))


def _serve_with_auto_reload(
    config_path: Path,
    port: int = 8585,
    open_browser: bool = True,
    offline_demo: bool = False,
    poll_interval: float = 0.8,
) -> None:
    """Supervise the dashboard server and automatically restart it when files under src/ change."""
    base_dir = config_path.resolve().parent
    watch_dir = base_dir / "src"
    url = f"http://127.0.0.1:{port}"

    def _spawn_child() -> subprocess.Popen[str]:
        cmd = [
            sys.executable,
            "-m",
            "src.pilot_runner",
            "--config",
            str(config_path.resolve()),
            "dashboard",
            "--port",
            str(port),
            "--no-browser",
            "--no-reload",
        ]
        if offline_demo:
            cmd.append("--offline-demo")
        env = dict(os.environ)
        env["NSE_ADVISOR_RELOAD_CHILD"] = "1"
        return subprocess.Popen(cmd, cwd=str(base_dir), env=env)

    def _stop_child(proc: Optional[subprocess.Popen[str]]) -> None:
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)

    print(f"[DASHBOARD] Auto-reload watcher active on {watch_dir} — live UI at {url} (Ctrl+C to stop)", flush=True)
    mtimes = _snapshot_src_mtimes(watch_dir)
    child = _spawn_child()
    if open_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()

    stop_requested = False

    def _handle_stop(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    prev_sigterm = signal.signal(signal.SIGTERM, _handle_stop)
    try:
        while not stop_requested:
            time.sleep(poll_interval)
            if stop_requested:
                break
            curr = _snapshot_src_mtimes(watch_dir)
            changed = _detect_changed_files(mtimes, curr)
            if changed:
                # Brief debounce for multi-file saves
                time.sleep(0.25)
                mtimes = _snapshot_src_mtimes(watch_dir)
                print(f"[DASHBOARD] 🔄 Detected change in {', '.join(changed[:4])} — restarting server...", flush=True)
                _stop_child(child)
                child = _spawn_child()
            elif child.poll() is not None:
                # Child exited unexpectedly or port already taken; exit supervisor cleanly
                break
    except KeyboardInterrupt:
        print("\n[DASHBOARD] Stopping auto-reload watcher...", flush=True)
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        _stop_child(child)


def serve_dashboard(
    config_path: Path,
    port: int = 8585,
    open_browser: bool = True,
    offline_demo: bool = False,
    auto_reload: bool = False,
) -> None:
    if auto_reload and not os.environ.get("NSE_ADVISOR_RELOAD_CHILD"):
        _serve_with_auto_reload(
            config_path=config_path,
            port=port,
            open_browser=open_browser,
            offline_demo=offline_demo,
        )
        return
    url = f"http://127.0.0.1:{port}"
    try:
        server, ctrl = make_dashboard_server(config_path, host="127.0.0.1", port=port, offline_demo=offline_demo)
    except OSError:
        print(f"[DASHBOARD] Already running at {url} — opening browser tab.")
        if open_browser:
            webbrowser.open(url)
        return

    def _graceful_sigterm(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    prev_sigterm = signal.signal(signal.SIGTERM, _graceful_sigterm)
    print(f"[DASHBOARD] AgentTradeHarness Control Center running at {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[DASHBOARD] Shutting down...", flush=True)
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        ctrl.stop_daemon()
        server.server_close()
