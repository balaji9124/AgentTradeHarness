"""Real NSE market data provider with local CSV caching and multi-regime offline stress generator."""

from __future__ import annotations

import hashlib
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

_YF_LOCK = threading.Lock()
REQUIRED_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=REQUIRED_COLUMNS)
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = [col[0] for col in df.columns]
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"OHLCV DataFrame missing columns: {missing}")

    clean = df[REQUIRED_COLUMNS].copy()
    clean.index = pd.to_datetime(clean.index)
    if clean.index.tz is not None:
        clean.index = clean.index.tz_localize(None)
    # Align daily bars to midnight so ETF and equity dates match cleanly
    if len(clean.index) >= 2 and (clean.index.to_series().diff().dropna().median() >= pd.Timedelta(hours=12)):
        clean.index = clean.index.normalize()
    clean = clean.sort_index()
    clean = clean[~clean.index.duplicated(keep="last")]
    for col in REQUIRED_COLUMNS:
        clean[col] = pd.to_numeric(clean[col], errors="coerce")
    clean = clean.dropna(subset=["Open", "High", "Low", "Close"])
    # Guard against corrupt zero/negative prices
    clean = clean[(clean["Open"] > 0) & (clean["High"] > 0) & (clean["Low"] > 0) & (clean["Close"] > 0)]
    return clean


def generate_synthetic_nse_ohlcv(
    symbol: str,
    days: int = 365,
    regime_mode: str = "mixed",
    end_date: datetime | None = None,
) -> pd.DataFrame:
    """Deterministic multi-regime synthetic OHLCV generator for offline testing only.

    regime_mode: 'mixed' (bull + correction + sideways), 'bull', 'bear', or 'sideways'.
    """
    seed = int(hashlib.sha256(f"{symbol}:{regime_mode}".encode("utf-8")).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)

    end = end_date or datetime.now().replace(hour=15, minute=30, second=0, microsecond=0)
    dates = pd.bdate_range(end=end, periods=days)
    base_price = float(rng.uniform(500.0, 3200.0))

    returns = np.zeros(days, dtype=float)
    for i in range(days):
        frac = i / max(1, days - 1)
        if regime_mode == "bull":
            drift = 0.0010 + 0.0025 * np.sin(2 * np.pi * i / 35.0)
            vol = 0.011
        elif regime_mode == "bear":
            drift = -0.0015 + 0.0015 * np.sin(2 * np.pi * i / 25.0)
            vol = 0.015
        elif regime_mode == "sideways":
            drift = 0.0038 * np.sin(2 * np.pi * i / 22.0)
            vol = 0.009
        else:
            # Realistic Nifty cycle: bull -> pullback -> sideways -> rally
            if frac < 0.35:
                drift = 0.0012 + 0.0020 * np.sin(2 * np.pi * i / 30.0)
                vol = 0.010
            elif frac < 0.55:
                drift = -0.0012
                vol = 0.014
            elif frac < 0.75:
                drift = 0.0032 * np.sin(2 * np.pi * i / 20.0)
                vol = 0.009
            else:
                drift = 0.0011 + 0.0020 * np.sin(2 * np.pi * i / 32.0)
                vol = 0.010
        returns[i] = drift + rng.normal(0.0, vol)

    closes = base_price * np.exp(np.cumsum(returns))
    opens = np.roll(closes, 1)
    opens[0] = base_price * (1.0 + rng.normal(0.0, 0.004))
    opens[1:] = closes[:-1] * (1.0 + rng.normal(0.0, 0.003, size=days - 1))
    spread = np.abs(rng.normal(0.007, 0.003, size=days))
    highs = np.maximum(opens, closes) * (1.0 + spread)
    lows = np.minimum(opens, closes) * (1.0 - spread)
    volumes = rng.integers(800_000, 7_500_000, size=days)

    return pd.DataFrame(
        {
            "Open": np.round(opens, 2),
            "High": np.round(highs, 2),
            "Low": np.round(lows, 2),
            "Close": np.round(closes, 2),
            "Volume": volumes,
        },
        index=dates,
    )


def generate_synthetic_intraday_ohlcv(
    symbol: str,
    interval: str = "5m",
    days: int = 5,
    regime_mode: str = "mixed",
    end_date: datetime | None = None,
) -> pd.DataFrame:
    """Deterministic synthetic 5m/15m NSE intraday OHLCV generator (09:15-15:30 IST) for offline testing."""
    step_min = 5 if interval == "5m" else (15 if interval == "15m" else 30)
    bars_per_day = int((6 * 60 + 15) // step_min)
    seed = int(hashlib.sha256(f"{symbol}:{interval}:{regime_mode}".encode("utf-8")).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    end = (end_date or datetime.now()).replace(hour=15, minute=15, second=0, microsecond=0)
    bdays = pd.bdate_range(end=end.date(), periods=max(2, days))

    timestamps: List[pd.Timestamp] = []
    for d in bdays:
        t0 = pd.Timestamp(d).replace(hour=9, minute=15)
        for b in range(bars_per_day):
            timestamps.append(t0 + pd.Timedelta(minutes=b * step_min))

    n = len(timestamps)
    base_price = float(rng.uniform(400.0, 2800.0))
    drift = 0.00018 if regime_mode == "bull" else (-0.00012 if regime_mode == "bear" else 0.00006)
    rets = drift + rng.normal(0.0, 0.0018, size=n)
    closes = base_price * np.exp(np.cumsum(rets))
    opens = np.roll(closes, 1)
    opens[0] = base_price
    spread = np.abs(rng.normal(0.0014, 0.0006, size=n))
    highs = np.maximum(opens, closes) * (1.0 + spread)
    lows = np.minimum(opens, closes) * (1.0 - spread)
    vols = rng.integers(25_000, 240_000, size=n)

    if regime_mode in ("bull", "mixed") and (seed % 3 == 0) and n > bars_per_day + 5:
        session_start = n - bars_per_day
        orb_hi = float(np.max(highs[session_start : session_start + max(3, 15 // step_min)]))
        closes[-1] = round(max(orb_hi * 1.006, closes[-2] * 1.004), 2)
        opens[-1] = round(closes[-1] * 0.996, 2)
        highs[-1] = round(closes[-1] * 1.002, 2)
        lows[-1] = round(opens[-1] * 0.998, 2)
        vols[-1] = int(np.mean(vols[-21:-1]) * 2.4)

    return pd.DataFrame(
        {
            "Open": np.round(opens, 2),
            "High": np.round(highs, 2),
            "Low": np.round(lows, 2),
            "Close": np.round(closes, 2),
            "Volume": vols,
        },
        index=pd.DatetimeIndex(timestamps),
    )


class MarketDataProvider:
    """Fetches real NSE OHLCV data via stateless Yahoo v8 HTTP (optional yfinance fallback) with local CSV caching."""

    def __init__(
        self,
        cache_dir: str | Path = "data/cache",
        offline_demo: bool = False,
        offline_regime: str = "mixed",
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.offline_demo = offline_demo
        self.offline_regime = offline_regime

    def _cache_path(self, symbol: str, interval: str) -> Path:
        safe = symbol.replace("/", "_").replace(":", "_")
        return self.cache_dir / f"{safe}_{interval}.csv"

    def fetch_history(
        self,
        symbol: str,
        lookback_days: int = 365,
        interval: str = "1d",
        refresh: bool = False,
    ) -> pd.DataFrame:
        if self.offline_demo:
            if interval in ("5m", "15m", "30m", "60m"):
                return generate_synthetic_intraday_ohlcv(
                    symbol=symbol, interval=interval, days=min(max(3, lookback_days), 10), regime_mode=self.offline_regime
                )
            return generate_synthetic_nse_ohlcv(
                symbol=symbol, days=lookback_days, regime_mode=self.offline_regime
            )

        cache_file = self._cache_path(symbol, interval)
        if not refresh and cache_file.exists():
            age_hours = (datetime.now().timestamp() - cache_file.stat().st_mtime) / 3600.0
            max_age = 6.0 if interval == "1d" else 0.15
            if age_hours < max_age:
                cached = pd.read_csv(cache_file, index_col=0, parse_dates=True)
                norm = _normalize_ohlcv(cached)
                if len(norm) >= min(60, lookback_days // 2):
                    return norm.tail(lookback_days)

        end = datetime.now()
        effective_days = min(lookback_days, 59) if interval in ("5m", "15m", "30m") else int(lookback_days * 1.5)
        start = end - timedelta(days=effective_days)

        # Primary: stateless, thread-safe Yahoo v8 chart API (never cross-contaminates symbols across threads).
        raw = None
        try:
            raw = self._fetch_yahoo_v8_http(symbol, start, end, interval)
        except Exception:
            raw = None

        # Fallback: yf.Ticker(symbol).history() serialized under a lock (yf.download is NOT thread-safe).
        if raw is None or (isinstance(raw, pd.DataFrame) and raw.empty):
            try:
                import yfinance as yf  # type: ignore

                with _YF_LOCK:
                    raw = yf.Ticker(symbol).history(
                        start=start.strftime("%Y-%m-%d"),
                        end=(end + timedelta(days=1)).strftime("%Y-%m-%d"),
                        interval=interval,
                        auto_adjust=False,
                    )
            except Exception as exc:
                if cache_file.exists():
                    cached = pd.read_csv(cache_file, index_col=0, parse_dates=True)
                    norm_cached = _normalize_ohlcv(cached)
                    if not norm_cached.empty:
                        print(f"[WARN] Live fetch failed for {symbol} ({exc}); falling back to cached CSV.")
                        return norm_cached.tail(lookback_days)
                raise

        norm = _normalize_ohlcv(raw)
        if norm.empty:
            if cache_file.exists():
                cached = pd.read_csv(cache_file, index_col=0, parse_dates=True)
                norm_cached = _normalize_ohlcv(cached)
                if not norm_cached.empty:
                    print(f"[WARN] Empty live data for {symbol}; falling back to cached CSV.")
                    return norm_cached.tail(lookback_days)
            raise RuntimeError(f"No market data returned for {symbol} ({interval}).")

        tmp_csv = cache_file.with_suffix(".csv.tmp")
        norm.to_csv(tmp_csv)
        tmp_csv.replace(cache_file)
        return norm.tail(lookback_days)

    def _fetch_yahoo_v8_http(
        self, symbol: str, start: datetime, end: datetime, interval: str
    ) -> pd.DataFrame:
        """Zero-dependency fallback fetching real NSE OHLCV from Yahoo Finance v8 chart API."""
        import json
        import urllib.parse
        import urllib.request

        p1 = int(start.timestamp())
        p2 = int((end + timedelta(days=1)).timestamp())
        qs = urllib.parse.urlencode({"period1": p1, "period2": p2, "interval": interval, "events": "history"})
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?{qs}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "NSE-Paper-Trader/1.0"},
        )
        import time
        payload = None
        last_err = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as exc:
                last_err = exc
                wait_s = (1.5 ** (attempt + 1)) + (0.2 * attempt)
                time.sleep(wait_s)
        if payload is None:
            raise RuntimeError(f"Failed fetching {symbol} after 3 attempts: {last_err}")
        chart = payload.get("chart", {})
        if chart.get("error"):
            raise RuntimeError(f"Yahoo Finance API error for {symbol}: {chart['error']}")
        result = (chart.get("result") or [None])[0]
        if not result or not result.get("timestamp"):
            return pd.DataFrame(columns=REQUIRED_COLUMNS)
        quote = result["indicators"]["quote"][0]
        idx = pd.to_datetime(result["timestamp"], unit="s")
        return pd.DataFrame(
            {
                "Open": quote.get("open", []),
                "High": quote.get("high", []),
                "Low": quote.get("low", []),
                "Close": quote.get("close", []),
                "Volume": quote.get("volume", []),
            },
            index=idx,
        )

    def fetch_watchlist(
        self,
        symbols: List[str],
        lookback_days: int = 365,
        interval: str = "1d",
        refresh: bool = False,
    ) -> Dict[str, pd.DataFrame]:
        results: Dict[str, pd.DataFrame] = {}
        for sym in symbols:
            try:
                df = self.fetch_history(sym, lookback_days=lookback_days, interval=interval, refresh=refresh)
                if not df.empty:
                    results[sym] = df
            except Exception as exc:
                print(f"[WARN] Skipping {sym}: {exc}")
        return results

    def fetch_watchlist_parallel(
        self,
        symbols: List[str],
        lookback_days: int = 260,
        interval: str = "1d",
        refresh: bool = False,
        max_workers: int = 8,
    ) -> Dict[str, pd.DataFrame]:
        """Fetch OHLCV concurrently across broad NSE universes while preserving cache safety."""
        from concurrent.futures import ThreadPoolExecutor

        unique_syms = list(dict.fromkeys(symbols))
        results: Dict[str, pd.DataFrame] = {}

        def _one(sym: str):
            try:
                df = self.fetch_history(sym, lookback_days=lookback_days, interval=interval, refresh=refresh)
                if not df.empty:
                    return sym, df
            except Exception:
                return sym, None
            return sym, None

        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(unique_syms) or 1))) as pool:
            for sym, df in pool.map(_one, unique_syms):
                if df is not None:
                    results[sym] = df
        return results
