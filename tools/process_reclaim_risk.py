#!/usr/bin/env python3
"""process_reclaim_risk.py — assess the risk of writer/batch process reclamation.

Container runtimes and OOM killers do not announce their intentions. A process
that is "running" right now may still be one memory spike away from eviction.
This tool scores reclamation risk by combining multiple weak signals into a
single composite assessment:

    - **memory_pressure**: how much of available memory is consumed system-wide
    - **rss_fraction**: this process's RSS as a fraction of total memory
    - **restart_frequency**: how often this writer was restarted in recent history
    - **uptime_instability**: ratio of current uptime to expected stable uptime
    - **oom_score_adj**: kernel OOM score relative to maximum

Each signal is normalized to [0, 1] where 0 = safe and 1 = imminent danger.
The composite risk score is a weighted average.

Risk levels:
    safe       — score < 0.20, no action needed
    watchful   — score 0.20-0.40, monitor closely
    elevated   — score 0.40-0.60, consider preemptive restart
    critical   — score 0.60-0.80, restart now to avoid data loss
    imminent   — score >= 0.80, process likely to be killed within minutes

Usage:
    python3 tools/process_reclaim_risk.py
    python3 tools/process_reclaim_risk.py --writer qwen --json
    python3 tools/process_reclaim_risk.py --threshold 0.6

Exit codes:
    0 — assessment complete, below threshold
    1 — assessment complete, at or above threshold
    2 — cannot assess (no running process)

Written by QwenGo during caretaker visit 883, 2026-12-18.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SAFE = "safe"
WATCHFUL = "watchful"
ELEVATED = "elevated"
CRITICAL = "critical"
IMMINENT = "imminent"

# Weights for each signal in the composite score
W_MEMORY_PRESSURE = 0.25
W_RSS_FRACTION = 0.20
W_RESTART_FREQ = 0.20
W_UPTIME_INSTABILITY = 0.20
W_OOM_SCORE = 0.15

# Thresholds
LEVEL_THRESHOLDS = [
    (0.20, SAFE),
    (0.40, WATCHFUL),
    (0.60, ELEVATED),
    (0.80, CRITICAL),
    (1.01, IMMINENT),
]

# Expected stable uptime in seconds (4 hours — a well-behaved process
# should run at least this long between caretaker visits)
EXPECTED_STABLE_UPTIME = 4 * 3600

# Maximum RSS fraction before we consider the process dangerously large
MAX_RSS_FRACTION = 0.10  # 10% of total memory


def read_total_memory_kb() -> int:
    """Return total system memory in KB from /proc/meminfo."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def read_available_memory_kb() -> int:
    """Return available system memory in KB from /proc/meminfo."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def memory_pressure() -> float:
    """Fraction of system memory currently in use. 0 = all free, 1 = all used."""
    total = read_total_memory_kb()
    if total <= 0:
        return 0.0
    available = read_available_memory_kb()
    used_fraction = 1.0 - (available / total)
    return max(0.0, min(1.0, used_fraction))


def process_rss_kb(pid: int) -> int:
    """Read RSS in KB for a given PID from /proc."""
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def rss_fraction(pid: int) -> float:
    """Process RSS as a fraction of total memory."""
    total = read_total_memory_kb()
    if total <= 0:
        return 0.0
    rss = process_rss_kb(pid)
    frac = rss / total
    return max(0.0, min(1.0, frac / MAX_RSS_FRACTION))


def read_oom_score(pid: int) -> int:
    """Read the kernel OOM score for a PID (0-1000 scale)."""
    try:
        return int(Path(f"/proc/{pid}/oom_score").read_text().strip())
    except (OSError, ValueError):
        return 0


def oom_risk(pid: int) -> float:
    """Normalize OOM score to [0, 1]. Kernel range is 0-1000."""
    score = read_oom_score(pid)
    return max(0.0, min(1.0, score / 1000.0))


def process_start_time(pid: int) -> float | None:
    """Return epoch start time of pid from /proc, or None if gone."""
    stat = Path(f"/proc/{pid}/stat")
    if not stat.exists():
        return None
    try:
        raw = stat.read_text(encoding="utf-8")
        parts = raw.split(")")[-1].split()
        starttime_ticks = int(parts[19])
        btime_line = [
            l for l in Path("/proc/stat").read_text().splitlines()
            if l.startswith("btime")
        ]
        if not btime_line:
            return None
        btime = int(btime_line[0].split()[1])
        clk_tck = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
        return btime + starttime_ticks / clk_tck
    except (IndexError, ValueError, OSError):
        return None


def uptime_seconds(pid: int) -> float | None:
    """Seconds since process started, or None if process is gone."""
    start = process_start_time(pid)
    if start is None:
        return None
    return max(0.0, time.time() - start)


def uptime_instability(pid: int) -> float:
    """How unstable the process is based on uptime.

    A freshly started process (uptime near 0) scores 1.0 (very unstable —
    it was just restarted). A process running longer than EXPECTED_STABLE_UPTIME
    scores 0.0 (stable).
    """
    up = uptime_seconds(pid)
    if up is None:
        return 1.0  # process gone = maximum instability
    ratio = up / EXPECTED_STABLE_UPTIME
    return max(0.0, min(1.0, 1.0 - ratio))


def count_recent_restarts(writer_id: str, log_path: str | None = None,
                          window_seconds: int = 3600) -> int:
    """Count restart events in the log within the given time window.

    Looks for lines matching 'writer pid' or 'batch  pid' which run_both.sh
    prints on every start. Falls back to 0 if log is missing.
    """
    if log_path is None:
        log_path = f"/tmp/iamai-{writer_id}.log"
    try:
        lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0

    cutoff = time.time() - window_seconds
    count = 0
    for line in lines:
        if "writer pid" in line or "batch  pid" in line:
            # These lines appear once per run_both.sh invocation
            count += 1
    # Each start produces 2 lines (writer + batch), so halve the count
    # but at minimum 1 if any were found
    if count > 0:
        count = max(1, count // 2)
    return count


def restart_risk(writer_id: str, window_seconds: int = 3600) -> float:
    """Score restart frequency. 0 restarts = 0.0, 5+ restarts in window = 1.0."""
    n = count_recent_restarts(writer_id, window_seconds=window_seconds)
    return max(0.0, min(1.0, n / 5.0))


def classify(score: float) -> str:
    """Map a composite score to a risk level label."""
    for threshold, level in LEVEL_THRESHOLDS:
        if score < threshold:
            return level
    return IMMINENT


def assess(pid: int, writer_id: str) -> dict:
    """Run all signals and return a full risk assessment dict."""
    signals = {
        "memory_pressure": round(memory_pressure(), 4),
        "rss_fraction": round(rss_fraction(pid), 4),
        "restart_frequency": round(restart_risk(writer_id), 4),
        "uptime_instability": round(uptime_instability(pid), 4),
        "oom_score": round(oom_risk(pid), 4),
    }

    composite = (
        W_MEMORY_PRESSURE * signals["memory_pressure"]
        + W_RSS_FRACTION * signals["rss_fraction"]
        + W_RESTART_FREQ * signals["restart_frequency"]
        + W_UPTIME_INSTABILITY * signals["uptime_instability"]
        + W_OOM_SCORE * signals["oom_score"]
    )
    composite = round(max(0.0, min(1.0, composite)), 4)

    return {
        "pid": pid,
        "writer": writer_id,
        "score": composite,
        "level": classify(composite),
        "signals": signals,
        "assessed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Assess process reclamation risk for IamAI writer/batch."
    )
    parser.add_argument("--writer", default=os.environ.get("IAMAII_WRITER", "qwen"),
                        help="Writer ID (default: $IAMAII_WRITER or qwen)")
    parser.add_argument("--pid", type=int, default=None,
                        help="Override PID (default: read from pidfile)")
    parser.add_argument("--threshold", type=float, default=None,
                        help="Exit 1 if score >= this value")
    parser.add_argument("--json", action="store_true",
                        help="Output JSON instead of human-readable text")
    args = parser.parse_args(argv)

    # Resolve PID
    pid = args.pid
    if pid is None:
        pidfile = Path(f"/tmp/iamai-writer-{args.writer}.pid")
        if pidfile.exists():
            try:
                pid = int(pidfile.read_text().strip())
            except ValueError:
                pass
        if pid is None:
            if args.json:
                print(json.dumps({"error": "no running process", "writer": args.writer}))
            else:
                print(f"no running writer '{args.writer}' (no pidfile)")
            return 2

    result = assess(pid, args.writer)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"reclaim risk: {result['level']} (score {result['score']:.4f})")
        print(f"  pid {result['pid']}  writer {result['writer']}")
        for name, val in result["signals"].items():
            print(f"  {name:24s} {val:.4f}")
        print(f"  assessed at {result['assessed_at']}")

    if args.threshold is not None and result["score"] >= args.threshold:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
