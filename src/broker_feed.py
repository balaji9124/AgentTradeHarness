"""Read-only live quote provider adapters (Yahoo v8 + Zerodha Kite Connect; zero order methods)."""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.kite_auth import load_cached_kite_token
from src.session_clock import IST


@dataclass(frozen=True)
class LiveQuote:
    symbol: str
    last_price: float
    bid: Optional[float]
    ask: Optional[float]
    timestamp: str
    source: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ReadOnlyQuoteFeed(ABC):
    """Abstract read-only NSE market quote adapter (zero order-execution methods)."""

    @abstractmethod
    def get_quotes(self, symbols: List[str]) -> Dict[str, LiveQuote]:
        raise NotImplementedError


class YahooReadOnlyQuoteFeed(ReadOnlyQuoteFeed):
    """Zero-dependency Yahoo Finance v8 read-only quote fetcher (15-min delayed fallback)."""

    def get_quotes(self, symbols: List[str]) -> Dict[str, LiveQuote]:
        out: Dict[str, LiveQuote] = {}
        now_str = datetime.now(IST).isoformat(timespec="seconds")
        for sym in symbols:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1d&interval=5m"
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "NSE-Paper-Trader/1.0"
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=8) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                meta = payload["chart"]["result"][0]["meta"]
                px = float(meta.get("regularMarketPrice") or meta.get("previousClose"))
                out[sym] = LiveQuote(
                    symbol=sym,
                    last_price=round(px, 2),
                    bid=None,
                    ask=None,
                    timestamp=now_str,
                    source="yahoo_v8_readonly",
                )
            except Exception:
                continue
        return out


class KiteReadOnlyQuoteFeed(ReadOnlyQuoteFeed):
    """Real-time read-only quote adapter for Zerodha Kite Connect (requires Connect ₹500/mo tier)."""

    def __init__(self, api_key: Optional[str] = None, access_token: Optional[str] = None, kite_client: Any = None):
        self._api_key = (api_key or os.environ.get("KITE_API_KEY", "")).strip()
        self._access_token = (access_token or load_cached_kite_token() or "").strip()
        self._kite = kite_client

    def _get_client(self) -> Any:
        if self._kite is not None:
            return self._kite
        if not self._api_key or not self._access_token:
            raise RuntimeError("Missing KITE_API_KEY or valid daily KITE_ACCESS_TOKEN for KiteReadOnlyQuoteFeed.")
        from kiteconnect import KiteConnect  # type: ignore

        kite = KiteConnect(api_key=self._api_key)
        kite.set_access_token(self._access_token)
        self._kite = kite
        return kite

    @staticmethod
    def _to_kite_key(symbol: str) -> str:
        clean = symbol.replace(".NS", "").replace(".BO", "")
        return f"NSE:{clean}"

    def get_quotes(self, symbols: List[str]) -> Dict[str, LiveQuote]:
        if not symbols:
            return {}
        kite = self._get_client()
        now_str = datetime.now(IST).isoformat(timespec="seconds")
        key_to_sym = {self._to_kite_key(s): s for s in symbols}
        keys = list(key_to_sym.keys())
        out: Dict[str, LiveQuote] = {}

        # Kite quote() supports up to 500 instruments per call
        for i in range(0, len(keys), 500):
            batch = keys[i : i + 500]
            resp = kite.quote(batch) or {}
            for k, payload in resp.items():
                sym = key_to_sym.get(k)
                if not sym:
                    continue
                depth = payload.get("depth") or {}
                buy_top = (depth.get("buy") or [{}])[0]
                sell_top = (depth.get("sell") or [{}])[0]
                out[sym] = LiveQuote(
                    symbol=sym,
                    last_price=round(float(payload.get("last_price", 0.0)), 2),
                    bid=round(float(buy_top["price"]), 2) if buy_top.get("price") else None,
                    ask=round(float(sell_top["price"]), 2) if sell_top.get("price") else None,
                    timestamp=now_str,
                    source="kite_connect_readonly",
                )
        return out
