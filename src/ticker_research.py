"""Live NSE Ticker Research, Fundamentals, Red-Flag Engine, Multi-Turn Decision Room & Head-to-Head Compare."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

import pandas as pd

from src.earnings_calendar import EarningsCalendar
from src.llm_brain import LocalLLMBrain, fetch_yahoo_news_headlines
from src.market_mechanics import compute_ticker_mechanics

USER_AGENT = "NSE-Paper-Trader/1.0"


def normalize_nse_symbol(raw: str) -> str:
    s = "".join(ch for ch in raw.strip().upper() if ch.isalnum() or ch in ("&", ".", "-", "^"))
    if not s:
        return ""
    return s if s.endswith(".NS") or s.startswith("^") else f"{s}.NS"


def _safe_num(val: Any) -> Optional[float]:
    if isinstance(val, dict):
        val = val.get("raw")
    try:
        if val is None:
            return None
        f = float(val)
        return None if pd.isna(f) else round(f, 4)
    except Exception:
        return None


import html as _html_lib
import re
import time

_SCREENER_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_SCREENER_TTL_SEC = 6 * 3600  # 6-hour in-memory cache per ticker
_SCREENER_SEARCH_CACHE: Dict[str, tuple[float, List[Dict[str, Any]]]] = {}
_SCREENER_SEARCH_TTL_SEC = 3600  # 1-hour cache for live Screener.in search queries

# Curated instant-prefill directory of Nifty 50, Nifty Next 50, popular NSE mid-caps & ETFs
# Format: clean NSE symbol -> (Company Name, Sector)
NSE_TICKER_DIRECTORY: Dict[str, tuple[str, str]] = {
    # Watchlist & Nifty 50 Core
    "RELIANCE": ("Reliance Industries Ltd", "Energy"),
    "ONGC": ("Oil & Natural Gas Corporation Ltd", "Energy"),
    "NTPC": ("NTPC Ltd", "Energy"),
    "POWERGRID": ("Power Grid Corporation of India Ltd", "Energy"),
    "COALINDIA": ("Coal India Ltd", "Energy"),
    "BPCL": ("Bharat Petroleum Corporation Ltd", "Energy"),
    "IOC": ("Indian Oil Corporation Ltd", "Energy"),
    "GAIL": ("GAIL (India) Ltd", "Energy"),
    "TATAPOWER": ("Tata Power Company Ltd", "Energy"),
    "ADANIGREEN": ("Adani Green Energy Ltd", "Energy"),
    "ADANIPOWER": ("Adani Power Ltd", "Energy"),
    "TCS": ("Tata Consultancy Services Ltd", "IT"),
    "INFY": ("Infosys Ltd", "IT"),
    "HCLTECH": ("HCL Technologies Ltd", "IT"),
    "TECHM": ("Tech Mahindra Ltd", "IT"),
    "WIPRO": ("Wipro Ltd", "IT"),
    "LTIM": ("LTIMindtree Ltd", "IT"),
    "PERSISTENT": ("Persistent Systems Ltd", "IT"),
    "COFORGE": ("Coforge Ltd", "IT"),
    "MPHASIS": ("Mphasis Ltd", "IT"),
    "TATAELXSI": ("Tata Elxsi Ltd", "IT"),
    "KPITTECH": ("KPIT Technologies Ltd", "IT"),
    "HDFCBANK": ("HDFC Bank Ltd", "Banking"),
    "ICICIBANK": ("ICICI Bank Ltd", "Banking"),
    "SBIN": ("State Bank of India", "Banking"),
    "AXISBANK": ("Axis Bank Ltd", "Banking"),
    "KOTAKBANK": ("Kotak Mahindra Bank Ltd", "Banking"),
    "INDUSINDBK": ("IndusInd Bank Ltd", "Banking"),
    "BANKBARODA": ("Bank of Baroda", "Banking"),
    "PNB": ("Punjab National Bank", "Banking"),
    "CANBK": ("Canara Bank", "Banking"),
    "FEDERALBNK": ("Federal Bank Ltd", "Banking"),
    "IDFCFIRSTB": ("IDFC First Bank Ltd", "Banking"),
    "AUBANK": ("AU Small Finance Bank Ltd", "Banking"),
    "BAJFINANCE": ("Bajaj Finance Ltd", "Finance"),
    "BAJAJFINSV": ("Bajaj Finserv Ltd", "Finance"),
    "SBILIFE": ("SBI Life Insurance Company Ltd", "Finance"),
    "HDFCLIFE": ("HDFC Life Insurance Company Ltd", "Finance"),
    "ICICIPRULI": ("ICICI Prudential Life Insurance Co Ltd", "Finance"),
    "ICICIGI": ("ICICI Lombard General Insurance Co Ltd", "Finance"),
    "JIOFIN": ("Jio Financial Services Ltd", "Finance"),
    "SHRIRAMFIN": ("Shriram Finance Ltd", "Finance"),
    "CHOLAFIN": ("Cholamandalam Investment & Finance Co Ltd", "Finance"),
    "MUTHOOTFIN": ("Muthoot Finance Ltd", "Finance"),
    "BAJAJHFL": ("Bajaj Housing Finance Ltd", "Finance"),
    "PFC": ("Power Finance Corporation Ltd", "Finance"),
    "RECLTD": ("REC Ltd", "Finance"),
    "IRFC": ("Indian Railway Finance Corporation Ltd", "Finance"),
    "CDSL": ("Central Depository Services (India) Ltd", "Finance"),
    "BSE": ("BSE Ltd", "Finance"),
    "ANGELONE": ("Angel One Ltd", "Finance"),
    "BHARTIARTL": ("Bharti Airtel Ltd", "Telecom"),
    "INDUSTOWER": ("Indus Towers Ltd", "Telecom"),
    "IDEA": ("Vodafone Idea Ltd", "Telecom"),
    "LT": ("Larsen & Toubro Ltd", "Infrastructure"),
    "ULTRACEMCO": ("UltraTech Cement Ltd", "Infrastructure"),
    "GRASIM": ("Grasim Industries Ltd", "Infrastructure"),
    "AMBUJACEM": ("Ambuja Cements Ltd", "Infrastructure"),
    "SHREECEM": ("Shree Cement Ltd", "Infrastructure"),
    "ACC": ("ACC Ltd", "Infrastructure"),
    "ADANIENT": ("Adani Enterprises Ltd", "Infrastructure"),
    "ADANIPORTS": ("Adani Ports & Special Economic Zone Ltd", "Infrastructure"),
    "RVNL": ("Rail Vikas Nigam Ltd", "Infrastructure"),
    "IRCTC": ("Indian Railway Catering & Tourism Corp Ltd", "Infrastructure"),
    "INDIGO": ("InterGlobe Aviation Ltd", "Aviation"),
    "SIEMENS": ("Siemens Ltd", "Capital Goods"),
    "ABB": ("ABB India Ltd", "Capital Goods"),
    "CGPOWER": ("CG Power and Industrial Solutions Ltd", "Capital Goods"),
    "CUMMINSIND": ("Cummins India Ltd", "Capital Goods"),
    "POLYCAB": ("Polycab India Ltd", "Capital Goods"),
    "HAVELLS": ("Havells India Ltd", "Consumer Durables"),
    "DIXON": ("Dixon Technologies (India) Ltd", "Consumer Durables"),
    "TITAN": ("Titan Company Ltd", "Consumer Durables"),
    "ASIANPAINT": ("Asian Paints Ltd", "Consumer Durables"),
    "PIDILITIND": ("Pidilite Industries Ltd", "Chemicals"),
    "ITC": ("ITC Ltd", "FMCG"),
    "HINDUNILVR": ("Hindustan Unilever Ltd", "FMCG"),
    "NESTLEIND": ("Nestle India Ltd", "FMCG"),
    "BRITANNIA": ("Britannia Industries Ltd", "FMCG"),
    "TATACONSUM": ("Tata Consumer Products Ltd", "FMCG"),
    "DABUR": ("Dabur India Ltd", "FMCG"),
    "GODREJCP": ("Godrej Consumer Products Ltd", "FMCG"),
    "MARICO": ("Marico Ltd", "FMCG"),
    "COLPAL": ("Colgate-Palmolive (India) Ltd", "FMCG"),
    "VBL": ("Varun Beverages Ltd", "FMCG"),
    "TRENT": ("Trent Ltd", "Retail"),
    "DMART": ("Avenue Supermarts Ltd", "Retail"),
    "ETERNAL": ("Eternal Ltd (Zomato)", "Consumer Tech"),
    "ZOMATO": ("Zomato / Eternal Ltd", "Consumer Tech"),
    "SWIGGY": ("Swiggy Ltd", "Consumer Tech"),
    "NAUKRI": ("Info Edge (India) Ltd", "Consumer Tech"),
    "PAYTM": ("One 97 Communications Ltd", "Consumer Tech"),
    "POLICYBZR": ("PB Fintech Ltd", "Consumer Tech"),
    "SUNPHARMA": ("Sun Pharmaceutical Industries Ltd", "Pharma"),
    "CIPLA": ("Cipla Ltd", "Pharma"),
    "DRREDDY": ("Dr. Reddy's Laboratories Ltd", "Pharma"),
    "DIVISLAB": ("Divi's Laboratories Ltd", "Pharma"),
    "LUPIN": ("Lupin Ltd", "Pharma"),
    "AUROPHARMA": ("Aurobindo Pharma Ltd", "Pharma"),
    "TORNTPHARM": ("Torrent Pharmaceuticals Ltd", "Pharma"),
    "APOLLOHOSP": ("Apollo Hospitals Enterprise Ltd", "Healthcare"),
    "MAXHEALTH": ("Max Healthcare Institute Ltd", "Healthcare"),
    "M&M": ("Mahindra & Mahindra Ltd", "Auto"),
    "MARUTI": ("Maruti Suzuki India Ltd", "Auto"),
    "BAJAJ-AUTO": ("Bajaj Auto Ltd", "Auto"),
    "TATAMOTORS": ("Tata Motors Ltd", "Auto"),
    "EICHERMOT": ("Eicher Motors Ltd", "Auto"),
    "HEROMOTOCO": ("Hero MotoCorp Ltd", "Auto"),
    "TVSMOTOR": ("TVS Motor Company Ltd", "Auto"),
    "ASHOKLEY": ("Ashok Leyland Ltd", "Auto"),
    "BHARATFORG": ("Bharat Forge Ltd", "Auto"),
    "MOTHERSON": ("Samvardhana Motherson International Ltd", "Auto"),
    "TATASTEEL": ("Tata Steel Ltd", "Metals"),
    "HINDALCO": ("Hindalco Industries Ltd", "Metals"),
    "JSWSTEEL": ("JSW Steel Ltd", "Metals"),
    "JINDALSTEL": ("Jindal Steel & Power Ltd", "Metals"),
    "VEDL": ("Vedanta Ltd", "Metals"),
    "NMDC": ("NMDC Ltd", "Metals"),
    "BEL": ("Bharat Electronics Ltd", "Defence"),
    "HAL": ("Hindustan Aeronautics Ltd", "Defence"),
    "MAZDOCK": ("Mazagon Dock Shipbuilders Ltd", "Defence"),
    "COCHINSHIP": ("Cochin Shipyard Ltd", "Defence"),
    "BDL": ("Bharat Dynamics Ltd", "Defence"),
    "DLF": ("DLF Ltd", "Realty"),
    "GODREJPROP": ("Godrej Properties Ltd", "Realty"),
    "OBEROIRLTY": ("Oberoi Realty Ltd", "Realty"),
    "LODHA": ("Macrotech Developers Ltd", "Realty"),
    # Popular NSE ETFs
    "NIFTYBEES": ("Nippon India ETF Nifty 50 BeES", "ETF"),
    "JUNIORBEES": ("Nippon India ETF Nifty Next 50 Junior BeES", "ETF"),
    "BANKBEES": ("Nippon India ETF Nifty Bank BeES", "ETF"),
    "GOLDBEES": ("Nippon India ETF Gold BeES", "ETF"),
    "SILVERBEES": ("Nippon India Silver ETF", "ETF"),
    "LIQUIDBEES": ("Nippon India ETF Nifty 1D Rate Liquid BeES", "ETF"),
    "ITBEES": ("Nippon India ETF Nifty IT", "ETF"),
    "PHARMABEES": ("Nippon India ETF Nifty Pharma", "ETF"),
    "MON100": ("Motilal Oswal Nasdaq 100 ETF", "ETF"),
}


def get_ticker_directory(
    watchlist: Optional[List[str]] = None,
    sectors: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Return instant-prefill NSE ticker catalog (user watchlist first, then curated NSE directory)."""
    wl_clean = []
    wl_set = set()
    sec_map = sectors or {}
    for raw in (watchlist or []):
        sym = normalize_nse_symbol(raw)
        clean = sym[:-3] if sym.endswith(".NS") else sym
        if clean and clean not in wl_set:
            wl_clean.append(clean)
            wl_set.add(clean)

    items: List[Dict[str, Any]] = []
    seen = set()

    def _add(clean: str, in_wl: bool) -> None:
        if clean in seen:
            return
        seen.add(clean)
        ns_sym = f"{clean}.NS" if not clean.startswith("^") else clean
        cat = NSE_TICKER_DIRECTORY.get(clean)
        name = cat[0] if cat else clean
        sec = sec_map.get(ns_sym) or sec_map.get(clean) or (cat[1] if cat else "NSE")
        items.append({
            "symbol": clean,
            "ns_symbol": ns_sym,
            "name": name,
            "sector": sec,
            "in_watchlist": in_wl,
        })

    for c in wl_clean:
        _add(c, True)
    for c in sorted(NSE_TICKER_DIRECTORY.keys()):
        _add(c, c in wl_set)
    return items


def search_nse_tickers(
    query: str,
    watchlist: Optional[List[str]] = None,
    sectors: Optional[Dict[str, str]] = None,
    include_remote: bool = True,
    limit: int = 12,
) -> List[Dict[str, Any]]:
    """Search NSE tickers by symbol, company name, or sector (instant local + live Screener.in fallback)."""
    q_raw = (query or "").strip()
    q_up = q_raw.upper().replace(".NS", "")
    q_lo = q_raw.lower()
    catalog = get_ticker_directory(watchlist=watchlist, sectors=sectors)

    if not q_raw:
        return catalog[:limit]

    scored: List[tuple[int, Dict[str, Any]]] = []
    for item in catalog:
        sym_u = item["symbol"].upper()
        name_l = item["name"].lower()
        sec_l = item["sector"].lower()
        wl_bonus = 0 if item["in_watchlist"] else 10
        if sym_u == q_up:
            scored.append((0 + wl_bonus, item))
        elif sym_u.startswith(q_up):
            scored.append((1 + wl_bonus, item))
        elif q_up in sym_u:
            scored.append((3 + wl_bonus, item))
        elif name_l.startswith(q_lo):
            scored.append((2 + wl_bonus, item))
        elif q_lo in name_l:
            scored.append((4 + wl_bonus, item))
        elif q_lo in sec_l:
            scored.append((6 + wl_bonus, item))

    scored.sort(key=lambda pair: (pair[0], len(pair[1]["symbol"]), pair[1]["symbol"]))
    results = [it for _, it in scored[:limit]]
    seen = {it["symbol"].upper() for it in results}

    # Merge live Screener.in search results for any unlisted NSE stock when query >= 2 chars
    if include_remote and len(q_raw) >= 2 and len(results) < limit:
        cache_k = q_lo
        cached = _SCREENER_SEARCH_CACHE.get(cache_k)
        remote_hits: List[Dict[str, Any]] = []
        if cached and (time.time() - cached[0]) < _SCREENER_SEARCH_TTL_SEC:
            remote_hits = cached[1]
        else:
            try:
                url = f"https://www.screener.in/api/company/search/?q={urllib.parse.quote(q_raw)}"
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
                        "Accept": "application/json",
                    },
                )
                with urllib.request.urlopen(req, timeout=2.5) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(payload, list):
                    for entry in payload:
                        u = str(entry.get("url") or "")
                        m = re.match(r"^/company/([A-Za-z0-9&\-]+)/", u)
                        if not m:
                            continue
                        code = m.group(1).upper()
                        # Skip purely numeric BSE-only codes when alphabetic NSE symbols are preferred
                        if code.isdigit():
                            continue
                        remote_hits.append({
                            "symbol": code,
                            "ns_symbol": f"{code}.NS",
                            "name": str(entry.get("name") or code).strip(),
                            "sector": "NSE (Screener.in)",
                            "in_watchlist": False,
                            "remote": True,
                        })
                _SCREENER_SEARCH_CACHE[cache_k] = (time.time(), remote_hits)
            except Exception:
                remote_hits = []

        for hit in remote_hits:
            if hit["symbol"] not in seen:
                seen.add(hit["symbol"])
                results.append(hit)
                if len(results) >= limit:
                    break

    return results[:limit]


def _parse_indian_num(raw: str) -> Optional[float]:
    s = re.sub(r"[₹,%\s+]", "", _html_lib.unescape(str(raw or ""))).strip()
    if not s or s in ("-", "--", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _extract_screener_table_rows(section_html: str) -> Dict[str, List[str]]:
    rows: Dict[str, List[str]] = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", section_html, re.S):
        cells = [
            re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", c))).strip()
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)
        ]
        if len(cells) >= 2 and cells[0]:
            label = re.sub(r"\s*\+\s*$", "", cells[0]).strip()
            rows[label.lower()] = cells[1:]
    return rows


def fetch_screener_fundamentals(symbol: str, include_tables: bool = False) -> Optional[Dict[str, Any]]:
    """Zero-dependency, no-login Indian fundamentals fetcher from Screener.in (6h cached)."""
    sym = normalize_nse_symbol(symbol)
    clean = sym[:-3] if sym.endswith(".NS") else sym
    if not clean or clean.startswith("^"):
        return None

    cache_key = f"{clean}:{'deep' if include_tables else 'core'}"
    cached = _SCREENER_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) < _SCREENER_TTL_SEC:
        return dict(cached[1])

    html = ""
    used_url = ""
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    enc = urllib.parse.quote(clean, safe="")
    for suffix in ("/consolidated/", "/"):
        url = f"https://www.screener.in/company/{enc}{suffix}"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                candidate = resp.read().decode("utf-8", errors="replace")
            if 'id="top-ratios"' in candidate:
                # Verify top-ratios actually has populated numbers (some standalone-only companies have empty consolidated)
                m_check = re.search(r'<ul id="top-ratios">(.*?)</ul>', candidate, re.S)
                nums_found = re.findall(r'<span class="number">([0-9,.\-]+)</span>', m_check.group(1)) if m_check else []
                if len(nums_found) >= 3:
                    html = candidate
                    used_url = url
                    break
        except Exception:
            continue

    if not html:
        return None

    # 1. Company name & sector/industry
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    name = re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", h1.group(1)))).strip() if h1 else clean
    sec_links = [
        re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", s))).strip()
        for s in re.findall(r'title="(?:Broad Sector|Sector|Broad Industry|Industry)"[^>]*>(.*?)</a>', html, re.S)
    ]
    sector = sec_links[0] if sec_links else "Unknown"
    industry = sec_links[1] if len(sec_links) > 1 else ""

    # 2. Top ratios list
    top_ratios: Dict[str, List[Optional[float]]] = {}
    m_top = re.search(r'<ul id="top-ratios">(.*?)</ul>', html, re.S)
    if m_top:
        for li in re.findall(r"<li[^>]*>(.*?)</li>", m_top.group(1), re.S):
            nm = re.search(r'<span class="name">(.*?)</span>', li, re.S)
            if not nm:
                continue
            key = re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", nm.group(1)))).strip().lower()
            nums = [_parse_indian_num(x) for x in re.findall(r'<span class="number">(.*?)</span>', li, re.S)]
            top_ratios[key] = nums

    def _top(k: str, idx: int = 0) -> Optional[float]:
        arr = top_ratios.get(k) or []
        return arr[idx] if idx < len(arr) else None

    mcap_cr = _top("market cap")
    cur_px = _top("current price")
    hi_52 = _top("high / low", 0)
    lo_52 = _top("high / low", 1)
    pe = _top("stock p/e")
    book_val = _top("book value")
    div_yield = _top("dividend yield")
    roce = _top("roce")
    roe = _top("roe")
    pb = round(cur_px / book_val, 2) if (cur_px and book_val and book_val > 0) else None

    # 3. Compounded sales & profit growth tables
    def _extract_growth(title: str) -> Dict[str, Optional[float]]:
        out: Dict[str, Optional[float]] = {}
        gm = re.search(re.escape(title) + r".*?</table>", html, re.S)
        if gm:
            for k, v in re.findall(r"<tr>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>", gm.group(0), re.S):
                kk = re.sub(r"[:\s]+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", k))).strip().lower()
                out[kk] = _parse_indian_num(re.sub(r"<[^>]+>", "", v))
        return out

    sales_g = _extract_growth("Compounded Sales Growth")
    profit_g = _extract_growth("Compounded Profit Growth")
    rev_growth = sales_g.get("ttm") if sales_g.get("ttm") is not None else sales_g.get("3 years")
    earn_growth = profit_g.get("ttm") if profit_g.get("ttm") is not None else profit_g.get("3 years")

    # 4. Balance sheet (Debt / Equity) & Profit-Loss (OPM %, Profit Margin %)
    de_ratio: Optional[float] = None
    bs_m = re.search(r'id="balance-sheet".*?</section>', html, re.S)
    if bs_m:
        bs_rows = _extract_screener_table_rows(bs_m.group(0))
        eq_cap = _parse_indian_num((bs_rows.get("equity capital") or [""])[-1])
        reserves = _parse_indian_num((bs_rows.get("reserves") or [""])[-1])
        borrowings = _parse_indian_num((bs_rows.get("borrowings") or [""])[-1])
        if borrowings is not None and eq_cap is not None and reserves is not None:
            total_eq = eq_cap + reserves
            if total_eq > 0:
                de_ratio = round(borrowings / total_eq, 2)

    opm_pct: Optional[float] = None
    pm_pct: Optional[float] = None
    pl_m = re.search(r'id="profit-loss".*?</section>', html, re.S)
    if pl_m:
        pl_rows = _extract_screener_table_rows(pl_m.group(0))
        opm_vals = pl_rows.get("opm %") or pl_rows.get("financing margin %") or []
        if opm_vals:
            opm_pct = _parse_indian_num(opm_vals[-1])
        sales_vals = pl_rows.get("sales") or pl_rows.get("revenue") or []
        np_vals = pl_rows.get("net profit") or []
        if sales_vals and np_vals:
            s_last = _parse_indian_num(sales_vals[-1])
            np_last = _parse_indian_num(np_vals[-1])
            if s_last and s_last > 0 and np_last is not None:
                pm_pct = round((np_last / s_last) * 100.0, 2)

    # 5. Screener Pros & Cons
    pros: List[str] = []
    cons: List[str] = []
    pm_sec = re.search(r'<div class="pros">(.*?)</div>', html, re.S)
    if pm_sec:
        pros = [re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", x))).strip() for x in re.findall(r"<li[^>]*>(.*?)</li>", pm_sec.group(1), re.S)]
    cm_sec = re.search(r'<div class="cons">(.*?)</div>', html, re.S)
    if cm_sec:
        cons = [re.sub(r"\s+", " ", _html_lib.unescape(re.sub(r"<[^>]+>", "", x))).strip() for x in re.findall(r"<li[^>]*>(.*?)</li>", cm_sec.group(1), re.S)]

    result: Dict[str, Any] = {
        "symbol": sym,
        "name": name,
        "sector": sector,
        "industry": industry,
        "market_cap_cr": round(mcap_cr, 1) if mcap_cr is not None else None,
        "trailing_pe": round(pe, 2) if pe is not None else None,
        "forward_pe": None,
        "price_to_book": pb,
        "roe_pct": round(roe, 2) if roe is not None else None,
        "roce_pct": round(roce, 2) if roce is not None else None,
        "operating_margin_pct": round(opm_pct, 2) if opm_pct is not None else None,
        "profit_margin_pct": pm_pct,
        "revenue_growth_pct": round(rev_growth, 2) if rev_growth is not None else None,
        "earnings_growth_pct": round(earn_growth, 2) if earn_growth is not None else None,
        "sales_cagr_3y_pct": sales_g.get("3 years"),
        "sales_cagr_5y_pct": sales_g.get("5 years"),
        "profit_cagr_3y_pct": profit_g.get("3 years"),
        "profit_cagr_5y_pct": profit_g.get("5 years"),
        "debt_to_equity": de_ratio,
        "dividend_yield_pct": round(div_yield, 2) if div_yield is not None else None,
        "beta": None,
        "fifty_two_week_high": hi_52,
        "fifty_two_week_low": lo_52,
        "analyst_target_mean": None,
        "recommendation": "",
        "pros": pros[:5],
        "cons": cons[:5],
        "screener_url": used_url,
        "source": "screener.in",
    }

    if include_tables:
        q_m = re.search(r'id="quarters".*?</section>', html, re.S)
        sh_m = re.search(r'id="shareholding".*?</section>', html, re.S)
        result["quarterly_summary"] = {k: v[-4:] for k, v in list(_extract_screener_table_rows(q_m.group(0)).items())[:6]} if q_m else {}
        result["shareholding_summary"] = {k: v[-4:] for k, v in list(_extract_screener_table_rows(sh_m.group(0)).items())[:6]} if sh_m else {}

    _SCREENER_CACHE[cache_key] = (time.time(), dict(result))
    return result


def fetch_fundamentals(symbol: str, offline: bool = False) -> Dict[str, Any]:
    """Fetch live NSE fundamentals (valuation, profitability, growth, debt) via Screener.in primary, with Yahoo fallback."""
    if offline:
        return {
            "symbol": symbol,
            "name": symbol.replace(".NS", ""),
            "sector": "N/A (Offline Demo)",
            "market_cap_cr": 185000.0,
            "trailing_pe": 24.5,
            "forward_pe": 21.8,
            "price_to_book": 4.2,
            "roe_pct": 18.4,
            "roce_pct": 22.6,
            "operating_margin_pct": 21.2,
            "profit_margin_pct": 15.6,
            "revenue_growth_pct": 12.8,
            "earnings_growth_pct": 16.4,
            "debt_to_equity": 0.28,
            "dividend_yield_pct": 1.4,
            "beta": 0.92,
            "fifty_two_week_high": None,
            "fifty_two_week_low": None,
            "analyst_target_mean": None,
            "recommendation": "buy",
            "source": "offline_demo",
        }

    # 1. Primary: Screener.in (Indian-native, no login, no Yahoo rate-limit)
    screener_data = fetch_screener_fundamentals(symbol, include_tables=False)
    if screener_data:
        return screener_data

    # 2. Fallback: yfinance if installed, then zero-dependency Yahoo v10 quoteSummary
    try:
        import yfinance as yf  # type: ignore

        info = yf.Ticker(symbol).info or {}
        if info and (info.get("marketCap") or info.get("trailingPE") or info.get("shortName")):
            mcap = _safe_num(info.get("marketCap"))
            de_raw = _safe_num(info.get("debtToEquity"))
            return {
                "symbol": symbol,
                "name": str(info.get("shortName") or info.get("longName") or symbol.replace(".NS", "")),
                "sector": str(info.get("sector") or "Unknown"),
                "industry": str(info.get("industry") or ""),
                "market_cap_cr": round(mcap / 1e7, 1) if mcap else None,
                "trailing_pe": _safe_num(info.get("trailingPE")),
                "forward_pe": _safe_num(info.get("forwardPE")),
                "price_to_book": _safe_num(info.get("priceToBook")),
                "roe_pct": round(_safe_num(info.get("returnOnEquity")) * 100.0, 2) if _safe_num(info.get("returnOnEquity")) is not None else None,
                "operating_margin_pct": round(_safe_num(info.get("operatingMargins")) * 100.0, 2) if _safe_num(info.get("operatingMargins")) is not None else None,
                "profit_margin_pct": round(_safe_num(info.get("profitMargins")) * 100.0, 2) if _safe_num(info.get("profitMargins")) is not None else None,
                "revenue_growth_pct": round(_safe_num(info.get("revenueGrowth")) * 100.0, 2) if _safe_num(info.get("revenueGrowth")) is not None else None,
                "earnings_growth_pct": round(_safe_num(info.get("earningsGrowth")) * 100.0, 2) if _safe_num(info.get("earningsGrowth")) is not None else None,
                "debt_to_equity": round(de_raw / 100.0, 2) if (de_raw is not None and de_raw > 10) else de_raw,
                "dividend_yield_pct": round(_safe_num(info.get("dividendYield")) * 100.0, 2) if (_safe_num(info.get("dividendYield")) is not None and _safe_num(info.get("dividendYield")) < 1.0) else _safe_num(info.get("dividendYield")),
                "beta": _safe_num(info.get("beta")),
                "fifty_two_week_high": _safe_num(info.get("fiftyTwoWeekHigh")),
                "fifty_two_week_low": _safe_num(info.get("fiftyTwoWeekLow")),
                "analyst_target_mean": _safe_num(info.get("targetMeanPrice")),
                "recommendation": str(info.get("recommendationKey") or ""),
                "source": "yfinance",
            }
    except Exception:
        pass

    try:
        qs = urllib.parse.urlencode({"modules": "summaryDetail,financialData,defaultKeyStatistics,assetProfile,price"})
        url = f"https://query1.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(symbol)}?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        res = (payload.get("quoteSummary", {}).get("result") or [{}])[0]
        sd = res.get("summaryDetail", {})
        fd = res.get("financialData", {})
        ks = res.get("defaultKeyStatistics", {})
        ap = res.get("assetProfile", {})
        pr = res.get("price", {})
        mcap = _safe_num(pr.get("marketCap"))
        de_raw = _safe_num(fd.get("debtToEquity"))
        roe = _safe_num(fd.get("returnOnEquity"))
        opm = _safe_num(fd.get("operatingMargins"))
        pm = _safe_num(fd.get("profitMargins"))
        rg = _safe_num(fd.get("revenueGrowth"))
        eg = _safe_num(fd.get("earningsGrowth"))
        dy = _safe_num(sd.get("dividendYield"))
        return {
            "symbol": symbol,
            "name": str(pr.get("shortName") or symbol.replace(".NS", "")),
            "sector": str(ap.get("sector") or "Unknown"),
            "industry": str(ap.get("industry") or ""),
            "market_cap_cr": round(mcap / 1e7, 1) if mcap else None,
            "trailing_pe": _safe_num(sd.get("trailingPE")),
            "forward_pe": _safe_num(sd.get("forwardPE") or ks.get("forwardPE")),
            "price_to_book": _safe_num(ks.get("priceToBook")),
            "roe_pct": round(roe * 100.0, 2) if roe is not None else None,
            "operating_margin_pct": round(opm * 100.0, 2) if opm is not None else None,
            "profit_margin_pct": round(pm * 100.0, 2) if pm is not None else None,
            "revenue_growth_pct": round(rg * 100.0, 2) if rg is not None else None,
            "earnings_growth_pct": round(eg * 100.0, 2) if eg is not None else None,
            "debt_to_equity": round(de_raw / 100.0, 2) if (de_raw is not None and de_raw > 10) else de_raw,
            "dividend_yield_pct": round(dy * 100.0, 2) if dy is not None else None,
            "beta": _safe_num(sd.get("beta")),
            "fifty_two_week_high": _safe_num(sd.get("fiftyTwoWeekHigh")),
            "fifty_two_week_low": _safe_num(sd.get("fiftyTwoWeekLow")),
            "analyst_target_mean": _safe_num(fd.get("targetMeanPrice")),
            "recommendation": str(fd.get("recommendationKey") or ""),
            "source": "yahoo_v10",
        }
    except Exception:
        return {"symbol": symbol, "name": symbol.replace(".NS", ""), "sector": "Unknown", "source": "unavailable"}


def evaluate_flags(fundamentals: Dict[str, Any], mechanics: Optional[Dict[str, Any]], is_earnings_blackout: bool) -> Dict[str, List[str]]:
    """Compute deterministic green flags and red flags for rapid investment triage."""
    greens: List[str] = []
    reds: List[str] = []

    roe = fundamentals.get("roe_pct")
    if roe is not None:
        if roe >= 15.0:
            greens.append(f"Strong ROE ({roe:.1f}%)")
        elif roe < 8.0:
            reds.append(f"Weak ROE ({roe:.1f}%)")

    rg = fundamentals.get("revenue_growth_pct")
    if rg is not None:
        if rg >= 12.0:
            greens.append(f"Healthy Revenue Growth ({rg:+.1f}%)")
        elif rg < 0.0:
            reds.append(f"Shrinking Revenue ({rg:+.1f}%)")

    eg = fundamentals.get("earnings_growth_pct")
    if eg is not None:
        if eg >= 15.0:
            greens.append(f"Strong Earnings Growth ({eg:+.1f}%)")
        elif eg < -10.0:
            reds.append(f"Earnings Contraction ({eg:+.1f}%)")

    pe = fundamentals.get("trailing_pe")
    if pe is not None:
        if pe > 50.0:
            reds.append(f"Expensive Valuation (P/E {pe:.1f}x)")
        elif 0 < pe <= 22.0:
            greens.append(f"Reasonable Valuation (P/E {pe:.1f}x)")

    de = fundamentals.get("debt_to_equity")
    if de is not None:
        if de > 1.5:
            reds.append(f"Elevated Leverage (D/E {de:.2f})")
        elif de <= 0.4:
            greens.append(f"Low Debt (D/E {de:.2f})")

    if mechanics:
        if mechanics["ltp"] > mechanics["ema50"] > mechanics["ema100"]:
            greens.append("Secular Uptrend (LTP > EMA50 > EMA100)")
        elif mechanics["ltp"] < mechanics["ema100"]:
            reds.append("Below EMA100 Downtrend")
        if mechanics["rsi14"] >= 75.0:
            reds.append(f"Short-Term Overbought (RSI {mechanics['rsi14']:.0f})")
        if mechanics["rs_63d_pct"] >= 8.0:
            greens.append(f"Strong 3M Momentum ({mechanics['rs_63d_pct']:+.1f}%)")
        elif mechanics["rs_63d_pct"] <= -8.0:
            reds.append(f"Weak 3M Momentum ({mechanics['rs_63d_pct']:+.1f}%)")

    if is_earnings_blackout:
        reds.append("Imminent Earnings Blackout (<4 days)")

    return {"green_flags": greens, "red_flags": reds}


def build_deepdive_packet(
    raw_symbol: str,
    market_data: Dict[str, pd.DataFrame],
    open_positions: Dict[str, Dict[str, Any]],
    ecal: Optional[EarningsCalendar] = None,
    offline: bool = False,
) -> Dict[str, Any]:
    sym = normalize_nse_symbol(raw_symbol)
    df = market_data.get(sym)
    mech_obj = compute_ticker_mechanics(sym, df) if df is not None else None
    mech = mech_obj.to_dict() if mech_obj else None
    fund = fetch_fundamentals(sym, offline=offline)

    if df is not None and len(df) >= 20:
        hi52 = round(float(df["High"].tail(252).max()), 2)
        lo52 = round(float(df["Low"].tail(252).min()), 2)
        if not fund.get("fifty_two_week_high"):
            fund["fifty_two_week_high"] = hi52
        if not fund.get("fifty_two_week_low"):
            fund["fifty_two_week_low"] = lo52
        if mech and hi52 > 0:
            fund["pct_from_52w_high"] = round(((mech["ltp"] - hi52) / hi52) * 100.0, 2)

    is_blk, days_e, eb_note = ecal.check_blackout(sym) if ecal else (False, None, "Earnings check unavailable")
    headlines = [] if offline else fetch_yahoo_news_headlines(sym, max_items=5)
    flags = evaluate_flags(fund, mech, is_blk)

    # Compute correlation with open holdings
    max_corr = None
    if df is not None and len(df) >= 20 and open_positions:
        cand_ret = df["Close"].pct_change().dropna().tail(63)
        for held in open_positions:
            if held == sym or held not in market_data:
                continue
            h_ret = market_data[held]["Close"].pct_change().dropna().tail(63)
            aligned = pd.concat([cand_ret, h_ret], axis=1).dropna()
            if len(aligned) >= 15:
                c = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
                if pd.notna(c):
                    max_corr = c if max_corr is None else max(max_corr, c)

    earnings_dict = {"blackout": is_blk, "days_to_earnings": days_e, "note": eb_note}
    from src.institutional_research import compute_auto_stock_intelligence

    institutional = compute_auto_stock_intelligence(
        symbol=sym,
        df=df,
        fund=fund,
        nifty_df=market_data.get("NIFTYBEES.NS"),
        earnings_info=earnings_dict,
        open_positions=open_positions,
    )

    return {
        "symbol": sym,
        "mechanics": mech,
        "fundamentals": fund,
        "earnings": earnings_dict,
        "flags": flags,
        "portfolio_fit": {
            "currently_held": sym in open_positions,
            "position": open_positions.get(sym),
            "max_corr_with_open": round(max_corr, 2) if max_corr is not None else None,
        },
        "institutional": institutional,
        "headlines": headlines,
    }


def run_deepdive_turn(
    packet: Dict[str, Any],
    user_message: str,
    history: List[Dict[str, str]],
    brain: LocalLLMBrain,
) -> str:
    """Execute one turn of multi-turn investment discussion grounded in the live ticker packet."""
    sym = packet["symbol"]
    if not brain.enabled:
        m = packet.get("mechanics") or {}
        f = packet.get("fundamentals") or {}
        g = ", ".join(packet["flags"]["green_flags"]) or "None"
        r = ", ".join(packet["flags"]["red_flags"]) or "None"
        return (
            f"Deterministic Investment Brief for {sym} (AI Analyst offline):\n"
            f"• Price: ₹{m.get('ltp', 'N/A')} (3M RS {m.get('rs_63d_pct', 'N/A')}%, RSI {m.get('rsi14', 'N/A')}) | "
            f"P/E: {f.get('trailing_pe', 'N/A')} | ROE: {f.get('roe_pct', 'N/A')}% | Rev Growth: {f.get('revenue_growth_pct', 'N/A')}% | D/E: {f.get('debt_to_equity', 'N/A')}\n"
            f"• Green Flags: {g}\n"
            f"• Red Flags: {r}\n"
            f"• Earnings: {packet['earnings']['note']}\n"
            f"Configure an AI Analyst provider in Settings (Local AI Server, OpenAI, Claude, Grok, or Gemini) for full interactive Bull/Bear discussion on '{user_message}'."
        )

    sys_msg = (
        "You are an institutional Indian NSE equity research analyst and personal financial advisor having a live "
        "multi-turn investment discussion with the capital owner. Ground EVERY figure strictly in the provided JSON "
        "packet (never invent financials or prices). The packet automatically includes verified institutional signals "
        "under `institutional` (Intrinsic DCF value & verdict, Systematic Quant multi-timeframe technical rating "
        "& LIMIT entry/SL/target/R:R, Pre-Earnings stance & implied move, Statistical Quant seasonality/regime edge, "
        "and Fundamental moat & 1-10 risk score). Automatically weave these institutional insights into your analysis "
        "without asking the user to run separate tools. When asked for an initial deep dive, structure concisely into: "
        "1) Business, Moat & Profitability Outlook, 2) DCF Valuation & Technical Trade Plan (Entry/SL/Target/R:R), "
        "3) Earnings Catalyst, Quant Edge & Red Flags, 4) Clear Verdict (Accumulate / Wait for Pullback / Avoid) with "
        "a concrete invalidation level. For follow-up questions, answer directly and specifically in plain English."
    )
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": f"LIVE TICKER PACKET ({sym}):\n{json.dumps(packet, default=str)}"},
        {"role": "assistant", "content": f"Understood. I have the live technical, fundamental, earnings, news, and portfolio-fit data for {sym}. Ready for your question."},
    ]
    for h in history[-8:]:
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": user_message})

    try:
        return brain._chat(messages).strip()
    except Exception as exc:
        return f"Local Bionic LLM unavailable ({exc}). Deterministic flags — Greens: {packet['flags']['green_flags']} | Reds: {packet['flags']['red_flags']}"


def compare_tickers(
    raw_symbols: List[str],
    market_data: Dict[str, pd.DataFrame],
    open_positions: Dict[str, Dict[str, Any]],
    ecal: Optional[EarningsCalendar],
    brain: LocalLLMBrain,
    offline: bool = False,
) -> Dict[str, Any]:
    """Compare 2-4 NSE tickers side-by-side on fundamentals, momentum, risk, and quality flags."""
    syms = [normalize_nse_symbol(s) for s in raw_symbols if normalize_nse_symbol(s)]
    syms = list(dict.fromkeys(syms))[:4]
    rows: List[Dict[str, Any]] = []

    for sym in syms:
        pkt = build_deepdive_packet(sym, market_data, open_positions, ecal=ecal, offline=offline)
        m = pkt.get("mechanics") or {}
        f = pkt.get("fundamentals") or {}
        inst = pkt.get("institutional") or {}
        dcf = inst.get("dcf") or {}
        cit = inst.get("citadel") or {}
        gs = inst.get("goldman") or {}
        jpm = inst.get("jpmorgan") or {}
        score = len(pkt["flags"]["green_flags"]) * 2 - len(pkt["flags"]["red_flags"]) * 2
        if m.get("rs_63d_pct") is not None:
            score += 1 if m["rs_63d_pct"] > 5 else (-1 if m["rs_63d_pct"] < -5 else 0)
        conv = inst.get("conviction_score")
        if conv is not None:
            score = round(score + (conv - 5.0), 1)
        rows.append({
            "symbol": sym,
            "ltp": m.get("ltp"),
            "day_change_pct": m.get("day_change_pct"),
            "rs_63d_pct": m.get("rs_63d_pct"),
            "rsi14": m.get("rsi14"),
            "trend": "UPTREND" if (m and m["ltp"] > m["ema50"] > m["ema100"]) else ("MIXED" if (m and m["ltp"] > m["ema100"]) else "WEAK"),
            "trailing_pe": f.get("trailing_pe"),
            "roe_pct": f.get("roe_pct"),
            "revenue_growth_pct": f.get("revenue_growth_pct"),
            "debt_to_equity": f.get("debt_to_equity"),
            "dcf_iv": dcf.get("intrinsic_value"),
            "dcf_upside_pct": dcf.get("upside_pct"),
            "dcf_verdict": dcf.get("verdict"),
            "moat": gs.get("moat"),
            "risk_score": gs.get("risk_score"),
            "citadel_rating": cit.get("rating"),
            "rr_ratio": cit.get("rr_ratio"),
            "earnings_play": jpm.get("best_play"),
            "conviction_score": conv,
            "conviction_label": inst.get("conviction_label"),
            "green_flags": pkt["flags"]["green_flags"],
            "red_flags": pkt["flags"]["red_flags"],
            "composite_score": score,
        })

    rows.sort(key=lambda r: r["composite_score"], reverse=True)
    leader = rows[0]["symbol"] if rows else ""

    if brain.enabled and len(rows) >= 2:
        verdict = brain.answer_advisor_query(
            f"Compare {', '.join(syms)} head-to-head and state which one is the strongest risk-adjusted NSE investment right now and why.",
            {"comparison_rows": rows},
        )
    else:
        verdict = (
            f"Deterministic leader: {leader} (highest combined trend, momentum, profitability, and low-red-flag score)."
            if leader
            else "Provide at least 2 NSE symbols to compare."
        )

    return {"symbols": syms, "leader": leader, "rows": rows, "verdict": verdict}
