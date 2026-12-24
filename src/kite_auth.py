"""Daily Zerodha Kite Connect session helper with 0600 local token storage (never stores API secret)."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.secure_store import (
    KITE_SESSION_NAME,
    atomic_write_json,
    resolve_secret_path,
    safe_read_json,
)
from src.session_clock import IST

DEFAULT_SESSION_FILE = Path("state/.kite_session.json")


def resolve_kite_session_path(base_dir: Optional[Path] = None) -> Path:
    return resolve_secret_path(KITE_SESSION_NAME, base_dir=base_dir, legacy_rel=str(DEFAULT_SESSION_FILE))


def save_kite_session(
    session_file: Optional[Path],
    api_key: str,
    access_token: str,
    user_id: str = "",
    base_dir: Optional[Path] = None,
) -> Path:
    """Persist today's Kite access_token atomically with strict 0600 permissions (owner read/write only)."""
    target = Path(session_file) if session_file is not None else resolve_kite_session_path(base_dir)
    payload = {
        "api_key_last4": api_key[-4:] if len(api_key) >= 4 else "",
        "user_id": user_id,
        "access_token": access_token,
        "saved_date_ist": datetime.now(IST).strftime("%Y-%m-%d"),
        "saved_at_ist": datetime.now(IST).isoformat(timespec="seconds"),
    }
    return atomic_write_json(target, payload)


def load_cached_kite_token(session_file: Optional[Path] = None, base_dir: Optional[Path] = None) -> Optional[str]:
    """Return KITE_ACCESS_TOKEN from env if set, else today's IST-valid cached token."""
    env_tok = os.environ.get("KITE_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok
    target = Path(session_file) if session_file is not None else resolve_kite_session_path(base_dir)
    data = safe_read_json(target, default={})
    if isinstance(data, dict) and data.get("saved_date_ist") == datetime.now(IST).strftime("%Y-%m-%d"):
        tok = str(data.get("access_token", "")).strip()
        return tok or None
    return None


def kite_login_flow(
    session_file: Path,
    request_token: Optional[str] = None,
    api_key_env: str = "KITE_API_KEY",
    api_secret_env: str = "KITE_API_SECRET",
) -> Dict[str, Any]:
    """Either print the daily Kite login URL or exchange request_token for a 0600-saved access_token."""
    api_key = os.environ.get(api_key_env, "").strip()
    if not api_key:
        return {
            "status": "missing_env",
            "message": f"Export {api_key_env} (and {api_secret_env} for token exchange) before running kite-login.",
        }
    try:
        from kiteconnect import KiteConnect  # type: ignore
    except ImportError:
        return {
            "status": "missing_sdk",
            "message": "kiteconnect SDK not installed. Run: pip install kiteconnect",
        }

    kite = KiteConnect(api_key=api_key)
    if not request_token:
        return {
            "status": "login_url",
            "login_url": kite.login_url(),
            "next_step": "Open login_url in your browser, complete 2FA/TOTP, copy ?request_token=... and re-run with --request-token <TOKEN>.",
        }

    api_secret = os.environ.get(api_secret_env, "").strip()
    if not api_secret:
        return {
            "status": "missing_env",
            "message": f"Export {api_secret_env} to exchange request_token for today's access_token.",
        }

    session = kite.generate_session(request_token.strip(), api_secret=api_secret)
    access_token = str(session["access_token"])
    user_id = str(session.get("user_id", ""))
    save_kite_session(session_file, api_key=api_key, access_token=access_token, user_id=user_id)
    return {
        "status": "authenticated",
        "user_id": user_id,
        "session_file": str(session_file),
        "permissions": "0600",
        "valid_until_ist": "Tomorrow 06:00 IST (Zerodha daily expiry)",
    }
