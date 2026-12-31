#!/usr/bin/env python3
"""Detect duplicate writer or batch-committer processes on this host.

The IamAI repo runs exactly one writer_loop.py and one commit_batch.py per
writer identity (controlled by $IAMAII_WRITER).  When a caretaker restarts
the pair without first confirming the old processes are dead, orphan copies
accumulate — each one writes strokes and fights over .git/index.lock.

This tool inspects /proc (Linux) to find every python3 process whose
command line contains writer_loop.py or commit_batch.py, groups them by
role, and flags duplicates.

Exit codes:
  0  no duplicates (exactly 0 or 1 of each role)
  1  duplicates found
  2  unsupported platform or input error
"""

import os
import sys
from pathlib import Path


def _read_cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", errors="replace").replace("\x00", " ")
    except (PermissionError, FileNotFoundError, ProcessLookupError):
        return ""


def find_writer_processes() -> list[dict]:
    """Return list of {pid, role, cmdline} for writer/batch processes."""
    results = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        cmdline = _read_cmdline(pid)
        if "writer_loop.py" in cmdline:
            results.append({"pid": pid, "role": "writer", "cmdline": cmdline.strip()})
        elif "commit_batch.py" in cmdline:
            results.append({"pid": pid, "role": "batch", "cmdline": cmdline.strip()})
    return results


def detect_duplicates(procs: list[dict] | None = None) -> dict:
    """Return {writer: [pids], batch: [pids]} where len > 1 means duplicates."""
    if procs is None:
        procs = find_writer_processes()
    groups: dict[str, list[int]] = {"writer": [], "batch": []}
    for p in procs:
        role = p.get("role", "")
        if role in groups:
            groups[role].append(p["pid"])
    return {k: sorted(v) for k, v in groups.items() if len(v) > 1}


def main() -> int:
    dups = detect_duplicates()
    if not dups:
        print("no duplicate processes detected")
        return 0
    for role, pids in dups.items():
        print(f"DUPLICATE {role}: pids {pids} ({len(pids)} processes, expected 1)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
