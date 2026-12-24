"""Zero-dependency Streamable HTTP client for NSE India's Official MCP Servers.

Official NSE endpoints (free, no-auth, read-only informational/educational data):
  - nse-bhavcopy: https://mcp.nseindia.in/bhavcopy/cm/mcp  (5Y EOD Bhavcopy, breadth, bulk quotes, 52W H/L)
  - cm-market:    https://mcp.nseindia.in/cmmkt/mcp        (Near-live 1-3 min delayed snapshot & live movers)

Note: NSE states these MCP endpoints are for informational/educational use (no tick/order-book depth).
Live order execution should continue using Zerodha Kite Connect.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

DEFAULT_NSE_BHAVCOPY_URL = "https://mcp.nseindia.in/bhavcopy/cm/mcp"
DEFAULT_NSE_CM_MARKET_URL = "https://mcp.nseindia.in/cmmkt/mcp"
DEFAULT_USER_AGENT = "NSE-Advisor-Pro/2.4 (MCP-Client)"


def strip_ns_suffix(symbol: str) -> str:
    s = str(symbol or "").strip().upper()
    if s.endswith(".NS") or s.endswith(".BO"):
        s = s[:-3]
    return s


def _parse_streamable_http_body(raw_text: str, content_type: str = "") -> Dict[str, Any]:
    """Parse either direct JSON-RPC or SSE (`text/event-stream`) Streamable HTTP MCP responses."""
    text = (raw_text or "").strip()
    if not text:
        return {}
    if "text/event-stream" in (content_type or "").lower() or text.startswith("event:") or text.startswith("data:"):
        last_json: Dict[str, Any] = {}
        for line in text.splitlines():
            line_s = line.strip()
            if not line_s.startswith("data:"):
                continue
            payload = line_s[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                obj = json.loads(payload)
                if isinstance(obj, dict):
                    last_json = obj
            except json.JSONDecodeError:
                continue
        return last_json
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {"raw": obj}
    except json.JSONDecodeError:
        return {"raw_text": text}


def _extract_tool_payload(rpc_resp: Dict[str, Any]) -> Any:
    """Extract structured JSON or plain text from an MCP `tools/call` JSON-RPC response."""
    if not isinstance(rpc_resp, dict):
        return rpc_resp
    if "error" in rpc_resp and rpc_resp["error"]:
        raise RuntimeError(f"NSE MCP error: {rpc_resp['error']}")
    result = rpc_resp.get("result", rpc_resp)
    if isinstance(result, dict):
        if "structuredContent" in result and result["structuredContent"] is not None:
            return result["structuredContent"]
        content = result.get("content")
        if isinstance(content, list) and content:
            texts = [str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") == "text"]
            joined = "\n".join(t for t in texts if t).strip()
            if joined:
                try:
                    return json.loads(joined)
                except json.JSONDecodeError:
                    return {"text": joined}
    return result


class StreamableHTTPMCPClient:
    """Minimal zero-dependency MCP Streamable HTTP JSON-RPC 2.0 client."""

    def __init__(
        self,
        url: str,
        timeout_sec: float = 10.0,
        http_post: Optional[Callable[[str, bytes, Dict[str, str], float], tuple[bytes, Dict[str, str]]]] = None,
    ):
        self.url = url.strip()
        self.timeout_sec = float(timeout_sec)
        self._http_post = http_post or self._default_http_post
        self._session_id: Optional[str] = None
        self._initialized = False
        self._req_id = 0
        self._tools_cache: Optional[List[Dict[str, Any]]] = None

    @staticmethod
    def _default_http_post(
        url: str, body: bytes, headers: Dict[str, str], timeout_sec: float
    ) -> tuple[bytes, Dict[str, str]]:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.read(), resp_headers

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None, is_notification: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not is_notification:
            self._req_id += 1
            payload["id"] = self._req_id
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        raw, resp_headers = self._http_post(self.url, json.dumps(payload).encode("utf-8"), headers, self.timeout_sec)
        sid = resp_headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        if is_notification or not raw:
            return {}
        return _parse_streamable_http_body(raw.decode("utf-8", errors="replace"), resp_headers.get("content-type", ""))

    def initialize(self) -> Dict[str, Any]:
        if self._initialized:
            return {"ok": True, "session_id": self._session_id}
        resp = self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "nse-advisor-pro", "version": "2.4.0"},
            },
        )
        try:
            self._rpc("notifications/initialized", {}, is_notification=True)
        except Exception:
            pass
        self._initialized = True
        return resp

    def list_tools(self) -> List[Dict[str, Any]]:
        if self._tools_cache is not None:
            return self._tools_cache
        self.initialize()
        resp = self._rpc("tools/list", {})
        tools = resp.get("result", {}).get("tools", []) if isinstance(resp, dict) else []
        self._tools_cache = tools if isinstance(tools, list) else []
        return self._tools_cache

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        self.initialize()
        resp = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        return _extract_tool_payload(resp)


def _first_float(d: Dict[str, Any], keys: List[str]) -> Optional[float]:
    for k in keys:
        if k in d and d[k] is not None and d[k] != "":
            try:
                return float(str(d[k]).replace(",", "").replace("%", "").strip())
            except (TypeError, ValueError):
                continue
    return None


class NSEOfficialMCPClient:
    """High-level wrapper over NSE India's official `nse-bhavcopy` and `cm-market` MCP endpoints."""

    def __init__(
        self,
        cfg: Optional[Dict[str, Any]] = None,
        bhavcopy_client: Optional[StreamableHTTPMCPClient] = None,
        live_client: Optional[StreamableHTTPMCPClient] = None,
    ):
        mcp_cfg = (cfg or {}).get("nse_official_mcp", {})
        self.enabled = bool(mcp_cfg.get("enabled", True))
        self.use_for_live_quotes = bool(mcp_cfg.get("use_for_live_quotes", True))
        self.use_for_breadth = bool(mcp_cfg.get("use_for_breadth", True))
        self.timeout_sec = float(mcp_cfg.get("timeout_sec", 10.0))
        self.bhavcopy_url = str(mcp_cfg.get("bhavcopy_url", DEFAULT_NSE_BHAVCOPY_URL))
        self.live_url = str(mcp_cfg.get("live_url", DEFAULT_NSE_CM_MARKET_URL))
        self.bhavcopy = bhavcopy_client or StreamableHTTPMCPClient(self.bhavcopy_url, self.timeout_sec)
        self.live = live_client or StreamableHTTPMCPClient(self.live_url, self.timeout_sec)

    def probe_health(self) -> Dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "bhavcopy_ok": False, "live_ok": False}
        out: Dict[str, Any] = {
            "enabled": True,
            "bhavcopy_url": self.bhavcopy_url,
            "live_url": self.live_url,
            "bhavcopy_ok": False,
            "live_ok": False,
            "bhavcopy_tools": 0,
            "live_tools": 0,
        }
        try:
            bt = self.bhavcopy.list_tools()
            out["bhavcopy_ok"] = True
            out["bhavcopy_tools"] = len(bt)
        except Exception as exc:
            out["bhavcopy_error"] = str(exc)
        try:
            lt = self.live.list_tools()
            out["live_ok"] = True
            out["live_tools"] = len(lt)
        except Exception as exc:
            out["live_error"] = str(exc)
        return out

    def get_data_status(self) -> Dict[str, Any]:
        if not self.enabled:
            return {"enabled": False}
        try:
            data = self.live.call_tool("cm_get_data_status", {})
            return {"ok": True, "source": "NSE_OFFICIAL_MCP", "data": data}
        except Exception as exc:
            return {"ok": False, "source": "NSE_OFFICIAL_MCP", "error": str(exc)}

    def get_market_breadth(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "error": "nse_official_mcp disabled"}
        args = {"date": date_str} if date_str else {}
        try:
            data = self.bhavcopy.call_tool("get_market_breadth", args)
            return {"ok": True, "source": "NSE_OFFICIAL_MCP_BHAVCOPY", "data": data}
        except Exception as exc:
            return {"ok": False, "source": "NSE_OFFICIAL_MCP_BHAVCOPY", "error": str(exc)}

    def get_live_movers(self, top_n: int = 10) -> Dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "error": "nse_official_mcp disabled"}
        try:
            data = self.live.call_tool("nse_get_market_movers", {"top_n": int(top_n)})
            return {"ok": True, "source": "NSE_OFFICIAL_MCP_LIVE", "data": data}
        except Exception as exc:
            return {"ok": False, "source": "NSE_OFFICIAL_MCP_LIVE", "error": str(exc)}

    def get_52w_high_low(self, symbol: str) -> Dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "error": "nse_official_mcp disabled"}
        clean = strip_ns_suffix(symbol)
        try:
            data = self.bhavcopy.call_tool("get_52_week_high_low", {"symbol": clean})
            return {"ok": True, "symbol": clean, "source": "NSE_OFFICIAL_MCP_BHAVCOPY", "data": data}
        except Exception as exc:
            return {"ok": False, "symbol": clean, "source": "NSE_OFFICIAL_MCP_BHAVCOPY", "error": str(exc)}

    def get_live_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        if not self.enabled or not self.use_for_live_quotes:
            return None
        clean = strip_ns_suffix(symbol)
        try:
            raw = self.live.call_tool("cm_get_stock_quote", {"symbol": clean})
        except Exception:
            return None
        row = raw
        if isinstance(raw, dict) and isinstance(raw.get("data"), dict):
            row = raw["data"]
        elif isinstance(raw, list) and raw and isinstance(raw[0], dict):
            row = raw[0]
        if not isinstance(row, dict):
            return None
        ltp = _first_float(row, ["ltp", "lastPrice", "last_price", "close", "price"])
        if ltp is None or ltp <= 0:
            return None
        prev_close = _first_float(row, ["prevClose", "previousClose", "prev_close", "pClose"]) or ltp
        pct_change = _first_float(row, ["pChange", "pct_change", "changePercent"])
        if pct_change is None and prev_close > 0:
            pct_change = round(((ltp - prev_close) / prev_close) * 100.0, 2)
        return {
            "symbol": f"{clean}.NS",
            "ltp": round(ltp, 2),
            "prev_close": round(prev_close, 2),
            "open": _first_float(row, ["open", "openPrice"]) or ltp,
            "high": _first_float(row, ["dayHigh", "high", "highPrice"]) or ltp,
            "low": _first_float(row, ["dayLow", "low", "lowPrice"]) or ltp,
            "volume": int(_first_float(row, ["totalTradedVolume", "volume", "tradedQty"]) or 0),
            "pct_change": round(float(pct_change or 0.0), 2),
            "source": "NSE_OFFICIAL_MCP",
        }

    def get_live_quotes_batch(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        """Fetch near-live quotes for a list of NSE symbols (fails open per symbol)."""
        if not self.enabled or not self.use_for_live_quotes:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for sym in symbols:
            q = self.get_live_quote(sym)
            if q:
                out[sym if sym.endswith(".NS") else f"{strip_ns_suffix(sym)}.NS"] = q
        return out

    def get_bulk_eod_quotes(self, symbols: List[str]) -> Dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "error": "nse_official_mcp disabled"}
        clean_syms = [strip_ns_suffix(s) for s in symbols][:50]
        try:
            data = self.bhavcopy.call_tool("get_bulk_quote", {"symbols": clean_syms})
            return {"ok": True, "source": "NSE_OFFICIAL_MCP_BHAVCOPY", "data": data}
        except Exception as exc:
            return {"ok": False, "source": "NSE_OFFICIAL_MCP_BHAVCOPY", "error": str(exc)}
