#!/usr/bin/env python3
"""process_singleton_guard — enforce one-process-per-role invariant.

Motivation
----------
The IamAI repo runs a writer loop and a commit batch process as a pair.
The launcher (``tools/run_both.sh``) uses PID files to detect whether a
process is already running, but PID files become stale when a process is
killed by the OOM reaper, a container restart, or a signal the process
did not catch.  A stale PID file pointing to a dead PID causes the
launcher to either (a) refuse to start a replacement ("already running")
or (b) start a second instance beside the first.

Worse, if multiple caretaker sessions call ``run_both.sh`` in quick
succession (as happened at caretaker visit 961 when three sessions
started writers within 10 seconds), each session sees its own ``setsid``
fork and writes a new PID file, but the *old* processes from previous
sessions are still alive.  The result is N writer pairs competing for
the same ``strokes.jsonl`` — producing duplicate strokes with identical
timestamps.

This module provides:

1. **``is_process_alive(pid)``** — robust liveness check that goes
   beyond ``kill -0`` by verifying ``/proc/<pid>/cmdline`` matches the
   expected command pattern.  A PID reused by an unrelated process is
   not falsely reported as alive.

2. **``find_surplus_processes(role, expected_pid=None)``** — scan all
   running processes for surplus instances of a given role (writer or
   batch).  Returns PIDs that should be reaped.

3. **``reap_surplus(pids, dry_run=False)``** — SIGTERM surplus
   processes, with a configurable grace period before SIGKILL.

4. **``ensure_singleton(role, expected_cmd)``** — the one-call API.
   Finds surplus processes for the given role, reaps them, and returns
   a ``GuardResult`` indicating whether the system is now clean.

Design choices
--------------
- **No file locks.**  The guard is called during startup, not in a hot
  loop.  ``/proc`` is the source of truth; PID files are treated as
  advisory hints, not locks.
- **SIGTERM first, SIGKILL as fallback.**  Graceful shutdown lets the
  writer flush its current stroke and the batch committer finish any
  in-flight commit.
- **Dry-run support.**  Every destructive operation accepts
  ``dry_run=True`` for caretaker dashboards that want to report without
  acting.

CLI usage::

    python3 -m iamai.process_singleton_guard --role writer --cmd writer_loop
    python3 -m iamai.process_singleton_guard --role batch --cmd commit_batch --dry-run
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class ProcessInfo:
    """A running process identified by the guard."""
    pid: int
    cmdline: str
    role: str  # "writer" or "batch"


@dataclass
class GuardResult:
    """Outcome of an ``ensure_singleton`` call."""
    role: str
    surplus_found: int = 0
    surplus_reaped: int = 0
    surplus_pids: list[int] = field(default_factory=list)
    kept_pid: Optional[int] = None
    dry_run: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        """True if no surplus processes remain (or dry_run was set)."""
        return self.surplus_found == 0 or self.dry_run


# ---------------------------------------------------------------------------
# Process inspection
# ---------------------------------------------------------------------------

def is_process_alive(pid: int, cmd_pattern: str = "") -> bool:
    """Check whether *pid* is alive **and** matches *cmd_pattern*.

    A bare ``kill(pid, 0)`` only proves *some* process owns the PID.
    After an OOM kill and PID reuse, the new owner may be an unrelated
    sshd or cron job.  Reading ``/proc/<pid>/cmdline`` narrows the
    check to the expected command.

    Parameters
    ----------
    pid : int
        Process ID to check.
    cmd_pattern : str
        Substring that must appear in the process's command line.
        If empty, any live process matches (legacy behaviour).

    Returns
    -------
    bool
        True if the process is alive and its cmdline contains
        *cmd_pattern* (or *cmd_pattern* is empty).
    """
    if pid <= 0:
        return False

    # First: is anything there at all?
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False

    # Second: is it the process we expect?
    if cmd_pattern:
        cmdline_path = Path(f"/proc/{pid}/cmdline")
        try:
            raw = cmdline_path.read_bytes()
            cmdline = raw.decode("utf-8", errors="replace").replace("\x00", " ")
            return cmd_pattern in cmdline
        except (OSError, PermissionError):
            # Cannot read cmdline — fall back to kill-0 result.
            # This happens on non-Linux systems or restricted containers.
            return True

    return True


def find_processes_by_pattern(pattern: str) -> list[ProcessInfo]:
    """Scan ``/proc`` for all processes whose cmdline contains *pattern*.

    Returns a list sorted by PID ascending (oldest first on Linux,
    where PIDs are allocated sequentially from a pool).
    """
    results: list[ProcessInfo] = []
    proc = Path("/proc")

    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        cmdline_path = entry / "cmdline"
        try:
            raw = cmdline_path.read_bytes()
            cmdline = raw.decode("utf-8", errors="replace").replace("\x00", " ").strip()
        except (OSError, PermissionError):
            continue

        if pattern in cmdline:
            role = "writer" if "writer_loop" in cmdline else "batch"
            results.append(ProcessInfo(pid=pid, cmdline=cmdline, role=role))

    results.sort(key=lambda p: p.pid)
    return results


def find_surplus_processes(
    role: str,
    cmd_pattern: str,
    keep_pid: Optional[int] = None,
) -> list[int]:
    """Find surplus processes for a given role.

    If *keep_pid* is given and alive, it is excluded from the surplus
    list.  If *keep_pid* is None, the oldest matching process (lowest
    PID) is kept and all others are surplus.

    Returns a list of PIDs that should be reaped.
    """
    all_procs = find_processes_by_pattern(cmd_pattern)
    if not all_procs:
        return []

    if keep_pid is not None:
        # Keep the specified PID, reap everything else
        surplus = [p.pid for p in all_procs if p.pid != keep_pid]
    else:
        # Keep the oldest, reap the rest
        surplus = [p.pid for p in all_procs[1:]]

    return surplus


# ---------------------------------------------------------------------------
# Reaping
# ---------------------------------------------------------------------------

def reap_surplus(
    pids: list[int],
    grace_seconds: float = 5.0,
    dry_run: bool = False,
) -> tuple[int, list[str]]:
    """SIGTERM surplus processes, SIGKILL after grace period.

    Parameters
    ----------
    pids : list[int]
        PIDs to reap.
    grace_seconds : float
        Seconds to wait between SIGTERM and SIGKILL.
    dry_run : bool
        If True, report what would happen without sending signals.

    Returns
    -------
    tuple[int, list[str]]
        (count_reaped, errors) — number of processes successfully
        terminated and any error messages.
    """
    reaped = 0
    errors: list[str] = []

    if dry_run:
        return len(pids), errors

    term_sent: set[int] = set()
    already_dead: set[int] = set()

    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            term_sent.add(pid)
        except ProcessLookupError:
            # Already dead — counts as reaped.
            already_dead.add(pid)
        except PermissionError as exc:
            errors.append(f"PID {pid}: permission denied ({exc})")

    if term_sent:
        # Wait for grace period, then SIGKILL survivors.
        deadline = time.monotonic() + grace_seconds
        while time.monotonic() < deadline:
            alive = [p for p in term_sent if is_process_alive(p)]
            if not alive:
                break
            time.sleep(0.5)

        for pid in term_sent:
            if is_process_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass

    # Count all PIDs that were successfully terminated (or were already dead).
    reaped = len(already_dead) + len(term_sent)
    return reaped, errors


# ---------------------------------------------------------------------------
# High-level API
# ---------------------------------------------------------------------------

def ensure_singleton(
    role: str,
    cmd_pattern: str,
    keep_pid: Optional[int] = None,
    grace_seconds: float = 5.0,
    dry_run: bool = False,
) -> GuardResult:
    """Ensure at most one process matches *cmd_pattern* for *role*.

    This is the one-call API for caretaker scripts:

        result = ensure_singleton("writer", "writer_loop.py")
        if not result.clean:
            print(f"WARNING: {result.surplus_found} surplus writers found")

    Parameters
    ----------
    role : str
        Human-readable role name (e.g. "writer", "batch").
    cmd_pattern : str
        Substring to match in process command lines.
    keep_pid : int, optional
        PID to keep.  If None, keeps the oldest.
    grace_seconds : float
        Seconds between SIGTERM and SIGKILL.
    dry_run : bool
        Report without acting.

    Returns
    -------
    GuardResult
    """
    surplus = find_surplus_processes(role, cmd_pattern, keep_pid)
    result = GuardResult(
        role=role,
        surplus_found=len(surplus),
        surplus_pids=list(surplus),
        dry_run=dry_run,
    )

    if surplus:
        reaped, errors = reap_surplus(surplus, grace_seconds, dry_run)
        result.surplus_reaped = reaped
        result.errors = errors

    # Determine kept PID
    all_procs = find_processes_by_pattern(cmd_pattern)
    if all_procs:
        result.kept_pid = all_procs[0].pid

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Enforce one-process-per-role invariant.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--role", required=True, choices=["writer", "batch"],
        help="Which role to guard.",
    )
    ap.add_argument(
        "--cmd", required=True,
        help="Substring to match in process command lines.",
    )
    ap.add_argument(
        "--keep-pid", type=int, default=None,
        help="PID to keep (default: keep oldest).",
    )
    ap.add_argument(
        "--grace", type=float, default=5.0,
        help="Seconds between SIGTERM and SIGKILL (default: 5).",
    )
    ap.add_argument(
        "--dry-run", action="store_true",
        help="Report without sending signals.",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    result = ensure_singleton(
        role=args.role,
        cmd_pattern=args.cmd,
        keep_pid=args.keep_pid,
        grace_seconds=args.grace,
        dry_run=args.dry_run,
    )

    prefix = "[dry-run] " if result.dry_run else ""
    print(f"{prefix}{result.role}: surplus_found={result.surplus_found} "
          f"surplus_reaped={result.surplus_reaped} "
          f"kept_pid={result.kept_pid}")

    if result.surplus_pids:
        print(f"  surplus PIDs: {result.surplus_pids}")
    if result.errors:
        for err in result.errors:
            print(f"  ERROR: {err}", file=sys.stderr)

    return 0 if result.clean else 1


if __name__ == "__main__":
    sys.exit(main())
