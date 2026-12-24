"""Multi-Provider AI Analyst Brain (Local AI Server, OpenAI, Anthropic Claude, xAI Grok, Google Gemini, Custom) with asymmetric safety bounds."""

from __future__ import annotations

import json
import os
import stat
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.secure_store import (
    LLM_TOKEN_NAME,
    atomic_write_json,
    resolve_secret_path,
    safe_read_json,
)

DEFAULT_LLM_TOKEN_FILE = "state/.llm_token.json"

LLM_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "local": {
        "label": "Local AI Server",
        "base_url": "http://localhost:1234/v1",
        "default_model": "local-model",
        "env_vars": ("LOCAL_AI_API_KEY", "LM_API_TOKEN", "BIONIC_API_KEY"),
        "is_cloud": False,
        "presets": [],
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "env_vars": ("OPENAI_API_KEY",),
        "is_cloud": True,
        "presets": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1", "o3-mini"],
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-20250514",
        "env_vars": ("ANTHROPIC_API_KEY",),
        "is_cloud": True,
        "presets": ["claude-sonnet-4-20250514", "claude-3-5-sonnet-latest", "claude-3-5-haiku-latest"],
    },
    "xai": {
        "label": "xAI Grok",
        "base_url": "https://api.x.ai/v1",
        "default_model": "grok-3-mini",
        "env_vars": ("XAI_API_KEY",),
        "is_cloud": True,
        "presets": ["grok-3-mini", "grok-3", "grok-2-latest"],
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "env_vars": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "is_cloud": True,
        "presets": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    },
    "custom": {
        "label": "Custom OpenAI-Compatible",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "",
        "env_vars": ("CUSTOM_LLM_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY"),
        "is_cloud": True,
        "presets": [],
    },
}


def infer_llm_provider(llm_cfg: Dict[str, Any] | None = None) -> str:
    """Resolve normalized provider key from explicit config or base_url."""
    cfg = llm_cfg or {}
    explicit = str(cfg.get("provider", "") or "").strip().lower()
    if explicit in LLM_PROVIDERS:
        return explicit
    url = str(cfg.get("base_url", "") or "").strip().lower()
    if not url or "localhost" in url or "127.0.0.1" in url or "0.0.0.0" in url or "[::1]" in url:
        return "local"
    if "api.openai.com" in url:
        return "openai"
    if "api.anthropic.com" in url:
        return "anthropic"
    if "api.x.ai" in url:
        return "xai"
    if "generativelanguage.googleapis.com" in url:
        return "gemini"
    return "custom"


def resolve_llm_token_path(base_dir: Optional[Path] = None) -> Path:
    return resolve_secret_path(LLM_TOKEN_NAME, base_dir=base_dir, legacy_rel=DEFAULT_LLM_TOKEN_FILE)


def save_llm_api_token(
    token_file: Optional[Path],
    api_token: str,
    base_dir: Optional[Path] = None,
    provider: Optional[str] = None,
) -> Path:
    """Persist AI provider API key privately with 0600 permissions (never in config.yaml)."""
    target = Path(token_file) if token_file is not None else resolve_llm_token_path(base_dir)
    existing = safe_read_json(target, default={})
    data: Dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    providers_map = dict(data.get("providers")) if isinstance(data.get("providers"), dict) else {}
    clean_tok = api_token.strip()
    prov = (provider or "local").strip().lower()
    if prov not in LLM_PROVIDERS:
        prov = "custom"
    providers_map[prov] = clean_tok
    data["providers"] = providers_map
    if prov == "local" or provider is None:
        data["api_token"] = clean_tok
    return atomic_write_json(target, data)


def load_llm_api_token(
    llm_cfg: Dict[str, Any] | None = None,
    base_dir: Optional[Path] = None,
    provider: Optional[str] = None,
) -> str:
    """Resolve AI provider API key from config, provider env vars, or private 0600 store."""
    cfg = llm_cfg or {}
    prov = (provider or infer_llm_provider(cfg)).strip().lower()
    if prov not in LLM_PROVIDERS:
        prov = "custom"
    direct = str(cfg.get("api_token", "") or cfg.get("api_key", "")).strip()
    if direct:
        return direct
    env_candidates: List[str] = []
    custom_env = str(cfg.get("api_token_env", "") or "").strip()
    if custom_env:
        env_candidates.append(custom_env)
    env_candidates.extend(LLM_PROVIDERS[prov].get("env_vars", ()))
    for key in dict.fromkeys(env_candidates):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    tf = resolve_llm_token_path(base_dir)
    data = safe_read_json(tf, default={})
    if isinstance(data, dict):
        providers_map = data.get("providers")
        if isinstance(providers_map, dict):
            tok = str(providers_map.get(prov, "") or "").strip()
            if tok:
                return tok
        if prov == "local":
            tok = str(data.get("api_token", "") or "").strip()
            if tok:
                return tok
    return ""

from src.strategies import TradeSignal


@dataclass(frozen=True)
class MacroPosture:
    macro_risk_multiplier: float  # Strictly bounded to {0.0, 0.5, 1.0}
    regime_note: str
    source: str = "deterministic_default"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CandidateVerdict:
    action: str  # "APPROVE", "REDUCE_50", or "VETO"
    confidence_multiplier: float  # Strictly bounded to [0.0, 1.0] — LLM can NEVER increase risk
    event_blackout: bool
    rationale: str
    source: str = "deterministic_default"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PositionAudit:
    action: str  # "HOLD", "TIGHTEN_TO_BREAKEVEN", or "EXIT_AT_OPEN" — NEVER widens stops
    rationale: str
    source: str = "deterministic_default"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def fetch_yahoo_news_headlines(symbol: str, max_items: int = 5) -> List[str]:
    """Zero-dependency live headline fetcher for an NSE ticker via Yahoo Finance search API."""
    qs = urllib.parse.urlencode({"q": symbol, "newsCount": max_items, "quotesCount": 0})
    url = f"https://query1.finance.yahoo.com/v1/finance/search?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "NSE-Paper-Trader/1.0"
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("news", [])[:max_items]
        out: List[str] = []
        for it in items:
            title = str(it.get("title", "")).strip()
            pub = str(it.get("publisher", "")).strip()
            if title:
                out.append(f"{title} ({pub})" if pub else title)
        return out
    except Exception:
        return []


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = raw_text.strip()
    if "```" in text:
        parts = text.split("```")
        for part in parts:
            cleaned = part.strip()
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()
            if cleaned.startswith("{") and cleaned.endswith("}"):
                text = cleaned
                break
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in LLM response")
    return json.loads(text[start : end + 1])


class LocalLLMBrain:
    """Connects to Local AI Server, OpenAI, Anthropic Claude, xAI Grok, Google Gemini, or Custom OpenAI-compatible endpoints with asymmetric safety bounds."""

    def __init__(
        self,
        llm_cfg: Dict[str, Any] | None = None,
        transport: Optional[Callable[[List[Dict[str, str]]], str]] = None,
        base_dir: Optional[Path] = None,
    ):
        cfg = llm_cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.provider = infer_llm_provider(cfg)
        self.provider_meta = LLM_PROVIDERS.get(self.provider, LLM_PROVIDERS["local"])
        self.provider_label = str(self.provider_meta.get("label", "Local AI Server"))
        self.is_cloud = bool(self.provider_meta.get("is_cloud", False))
        default_url = str(self.provider_meta.get("base_url", "http://localhost:1234/v1"))
        raw_url = str(cfg.get("base_url", "") or "").strip()
        self.base_url = (raw_url or default_url).rstrip("/")
        default_model = str(self.provider_meta.get("default_model", "local-model"))
        raw_model = str(cfg.get("model", "") or "").strip()
        self.model = raw_model or default_model
        self.timeout_sec = float(cfg.get("timeout_sec", 60.0))
        self.temperature = float(cfg.get("temperature", 0.1))
        self.reasoning_effort = str(cfg.get("reasoning_effort", "default") or "default").strip().lower()
        self.context_length = int(cfg.get("context_length", 32768) or 32768)
        self.max_tokens = int(cfg.get("max_tokens", 4096) or 4096)
        self.fail_open = bool(cfg.get("fail_open", True))
        self.fetch_live_news = bool(cfg.get("fetch_live_news", True))
        self.api_token = load_llm_api_token(cfg, base_dir=base_dir, provider=self.provider)
        self._transport = transport
        self._resolved_model: Optional[str] = None
        self._resolved_base_url: Optional[str] = None

    def _auth_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = dict(extra or {})
        if self.provider == "anthropic":
            if self.api_token:
                headers["x-api-key"] = self.api_token
            headers["anthropic-version"] = "2023-06-01"
        elif self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    def _candidate_base_urls(self) -> List[str]:
        if self.is_cloud:
            return [self.base_url]
        urls = [self.base_url]
        if "localhost:" in self.base_url:
            # Prefer explicit IPv4 loopback fallback because macOS resolves localhost to ::1 first
            # while local inference servers often bind IPv4 127.0.0.1 only.
            urls.append(self.base_url.replace("localhost:", "127.0.0.1:"))
        for u in list(urls):
            if ":1234" in u:
                urls.append(u.replace(":1234", ":1235"))
            elif ":1235" in u:
                urls.append(u.replace(":1235", ":1234"))
        return list(dict.fromkeys(urls))

    def _probe_cloud(self, timeout: float = 4.0) -> Dict[str, Any]:
        presets = list(self.provider_meta.get("presets", []))
        active = (self.model or "").strip()
        if not active or active.lower() in ("local-model", "default", "auto"):
            active = str(self.provider_meta.get("default_model", "")) or (presets[0] if presets else "")
        if not self.api_token:
            return {
                "ok": False,
                "auth_required": True,
                "provider": self.provider,
                "provider_label": self.provider_label,
                "is_cloud": True,
                "base_url": self.base_url,
                "active_model": active,
                "models": presets,
                "error": f"{self.provider_label} API key required. Save your key in Settings.",
            }
        try:
            req = urllib.request.Request(f"{self.base_url}/models", headers=self._auth_headers())
            with urllib.request.urlopen(req, timeout=max(timeout, 4.0)) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            raw_items = payload.get("data") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
            if not raw_items and isinstance(payload, dict):
                raw_items = payload.get("models") or []
            live_models = [
                str(m.get("id") or m.get("name") or m.get("model") or "").strip()
                for m in raw_items
                if isinstance(m, dict) and (m.get("id") or m.get("name") or m.get("model"))
            ]
            merged = list(dict.fromkeys([*presets, *live_models]))
            if not active and merged:
                active = merged[0]
            self._resolved_base_url = self.base_url
            self._resolved_model = active
            return {
                "ok": True,
                "auth_required": False,
                "provider": self.provider,
                "provider_label": self.provider_label,
                "is_cloud": True,
                "base_url": self.base_url,
                "active_model": active,
                "models": merged,
                "fallback_used": False,
            }
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return {
                    "ok": False,
                    "auth_required": True,
                    "provider": self.provider,
                    "provider_label": self.provider_label,
                    "is_cloud": True,
                    "base_url": self.base_url,
                    "active_model": active,
                    "models": presets,
                    "error": f"HTTP {exc.code} Unauthorized — check your {self.provider_label} API key.",
                }
            # Some OpenAI-compatible gateways disable GET /models while allowing POST /chat/completions
            if exc.code in (404, 405) and self.api_token:
                self._resolved_base_url = self.base_url
                self._resolved_model = active
                return {
                    "ok": True,
                    "auth_required": False,
                    "provider": self.provider,
                    "provider_label": self.provider_label,
                    "is_cloud": True,
                    "base_url": self.base_url,
                    "active_model": active,
                    "models": presets,
                    "fallback_used": False,
                }
            return {
                "ok": False,
                "auth_required": False,
                "provider": self.provider,
                "provider_label": self.provider_label,
                "is_cloud": True,
                "base_url": self.base_url,
                "active_model": active,
                "models": presets,
                "error": f"HTTP {exc.code}: {exc.reason}",
            }
        except Exception as exc:
            return {
                "ok": False,
                "auth_required": False,
                "provider": self.provider,
                "provider_label": self.provider_label,
                "is_cloud": True,
                "base_url": self.base_url,
                "active_model": active,
                "models": presets,
                "error": str(exc),
            }

    def probe_connection(self, timeout: float = 2.0) -> Dict[str, Any]:
        """Probe configured AI provider (cloud API or local server with automatic 1234 <-> 1235 fallback)."""
        if self.is_cloud:
            return self._probe_cloud(timeout=max(timeout, 4.0))
        last_err = ""
        auth_required = False
        auth_url = ""
        for u in self._candidate_base_urls():
            try:
                req = urllib.request.Request(f"{u}/models", headers=self._auth_headers())
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                raw_items = payload.get("data") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
                if not raw_items and isinstance(payload, dict):
                    raw_items = payload.get("models") or []
                models = [
                    str(m.get("id") or m.get("name") or m.get("model") or "").strip()
                    for m in raw_items
                    if isinstance(m, dict) and (m.get("id") or m.get("name") or m.get("model"))
                ]
                # Prefer a model that is actually loaded in RAM (via local /api/v0/models)
                loaded_models: List[str] = []
                root_url = u[:-3] if u.endswith("/v1") else u
                try:
                    v0_req = urllib.request.Request(f"{root_url}/api/v0/models", headers=self._auth_headers())
                    with urllib.request.urlopen(v0_req, timeout=min(1.5, timeout)) as v0_resp:
                        v0_payload = json.loads(v0_resp.read().decode("utf-8"))
                    for item in v0_payload.get("data", []):
                        if isinstance(item, dict) and item.get("state") == "loaded":
                            mid = str(item.get("id", "")).strip()
                            if mid and "embed" not in mid.lower():
                                loaded_models.append(mid)
                except Exception:
                    pass
                chat_models = [m for m in models if "embed" not in m.lower()]
                if loaded_models:
                    active = loaded_models[0]
                else:
                    active = chat_models[0] if chat_models else (models[0] if models else "local-model")
                self._resolved_base_url = u
                raw = (self.model or "").strip()
                if not raw or raw.lower() in ("local-model", "default", "auto"):
                    self._resolved_model = active
                return {
                    "ok": True,
                    "auth_required": False,
                    "provider": self.provider,
                    "provider_label": self.provider_label,
                    "is_cloud": False,
                    "base_url": u,
                    "active_model": self._resolved_model or raw or active,
                    "models": models,
                    "fallback_used": u != self.base_url,
                }
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    auth_required = True
                    auth_url = u
                    last_err = f"HTTP 401 Unauthorized on {u} — Local AI Server API token required."
                    break
                last_err = str(exc)
            except Exception as exc:
                last_err = str(exc)
        return {
            "ok": False,
            "auth_required": auth_required,
            "provider": self.provider,
            "provider_label": self.provider_label,
            "is_cloud": False,
            "base_url": auth_url or self.base_url,
            "active_model": "",
            "models": [],
            "error": last_err or "Connection refused",
        }

    def _resolve_model(self) -> str:
        """Resolve active model ID from config, cloud preset, or local server discovery."""
        raw = (self.model or "").strip()
        if raw and raw.lower() not in ("local-model", "default", "auto"):
            return raw
        if self.is_cloud:
            return str(self.provider_meta.get("default_model", "")) or raw or "gpt-4o-mini"
        if self._resolved_model:
            return self._resolved_model
        info = self.probe_connection(timeout=min(3.0, self.timeout_sec))
        if info.get("ok") and info.get("active_model"):
            return str(info["active_model"])
        return raw or "local-model"

    def _root_url(self, base_url: Optional[str] = None) -> str:
        u = (base_url or self._resolved_base_url or self.base_url).rstrip("/")
        return u[:-3] if u.endswith("/v1") else u

    def list_models_detailed(self, timeout: float = 3.0) -> Dict[str, Any]:
        """List available models for the active provider (local RAM state or cloud presets/catalog)."""
        if self.is_cloud:
            probe = self.probe_connection(timeout=max(timeout, 4.0))
            presets = list(self.provider_meta.get("presets", []))
            raw_models = list(dict.fromkeys([*(probe.get("models") or []), *presets]))
            active = str(probe.get("active_model") or self._resolve_model())
            if active and active not in raw_models:
                raw_models.insert(0, active)
            detailed = [
                {
                    "id": mid,
                    "state": "loaded" if mid == active else "available",
                    "quantization": "cloud",
                    "arch": self.provider,
                    "type": "llm",
                    "max_context_length": 0,
                    "is_embedding": "embed" in mid.lower(),
                }
                for mid in raw_models
                if mid
            ]
            return {
                "ok": bool(probe.get("ok")),
                "auth_required": bool(probe.get("auth_required")),
                "provider": self.provider,
                "provider_label": self.provider_label,
                "is_cloud": True,
                "base_url": self.base_url,
                "active_model": active,
                "models": detailed,
                "error": probe.get("error", "") if not probe.get("ok") else "",
            }

        probe = self.probe_connection(timeout=timeout)
        if not probe.get("ok"):
            return {
                "ok": False,
                "auth_required": bool(probe.get("auth_required")),
                "provider": self.provider,
                "provider_label": self.provider_label,
                "is_cloud": False,
                "base_url": probe.get("base_url", self.base_url),
                "active_model": "",
                "models": [],
                "error": probe.get("error", "Connection refused"),
            }
        base_url = str(probe["base_url"])
        root = self._root_url(base_url)
        detailed: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(f"{root}/api/v0/models", headers=self._auth_headers())
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                v0 = json.loads(resp.read().decode("utf-8"))
            for item in v0.get("data", []):
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                mid = str(item["id"]).strip()
                mtype = str(item.get("type", "llm")).lower()
                is_embed = (mtype == "embeddings") or ("embed" in mid.lower())
                detailed.append(
                    {
                        "id": mid,
                        "state": str(item.get("state", "not-loaded")),
                        "quantization": str(item.get("quantization", "")),
                        "arch": str(item.get("arch", "")),
                        "type": mtype,
                        "max_context_length": int(item.get("max_context_length") or 0),
                        "is_embedding": is_embed,
                    }
                )
        except Exception:
            for mid in probe.get("models", []):
                detailed.append(
                    {
                        "id": mid,
                        "state": "loaded" if mid == probe.get("active_model") else "unknown",
                        "quantization": "",
                        "arch": "",
                        "type": "embeddings" if "embed" in mid.lower() else "llm",
                        "max_context_length": 0,
                        "is_embedding": "embed" in mid.lower(),
                    }
                )
        # Sort loaded models first, non-embedding before embedding
        detailed.sort(key=lambda m: (m["is_embedding"], 0 if m["state"] == "loaded" else 1, m["id"].lower()))
        return {
            "ok": True,
            "auth_required": False,
            "provider": self.provider,
            "provider_label": self.provider_label,
            "is_cloud": False,
            "base_url": base_url,
            "active_model": str(probe.get("active_model", "")),
            "models": detailed,
        }

    def unload_model(self, instance_id: str, timeout: float = 15.0) -> Dict[str, Any]:
        """Unload a loaded model instance from Local AI Server RAM."""
        if self.is_cloud:
            return {"ok": True, "cloud": True, "message": f"{self.provider_label} models are hosted in the cloud — nothing to unload locally."}
        if not instance_id.strip():
            return {"ok": False, "error": "Model instance_id is required."}
        probe = self.probe_connection(timeout=3.0)
        if not probe.get("ok"):
            return {"ok": False, "error": probe.get("error", "Local AI Server unreachable.")}
        root = self._root_url(str(probe["base_url"]))
        req = urllib.request.Request(
            f"{root}/api/v1/models/unload",
            data=json.dumps({"instance_id": instance_id.strip()}).encode("utf-8"),
            headers=self._auth_headers({"Content-Type": "application/json"}),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self._resolved_model = None
            return {"ok": True, "unloaded": instance_id.strip(), "response": data}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            return {"ok": False, "error": f"HTTP {exc.code}: {err_body}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def load_model(
        self,
        model_id: str,
        context_length: Optional[int] = None,
        unload_others: bool = True,
        timeout: float = 60.0,
    ) -> Dict[str, Any]:
        """Load a model directly into Local AI Server via /api/v1/models/load (no-op for cloud providers)."""
        target = model_id.strip()
        if self.is_cloud:
            self._resolved_model = target or self._resolve_model()
            return {"ok": True, "cloud": True, "model": self._resolved_model, "already_loaded": True, "unloaded": [], "base_url": self.base_url}
        if not target or target.lower() in ("local-model", "default", "auto"):
            return {"ok": False, "error": "Select a specific installed model to load."}
        info = self.list_models_detailed(timeout=3.0)
        if not info.get("ok"):
            return {"ok": False, "error": info.get("error", "Local AI Server unreachable.")}
        base_url = str(info["base_url"])
        root = self._root_url(base_url)

        # Already loaded?
        for m in info.get("models", []):
            if m["id"] == target and m["state"] == "loaded":
                self._resolved_model = target
                self._resolved_base_url = base_url
                return {"ok": True, "model": target, "already_loaded": True, "unloaded": [], "base_url": base_url}

        unloaded: List[str] = []
        if unload_others:
            for m in info.get("models", []):
                if m["state"] == "loaded" and m["id"] != target and not m["is_embedding"]:
                    res = self.unload_model(m["id"], timeout=15.0)
                    if res.get("ok"):
                        unloaded.append(m["id"])

        payload: Dict[str, Any] = {"model": target}
        ctx = int(context_length or self.context_length or 32768)
        if ctx > 0:
            payload["context_length"] = ctx

        req = urllib.request.Request(
            f"{root}/api/v1/models/load",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._auth_headers({"Content-Type": "application/json"}),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self._resolved_model = target
            self._resolved_base_url = base_url
            return {"ok": True, "model": target, "already_loaded": False, "unloaded": unloaded, "base_url": base_url, "response": data}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            try:
                parsed = json.loads(err_body)
                msg = parsed.get("error", {}).get("message") or err_body
            except Exception:
                msg = err_body
            return {"ok": False, "model": target, "unloaded": unloaded, "error": f"HTTP {exc.code}: {msg}"}
        except Exception as exc:
            return {"ok": False, "model": target, "unloaded": unloaded, "error": str(exc)}

    def _build_chat_payload(self, model_id: str, messages: List[Dict[str, str]], include_effort: bool = True) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": max(1024, int(self.max_tokens or 4096)),
        }
        effort = (self.reasoning_effort or "default").strip().lower()
        if include_effort and effort in ("off", "none", "low", "medium", "high"):
            payload["reasoning_effort"] = "none" if effort == "off" else effort
        return payload

    @staticmethod
    def _extract_reply_text(data: Dict[str, Any]) -> tuple[str, str]:
        """Return (final_content, reasoning_fallback) from an OpenAI-compatible chat completion payload."""
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        if "<think>" in content and "</think>" in content:
            after = content.split("</think>", 1)[1].strip()
            if after:
                content = after
        reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip()
        return content, reasoning

    def _chat_anthropic(self, model_id: str, messages: List[Dict[str, str]]) -> str:
        """Native Anthropic Messages API (/v1/messages) adapter using stdlib urllib."""
        system_parts: List[str] = []
        conv_messages: List[Dict[str, str]] = []
        for m in messages:
            role = str(m.get("role", "user")).strip().lower()
            content = str(m.get("content", ""))
            if role == "system":
                if content.strip():
                    system_parts.append(content.strip())
            else:
                conv_messages.append({"role": "assistant" if role == "assistant" else "user", "content": content})
        if not conv_messages:
            conv_messages = [{"role": "user", "content": "Hello"}]
        payload: Dict[str, Any] = {
            "model": model_id,
            "max_tokens": max(1024, int(self.max_tokens or 4096)),
            "temperature": self.temperature,
            "messages": conv_messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        req = urllib.request.Request(
            f"{self.base_url}/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._auth_headers({"Content-Type": "application/json"}),
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=max(self.timeout_sec, 60.0)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        blocks = data.get("content") or []
        texts = [
            str(b.get("text", "")).strip()
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text" and str(b.get("text", "")).strip()
        ]
        return "\n".join(texts).strip()

    def _chat(self, messages: List[Dict[str, str]]) -> str:
        if self._transport is not None:
            return self._transport(messages)

        model_id = self._resolve_model()
        if self.provider == "anthropic":
            return self._chat_anthropic(model_id, messages)

        active_base = self._resolved_base_url or self.base_url
        url = f"{active_base}/chat/completions"
        payload = self._build_chat_payload(model_id, messages, include_effort=True)

        def _send_raw(pl: Dict[str, Any]) -> Dict[str, Any]:
            req = urllib.request.Request(
                url,
                data=json.dumps(pl).encode("utf-8"),
                headers=self._auth_headers({"Content-Type": "application/json"}),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=max(self.timeout_sec, 60.0)) as resp:
                return json.loads(resp.read().decode("utf-8"))

        data: Optional[Dict[str, Any]] = None
        for _ in range(3):
            try:
                data = _send_raw(payload)
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 400:
                    raise
                err_body = exc.read().decode("utf-8", errors="replace").lower()
                changed = False
                if "max_completion_tokens" in err_body and "max_tokens" in payload:
                    payload["max_completion_tokens"] = payload.pop("max_tokens")
                    changed = True
                if "reasoning" in err_body or "unknown" in err_body or "invalid" in err_body:
                    if "reasoning_effort" in payload:
                        payload.pop("reasoning_effort", None)
                        changed = True
                if "temperature" in err_body and "temperature" in payload:
                    payload.pop("temperature", None)
                    changed = True
                if not changed:
                    raise
        if data is None:
            raise RuntimeError("AI completion request failed after parameter fallback.")

        content, reasoning = self._extract_reply_text(data)
        if content:
            return content
        # Reasoning models can exhaust token budget inside reasoning_content before writing content.
        # Retry once with lower reasoning effort so we always get a concise final answer.
        retry_pl = dict(payload)
        retry_pl["reasoning_effort"] = "low" if retry_pl.get("reasoning_effort") not in ("low", "none") else "none"
        tok_key = "max_completion_tokens" if "max_completion_tokens" in retry_pl else "max_tokens"
        retry_pl[tok_key] = max(4096, int(retry_pl.get(tok_key, 4096)))
        try:
            retry_data = _send_raw(retry_pl)
            r_content, r_reasoning = self._extract_reply_text(retry_data)
            if r_content:
                return r_content
            if r_reasoning:
                return r_reasoning
        except Exception:
            pass
        return reasoning or ""

    def assess_macro_posture(
        self,
        india_vix: float | None,
        breadth_pct: float,
        nifty_above_ema100: bool,
        headlines: Optional[List[str]] = None,
    ) -> MacroPosture:
        """Return bounded macro_risk_multiplier in {0.0, 0.5, 1.0}."""
        # Hard deterministic floor first (even before asking LLM)
        if india_vix is not None and india_vix >= 26.0:
            return MacroPosture(0.0, f"Deterministic VIX halt (India VIX {india_vix:.1f} >= 26).", "deterministic_vix")

        det_mult = 0.5 if (india_vix is not None and india_vix >= 20.0) else 1.0
        if not self.enabled:
            return MacroPosture(det_mult, f"Deterministic posture (VIX={india_vix}, breadth={breadth_pct:.1f}%).", "deterministic")

        news = headlines if headlines is not None else (fetch_yahoo_news_headlines("^NSEI", 5) if self.fetch_live_news else [])
        prompt = {
            "task": "Assess Indian NSE macro risk posture for today's equity swing session.",
            "india_vix": india_vix,
            "watchlist_breadth_pct": round(breadth_pct, 1),
            "nifty_above_ema100": nifty_above_ema100,
            "macro_headlines": news,
            "output_schema": {
                "macro_risk_multiplier": "one of 1.0 (normal), 0.5 (cautious), 0.0 (defensive/no new longs)",
                "regime_note": "concise 1-sentence reason",
            },
        }
        try:
            raw = self._chat(
                [
                    {
                        "role": "system",
                        "content": "You are an institutional Indian NSE risk officer. Reply ONLY with valid JSON matching output_schema.",
                    },
                    {"role": "user", "content": json.dumps(prompt)},
                ]
            )
            parsed = _extract_json_object(raw)
            val = float(parsed.get("macro_risk_multiplier", det_mult))
            # Asymmetric safety: LLM can never exceed deterministic ceiling
            bounded = min(det_mult, 0.0 if val <= 0.25 else (0.5 if val <= 0.75 else 1.0))
            return MacroPosture(bounded, str(parsed.get("regime_note", "LLM macro assessment")), "llm_brain")
        except Exception as exc:
            fallback = det_mult if self.fail_open else 0.0
            return MacroPosture(fallback, f"LLM unavailable ({exc}); using fail-safe multiplier {fallback}.", "fallback")

    def vet_candidate(
        self,
        signal: TradeSignal,
        rs_vs_nifty: float | None = None,
        india_vix: float | None = None,
        headlines: Optional[List[str]] = None,
    ) -> CandidateVerdict:
        """Pre-trade due-diligence gate. Can ONLY APPROVE, REDUCE_50, or VETO (never increases risk)."""
        if not self.enabled:
            return CandidateVerdict("APPROVE", 1.0, False, "LLM gate disabled; deterministic pass.", "deterministic")

        news = headlines if headlines is not None else (fetch_yahoo_news_headlines(signal.symbol, 5) if self.fetch_live_news else [])
        prompt = {
            "task": "Perform pre-trade due diligence on this NSE BUY LIMIT setup. VETO if earnings/results are imminent (<4 days), or if there is a regulatory/SEBI/USFDA/fraud/guidance-cut red flag.",
            "signal": signal.to_dict(),
            "rs_vs_nifty_63d": round(rs_vs_nifty, 4) if rs_vs_nifty is not None else None,
            "india_vix": india_vix,
            "recent_headlines": news,
            "output_schema": {
                "action": "APPROVE | REDUCE_50 | VETO",
                "event_blackout": "true or false",
                "rationale": "concise 1-sentence justification",
            },
        }
        try:
            raw = self._chat(
                [
                    {
                        "role": "system",
                        "content": "You are a strict NSE equity analyst doing pre-trade risk veto. Reply ONLY with valid JSON.",
                    },
                    {"role": "user", "content": json.dumps(prompt)},
                ]
            )
            parsed = _extract_json_object(raw)
            action = str(parsed.get("action", "APPROVE")).upper().strip()
            event_blackout = bool(parsed.get("event_blackout", False))
            if event_blackout or action == "VETO":
                return CandidateVerdict("VETO", 0.0, event_blackout, str(parsed.get("rationale", "Vetoed by LLM")), "llm_brain")
            if action == "REDUCE_50":
                return CandidateVerdict("REDUCE_50", 0.5, False, str(parsed.get("rationale", "Half-sized by LLM")), "llm_brain")
            return CandidateVerdict("APPROVE", 1.0, False, str(parsed.get("rationale", "Approved by LLM")), "llm_brain")
        except Exception as exc:
            if self.fail_open:
                return CandidateVerdict("APPROVE", 1.0, False, f"LLM unavailable ({exc}); fail-open APPROVE.", "fallback")
            return CandidateVerdict("VETO", 0.0, False, f"LLM unavailable ({exc}); fail-closed VETO.", "fallback")

    def audit_open_position(
        self,
        symbol: str,
        position: Dict[str, Any],
        headlines: Optional[List[str]] = None,
    ) -> PositionAudit:
        """Overnight/daily catalyst check on open positions. Can ONLY HOLD, TIGHTEN_TO_BREAKEVEN, or EXIT_AT_OPEN."""
        if not self.enabled:
            return PositionAudit("HOLD", "LLM position audit disabled.", "deterministic")

        news = headlines if headlines is not None else (fetch_yahoo_news_headlines(symbol, 5) if self.fetch_live_news else [])
        if not news:
            return PositionAudit("HOLD", "No fresh headlines found; maintain deterministic stops.", "deterministic")

        prompt = {
            "task": "Audit an open NSE long position for thesis-breaking negative catalysts (earnings miss, fraud, SEBI/USFDA action, CEO exit). Only recommend TIGHTEN_TO_BREAKEVEN or EXIT_AT_OPEN on clear material negative news.",
            "symbol": symbol,
            "entry_price": position.get("entry_price"),
            "current_stop_loss": position.get("stop_loss"),
            "bars_held": position.get("bars_held"),
            "recent_headlines": news,
            "output_schema": {
                "action": "HOLD | TIGHTEN_TO_BREAKEVEN | EXIT_AT_OPEN",
                "rationale": "concise 1-sentence reason",
            },
        }
        try:
            raw = self._chat(
                [
                    {
                        "role": "system",
                        "content": "You are a disciplined NSE portfolio risk manager. Reply ONLY with valid JSON.",
                    },
                    {"role": "user", "content": json.dumps(prompt)},
                ]
            )
            parsed = _extract_json_object(raw)
            action = str(parsed.get("action", "HOLD")).upper().strip()
            if action not in ("HOLD", "TIGHTEN_TO_BREAKEVEN", "EXIT_AT_OPEN"):
                action = "HOLD"
            return PositionAudit(action, str(parsed.get("rationale", "LLM audit")), "llm_brain")
        except Exception as exc:
            return PositionAudit("HOLD", f"LLM unavailable ({exc}); retaining deterministic stops.", "fallback")

    def rank_competing_candidates(
        self,
        candidates: List[TradeSignal],
        slots_available: int,
    ) -> List[TradeSignal]:
        """Qualitative tie-breaker when more deterministic leaders fire than open slots remain."""
        if not self.enabled or len(candidates) <= max(1, slots_available):
            return candidates

        prompt = {
            "task": f"Rank these {len(candidates)} approved NSE setups from highest to lowest conviction for {slots_available} remaining slot(s).",
            "candidates": [
                {
                    "symbol": s.symbol,
                    "strategy": s.strategy_name,
                    "reward_to_risk": s.reward_to_risk,
                    "confidence": s.confidence,
                    "rationale": s.rationale,
                }
                for s in candidates
            ],
            "output_schema": {"ordered_symbols": ["SYM1.NS", "SYM2.NS"]},
        }
        try:
            raw = self._chat(
                [
                    {
                        "role": "system",
                        "content": "You are an NSE portfolio allocator. Reply ONLY with valid JSON containing ordered_symbols.",
                    },
                    {"role": "user", "content": json.dumps(prompt)},
                ]
            )
            parsed = _extract_json_object(raw)
            order = [str(s) for s in parsed.get("ordered_symbols", [])]
            by_sym = {s.symbol: s for s in candidates}
            ranked = [by_sym[sym] for sym in order if sym in by_sym]
            seen = {s.symbol for s in ranked}
            ranked.extend(s for s in candidates if s.symbol not in seen)
            return ranked
        except Exception:
            return candidates

    def generate_weekly_forensics(self, review_packet: Dict[str, Any]) -> Dict[str, Any]:
        """Analyze paper-trading logs and propose at most 2 bounded config.yaml adjustments."""
        if not self.enabled:
            return {
                "status": "disabled",
                "note": "Enable AI Analyst (llm_brain.enabled: true) in Settings to run weekly forensics.",
            }

        prompt = {
            "task": "Perform post-trade forensics on this NSE PAPER_ONLY pilot packet. Identify top failure patterns and propose AT MOST 2 bounded config.yaml parameter changes for backtest validation.",
            "packet": review_packet,
            "output_schema": {
                "summary": "2-sentence performance diagnosis",
                "failure_patterns": ["pattern 1", "pattern 2"],
                "proposed_config_diffs": [
                    {"key": "strategy.exits.trailing_atr_mult", "suggested_value": 1.65, "reason": "short reason"}
                ],
            },
        }
        try:
            raw = self._chat(
                [
                    {
                        "role": "system",
                        "content": "You are a senior quantitative researcher reviewing an NSE paper-trading pilot. Reply ONLY with valid JSON.",
                    },
                    {"role": "user", "content": json.dumps(prompt)},
                ]
            )
            return {"status": "ok", "forensics": _extract_json_object(raw)}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def classify_news_impact(
        self,
        symbol: str,
        headlines: List[str],
        is_holding: bool = False,
    ) -> Dict[str, str]:
        """Classify fresh headlines as THESIS_BREAKER, HIGH_IMPACT_BULLISH, or NOISE."""
        if not headlines:
            return {"impact": "NOISE", "summary": "No headlines."}
        if not self.enabled:
            joined = " ".join(headlines).lower()
            bear_kw = ("fraud", "sebi ban", "usfda warning", "raid", "default", "resigns abruptly", "guidance cut", "massive loss")
            if any(k in joined for k in bear_kw):
                return {"impact": "THESIS_BREAKER", "summary": f"Keyword risk flag detected in {symbol} news."}
            return {"impact": "NOISE", "summary": "LLM disabled; no deterministic red-flag keywords."}

        prompt = {
            "task": "Classify these fresh NSE headlines for material trading impact. Use THESIS_BREAKER only for major negative catalysts (fraud, regulatory action, earnings shock, guidance cut, sudden CEO exit). Use HIGH_IMPACT_BULLISH only for major order wins, strong earnings beat, or M&A catalyst. Otherwise NOISE.",
            "symbol": symbol,
            "is_currently_held": is_holding,
            "headlines": headlines,
            "output_schema": {
                "impact": "THESIS_BREAKER | HIGH_IMPACT_BULLISH | NOISE",
                "summary": "concise 1-sentence plain-English takeaway",
            },
        }
        try:
            raw = self._chat(
                [
                    {"role": "system", "content": "You are an institutional NSE equity news triage desk. Reply ONLY with valid JSON."},
                    {"role": "user", "content": json.dumps(prompt)},
                ]
            )
            parsed = _extract_json_object(raw)
            imp = str(parsed.get("impact", "NOISE")).upper().strip()
            if imp not in ("THESIS_BREAKER", "HIGH_IMPACT_BULLISH", "NOISE"):
                imp = "NOISE"
            return {"impact": imp, "summary": str(parsed.get("summary", headlines[0]))}
        except Exception as exc:
            return {"impact": "NOISE", "summary": f"News classifier unavailable ({exc})."}

    def answer_advisor_query(
        self,
        question: str,
        context_packet: Dict[str, Any],
    ) -> str:
        """On-call financial advisor Q&A grounded strictly in live NSE quotes, mechanics, news, and portfolio state."""
        if not self.enabled:
            mech = context_packet.get("mechanics")
            if isinstance(mech, dict):
                trend = "uptrend" if mech.get("ltp", 0) > mech.get("ema50", 0) else "below EMA50"
                return (
                    f"Deterministic summary (AI Analyst disabled): {context_packet.get('symbol')} is at ₹{mech.get('ltp')} "
                    f"({trend}, RSI {mech.get('rsi14')}, RVOL {mech.get('rvol')}x, 3M RS {mech.get('rs_63d_pct')}%)."
                )
            return "AI Analyst is disabled. Enable it in Settings or use /pulse, /portfolio, or /ask <SYMBOL> for live deterministic metrics."

        prompt = {
            "user_question": question,
            "live_context": context_packet,
            "instructions": (
                "Answer concisely in 3-5 bullet points or 2-3 short sentences as a sharp, pragmatic Indian NSE "
                "financial advisor. Cite ONLY numbers present in live_context. Never fabricate prices, never guarantee returns, "
                "and highlight key downside risk / stop-loss discipline."
            ),
        }
        try:
            raw = self._chat(
                [
                    {
                        "role": "system",
                        "content": "You are a disciplined personal Indian NSE equity trading advisor on call. Be concrete, concise, and strictly grounded in the provided data.",
                    },
                    {"role": "user", "content": json.dumps(prompt, default=str)},
                ]
            )
            return raw.strip()
        except Exception as exc:
            return f"AI Analyst ({self.provider_label}) unavailable ({exc}). Check AI Settings for {self.base_url}."
