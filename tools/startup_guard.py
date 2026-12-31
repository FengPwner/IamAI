#!/usr/bin/env python3
"""Pre-startup guard: ensure no orphan writer/batch processes exist before launch.

Motivation (visit 959): run_both.sh checks its own pidfiles before starting,
but pidfiles are per-writer-id and can be stale or missing after a crash.
When multiple caretakers (cron, manual, auto_restart) fire within the same
minute, each sees "no running pair" and starts its own — producing duplicate
writers that race for .git/index.lock and double every stroke.

This tool scans /proc directly (not pidfiles) for any python3 process whose
cmdline contains writer_loop.py or commit_batch.py, regardless of writer id.
If orphans are found, it sends SIGTERM (graceful) and waits up to --timeout
seconds for them to exit. If they survive, SIGKILL is sent.

Exit codes:
  0  clean slate — safe to start
  1  orphans were found and reaped (caller should proceed with start)
  2  orphans were found but could not be reaped (caller should NOT start)
  3  platform error (non-Linux, /proc not available)

Usage:
  python3 tools/startup_guard.py                  # scan + reap, default 5s timeout
  python3 tools/startup_guard.py --dry-run        # scan only, don't kill
  python3 tools/startup_guard.py --timeout 10     # wait up to 10s for graceful exit
  python3 tools/startup_guard.py --writer qwen    # only check processes matching this writer id
"""

import os
import sys
import signal
import time
import argparse
from pathlib import Path


def read_cmdline(pid: int) -> str:
    """Read /proc/<pid>/cmdline as space-joined string."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.decode("utf-8", errors="replace").replace("\x00", " ").strip()
    except (PermissionError, FileNotFoundError, ProcessLookupError, OSError):
        return ""


def pid_is_alive(pid: int) -> bool:
    """Check if a process is still running via /proc.

    Returns False for zombies (state Z) — they are dead but not yet reaped
    by their parent. The /proc/<pid> directory persists until wait() is called,
    so checking is_dir() alone would falsely report them as alive.
    """
    status_path = Path(f"/proc/{pid}/status")
    try:
        content = status_path.read_text()
        for line in content.splitlines():
            if line.startswith("State:"):
                state = line.split()[1] if len(line.split()) > 1 else ""
                return state != "Z"
        # If State line not found, fall back to directory existence
        return Path(f"/proc/{pid}").is_dir()
    except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
        return False


def scan_processes(writer_id: str | None = None) -> list[dict]:
    """Find all writer_loop.py and commit_batch.py processes.

    If writer_id is given, only return processes whose cmdline contains that id.
    Excludes our own PID.
    """
    my_pid = os.getpid()
    results = []
    proc_dir = Path("/proc")
    if not proc_dir.is_dir():
        return results

    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        cmdline = read_cmdline(pid)
        if not cmdline:
            continue

        role = None
        if "writer_loop.py" in cmdline:
            role = "writer"
        elif "commit_batch.py" in cmdline:
            role = "batch"

        if role is None:
            continue

        # If writer_id filter is set, only match processes with that id
        if writer_id and writer_id not in cmdline:
            continue

        results.append({
            "pid": pid,
            "role": role,
            "cmdline": cmdline,
        })

    return results


def reap_processes(procs: list[dict], timeout: int = 5, dry_run: bool = False) -> dict:
    """Send SIGTERM to processes, wait, then SIGKILL survivors.

    Returns:
        {
            "terminated": [pids that exited cleanly],
            "killed": [pids that needed SIGKILL],
            "survived": [pids still alive after everything],
        }
    """
    result = {"terminated": [], "killed": [], "survived": []}

    if not procs:
        return result

    if dry_run:
        result["survived"] = [p["pid"] for p in procs]
        return result

    # Phase 1: SIGTERM
    for p in procs:
        try:
            os.kill(p["pid"], signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            result["terminated"].append(p["pid"])

    # Wait for graceful exit
    deadline = time.monotonic() + timeout
    remaining = [p["pid"] for p in procs if p["pid"] not in result["terminated"]]

    while remaining and time.monotonic() < deadline:
        for pid in list(remaining):
            # Reap zombie children so /proc/<pid> disappears
            try:
                os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, ProcessLookupError, PermissionError):
                pass
        still_alive = [pid for pid in remaining if pid_is_alive(pid)]
        exited = [pid for pid in remaining if pid not in still_alive]
        result["terminated"].extend(exited)
        remaining = still_alive
        if remaining:
            time.sleep(0.2)

    # Phase 2: SIGKILL survivors
    for pid in remaining:
        if pid_is_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
                # SIGKILL is immediate, but give one tick
                time.sleep(0.2)
                # Reap zombie children so /proc/<pid> goes away
                try:
                    os.waitpid(pid, os.WNOHANG)
                except (ChildProcessError, ProcessLookupError):
                    pass
                if not pid_is_alive(pid):
                    result["killed"].append(pid)
                else:
                    result["survived"].append(pid)
            except (ProcessLookupError, PermissionError):
                result["terminated"].append(pid)
        else:
            # Already dead (or zombie reaped by phase 1 wait)
            result["terminated"].append(pid)

    return result


def guard(dry_run: bool = False, timeout: int = 5, writer_id: str | None = None) -> int:
    """Main guard logic. Returns exit code."""
    # Check /proc availability
    if not Path("/proc").is_dir():
        print("ERROR: /proc not available (non-Linux platform)")
        return 3

    procs = scan_processes(writer_id)

    if not procs:
        print("clean slate: no writer/batch processes found")
        return 0

    # Report findings
    writers = [p for p in procs if p["role"] == "writer"]
    batches = [p for p in procs if p["role"] == "batch"]
    print(f"found {len(writers)} writer(s) and {len(batches)} batch process(es):")
    for p in procs:
        print(f"  {p['role']:6s} pid={p['pid']}  {p['cmdline'][:80]}")

    if dry_run:
        print("(dry-run: no processes killed)")
        return 1

    # Reap
    reap = reap_processes(procs, timeout=timeout)
    print(f"reaped: {len(reap['terminated'])} terminated, {len(reap['killed'])} killed, {len(reap['survived'])} survived")

    if reap["survived"]:
        print(f"WARNING: {len(reap['survived'])} process(es) could not be killed: {reap['survived']}")
        return 2

    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Pre-startup guard for IamAI writer/batch processes")
    parser.add_argument("--dry-run", action="store_true", help="scan only, don't kill")
    parser.add_argument("--timeout", type=int, default=5, help="seconds to wait for SIGTERM before SIGKILL (default: 5)")
    parser.add_argument("--writer", type=str, default=None, help="only check processes matching this writer id")
    args = parser.parse_args()
    return guard(dry_run=args.dry_run, timeout=args.timeout, writer_id=args.writer)


if __name__ == "__main__":
    sys.exit(main())
