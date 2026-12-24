"""IST NSE trading-session clock and phase-aware execution policy."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, time
from typing import Any, Dict, Iterable, Set
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# Standard NSE fixed national holidays (YYYY-MM-DD); add floating lunar holidays from NSE circular in config.yaml -> session.holidays
DEFAULT_NSE_HOLIDAYS: Set[str] = {
    # 2026 fixed/standard dates
    "2026-01-26",  # Republic Day
    "2026-03-03",  # Holi
    "2026-04-03",  # Good Friday
    "2026-04-14",  # Dr. Ambedkar Jayanti
    "2026-05-01",  # Maharashtra Day
    "2026-08-15",  # Independence Day
    "2026-10-02",  # Mahatma Gandhi Jayanti
    "2026-12-25",  # Christmas
    # 2027 fixed national holidays
    "2027-01-26",  # Republic Day
    "2027-03-26",  # Good Friday
    "2027-04-14",  # Dr. Ambedkar Jayanti
    "2027-05-01",  # Maharashtra Day
    "2027-08-15",  # Independence Day
    "2027-10-02",  # Mahatma Gandhi Jayanti
    "2027-12-25",  # Christmas
}


@dataclass(frozen=True)
class SessionStatus:
    ist_timestamp: str
    phase: str
    is_trading_day: bool
    allow_new_entries: bool
    allow_eod_staging: bool
    monitor_stops: bool
    force_mis_squareoff: bool
    recommended_action: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def get_nse_session_status(
    now: datetime | None = None,
    extra_holidays: Iterable[str] | None = None,
    product_type: str = "CNC",
) -> SessionStatus:
    """Classify the current IST time into an NSE market phase and execution policy."""
    dt = now.astimezone(IST) if (now and now.tzinfo is not None) else (
        now.replace(tzinfo=IST) if now else datetime.now(IST)
    )
    holidays = set(DEFAULT_NSE_HOLIDAYS)
    if extra_holidays:
        holidays.update(str(h) for h in extra_holidays)

    date_str = dt.strftime("%Y-%m-%d")
    ts_str = dt.isoformat(timespec="seconds")
    is_mis = product_type.upper() == "MIS"

    if dt.weekday() >= 5:
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="CLOSED_WEEKEND",
            is_trading_day=False,
            allow_new_entries=False,
            allow_eod_staging=True,
            monitor_stops=False,
            force_mis_squareoff=False,
            recommended_action="Weekend: safe to run backtests, weekly LLM forensics, or stage EOD CNC LIMIT orders.",
        )

    if date_str in holidays:
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="CLOSED_HOLIDAY",
            is_trading_day=False,
            allow_new_entries=False,
            allow_eod_staging=True,
            monitor_stops=False,
            force_mis_squareoff=False,
            recommended_action="NSE holiday: market closed. Run backtests or review only.",
        )

    t = dt.time()
    if t < time(8, 30):
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="OVERNIGHT",
            is_trading_day=True,
            allow_new_entries=False,
            allow_eod_staging=True,
            monitor_stops=False,
            force_mis_squareoff=False,
            recommended_action="Pre-market overnight: wait for 08:45 IST macro brief before open.",
        )
    if t < time(9, 15):
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="PRE_OPEN",
            is_trading_day=True,
            allow_new_entries=False,
            allow_eod_staging=False,
            monitor_stops=False,
            force_mis_squareoff=False,
            recommended_action="NSE Pre-Open (08:30-09:15 IST): run LLM macro posture & overnight catalyst checks.",
        )
    if t < time(9, 30):
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="OPEN_VOLATILITY",
            is_trading_day=True,
            allow_new_entries=False,
            allow_eod_staging=False,
            monitor_stops=True,
            force_mis_squareoff=False,
            recommended_action="Opening volatility window (09:15-09:30 IST): monitor stops only; block new entries.",
        )
    if t < time(15, 10):
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="LIVE_NORMAL",
            is_trading_day=True,
            allow_new_entries=True,
            allow_eod_staging=False,
            monitor_stops=True,
            force_mis_squareoff=False,
            recommended_action="Live NSE session: fill pending LIMITs and monitor trailing stops (avoid 1d EOD staging until 15:35 IST).",
        )
    if t < time(15, 25):
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="MIS_SQUAREOFF",
            is_trading_day=True,
            allow_new_entries=False,
            allow_eod_staging=False,
            monitor_stops=True,
            force_mis_squareoff=is_mis,
            recommended_action="Closing window (15:10-15:25 IST): force-square-off MIS intraday positions before 15:20 broker cutoff.",
        )
    if t < time(15, 35):
        return SessionStatus(
            ist_timestamp=ts_str,
            phase="CLOSE_AUCTION",
            is_trading_day=True,
            allow_new_entries=False,
            allow_eod_staging=False,
            monitor_stops=False,
            force_mis_squareoff=is_mis,
            recommended_action="Closing auction (15:25-15:35 IST): wait for official NSE daily close print.",
        )

    return SessionStatus(
        ist_timestamp=ts_str,
        phase="EOD_STAGING",
        is_trading_day=True,
        allow_new_entries=False,
        allow_eod_staging=True,
        monitor_stops=True,
        force_mis_squareoff=False,
        recommended_action="Post-close EOD window (>=15:35 IST): ideal time to run daily paper-step, LLM due diligence, and stage next-day LIMIT orders.",
    )
