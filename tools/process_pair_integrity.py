#!/usr/bin/env python3
"""Verify writer-batch process pair integrity.

The IamAI repo must run exactly one writer_loop.py and one commit_batch.py
per writer identity.  When caretakers restart without reaping, surplus pairs
accumulate — each racing for .git/index.lock and doubling strokes.

This tool goes beyond detection (process_duplicate_detector.py) by:
  1. Computing an integrity score (100 = perfect, 0 = total failure)
  2. Classifying the failure mode: surplus, deficit, mismatch, orphan
  3. Identifying which processes to keep (oldest PID = likely original)
  4. Providing a reap plan: which PIDs to kill and in what order

Integrity score formula:
  - 100: exactly 1 writer + 1 batch, both alive
  -  75: both roles present but surplus processes exist
  -  50: one role missing entirely (deficit)
  -  25: surplus on one role AND deficit on the other (mismatch)
  -   0: no processes at all (total failure)

Exit codes:
  0  integrity = 100 (pair is clean)
  1  integrity < 100 (needs attention)
  2  platform error or bad arguments
"""

import os
import sys
import signal
from pathlib import Path
from datetime import datetime, timezone


def read_cmdline(pid: int) -> str:
    """Read /proc/<pid>/cmdline, return space-joined string."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.decode("utf-8", errors="replace").replace("\x00", " ").strip()
    except (PermissionError, FileNotFoundError, ProcessLookupError, OSError):
        return ""


def read_start_time(pid: int) -> float:
    """Read /proc/<pid>/stat field 22 (starttime in clock ticks since boot).

    Returns 0.0 if unreadable.  Lower value = started earlier.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
        # field 22 is 0-indexed position 21; but stat has variable-length comm
        # so we find the last ')' and count from there
        close_paren = stat.rfind(")")
        if close_paren < 0:
            return 0.0
        fields = stat[close_paren + 2:].split()
        # starttime is field index 19 after comm (field 2)
        return float(fields[19])
    except (FileNotFoundError, PermissionError, IndexError, ValueError, ProcessLookupError, OSError):
        return 0.0


def scan_processes(procs_input: list[dict] | None = None) -> list[dict]:
    """Find all writer/batch python processes on the system.

    Returns list of {pid, role, cmdline, start_time}.
    If procs_input is provided, use that instead of scanning /proc (for testing).
    """
    if procs_input is not None:
        return procs_input

    results = []
    my_pid = os.getpid()
    proc_path = Path("/proc")
    try:
        entries = list(proc_path.iterdir())
    except PermissionError:
        return results

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        cmdline = read_cmdline(pid)
        role = None
        if "writer_loop.py" in cmdline:
            role = "writer"
        elif "commit_batch.py" in cmdline:
            role = "batch"
        if role:
            start_time = read_start_time(pid)
            results.append({
                "pid": pid,
                "role": role,
                "cmdline": cmdline,
                "start_time": start_time,
            })
    return results


def classify_pair(writer_pids: list[int], batch_pids: list[int]) -> str:
    """Classify the current state of the writer-batch pair.

    Returns one of: clean, surplus, deficit, mismatch, orphan, dead.
    """
    w_count = len(writer_pids)
    b_count = len(batch_pids)

    if w_count == 0 and b_count == 0:
        return "dead"
    if w_count == 1 and b_count == 1:
        return "clean"
    if w_count > 1 and b_count > 1:
        return "surplus"
    if w_count > 1 and b_count == 0:
        return "orphan"  # writer(s) with no batch
    if w_count == 0 and b_count > 1:
        return "orphan"  # batch(es) with no writer
    if w_count == 1 and b_count == 0:
        return "deficit"  # writer alone
    if w_count == 0 and b_count == 1:
        return "deficit"  # batch alone
    # w_count > 1 and b_count == 1, or w_count == 1 and b_count > 1
    return "mismatch"


def integrity_score(classification: str) -> int:
    """Map classification to a 0-100 integrity score."""
    scores = {
        "clean": 100,
        "surplus": 75,
        "deficit": 50,
        "mismatch": 25,
        "orphan": 25,
        "dead": 0,
    }
    return scores.get(classification, 0)


def build_reap_plan(
    procs: list[dict],
    keep_oldest: bool = True,
) -> dict:
    """Build a plan for which processes to kill to restore pair integrity.

    Groups by role, sorts by start_time (or pid if start_time unavailable),
    keeps the oldest, marks the rest for reaping.

    Returns:
        {
            "keep": [{pid, role, reason}],
            "reap": [{pid, role, reason}],
        }
    """
    groups: dict[str, list[dict]] = {"writer": [], "batch": []}
    for p in procs:
        role = p.get("role", "")
        if role in groups:
            groups[role].append(p)

    keep = []
    reap = []

    for role, members in groups.items():
        if len(members) <= 1:
            for m in members:
                keep.append({"pid": m["pid"], "role": role, "reason": "sole member"})
            continue

        # Sort: prefer lowest start_time (earliest); ties broken by lowest pid
        if all(m["start_time"] > 0 for m in members):
            sorted_members = sorted(members, key=lambda m: (m["start_time"], m["pid"]))
        else:
            sorted_members = sorted(members, key=lambda m: m["pid"])

        if keep_oldest:
            winner = sorted_members[0]
            losers = sorted_members[1:]
        else:
            winner = sorted_members[-1]
            losers = sorted_members[:-1]

        keep.append({
            "pid": winner["pid"],
            "role": role,
            "reason": "oldest" if keep_oldest else "newest",
        })
        for loser in losers:
            reap.append({
                "pid": loser["pid"],
                "role": role,
                "reason": f"surplus ({len(members)} total, keeping 1)",
            })

    return {"keep": keep, "reap": reap}


def execute_reap(reap_plan: list[dict], dry_run: bool = False) -> list[dict]:
    """Kill processes in the reap plan.

    Returns list of {pid, role, action, result} for each process.
    """
    results = []
    for entry in reap_plan:
        pid = entry["pid"]
        role = entry["role"]
        if dry_run:
            results.append({
                "pid": pid,
                "role": role,
                "action": "dry-run",
                "result": "would kill",
            })
            continue

        try:
            os.kill(pid, signal.SIGTERM)
            results.append({
                "pid": pid,
                "role": role,
                "action": "SIGTERM",
                "result": "sent",
            })
        except ProcessLookupError:
            results.append({
                "pid": pid,
                "role": role,
                "action": "SIGTERM",
                "result": "already dead",
            })
        except PermissionError:
            results.append({
                "pid": pid,
                "role": role,
                "action": "SIGTERM",
                "result": "permission denied",
            })

    return results


def diagnose(procs: list[dict] | None = None, reap: bool = False, dry_run: bool = False) -> dict:
    """Full diagnosis: scan, classify, score, optionally reap.

    Returns a report dict with all findings.
    """
    scanned = scan_processes(procs)
    writer_pids = sorted([p["pid"] for p in scanned if p["role"] == "writer"])
    batch_pids = sorted([p["pid"] for p in scanned if p["role"] == "batch"])

    classification = classify_pair(writer_pids, batch_pids)
    score = integrity_score(classification)
    plan = build_reap_plan(scanned)

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "classification": classification,
        "integrity_score": score,
        "writer_pids": writer_pids,
        "batch_pids": batch_pids,
        "total_processes": len(scanned),
        "reap_plan": plan,
    }

    if reap and plan["reap"]:
        report["reap_results"] = execute_reap(plan["reap"], dry_run=dry_run)

    return report


def format_report(report: dict) -> str:
    """Format diagnosis report as human-readable string."""
    lines = []
    lines.append(f"Pair Integrity: {report['classification']} (score: {report['integrity_score']}/100)")
    lines.append(f"  Writers: {report['writer_pids']}")
    lines.append(f"  Batch:   {report['batch_pids']}")
    lines.append(f"  Total:   {report['total_processes']} processes")

    plan = report.get("reap_plan", {})
    if plan.get("reap"):
        lines.append("  Reap plan:")
        for entry in plan["reap"]:
            lines.append(f"    kill pid {entry['pid']} ({entry['role']}): {entry['reason']}")
        for entry in plan.get("keep", []):
            lines.append(f"    keep pid {entry['pid']} ({entry['role']}): {entry['reason']}")

    if report.get("reap_results"):
        lines.append("  Reap results:")
        for r in report["reap_results"]:
            lines.append(f"    pid {r['pid']}: {r['action']} -> {r['result']}")

    return "\n".join(lines)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Verify writer-batch process pair integrity."
    )
    parser.add_argument(
        "--reap", action="store_true",
        help="Kill surplus processes to restore pair integrity.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be reaped without actually killing.",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output JSON instead of human-readable text.",
    )
    args = parser.parse_args()

    report = diagnose(reap=args.reap, dry_run=args.dry_run)

    if args.json:
        import json
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))

    return 0 if report["integrity_score"] == 100 else 1


if __name__ == "__main__":
    sys.exit(main())
