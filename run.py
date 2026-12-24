#!/usr/bin/env python3
"""Zero-setup cross-platform launcher for NSE Paper Trader & Financial Research Copilot.

Works from ANY working directory on macOS, Linux, and Windows:
  - `python3 run.py`                       -> launches Web Dashboard on http://127.0.0.1:8585 with auto-reload
  - `python3 run.py --no-reload`           -> launches Web Dashboard without file-watch auto-reload
  - `python3 run.py dashboard --port 8585` -> launches Web Dashboard with custom flags
  - `python3 run.py doctor`                -> runs any CLI subcommand from src.pilot_runner

Automatically creates `.venv` and installs `requirements.txt` on first run if dependencies
are missing in the active Python interpreter.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent
os.chdir(str(REPO_ROOT))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.bootstrap import ensure_dependencies  # noqa: E402


def _snapshot_py_mtimes(watch_dir: Path) -> Dict[str, int]:
    """Return {relative_path: mtime_ns} for all Python files under watch_dir."""
    snap: Dict[str, int] = {}
    if not watch_dir.exists():
        return snap
    for p in watch_dir.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        try:
            snap[str(p.relative_to(REPO_ROOT))] = p.stat().st_mtime_ns
        except OSError:
            continue
    return snap


def _find_changed_file(before: Dict[str, int], after: Dict[str, int]) -> Optional[str]:
    for path, mtime in after.items():
        if before.get(path) != mtime:
            return path
    for path in before:
        if path not in after:
            return path
    return None


def _terminate_child(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=4.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


def _run_with_autoreload(child_args: List[str], poll_interval: float = 0.8) -> int:
    """Supervise the dashboard process and restart cleanly whenever any file in src/ changes."""
    watch_dir = REPO_ROOT / "src"
    env = dict(os.environ)
    env["NSE_RELOADER_CHILD"] = "1"

    restart_count = 0
    proc: Optional[subprocess.Popen] = None

    def _spawn(is_reload: bool) -> subprocess.Popen:
        args = list(child_args)
        if is_reload and "--no-browser" not in args:
            args.append("--no-browser")
        return subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), *args],
            cwd=str(REPO_ROOT),
            env=env,
        )

    def _handle_sig(_signum, _frame):
        if proc is not None:
            _terminate_child(proc)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    print("[RELOAD] Auto-reload active — watching src/*.py for changes (pass --no-reload to disable).", flush=True)
    snap = _snapshot_py_mtimes(watch_dir)
    proc = _spawn(is_reload=False)

    try:
        while True:
            time.sleep(poll_interval)
            new_snap = _snapshot_py_mtimes(watch_dir)
            changed = _find_changed_file(snap, new_snap)
            if changed:
                snap = new_snap
                restart_count += 1
                print(f"\n[RELOAD #{restart_count}] Detected change in {changed} — restarting dashboard...", flush=True)
                _terminate_child(proc)
                proc = _spawn(is_reload=True)
                continue

            rc = proc.poll()
            if rc is not None:
                # If the child exited cleanly (e.g. --help or deliberate shutdown), exit too.
                return int(rc)
    except KeyboardInterrupt:
        if proc is not None:
            _terminate_child(proc)
        return 0


def _normalize_cli_args(raw_args: List[str]) -> tuple[List[str], bool]:
    """Normalize CLI args, extract --no-reload / --reload, and default flag-only calls to `dashboard`."""
    use_reload: Optional[bool] = None
    cleaned: List[str] = []
    for arg in raw_args:
        if arg == "--no-reload":
            use_reload = False
        elif arg == "--reload":
            use_reload = True
        else:
            cleaned.append(arg)

    if not cleaned:
        cleaned = ["dashboard", "--port", "8585"]
    elif cleaned[0].startswith("-"):
        # e.g. `python3 run.py --no-browser` -> `dashboard --port 8585 --no-browser`
        prefix = ["dashboard"]
        if "--port" not in cleaned:
            prefix.extend(["--port", "8585"])
        cleaned = prefix + cleaned

    is_dashboard = len(cleaned) > 0 and cleaned[0] == "dashboard"
    if use_reload is None:
        use_reload = is_dashboard
    return cleaned, bool(is_dashboard and use_reload)


def main() -> None:
    raw_args = sys.argv[1:]
    cli_args, should_reload = _normalize_cli_args(raw_args)
    ensure_dependencies(
        repo_root=REPO_ROOT,
        reexec_argv=[str(Path(__file__).resolve()), *raw_args],
    )

    if should_reload and os.environ.get("NSE_RELOADER_CHILD") != "1":
        raise SystemExit(_run_with_autoreload(cli_args))

    sys.argv = ["src.pilot_runner", *cli_args]
    from src.pilot_runner import main as pilot_main

    pilot_main()


if __name__ == "__main__":
    main()
