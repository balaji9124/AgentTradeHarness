"""Zero-setup cross-platform dependency bootstrapper (macOS, Windows, Linux).

Uses ONLY the Python standard library so it can run safely on any fresh Python 3.9+
interpreter before third-party packages (numpy, pandas, PyYAML) are installed.

Behavior:
  1. Fast-path (<1 ms): if all required packages are importable, returns immediately.
  2. If any package is missing, automatically creates/reuses `<repo>/.venv`, installs
     `requirements.txt` inside `.venv` (never modifying global system Python / avoiding
     PEP 668 externally-managed-environment errors), and re-execs the exact command
     inside `.venv`.
  3. All progress logs go to `sys.stderr` so JSON/MCP `stdout` protocols stay clean.
  4. Set `NSE_ADVISOR_NO_BOOTSTRAP=1` to disable automatic installation (e.g. CI/offline).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import venv
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

REQUIRED_IMPORTS: Tuple[str, ...] = ("numpy", "pandas", "yaml")
ENV_BOOTSTRAPPED = "NSE_ADVISOR_BOOTSTRAPPED"
ENV_NO_BOOTSTRAP = "NSE_ADVISOR_NO_BOOTSTRAP"


def find_missing_packages(required: Sequence[str] = REQUIRED_IMPORTS) -> List[str]:
    """Return the subset of required top-level modules not currently importable."""
    missing: List[str] = []
    for mod in required:
        if importlib.util.find_spec(mod) is None:
            missing.append(mod)
    return missing


def get_venv_python(repo_root: Path, platform_name: Optional[str] = None) -> Path:
    """Return the expected Python executable inside `<repo_root>/.venv` for the given OS."""
    plat = platform_name or sys.platform
    venv_dir = Path(repo_root) / ".venv"
    if plat == "win32":
        return venv_dir / "Scripts" / "python.exe"
    py3 = venv_dir / "bin" / "python3"
    if py3.exists():
        return py3
    py = venv_dir / "bin" / "python"
    return py if py.exists() else py3


def _venv_has_packages(venv_py: Path, required: Sequence[str] = REQUIRED_IMPORTS) -> bool:
    if not venv_py.exists():
        return False
    check_code = (
        "import importlib.util, sys; "
        f"mods = {list(required)!r}; "
        "sys.exit(0 if all(importlib.util.find_spec(m) is not None for m in mods) else 1)"
    )
    try:
        res = subprocess.run(
            [str(venv_py), "-c", check_code],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        return res.returncode == 0
    except Exception:
        return False


def _create_venv(venv_dir: Path) -> None:
    try:
        venv.EnvBuilder(with_pip=True).create(str(venv_dir))
    except Exception:
        subprocess.check_call([sys.executable, "-m", "venv", str(venv_dir)], stdout=sys.stderr)


def _install_requirements(venv_py: Path, req_file: Path) -> None:
    if not req_file.exists():
        raise RuntimeError(f"requirements.txt not found at {req_file}")
    print(
        f"[bootstrap] Installing required packages from {req_file.name} into {venv_py.parent.parent}...",
        file=sys.stderr,
        flush=True,
    )
    # Upgrade pip quietly (best-effort; do not fail if offline cache or older pip works)
    subprocess.run(
        [str(venv_py), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--upgrade", "pip"],
        stdout=sys.stderr,
        stderr=sys.stderr,
        check=False,
    )
    subprocess.check_call(
        [str(venv_py), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req_file)],
        stdout=sys.stderr,
        stderr=sys.stderr,
    )


def ensure_dependencies(
    repo_root: Optional[Path] = None,
    reexec_argv: Optional[Sequence[str]] = None,
    required: Sequence[str] = REQUIRED_IMPORTS,
) -> bool:
    """Ensure all required third-party packages are available; bootstrap `.venv` and re-exec if not.

    Returns False immediately when all dependencies are already importable in the current
    Python interpreter. Never returns when it re-execs into `.venv` (replaces process or exits).
    """
    missing = find_missing_packages(required)
    if not missing:
        return False

    if os.environ.get(ENV_NO_BOOTSTRAP) == "1":
        raise RuntimeError(
            f"Missing required Python packages: {', '.join(missing)}. "
            f"Install with: pip install -r requirements.txt (auto-bootstrap disabled via {ENV_NO_BOOTSTRAP}=1)."
        )

    if os.environ.get(ENV_BOOTSTRAPPED) == "1":
        raise RuntimeError(
            f"Auto-bootstrap completed, but packages are still missing: {', '.join(missing)}. "
            "Check your internet connection and run: pip install -r requirements.txt"
        )

    root = Path(repo_root).resolve() if repo_root else Path(__file__).resolve().parent.parent
    venv_dir = root / ".venv"
    venv_py = get_venv_python(root)
    req_file = root / "requirements.txt"

    if not venv_py.exists():
        print(
            f"[bootstrap] Missing packages ({', '.join(missing)}). Creating local virtual environment at {venv_dir}...",
            file=sys.stderr,
            flush=True,
        )
        _create_venv(venv_dir)
        venv_py = get_venv_python(root)

    if not _venv_has_packages(venv_py, required):
        _install_requirements(venv_py, req_file)

    env = os.environ.copy()
    env[ENV_BOOTSTRAPPED] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{root}{os.pathsep}{existing_pp}" if existing_pp else str(root)

    if reexec_argv is not None:
        cmd = [str(venv_py), *list(reexec_argv)]
    else:
        cmd = [str(venv_py), *sys.argv]

    os.chdir(str(root))
    if sys.platform == "win32":
        rc = subprocess.call(cmd, env=env)
        raise SystemExit(rc)
    os.execve(str(venv_py), cmd, env)
    return True
