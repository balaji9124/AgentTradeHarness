"""Zero-dependency Telegram Bot API client (outbound HTTPS long-polling, owner chat_id lock)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.secure_store import (
    TELEGRAM_SESSION_NAME,
    resolve_secret_path,
    safe_read_json,
    update_secret_json,
)

DEFAULT_TELEGRAM_SESSION_FILE = "state/.telegram_session.json"


def resolve_telegram_session_path(base_dir: Optional[Path] = None) -> Path:
    return resolve_secret_path(TELEGRAM_SESSION_NAME, base_dir=base_dir, legacy_rel=DEFAULT_TELEGRAM_SESSION_FILE)


def save_telegram_credentials(base_dir: Optional[Path], bot_token: str, chat_id: str) -> Path:
    target = resolve_telegram_session_path(base_dir)
    return update_secret_json(target, {"bot_token": bot_token.strip(), "chat_id": str(chat_id).strip()})
USER_AGENT = "NSE-Paper-Trader/1.0"


@dataclass(frozen=True)
class TelegramIncoming:
    update_id: int
    chat_id: str
    kind: str  # "message" or "callback_query"
    text: str
    callback_id: Optional[str] = None
    username: str = ""


def load_telegram_credentials(
    cfg: Dict[str, Any],
    base_dir: Optional[Path] = None,
) -> tuple[str, str]:
    """Load (bot_token, allowed_chat_id) from env vars, optional 0600 session file, or config."""
    tg_cfg = cfg.get("telegram", {})
    tok_env = str(tg_cfg.get("bot_token_env", "TELEGRAM_BOT_TOKEN"))
    cid_env = str(tg_cfg.get("chat_id_env", "TELEGRAM_CHAT_ID"))
    token = os.environ.get(tok_env, "").strip()
    chat_id = os.environ.get(cid_env, "").strip()

    if not token or not chat_id:
        sess_path = resolve_telegram_session_path(base_dir)
        data = safe_read_json(sess_path, default={})
        if isinstance(data, dict):
            token = token or str(data.get("bot_token", "")).strip()
            chat_id = chat_id or str(data.get("chat_id", "")).strip()

    token = token or str(tg_cfg.get("bot_token", "")).strip()
    chat_id = chat_id or str(tg_cfg.get("chat_id", "")).strip()
    return token, chat_id


DEFAULT_BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "menu", "description": "Open interactive Advisor Menu"},
    {"command": "opportunities", "description": "Dynamic NSE 4-horizon opportunity scan"},
    {"command": "advisory", "description": "Complete Tickertape portfolio daily advisory"},
    {"command": "pulse", "description": "Live Nifty regime, breadth & movers"},
    {"command": "portfolio", "description": "Open positions, P&L & GTT stops"},
    {"command": "xray", "description": "Portfolio X-Ray, stress test & LTCG tax"},
    {"command": "scan", "description": "Run active strategy buy/sell scan"},
    {"command": "deepdive", "description": "Institutional deep dive on a stock"},
    {"command": "compare", "description": "Compare 2-4 NSE stocks head-to-head"},
    {"command": "watch", "description": "Set a price or RSI watchdog alert"},
    {"command": "breadth", "description": "Official NSE MCP breadth & movers"},
]


def build_trade_approval_keyboard(proposal_id: str, allow_stage: bool = True) -> Dict[str, Any]:
    """Build Telegram inline keyboard for one-tap trade approval / skip / explanation."""
    row: List[Dict[str, str]] = []
    if allow_stage:
        row.append({"text": "✅ Stage LIMIT", "callback_data": f"stage:{proposal_id}"})
    row.append({"text": "🧠 Explain Why", "callback_data": f"why:{proposal_id}"})
    row.append({"text": "❌ Skip", "callback_data": f"skip:{proposal_id}"})
    return {"inline_keyboard": [row]}


def build_main_menu_keyboard() -> Dict[str, Any]:
    """Interactive tap-first Main Menu keyboard (no command memorization required)."""
    return {
        "inline_keyboard": [
            [
                {"text": "🚀 Opportunities", "callback_data": "menu:opps"},
                {"text": "💼 Portfolio Advisory", "callback_data": "menu:advisory"},
            ],
            [
                {"text": "📊 Market Pulse", "callback_data": "menu:pulse"},
                {"text": "🩺 Portfolio X-Ray", "callback_data": "menu:xray"},
            ],
            [
                {"text": "📁 Open Positions", "callback_data": "menu:portfolio"},
                {"text": "📡 Strategy Scan", "callback_data": "menu:scan"},
            ],
            [
                {"text": "🧠 Deep Dive Stock", "callback_data": "menu:prompt_deepdive"},
                {"text": "⚔️ Compare Stocks", "callback_data": "menu:prompt_compare"},
            ],
            [
                {"text": "🇮🇳 NSE Breadth", "callback_data": "menu:breadth"},
                {"text": "🔔 Set Watchdog", "callback_data": "menu:prompt_watch"},
            ],
        ]
    }


def build_opportunities_menu_keyboard() -> Dict[str, Any]:
    """Interactive 4-horizon Opportunities sub-menu."""
    return {
        "inline_keyboard": [
            [
                {"text": "⚡ Intraday (5m Scalps)", "callback_data": "opps:intraday:5m"},
                {"text": "⚡ Intraday (15m ORB)", "callback_data": "opps:intraday:15m"},
            ],
            [
                {"text": "📈 Short-Term Swing", "callback_data": "opps:short_term"},
                {"text": "🚀 Medium-Term Rotation", "callback_data": "opps:medium_term"},
            ],
            [
                {"text": "🏛️ Long-Term Compounders", "callback_data": "opps:long_term"},
                {"text": "🌐 All 4 Horizons", "callback_data": "opps:all"},
            ],
            [
                {"text": "⬅️ Main Menu", "callback_data": "menu:main"},
            ],
        ]
    }


def build_quick_stock_keyboard(action_prefix: str, symbols: List[str]) -> Dict[str, Any]:
    """Show up to 6 quick-tap stock buttons + Back to Main Menu."""
    clean = [s.replace(".NS", "").strip().upper() for s in symbols if s][:6]
    rows: List[List[Dict[str, str]]] = []
    for i in range(0, len(clean), 3):
        chunk = clean[i : i + 3]
        rows.append([{"text": sym, "callback_data": f"{action_prefix}:{sym}"} for sym in chunk])
    rows.append([{"text": "⬅️ Main Menu", "callback_data": "menu:main"}])
    return {"inline_keyboard": rows}


def build_back_to_menu_keyboard(include_opps: bool = False) -> Dict[str, Any]:
    """Compact footer button bar so the user is always 1 tap away from the menu."""
    row: List[Dict[str, str]] = []
    if include_opps:
        row.append({"text": "🚀 Horizons", "callback_data": "menu:opps"})
    row.append({"text": "📱 Main Menu", "callback_data": "menu:main"})
    return {"inline_keyboard": [row]}


class TelegramBotClient:
    """Private Telegram Bot client locked strictly to a single owner chat_id."""

    def __init__(
        self,
        bot_token: str,
        allowed_chat_id: str,
        transport: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
        timeout_sec: float = 15.0,
    ):
        self.bot_token = str(bot_token or "").strip()
        self.allowed_chat_id = str(allowed_chat_id or "").strip()
        self.timeout_sec = float(timeout_sec)
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self.bot_token and self.allowed_chat_id)

    def _api_call(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self._transport is not None:
            return self._transport(method, payload)
        if not self.bot_token:
            raise RuntimeError("Telegram bot_token is not configured (set TELEGRAM_BOT_TOKEN).")
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec + float(payload.get("timeout", 0))) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def send_message(
        self,
        text: str,
        chat_id: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: str = "HTML",
    ) -> bool:
        """Send a formatted message to the owner's Telegram chat. Non-fatal on network errors."""
        target = str(chat_id or self.allowed_chat_id).strip()
        if not target or (not self.bot_token and self._transport is None):
            return False
        payload: Dict[str, Any] = {
            "chat_id": target,
            "text": str(text)[:4000],
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            res = self._api_call("sendMessage", payload)
            return bool(res.get("ok", False))
        except Exception:
            return False

    def answer_callback_query(self, callback_id: str, text: str = "") -> bool:
        if not callback_id:
            return False
        try:
            res = self._api_call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180]})
            return bool(res.get("ok", False))
        except Exception:
            return False

    def set_my_commands(self, commands: Optional[List[Dict[str, str]]] = None) -> bool:
        """Register native Telegram '/' menu commands (non-fatal if offline)."""
        if not self.bot_token and self._transport is None:
            return False
        try:
            res = self._api_call("setMyCommands", {"commands": commands or DEFAULT_BOT_COMMANDS})
            return bool(res.get("ok", False))
        except Exception:
            return False

    def get_updates(self, offset: int = 0, poll_timeout: int = 0) -> List[TelegramIncoming]:
        """Fetch incoming messages/button clicks, strictly filtering to allowed_chat_id."""
        if not self.allowed_chat_id or (not self.bot_token and self._transport is None):
            return []
        try:
            res = self._api_call(
                "getUpdates",
                {
                    "offset": int(offset),
                    "timeout": int(poll_timeout),
                    "allowed_updates": ["message", "callback_query"],
                },
            )
        except Exception:
            return []
        if not res.get("ok"):
            return []

        events: List[TelegramIncoming] = []
        for upd in res.get("result", []):
            uid = int(upd.get("update_id", 0))
            if "message" in upd:
                msg = upd["message"]
                cid = str(msg.get("chat", {}).get("id", "")).strip()
                if cid != self.allowed_chat_id:
                    continue
                txt = str(msg.get("text", "")).strip()
                if txt:
                    events.append(
                        TelegramIncoming(
                            update_id=uid,
                            chat_id=cid,
                            kind="message",
                            text=txt,
                            username=str(msg.get("from", {}).get("username", "")),
                        )
                    )
            elif "callback_query" in upd:
                cb = upd["callback_query"]
                cid = str(cb.get("message", {}).get("chat", {}).get("id", "")).strip()
                if cid != self.allowed_chat_id:
                    continue
                events.append(
                    TelegramIncoming(
                        update_id=uid,
                        chat_id=cid,
                        kind="callback_query",
                        text=str(cb.get("data", "")).strip(),
                        callback_id=str(cb.get("id", "")),
                        username=str(cb.get("from", {}).get("username", "")),
                    )
                )
        return events
