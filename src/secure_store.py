"""Cross-platform secure storage for secrets, broker/OAuth sessions, and PII outside the codebase.

Default OS-native locations (overridable via ``NSE_ADVISOR_DATA_DIR``):
- macOS:   ``~/Library/Application Support/nse-paper-trader``
- Windows: ``%LOCALAPPDATA%\\nse-paper-trader``
- Linux:   ``${XDG_DATA_HOME:-~/.local/share}/nse-paper-trader``

All directories are created with ``0700`` permissions and all JSON files are written
atomically with ``0600`` owner-only permissions on POSIX systems. Missing or corrupt files
are handled gracefully without raising errors, and any legacy files in ``<repo>/state/``
are transparently migrated into the OS-native secure folder on first access.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

APP_DIR_NAME = "nse-paper-trader"
ENV_DATA_DIR = "NSE_ADVISOR_DATA_DIR"

# Canonical filenames stored inside the OS-native secure directory
KITE_SESSION_NAME = "kite_session.json"
TELEGRAM_SESSION_NAME = "telegram_session.json"
LLM_TOKEN_NAME = "llm_token.json"
TICKERTAPE_SESSION_NAME = "tickertape_mcp_session.json"
TICKERTAPE_PORTFOLIO_NAME = "tickertape_portfolio.json"
DAILY_ADVISORY_NAME = "daily_portfolio_advisory.json"


def get_secure_data_dir(
    app_name: str = APP_DIR_NAME,
    *,
    platform_override: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Path:
    """Return the OS-appropriate user-private directory outside the repository."""
    environ = env if env is not None else os.environ
    explicit = str(environ.get(ENV_DATA_DIR, "") or "").strip()
    if explicit:
        return Path(explicit).expanduser()

    plat = (platform_override or sys.platform).lower()
    if plat == "darwin":
        return Path.home() / "Library" / "Application Support" / app_name
    if plat.startswith("win"):
        local_app = str(environ.get("LOCALAPPDATA", "") or "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / app_name
    xdg = str(environ.get("XDG_DATA_HOME", "") or "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return base / app_name


def _is_temp_sandbox(path: Optional[Path]) -> bool:
    """Return True when ``path`` lives inside the OS temp directory (used by unit tests)."""
    if path is None:
        return False
    try:
        resolved = Path(path).resolve()
        tmp_roots = {Path(tempfile.gettempdir()).resolve()}
        if Path("/tmp").exists():
            tmp_roots.add(Path("/tmp").resolve())
        if Path("/private/tmp").exists():
            tmp_roots.add(Path("/private/tmp").resolve())
        for root in tmp_roots:
            try:
                resolved.relative_to(root)
                return True
            except ValueError:
                continue
    except Exception:
        return False
    return False


def ensure_secure_dir(directory: Path) -> Path:
    """Create ``directory`` if missing and restrict permissions to ``0700`` on POSIX."""
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(directory, stat.S_IRWXU)
        except Exception:
            pass
    return directory


def atomic_write_json(path: Path, data: Any) -> Path:
    """Atomically write JSON with strict ``0600`` owner-only permissions on POSIX."""
    ensure_secure_dir(path.parent)
    serialized = json.dumps(data, indent=2).encode("utf-8")
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    if os.name != "nt":
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, serialized)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.chmod(tmp_path, 0o600)
        except Exception:
            pass
    else:
        tmp_path.write_bytes(serialized)
    os.replace(tmp_path, path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
    return path


def safe_read_json(path: Path, default: Any = None) -> Any:
    """Read JSON gracefully; return ``default`` if file is missing, empty, or corrupted."""
    if not path.exists():
        return default
    try:
        raw = path.read_text(encoding="utf-8").strip()
        if not raw:
            return default
        return json.loads(raw)
    except Exception:
        return default


def update_secret_json(path: Path, updates: Dict[str, Any]) -> Dict[str, Any]:
    """Agile partial update of a secret/PII JSON file (creates if missing, removes keys set to None)."""
    current = safe_read_json(path, default={})
    if not isinstance(current, dict):
        current = {}
    for k, v in updates.items():
        if v is None:
            current.pop(k, None)
        else:
            current[k] = v
    atomic_write_json(path, current)
    return current


def delete_secret_file(path: Path) -> bool:
    """Delete a secret/PII file if present; return True if removed."""
    try:
        if path.exists():
            path.unlink()
            return True
    except Exception:
        pass
    return False


def resolve_secret_path(
    filename: str,
    *,
    base_dir: Optional[Path] = None,
    legacy_rel: Optional[str] = None,
    migrate_legacy: bool = True,
) -> Path:
    """Resolve a secret/PII file path to the OS-native secure directory (with agile legacy migration).

    When running inside an isolated temporary directory (e.g., unit tests passing a tmp ``base_dir``)
    and ``NSE_ADVISOR_DATA_DIR`` is not set, keeps files inside ``base_dir`` so tests never touch
    the host user's real OS data folder.
    """
    if not os.environ.get(ENV_DATA_DIR) and _is_temp_sandbox(base_dir):
        if legacy_rel:
            return Path(base_dir) / legacy_rel  # type: ignore[arg-type]
        return Path(base_dir) / "state" / filename  # type: ignore[arg-type]

    target = get_secure_data_dir() / filename
    if migrate_legacy and legacy_rel and not target.exists():
        legacy_root = Path(base_dir) if base_dir is not None else Path(".")
        legacy_path = legacy_root / legacy_rel
        if legacy_path.exists() and legacy_path.is_file():
            data = safe_read_json(legacy_path, default=None)
            if data is not None:
                try:
                    atomic_write_json(target, data)
                    legacy_path.unlink()
                except Exception:
                    return legacy_path
    return target
