"""git_lock_monitor.py — detect and diagnose stale .git/index.lock files.

A stale index.lock is the #1 cause of "another git process seems to be running"
errors that block automated commits. This module provides:

  - lock_age(repo_path): seconds since the lock was created (None if absent)
  - lock_holder_pid(repo_path): PID of the process holding the lock, or None
  - lock_status(repo_path): LockStatus dataclass with full diagnosis
  - safe_cleanup(repo_path): remove stale lock if holder is dead, returns bool

Usage:
    from iamai.git_lock_monitor import lock_status, safe_cleanup
    status = lock_status("/path/to/repo")
    if status.stale:
        safe_cleanup("/path/to/repo")
"""

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class LockStatus:
    """Diagnosis of the current .git/index.lock state."""

    exists: bool
    age_seconds: Optional[float] = None
    holder_pid: Optional[int] = None
    holder_alive: bool = False
    stale: bool = False

    @property
    def healthy(self) -> bool:
        """No lock, or lock is held by a living process."""
        if not self.exists:
            return True
        return self.holder_alive

    def summary(self) -> str:
        if not self.exists:
            return "no lock file"
        if self.holder_alive:
            return f"lock held by pid {self.holder_pid} (alive, age {self.age_seconds:.0f}s)"
        return f"STALE lock (age {self.age_seconds:.0f}s, holder pid {self.holder_pid} dead)"


def _lock_path(repo_path: str) -> Path:
    return Path(repo_path) / ".git" / "index.lock"


def lock_age(repo_path: str) -> Optional[float]:
    """Seconds since the lock file was last modified. None if absent."""
    p = _lock_path(repo_path)
    if not p.exists():
        return None
    return time.time() - p.stat().st_mtime


def lock_holder_pid(repo_path: str) -> Optional[int]:
    """Try to find the PID of the process holding the lock.

    Uses fuser-style check on the lock file. Falls back to None.
    """
    p = _lock_path(repo_path)
    if not p.exists():
        return None
    try:
        # Read /proc to find processes with this file open
        proc = Path("/proc")
        lock_inode = p.stat().st_ino
        for pid_dir in proc.iterdir():
            if not pid_dir.name.isdigit():
                continue
            fd_dir = pid_dir / "fd"
            if not fd_dir.exists():
                continue
            try:
                for fd in fd_dir.iterdir():
                    try:
                        if fd.stat().st_ino == lock_inode:
                            return int(pid_dir.name)
                    except (OSError, PermissionError):
                        continue
            except (OSError, PermissionError):
                continue
    except (OSError, PermissionError):
        pass
    return None


def _pid_alive(pid: int) -> bool:
    """Check if a process is still running."""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def lock_status(repo_path: str) -> LockStatus:
    """Full diagnosis of the .git/index.lock state."""
    p = _lock_path(repo_path)
    if not p.exists():
        return LockStatus(exists=False)

    age = lock_age(repo_path)
    pid = lock_holder_pid(repo_path)
    alive = _pid_alive(pid) if pid is not None else False

    # A lock with no living holder is stale
    stale = not alive

    return LockStatus(
        exists=True,
        age_seconds=age,
        holder_pid=pid,
        holder_alive=alive,
        stale=stale,
    )


def safe_cleanup(repo_path: str, max_age_seconds: float = 300.0) -> bool:
    """Remove a stale lock file if its holder is dead.

    Only removes locks older than max_age_seconds (default 5 minutes)
    to avoid racing with a process that just started.
    Returns True if a lock was removed, False otherwise.
    """
    status = lock_status(repo_path)
    if not status.exists:
        return False
    if status.holder_alive:
        return False
    if status.age_seconds is not None and status.age_seconds < max_age_seconds:
        return False
    p = _lock_path(repo_path)
    try:
        p.unlink()
        return True
    except OSError:
        return False
