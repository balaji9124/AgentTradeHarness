"""Zero-dependency Official Tickertape MCP client (OAuth 2.1 + PKCE + Streamable HTTP JSON-RPC 2.0)."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

TICKERTAPE_MCP_URL = "https://mcp.tickertape.in/mcp"
TICKERTAPE_AUTH_BASE = "https://auth.api.tickertape.in"
TICKERTAPE_AUTHORIZE_URL = f"{TICKERTAPE_AUTH_BASE}/oauth/authorize"
TICKERTAPE_TOKEN_URL = f"{TICKERTAPE_AUTH_BASE}/oauth/token"
TICKERTAPE_REGISTER_URL = f"{TICKERTAPE_AUTH_BASE}/oauth/register"
TICKERTAPE_SCOPES = "market_data portfolio"  # Read-only scopes; never request trade scope

from src.secure_store import (
    TICKERTAPE_PORTFOLIO_NAME,
    TICKERTAPE_SESSION_NAME,
    atomic_write_json,
    delete_secret_file,
    resolve_secret_path,
    safe_read_json,
)

DEFAULT_TT_SESSION_FILE = "state/.tickertape_mcp_session.json"
DEFAULT_TT_PORTFOLIO_FILE = "state/tickertape_portfolio.json"
USER_AGENT = "NSE-Advisor-Pro/1.0"

# Ephemeral in-memory PKCE state keyed by OAuth `state` nonce
_PENDING_OAUTH: Dict[str, Dict[str, Any]] = {}

# Official Tickertape MCP read-only portfolio holdings tools (exact whitelist)
_OFFICIAL_PORTFOLIO_HOLDING_TOOLS = (
    "pf_stocks_holdings_read",
    "pf_stocks_performance_detail_read",
    "pf_mf_performance_detail_read",
    "pf_useq_holdings_read",
    "pf_useq_performance_detail_read",
    "pf_gold_holdings_read",
    "pf_portfolio_value_summary_read",
)
_SUMMARY_ONLY_TOOLS = frozenset({"pf_portfolio_value_summary_read"})

# Fallback tool-name filters for mock / custom MCP servers
_PORTFOLIO_TOOL_KEYWORDS = (
    "portfolio",
    "holding",
    "position",
    "mutual",
    "equity",
    "gold",
)
_WRITE_TOOL_BLOCKLIST = (
    "place",
    "order",
    "buy",
    "sell",
    "cancel",
    "trade",
    "modify",
    "delete",
    "remove",
    "execute",
    "create",
    "update",
    "write",
    "manage",
    "screen",
    "deal",
    "watchlist",
    "wl_",
    "news",
    "index",
    "overlap",
    "forecast",
    "redflag",
    "contribution",
    "diversification",
    "composition",
    "allocation",
    "geography",
    "sector",
    "marketcap",
)
_SKIP_CONTAINER_KEYS = frozenset({
    "bysector",
    "bymarketcap",
    "breakdown",
    "summary",
    "totals",
    "allocation",
    "errors",
})


def generate_pkce_pair() -> Tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _normalize_nse_symbol(raw: str) -> str:
    s = str(raw or "").strip().upper()
    s = re.sub(r"^(NSE:|BSE:|BOM:)", "", s)
    s = s.replace(".BO", "").replace(".NS", "").strip()
    s = re.sub(r"[^A-Z0-9&-]", "", s)
    return f"{s}.NS" if s else ""


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[,₹$%\s]", "", str(val).strip())
    try:
        return float(s)
    except Exception:
        return default


def _parse_sse_or_json(raw_text: str) -> Dict[str, Any]:
    """Parse either direct JSON or MCP Streamable HTTP SSE (`data: {...}`) payload."""
    txt = (raw_text or "").strip()
    if not txt:
        return {}
    if txt.startswith("{") or txt.startswith("["):
        try:
            obj = json.loads(txt)
            return obj if isinstance(obj, dict) else {"result": obj}
        except Exception:
            pass
    # Parse SSE lines; return the last valid JSON-RPC message with result or error
    last_obj: Dict[str, Any] = {}
    for line in txt.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
            if isinstance(obj, dict):
                last_obj = obj
                if "result" in obj or "error" in obj:
                    return obj
        except Exception:
            continue
    return last_obj


class TickertapeMCPClient:
    """Native OAuth 2.1 + PKCE + Streamable HTTP client for Official Tickertape MCP."""

    def __init__(
        self,
        base_dir: Path,
        mcp_url: str = TICKERTAPE_MCP_URL,
        http_fn: Optional[Callable[..., Tuple[int, Dict[str, str], str]]] = None,
        timeout_sec: float = 20.0,
    ):
        self.base_dir = Path(base_dir)
        self.mcp_url = mcp_url
        self.timeout_sec = float(timeout_sec)
        self._http_fn = http_fn
        self._mcp_session_id: Optional[str] = None
        self._rpc_id = 0

    @property
    def session_path(self) -> Path:
        return resolve_secret_path(
            TICKERTAPE_SESSION_NAME,
            base_dir=self.base_dir,
            legacy_rel=DEFAULT_TT_SESSION_FILE,
        )

    @property
    def portfolio_path(self) -> Path:
        return resolve_secret_path(
            TICKERTAPE_PORTFOLIO_NAME,
            base_dir=self.base_dir,
            legacy_rel=DEFAULT_TT_PORTFOLIO_FILE,
        )

    def _http(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        body: Optional[bytes] = None,
    ) -> Tuple[int, Dict[str, str], str]:
        if self._http_fn is not None:
            return self._http_fn(url, method=method, headers=headers or {}, body=body)
        req_headers = {"User-Agent": USER_AGENT, **(headers or {})}
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return exc.code, resp_headers, exc.read().decode("utf-8", errors="replace")

    def load_session(self) -> Dict[str, Any]:
        data = safe_read_json(self.session_path, default={})
        return data if isinstance(data, dict) else {}

    def save_session(self, data: Dict[str, Any]) -> None:
        atomic_write_json(self.session_path, data)

    def disconnect(self) -> None:
        delete_secret_file(self.session_path)
        self._mcp_session_id = None

    def is_connected(self) -> bool:
        sess = self.load_session()
        return bool(sess.get("access_token") or sess.get("refresh_token"))

    def get_status(self) -> Dict[str, Any]:
        sess = self.load_session()
        snap = self.load_portfolio_snapshot()
        return {
            "connected": bool(sess.get("access_token") or sess.get("refresh_token")),
            "connected_at": sess.get("connected_at"),
            "expires_at": sess.get("expires_at"),
            "scope": sess.get("scope", TICKERTAPE_SCOPES),
            "discovered_tools": sess.get("discovered_tools", []),
            "has_portfolio_snapshot": bool(snap),
            "last_synced_at": snap.get("synced_at") if snap else None,
            "portfolio_source": snap.get("source") if snap else None,
            "holdings_count": snap.get("totals", {}).get("holdings_count", 0) if snap else 0,
            "mcp_url": self.mcp_url,
        }

    # --- OAuth 2.1 + PKCE ---

    def _register_client(self, redirect_uri: str) -> str:
        # Reuse existing client_id if registered for the exact same redirect_uri
        sess = self.load_session()
        if sess.get("client_id") and sess.get("redirect_uri") == redirect_uri:
            return str(sess["client_id"])

        payload = {
            "client_name": "NSE Advisor Pro",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
        status, _, raw = self._http(
            TICKERTAPE_REGISTER_URL,
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            body=json.dumps(payload).encode("utf-8"),
        )
        if status not in (200, 201):
            raise RuntimeError(f"Tickertape OAuth client registration failed (HTTP {status}): {raw[:240]}")
        res = json.loads(raw)
        cid = str(res.get("client_id", "")).strip()
        if not cid:
            raise RuntimeError("Tickertape OAuth registration response missing client_id.")
        return cid

    def start_oauth_flow(self, redirect_uri: str) -> Dict[str, Any]:
        client_id = self._register_client(redirect_uri)
        verifier, challenge = generate_pkce_pair()
        state = secrets.token_urlsafe(24)
        _PENDING_OAUTH[state] = {
            "code_verifier": verifier,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "created_at": time.time(),
        }
        # Prune stale pending flows older than 15 minutes
        cutoff = time.time() - 900
        for k in [k for k, v in _PENDING_OAUTH.items() if v.get("created_at", 0) < cutoff]:
            _PENDING_OAUTH.pop(k, None)

        params = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": TICKERTAPE_SCOPES,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": self.mcp_url,
            }
        )
        return {
            "ok": True,
            "auth_url": f"{TICKERTAPE_AUTHORIZE_URL}?{params}",
            "state": state,
            "redirect_uri": redirect_uri,
        }

    def complete_oauth_callback(self, code: str, state: str) -> Dict[str, Any]:
        pending = _PENDING_OAUTH.pop(state, None)
        if not pending:
            return {"ok": False, "error": "OAuth state expired or invalid. Please click Connect Tickertape MCP again."}
        form = urllib.parse.urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": pending["redirect_uri"],
                "client_id": pending["client_id"],
                "code_verifier": pending["code_verifier"],
                "resource": self.mcp_url,
            }
        ).encode("utf-8")
        status, _, raw = self._http(
            TICKERTAPE_TOKEN_URL,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            body=form,
        )
        if status != 200:
            return {"ok": False, "error": f"Token exchange failed (HTTP {status}): {raw[:240]}"}
        tok = json.loads(raw)
        access_token = str(tok.get("access_token", "")).strip()
        if not access_token:
            return {"ok": False, "error": "Token response missing access_token."}
        expires_in = int(tok.get("expires_in", 3600) or 3600)
        sess = {
            "client_id": pending["client_id"],
            "redirect_uri": pending["redirect_uri"],
            "access_token": access_token,
            "refresh_token": str(tok.get("refresh_token", "")).strip(),
            "token_type": str(tok.get("token_type", "Bearer")),
            "scope": str(tok.get("scope", TICKERTAPE_SCOPES)),
            "expires_at": int(time.time() + expires_in - 60),
            "connected_at": datetime.now(timezone.utc).isoformat(),
            "discovered_tools": [],
        }
        self.save_session(sess)
        return {"ok": True, "message": "Tickertape MCP connected successfully!"}

    def _ensure_valid_token(self) -> str:
        sess = self.load_session()
        tok = str(sess.get("access_token", "")).strip()
        exp = int(sess.get("expires_at", 0) or 0)
        if tok and (exp == 0 or time.time() < exp):
            return tok
        refresh = str(sess.get("refresh_token", "")).strip()
        cid = str(sess.get("client_id", "")).strip()
        if not refresh or not cid:
            if tok:
                return tok
            raise RuntimeError("Tickertape MCP is not connected. Click 'Connect Tickertape MCP' first.")
        form = urllib.parse.urlencode(
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": cid,
                "resource": self.mcp_url,
            }
        ).encode("utf-8")
        status, _, raw = self._http(
            TICKERTAPE_TOKEN_URL,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            body=form,
        )
        if status != 200:
            raise RuntimeError(f"Tickertape token refresh failed (HTTP {status}). Please reconnect Tickertape MCP.")
        new_tok = json.loads(raw)
        sess["access_token"] = str(new_tok.get("access_token", "")).strip()
        if new_tok.get("refresh_token"):
            sess["refresh_token"] = str(new_tok["refresh_token"]).strip()
        expires_in = int(new_tok.get("expires_in", 3600) or 3600)
        sess["expires_at"] = int(time.time() + expires_in - 60)
        self.save_session(sess)
        return sess["access_token"]

    # --- Streamable HTTP MCP JSON-RPC 2.0 ---

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None, is_notification: bool = False) -> Dict[str, Any]:
        token = self._ensure_valid_token()
        self._rpc_id += 1
        body_obj: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not is_notification:
            body_obj["id"] = self._rpc_id
        if params is not None:
            body_obj["params"] = params

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._mcp_session_id:
            headers["Mcp-Session-Id"] = self._mcp_session_id

        status, resp_headers, raw = self._http(
            self.mcp_url,
            method="POST",
            headers=headers,
            body=json.dumps(body_obj).encode("utf-8"),
        )
        if resp_headers.get("mcp-session-id"):
            self._mcp_session_id = resp_headers["mcp-session-id"]
        if status == 401:
            # Force refresh once
            sess = self.load_session()
            sess["expires_at"] = 1
            self.save_session(sess)
            token = self._ensure_valid_token()
            headers["Authorization"] = f"Bearer {token}"
            status, resp_headers, raw = self._http(
                self.mcp_url,
                method="POST",
                headers=headers,
                body=json.dumps(body_obj).encode("utf-8"),
            )
            if resp_headers.get("mcp-session-id"):
                self._mcp_session_id = resp_headers["mcp-session-id"]

        if is_notification and status in (200, 202, 204):
            return {"ok": True}
        if status not in (200, 202):
            raise RuntimeError(f"Tickertape MCP {method} failed (HTTP {status}): {raw[:240]}")
        parsed = _parse_sse_or_json(raw)
        if "error" in parsed:
            raise RuntimeError(f"Tickertape MCP error on {method}: {parsed['error']}")
        return parsed.get("result", parsed)

    def _ensure_initialized(self) -> None:
        if self._mcp_session_id:
            return
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "nse-advisor-pro", "version": "1.0.0"},
            },
        )
        try:
            self._rpc("notifications/initialized", {}, is_notification=True)
        except Exception:
            pass

    def discover_tools(self) -> List[Dict[str, Any]]:
        self._ensure_initialized()
        res = self._rpc("tools/list", {})
        tools = res.get("tools", []) if isinstance(res, dict) else []
        sess = self.load_session()
        if sess:
            sess["discovered_tools"] = [t.get("name", "") for t in tools if isinstance(t, dict)]
            self.save_session(sess)
        return tools

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        self._ensure_initialized()
        res = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        # Unwrap standard MCP content blocks
        if isinstance(res, dict) and isinstance(res.get("content"), list):
            parts = []
            for blk in res["content"]:
                if isinstance(blk, dict) and blk.get("type") == "text":
                    txt = str(blk.get("text", "")).strip()
                    try:
                        parts.append(json.loads(txt))
                    except Exception:
                        parts.append(txt)
                else:
                    parts.append(blk)
            return parts[0] if len(parts) == 1 else parts
        return res

    def fetch_complete_portfolio(self) -> Dict[str, Any]:
        """Discover and invoke read-only Tickertape MCP portfolio tools and normalize into a unified snapshot."""
        tools = self.discover_tools()
        tools_by_name = {
            str(t.get("name", "")).strip(): t
            for t in tools
            if isinstance(t, dict) and str(t.get("name", "")).strip()
        }
        official_hits = [tools_by_name[n] for n in _OFFICIAL_PORTFOLIO_HOLDING_TOOLS if n in tools_by_name]
        if official_hits:
            candidate_tools = official_hits
        else:
            candidate_tools = []
            for name, t in tools_by_name.items():
                lname = name.lower()
                if any(bad in lname for bad in _WRITE_TOOL_BLOCKLIST):
                    continue
                if any(kw in lname for kw in _PORTFOLIO_TOOL_KEYWORDS):
                    candidate_tools.append(t)

        raw_outputs: Dict[str, Any] = {}
        errors: List[str] = []
        for t in candidate_tools:
            tname = str(t.get("name", ""))
            # Only auto-call tools that have no required params (or optional params only)
            schema = t.get("inputSchema") or {}
            req_fields = schema.get("required") or []
            args: Dict[str, Any] = {}
            if req_fields:
                # Try sensible defaults for common enum/assetType params; skip ticker-specific tools
                props = schema.get("properties") or {}
                skip = False
                for rf in req_fields:
                    pinfo = props.get(rf) or {}
                    if "enum" in pinfo and pinfo["enum"]:
                        args[rf] = pinfo["enum"][0]
                    elif "default" in pinfo:
                        args[rf] = pinfo["default"]
                    else:
                        skip = True
                        break
                if skip:
                    continue
            try:
                raw_outputs[tname] = self.call_tool(tname, args)
            except Exception as exc:
                errors.append(f"{tname}: {exc}")

        snapshot = normalize_tickertape_payloads(
            raw_outputs,
            discovered_tools=[t.get("name", "") for t in tools if isinstance(t, dict)],
            errors=errors,
            source="tickertape_mcp",
        )
        self.save_portfolio_snapshot(snapshot)
        return snapshot

    def save_portfolio_snapshot(self, snapshot: Dict[str, Any]) -> None:
        atomic_write_json(self.portfolio_path, snapshot)

    def load_portfolio_snapshot(self) -> Optional[Dict[str, Any]]:
        data = safe_read_json(self.portfolio_path, default=None)
        return data if isinstance(data, dict) else None


# --- Payload Normalization & CSV Holdings Importer ---

def _extract_holding_lists(obj: Any, bucket: List[Dict[str, Any]], depth: int = 0) -> None:
    """Recursively collect dict rows that look like portfolio holdings from arbitrary Tickertape MCP JSON."""
    if depth > 6 or obj is None:
        return
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                keys_l = {str(k).lower() for k in item.keys()}
                # Heuristic: a holding row has a symbol/name/ticker AND a qty/value/invested/price field
                has_id = bool(keys_l & {"symbol", "ticker", "tradingsymbol", "sid", "name", "stock", "scheme_name", "fund_name", "isin"})
                has_num = bool(
                    keys_l
                    & {
                        "qty",
                        "quantity",
                        "units",
                        "shares",
                        "current_value",
                        "currentvalue",
                        "market_value",
                        "marketvalue",
                        "invested",
                        "invested_value",
                        "investedvalue",
                        "avg_price",
                        "avgprice",
                        "average_price",
                        "ltp",
                        "price",
                        "value",
                    }
                )
                if has_id and has_num:
                    bucket.append(item)
                else:
                    _extract_holding_lists(item, bucket, depth + 1)
            else:
                _extract_holding_lists(item, bucket, depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower().replace("_", "") in _SKIP_CONTAINER_KEYS:
                continue
            _extract_holding_lists(v, bucket, depth + 1)


def _get_ci(row: Dict[str, Any], *names: str) -> Any:
    low = {str(k).lower().replace(" ", "").replace("_", ""): v for k, v in row.items()}
    for n in names:
        key = n.lower().replace(" ", "").replace("_", "")
        if key in low and low[key] not in (None, ""):
            return low[key]
    return None


def normalize_tickertape_payloads(
    raw_outputs: Dict[str, Any],
    discovered_tools: Optional[List[str]] = None,
    errors: Optional[List[str]] = None,
    source: str = "tickertape_mcp",
) -> Dict[str, Any]:
    """Normalize heterogeneous Tickertape MCP tool outputs into a clean complete-portfolio snapshot."""
    rows: List[Dict[str, Any]] = []
    official_summary: Optional[Dict[str, Any]] = None
    gold_other: List[Dict[str, Any]] = []

    for tool_name, payload in raw_outputs.items():
        if payload is None or isinstance(payload, str):
            continue
        if tool_name in _SUMMARY_ONLY_TOOLS:
            if isinstance(payload, dict):
                official_summary = {
                    "total_invested_inr": round(_safe_float(payload.get("totalInvested"), 0.0), 2),
                    "total_current_inr": round(_safe_float(payload.get("totalCurrent"), 0.0), 2),
                    "total_pnl_inr": round(_safe_float(payload.get("totalPnl"), 0.0), 2),
                    "total_pnl_pct": round(_safe_float(payload.get("totalReturnPct"), 0.0), 2),
                }
            continue
        if tool_name == "pf_gold_holdings_read" and isinstance(payload, dict):
            grams = _safe_float(payload.get("gramsHeld"), 0.0)
            cur_g = _safe_float(payload.get("currentValue"), 0.0)
            inv_g = _safe_float(payload.get("investedValue"), 0.0)
            if payload.get("available") and (grams > 0 or cur_g > 0):
                pnl_g = _safe_float(payload.get("pnl"), cur_g - inv_g)
                pct_g = _safe_float(payload.get("returnPct"), ((cur_g - inv_g) / inv_g * 100.0) if inv_g > 0 else 0.0)
                gold_other.append(
                    {
                        "name": "Digital Gold (Tickertape)",
                        "asset_class": "Gold / Fixed Income",
                        "qty": round(grams, 4),
                        "invested_inr": round(inv_g, 2),
                        "current_value_inr": round(cur_g, 2),
                        "pnl_inr": round(pnl_g, 2),
                        "pnl_pct": round(pct_g, 2),
                    }
                )
            continue

        found: List[Dict[str, Any]] = []
        _extract_holding_lists(payload, found)
        for r in found:
            r_copy = dict(r)
            r_copy.setdefault("_source_tool", tool_name)
            rows.append(r_copy)

    # Merge complementary tool rows (e.g. pf_stocks_holdings_read + pf_stocks_performance_detail_read)
    merged_rows: List[Dict[str, Any]] = []
    by_merge_key: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        sid = str(_get_ci(r, "sid", "isin") or "").strip().upper()
        raw_sym = str(_get_ci(r, "ticker", "symbol", "tradingsymbol", "stock_symbol", "nse_symbol") or "").strip().upper()
        name = str(_get_ci(r, "name", "company_name", "scheme_name", "fund_name", "stock", "title") or raw_sym).strip()
        src_tool = str(r.get("_source_tool") or "").lower()
        asset_hint = "mf" if ("mf" in src_tool or "mutual" in src_tool) else ("us" if "useq" in src_tool else ("gold" if "gold" in src_tool else "eq"))
        mkey = f"{asset_hint}:{sid or raw_sym or name.upper()}"
        if mkey in by_merge_key:
            existing = by_merge_key[mkey]
            for k, v in r.items():
                if k == "_source_tool":
                    continue
                if v not in (None, "", 0, 0.0) and existing.get(k) in (None, "", 0, 0.0, "Unknown"):
                    existing[k] = v
                elif k not in existing and v not in (None, ""):
                    existing[k] = v
        else:
            rec = dict(r)
            by_merge_key[mkey] = rec
            merged_rows.append(rec)

    indian_equities: List[Dict[str, Any]] = []
    mutual_funds: List[Dict[str, Any]] = []
    us_equities: List[Dict[str, Any]] = []

    seen_keys = set()
    for r in merged_rows:
        raw_sym = str(_get_ci(r, "ticker", "symbol", "tradingsymbol", "stock_symbol", "nse_symbol") or "").strip()
        name = str(_get_ci(r, "name", "company_name", "scheme_name", "fund_name", "stock", "title") or raw_sym).strip()
        asset_raw = str(_get_ci(r, "asset_class", "assetType", "type", "category", "instrument_type", "_source_tool") or "").lower()
        exchange = str(_get_ci(r, "exchange", "market", "country") or "").upper()
        currency = str(_get_ci(r, "currency") or "INR").upper()

        qty = _safe_float(_get_ci(r, "quantity", "qty", "units", "shares"), 0.0)
        avg_price = _safe_float(_get_ci(r, "avg_price", "average_price", "buy_price", "avg_cost", "avgCost", "cost_price"), 0.0)
        ltp = _safe_float(_get_ci(r, "ltp", "last_price", "current_price", "nav", "price", "close"), 0.0)
        invested = _safe_float(_get_ci(r, "invested_value", "invested", "invested_amount", "cost_value", "buy_value"), 0.0)
        current_val = _safe_float(_get_ci(r, "current_value", "market_value", "value", "present_value"), 0.0)
        if invested <= 0 and qty > 0 and avg_price > 0:
            invested = round(qty * avg_price, 2)
        if current_val <= 0 and qty > 0 and ltp > 0:
            current_val = round(qty * ltp, 2)
        if current_val <= 0 and invested > 0:
            current_val = invested
        if avg_price <= 0 and qty > 0 and invested > 0:
            avg_price = round(invested / qty, 2)
        if ltp <= 0 and qty > 0 and current_val > 0:
            ltp = round(current_val / qty, 2)

        pnl = _safe_float(_get_ci(r, "pnl", "unrealized_pnl", "returns", "gain", "profit_loss"), current_val - invested)
        pnl_pct = _safe_float(
            _get_ci(r, "pnl_pct", "returns_pct", "return_pct", "gain_pct", "change_pct"),
            ((current_val - invested) / invested * 100.0) if invested > 0 else 0.0,
        )
        sector = str(_get_ci(r, "sector", "sub_sector", "industry") or "Unknown").strip()

        if qty <= 0 and current_val <= 0 and invested <= 0:
            continue

        dedup_key = (raw_sym.upper() or name.upper(), round(qty, 4), round(current_val, 1))
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        is_mf = any(k in asset_raw for k in ("mutual", "mf", "fund", "sip")) or (
            not raw_sym and any(w in name.lower() for w in ("fund", "direct", "growth", "idcw", "elss"))
        )
        is_gold = any(k in asset_raw for k in ("gold", "sgb", "commodity", "bond", "fd")) or "sovereign gold" in name.lower()
        is_us = currency == "USD" or exchange in ("NASDAQ", "NYSE", "US", "AMEX") or "useq" in asset_raw or "us_" in asset_raw or "us stock" in asset_raw

        if is_mf:
            mutual_funds.append(
                {
                    "name": name or "Mutual Fund",
                    "category": sector if sector != "Unknown" else "Mutual Fund",
                    "units": round(qty, 4),
                    "invested_inr": round(invested, 2),
                    "current_value_inr": round(current_val, 2),
                    "pnl_inr": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                }
            )
        elif is_gold:
            gold_other.append(
                {
                    "name": name or raw_sym or "Gold / Other",
                    "asset_class": "Gold / Fixed Income",
                    "qty": round(qty, 4),
                    "invested_inr": round(invested, 2),
                    "current_value_inr": round(current_val, 2),
                    "pnl_inr": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                }
            )
        elif is_us:
            us_equities.append(
                {
                    "symbol": raw_sym.upper() or name.upper()[:8],
                    "name": name,
                    "qty": round(qty, 4),
                    "avg_price": round(avg_price, 2),
                    "ltp": round(ltp, 2),
                    "invested_inr": round(invested * (84.0 if currency == "USD" else 1.0), 2),
                    "current_value_inr": round(current_val * (84.0 if currency == "USD" else 1.0), 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "currency": currency,
                }
            )
        else:
            nse_sym = _normalize_nse_symbol(raw_sym or name)
            if not nse_sym:
                continue
            indian_equities.append(
                {
                    "symbol": nse_sym.replace(".NS", ""),
                    "nse_symbol": nse_sym,
                    "name": name or nse_sym.replace(".NS", ""),
                    "qty": round(qty, 4),
                    "avg_price": round(avg_price, 2),
                    "ltp": round(ltp, 2),
                    "invested_inr": round(invested, 2),
                    "current_value_inr": round(current_val, 2),
                    "pnl_inr": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "sector": sector,
                    "asset_class": "Indian Equity",
                }
            )

    eq_val = sum(x["current_value_inr"] for x in indian_equities)
    mf_val = sum(x["current_value_inr"] for x in mutual_funds)
    us_val = sum(x["current_value_inr"] for x in us_equities)
    gd_val = sum(x["current_value_inr"] for x in gold_other)
    total_cur = round(eq_val + mf_val + us_val + gd_val, 2)
    total_inv = round(
        sum(x["invested_inr"] for x in indian_equities)
        + sum(x["invested_inr"] for x in mutual_funds)
        + sum(x["invested_inr"] for x in us_equities)
        + sum(x["invested_inr"] for x in gold_other),
        2,
    )
    total_pnl = round(total_cur - total_inv, 2)
    total_pnl_pct = round((total_pnl / total_inv * 100.0) if total_inv > 0 else 0.0, 2)

    alloc = {}
    if total_cur > 0:
        if eq_val > 0:
            alloc["Indian Equities"] = round(eq_val / total_cur * 100.0, 1)
        if mf_val > 0:
            alloc["Mutual Funds"] = round(mf_val / total_cur * 100.0, 1)
        if us_val > 0:
            alloc["US Equities"] = round(us_val / total_cur * 100.0, 1)
        if gd_val > 0:
            alloc["Gold & Other"] = round(gd_val / total_cur * 100.0, 1)

    res = {
        "ok": True,
        "source": source,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "discovered_tools": discovered_tools or [],
        "called_tools": list(raw_outputs.keys()),
        "errors": errors or [],
        "indian_equities": sorted(indian_equities, key=lambda x: x["current_value_inr"], reverse=True),
        "mutual_funds": sorted(mutual_funds, key=lambda x: x["current_value_inr"], reverse=True),
        "us_equities": sorted(us_equities, key=lambda x: x["current_value_inr"], reverse=True),
        "gold_other": sorted(gold_other, key=lambda x: x["current_value_inr"], reverse=True),
        "totals": {
            "total_invested_inr": total_inv,
            "total_current_inr": total_cur,
            "total_pnl_inr": total_pnl,
            "total_pnl_pct": total_pnl_pct,
            "holdings_count": len(indian_equities) + len(mutual_funds) + len(us_equities) + len(gold_other),
            "indian_equity_count": len(indian_equities),
            "asset_allocation": alloc,
        },
    }
    if official_summary:
        res["official_summary"] = official_summary
    return res


def parse_holdings_csv_text(csv_text: str) -> Dict[str, Any]:
    """Parse a Tickertape / Zerodha / Groww holdings CSV into the same unified portfolio snapshot."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValueError("CSV text is empty or missing header row.")
    rows = [dict(r) for r in reader if any(str(v or "").strip() for v in r.values())]
    if not rows:
        raise ValueError("No holding rows found in CSV.")
    return normalize_tickertape_payloads({"csv_import": rows}, source="csv_import")
