# AgentTradeHarness — Engineering Audit Backlog

All identified architectural, execution, data-integrity, backtest-parity, timezone, and operational gaps across **four audit passes** have been resolved and verified with unit + CLI tests.

## Passes 1 & 2 — Core Parity & Operational Foundations (`BG-01` – `BG-11`)

| ID | Priority | Gap Identified | Resolution Implemented | Verification | Status |
|---|---|---|---|---|---|
| **BG-01** | P0 | **Live Paper vs. Backtest Core-Satellite Mismatch** | Added `core_sleeve` ledger, `sync_core_sleeve()`, `accrue_daily_liquid_yield()`, and `active_equity()` to `src/paper_broker.py` + wired into `cmd_paper_step`. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |
| **BG-02** | P0 | **Corporate-Action / Stock-Split Trap** | Added `split_anomaly_drop_pct: 40.0` guard in `PaperBroker.update_and_check_exits()` that flags `split_review_required: true` and emits `SPLIT_ANOMALY_HOLD`. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |
| **BG-03** | P0 | **Concurrent Process State Race** | Added POSIX non-blocking `fcntl.flock(..., LOCK_EX \| LOCK_NB)` context manager in `src/locking.py` wrapping all state-mutating CLI commands. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |
| **BG-04** | P1 | **No Daily Live Paper Equity Curve or Benchmark Alpha** | Added idempotent `PaperBroker.record_equity_snapshot()` writing daily `logs/equity_curve.csv` with Total/Active/Core equity, Open Heat %, and Alpha %. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |
| **BG-05** | P1 | **No Real-Time Alerting** | Built zero-dependency `src/notifier.py` supporting native macOS `osascript` desktop alerts + optional webhook POST. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |
| **BG-06** | P1 | **No Automated macOS EOD Scheduler** | Added `scripts/com.nse.papertrader.eod.plist` (Mon–Fri `15:40 IST`) and `scripts/install_scheduler.sh`. | Verified plist & installer script | **CLOSED** |
| **BG-07** | P1 | **No Broker-Agnostic Read-Only Quote Adapter** | Created `src/broker_feed.py` (`ReadOnlyQuoteFeed` + `YahooReadOnlyQuoteFeed`, zero order-execution methods). | Module verified | **CLOSED** |
| **BG-08** | P2 | **No Preflight Health Diagnostic Command** | Added `python3 -m src.pilot_runner doctor`. | `test_cli_end_to_end_subcommands` | **CLOSED** |
| **BG-09** | P1 | **Corrupt State File Crash Recovery** | Added automatic rolling `.json.bak` backup in `_save_state()` and auto-recovery in `_load_or_init_state()`. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |
| **BG-10** | P1 | **Stale Market-Data Guard** | Added 7-calendar-day freshness gate in `cmd_paper_step` that pauses new entries and alerts on stale feeds. | Verified in `pilot_runner.py` | **CLOSED** |
| **BG-11** | P2 | **No Clean CLI to Resolve Split Flags** | Added `PaperBroker.apply_corporate_split(symbol, ratio)` + `adjust-split --symbol ... --ratio ...` CLI command. | `test_broker_core_parity_split_guard_lock_equity_curve_and_notifier` | **CLOSED** |

## Pass 3 — Deep Multi-Week Drift, Backtest Parity & Resilience (`BG-12` – `BG-23`)

| ID | Priority | Gap Identified | Resolution Implemented | Verification | Status |
|---|---|---|---|---|---|
| **BG-12** | P0 | **Flagged Split Positions & Early-Return Snapshot Gaps:** `cmd_paper_step` still ran LLM catalyst audit on `split_review_required` positions and skipped `equity_curve.csv` on stale/session-paused returns. | Skip `update_and_check_exits` & `audit_open_position` when `split_review_required` is `true`; record `equity_curve.csv` snapshot before stale/session-paused early returns. | `test_v12_pass3_hardening_regressions` | **CLOSED** |
| **BG-13** | P0 | **Pending LIMIT Order Over-Staging:** Cash was not reserved when staging multiple LIMIT orders in a single scan cycle. | Added `PaperBroker.available_cash_for_new_orders()` (deducting pending notional + `0.2%` cost buffer) and wired into `cmd_scan`, `cmd_paper_step`, and `src/backtester.py`. | `test_v12_pass3_hardening_regressions` | **CLOSED** |
| **BG-14** | P0 | **Yahoo Empty-DF & Cache-Fallback Bug:** Empty `yfinance` DataFrames bypassed HTTP fallback; transient failures dropped tickers instead of falling back to existing CSV cache; non-atomic CSV writes. | Fall back to HTTP v8 on empty DataFrame, fall back to cached CSV on live failure, add exponential backoff, and write CSVs atomically via `.csv.tmp`. | `test_data_provider_sanitizes_corrupt_rows` | **CLOSED** |
| **BG-15** | P1 | **Reverse-Split / Bad-Tick Guard & Core ETF Split Support:** No guard against `>2.5x` upward corporate-action/bad-tick spikes; `apply_corporate_split` ignored `core_sleeve`. | Added `split_ceil = entry_price * 2.5` guard in `update_and_check_exits()`, skipped already-flagged positions, and enabled `apply_corporate_split()` for `NIFTYBEES.NS` core sleeve. | `test_v12_pass3_hardening_regressions` | **CLOSED** |
| **BG-16** | P1 | **Corrupt `.bak` Overwrite & Non-Atomic Equity CSV:** `_save_state()` could copy corrupt JSON over good `.bak`; `equity_curve.csv` wrote directly without atomic rename. | Verify existing `portfolio.json` parses cleanly before copying to `.bak`; write `equity_curve.csv` via `.csv.tmp` + `replace()`. | `test_v12_pass3_hardening_regressions` | **CLOSED** |
| **BG-17** | P1 | **Non-IST `datetime.now()` in `PaperBroker`:** `daily_date` rollover used system local time rather than `Asia/Kolkata`. | Switched `PaperBroker` timestamps and `daily_date` checks to `datetime.now(IST)`. | Pass 4 static audit (`0` non-IST hits) | **CLOSED** |
| **BG-18** | P1 | **AppleScript Injection / Escaping Bug in `Notifier`:** Backslashes, quotes, and newlines in LLM rationales broke `osascript`. | Added `Notifier._escape_applescript()` escaping `\`, `"`, `\r`, `\n`, capping length, and checking `returncode == 0`. | `test_v12_pass3_hardening_regressions` | **CLOSED** |
| **BG-19** | P1 | **Missing 2027 NSE Fixed Holidays:** `DEFAULT_NSE_HOLIDAYS` only covered 2026 dates. | Added 2027 fixed national NSE holidays to `src/session_clock.py`. | `test_v12_pass3_hardening_regressions` | **CLOSED** |
| **BG-20** | P1 | **Hardcoded Missing `.venv/bin/python3` in Scheduler:** `launchd` plist referenced a non-existent `.venv`. | Updated `scripts/install_scheduler.sh` to auto-detect `.venv/bin/python3` or system `python3` and resolve repo path dynamically. | Verified installer script | **CLOSED** |
| **BG-21** | P1 | **Backtest vs. Live Heat & Correlation Parity Gap:** `src/backtester.py` omitted `open_heat_pct` and `max_corr_with_open` when calling `risk_mgr.evaluate()`. | Wired live-equivalent `open_heat_pct` (open + pending) and 63-day `max_corr_with_open` into `src/backtester.py`. | `test_core_satellite_backtest_sleeve` | **CLOSED** |
| **BG-22** | P2 | **Resilient `live-paper` Loop & Enriched `doctor` Diagnostics:** Uncaught per-cycle exception killed `live-paper`; `doctor` lacked Python path, cache age, `.bak`, and CSV row count. | Wrapped `cmd_live_paper` cycles in exception guard + clean `KeyboardInterrupt` handler; added `python_executable`, `available_cash_for_new_orders_inr`, `backup_file_exists`, `equity_curve_rows`, and `newest_cache_age_hours` to `doctor`. | `test_cli_end_to_end_subcommands` | **CLOSED** |
| **BG-23** | P2 | **Earnings Calendar Cache Poisoning:** Transient Yahoo errors cached `earnings_date: None` for the entire day. | `_fetch_next_earnings_yahoo()` now returns `(date_str, ok)` and only caches on `ok=True`. | `test_v12_pass3_hardening_regressions` | **CLOSED** |

## Pass 4 — Re-Audit Verification
- `py_compile`: **ALL CLEAN** (every module in `src/` and `tests/`).
- Live order-placement API scan (`place_order`, `modify_order`, `cancel_order`, `kiteconnect`, `dhanhq`, `fyers_apiv3`, `SmartConnect`): **0 hits**.
- Non-IST `datetime.now()` scan in stateful/runner modules: **0 hits**.
- Full unit & CLI test suite: **12/12 PASSED** (`6.841s`).
- `doctor --offline-demo`: `"status": "OK"`, `"paper_only_lock_ok": true`, `"split_review_flagged_symbols": []`.
- Remaining open gaps identified: **0**.
