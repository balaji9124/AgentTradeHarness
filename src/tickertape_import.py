"""Tickertape exported screener CSV importer for NSE watchlist & sector mapping."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml


def _normalize_nse_ticker(raw: str) -> str:
    s = str(raw).strip().upper()
    s = re.sub(r"^(NSE:|BOM:|BSE:)", "", s)
    s = s.replace(".BO", "").replace(".NS", "").strip()
    s = re.sub(r"[^A-Z0-9&-]", "", s)
    return f"{s}.NS" if s else ""


def parse_tickertape_csv(csv_path: Path, max_symbols: int = 50) -> Tuple[List[str], Dict[str, str]]:
    """Parse an exported Tickertape screener CSV into deduplicated `<TICKER>.NS` list and sector map."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Tickertape CSV not found: {csv_path}")

    symbols: List[str] = []
    sectors: Dict[str, str] = {}
    seen = set()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            return [], {}
        headers = {h.strip().lower(): h for h in reader.fieldnames if h}
        ticker_col = (
            headers.get("ticker")
            or headers.get("symbol")
            or headers.get("nse symbol")
            or headers.get("stock")
        )
        sector_col = headers.get("sub-sector") or headers.get("sector") or headers.get("industry")
        if not ticker_col:
            raise ValueError(
                f"CSV missing Ticker/Symbol column. Found headers: {reader.fieldnames}"
            )

        for row in reader:
            raw_t = row.get(ticker_col, "")
            sym = _normalize_nse_ticker(raw_t)
            if not sym or sym in seen:
                continue
            seen.add(sym)
            symbols.append(sym)
            if sector_col and row.get(sector_col):
                sectors[sym] = str(row[sector_col]).strip()
            if len(symbols) >= max_symbols:
                break

    return symbols, sectors


def preview_or_apply_tickertape_import(
    csv_path: Path,
    config_path: Path,
    apply: bool = False,
    replace_watchlist: bool = False,
    max_symbols: int = 50,
) -> Dict[str, Any]:
    """Compare exported Tickertape tickers against config.yaml and optionally apply with .bak backup."""
    imported_syms, imported_sectors = parse_tickertape_csv(csv_path, max_symbols=max_symbols)
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    existing = list(cfg.get("watchlist", []))
    existing_set = set(existing)

    if replace_watchlist:
        new_watchlist = imported_syms
    else:
        new_watchlist = list(existing)
        for s in imported_syms:
            if s not in existing_set:
                new_watchlist.append(s)

    added = [s for s in new_watchlist if s not in existing_set]
    removed = [s for s in existing if s not in set(new_watchlist)]

    if apply:
        bak = config_path.with_suffix(".yaml.bak")
        bak.write_text(config_path.read_text(encoding="utf-8"), encoding="utf-8")
        cfg["watchlist"] = new_watchlist
        sec_map = dict(cfg.get("sectors", {}))
        for sym, sec in imported_sectors.items():
            sec_map.setdefault(sym, sec)
        cfg["sectors"] = sec_map
        tmp = config_path.with_suffix(".yaml.tmp")
        tmp.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        tmp.replace(config_path)

    return {
        "applied": apply,
        "csv_file": str(csv_path),
        "imported_count": len(imported_syms),
        "previous_watchlist_count": len(existing),
        "new_watchlist_count": len(new_watchlist),
        "added_symbols": added,
        "removed_symbols": removed,
        "sectors_mapped": len(imported_sectors),
    }
