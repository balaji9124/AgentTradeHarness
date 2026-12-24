"""Zero-dependency macOS desktop + optional webhook alert notifier (strictly non-fatal)."""

from __future__ import annotations

import html
import json
import os
import platform
import subprocess
import urllib.parse
import urllib.request
from typing import Any, Dict


def _is_safe_http_url(url: str) -> bool:
    """Allow only http:// or https:// URLs with a non-empty host (blocks file:// and other schemes)."""
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


class Notifier:
    """Sends lightweight alerts for fills, exits, LLM catalyst warnings, and split anomalies."""

    def __init__(self, notify_cfg: Dict[str, Any] | None = None, dry_run: bool = False):
        cfg = notify_cfg or {}
        self.enabled = bool(cfg.get("enabled", True)) and not dry_run
        self.macos_desktop = bool(cfg.get("macos_desktop", True))
        self.webhook_url = str(cfg.get("webhook_url", "")).strip()
        self.telegram_enabled = bool(cfg.get("telegram_enabled", True))
        self.telegram_token = str(cfg.get("telegram_bot_token", "") or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
        self.telegram_chat_id = str(cfg.get("telegram_chat_id", "") or os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
        self.dry_run = dry_run
        self.history: list[Dict[str, str]] = []

    @staticmethod
    def _escape_applescript(text: str, max_len: int = 240) -> str:
        """Sanitize control characters, quotes, and newlines for safe notification display."""
        cleaned = str(text).replace("\\", "\\\\").replace('"', "'").replace("\r", " ").replace("\n", " ")
        return cleaned[:max_len]

    def send(self, title: str, message: str) -> bool:
        """Dispatch alert via enabled channels. Never raises to avoid interrupting trading logic."""
        self.history.append({"title": title, "message": message})
        if not self.enabled:
            return False

        sent = False
        if self.macos_desktop and platform.system() == "Darwin":
            try:
                safe_title = str(title).replace("\r", " ").replace("\n", " ")[:80]
                safe_msg = str(message).replace("\r", " ").replace("\n", " ")[:240]
                # Pass title & message via argv so quotes/backslashes/special chars can never inject AppleScript
                proc = subprocess.run(
                    [
                        "osascript",
                        "-e",
                        "on run argv",
                        "-e",
                        "display notification (item 2 of argv) with title (item 1 of argv)",
                        "-e",
                        "end run",
                        "--",
                        safe_title,
                        safe_msg,
                    ],
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
                sent = proc.returncode == 0
            except Exception:
                pass

        if self.webhook_url and _is_safe_http_url(self.webhook_url):
            try:
                body = json.dumps({"text": f"*{title}*\n{message}"}).encode("utf-8")
                req = urllib.request.Request(
                    self.webhook_url,
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": "NSE-Paper-Trader/1.0",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5):
                    sent = True
            except Exception:
                pass

        if self.telegram_enabled and self.telegram_token and self.telegram_chat_id:
            try:
                tg_url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
                tg_body = json.dumps(
                    {
                        "chat_id": self.telegram_chat_id,
                        "text": f"<b>{html.escape(str(title))}</b>\n{html.escape(str(message))}",
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    }
                ).encode("utf-8")
                tg_req = urllib.request.Request(
                    tg_url,
                    data=tg_body,
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": "NSE-Paper-Trader/1.0",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(tg_req, timeout=5):
                    sent = True
            except Exception:
                pass

        return sent
