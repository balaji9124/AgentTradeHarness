"""Deterministic NSE earnings & corporate-action blackout calendar with local JSON cache."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


class EarningsCalendar:
    """Fetches and caches upcoming NSE earnings dates so entries are deterministically blocked before results."""

    def __init__(
        self,
        cache_file: Path,
        blackout_days: int = 4,
        manual_overrides: Optional[Dict[str, str]] = None,
        offline: bool = False,
    ):
        self.cache_file = cache_file
        self.blackout_days = int(blackout_days)
        self.manual_overrides = {k: str(v)[:10] for k, v in (manual_overrides or {}).items()}
        self.offline = offline
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self._cache: Dict[str, Dict[str, Any]] = self._load_cache()

    def _load_cache(self) -> Dict[str, Dict[str, Any]]:
        if self.cache_file.exists():
            try:
                return json.loads(self.cache_file.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_cache(self) -> None:
        tmp = self.cache_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._cache, indent=2), encoding="utf-8")
        tmp.replace(self.cache_file)

    def _fetch_next_earnings_yahoo(self, symbol: str) -> Tuple[Optional[str], bool]:
        """Query Yahoo Finance quoteSummary calendarEvents. Returns (iso_date_or_none, fetch_succeeded)."""
        qs = urllib.parse.urlencode({"modules": "calendarEvents"})
        url = f"https://query1.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(symbol)}?{qs}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "NSE-Paper-Trader/1.0"
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            res = payload.get("quoteSummary", {}).get("result", [])
            if not res:
                return None, True
            dates = res[0].get("calendarEvents", {}).get("earnings", {}).get("earningsDate", [])
            if not dates:
                return None, True
            raw_epoch = dates[0].get("raw")
            if raw_epoch is None:
                return None, True
            dt = datetime.fromtimestamp(int(raw_epoch), tz=timezone.utc).date()
            return dt.isoformat(), True
        except Exception:
            return None, False

    def get_next_earnings_date(self, symbol: str, as_of: Optional[date] = None) -> Optional[date]:
        today = as_of or date.today()
        if symbol in self.manual_overrides:
            try:
                return date.fromisoformat(self.manual_overrides[symbol])
            except ValueError:
                pass

        cached = self._cache.get(symbol)
        if cached and cached.get("checked_on") == today.isoformat():
            ed = cached.get("earnings_date")
            return date.fromisoformat(ed) if ed else None

        if self.offline:
            if cached and cached.get("earnings_date"):
                return date.fromisoformat(cached["earnings_date"])
            return None

        fetched, ok = self._fetch_next_earnings_yahoo(symbol)
        if ok:
            self._cache[symbol] = {"checked_on": today.isoformat(), "earnings_date": fetched}
            self._save_cache()
            return date.fromisoformat(fetched) if fetched else None

        # On transient fetch error, keep previously cached date without blocking future retries today
        if cached and cached.get("earnings_date"):
            return date.fromisoformat(cached["earnings_date"])
        return None

    def check_blackout(self, symbol: str, as_of: Optional[date] = None) -> Tuple[bool, Optional[int], str]:
        """
        Return (is_blackout, days_to_earnings, note).
        Blocks entries when 0 <= days_to_earnings <= blackout_days.
        """
        today = as_of or date.today()
        ed = self.get_next_earnings_date(symbol, as_of=today)
        if ed is None:
            return False, None, "No scheduled earnings date found."
        days_left = (ed - today).days
        if 0 <= days_left <= self.blackout_days:
            return True, days_left, f"Earnings blackout: {symbol} reports on {ed.isoformat()} ({days_left}d away)."
        return False, days_left, f"Next earnings {ed.isoformat()} ({days_left}d away)."
