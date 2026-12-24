"""POSIX file lock preventing concurrent paper-step / live-paper state races."""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class StateLockError(RuntimeError):
    """Raised when another pilot_runner instance already holds the state lock."""


@contextmanager
def acquire_state_lock(lock_path: Path) -> Iterator[None]:
    """Acquire an exclusive non-blocking POSIX lock on lock_path."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("w", encoding="utf-8")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StateLockError(
                f"Another nse-paper-trader process is already running (lock held: {lock_path})."
            ) from exc
        fh.write("locked\n")
        fh.flush()
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()
