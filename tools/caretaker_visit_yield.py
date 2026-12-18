#!/usr/bin/env python3
"""caretaker_visit_yield.py — measure the efficiency of the caretaker visit loop.

problem:
  the caretaker runs a periodic check-restart cycle. most visits find
  everything running fine. some visits find dead processes and restart them.
  a few visits arrive to find both writer and batch dead with accumulated
  uncommitted changes — the expensive case.

  but we never measure this ratio. without it, we can't answer:

    "is the visit cadence too frequent (mostly no-ops) or too sparse
     (too many arrive to find damage)?"

what this tool measures:
  git log is scanned for commit messages matching caretaker visit patterns.
  each visit commit is classified by its outcome:

    NOOP        — no restart, no backlog commit (everything was fine)
    RESTART     — at least one process was restarted
    RECOVERY    — restart + backlog commit (arrived to damage)
    PUSH_FIX    — push conflict or divergence resolution

  the yield is then:

    yield = (RECOVERY + PUSH_FIX) / total_visits

  high yield (>0.3) → visits are arriving too late, cadence too sparse
  low yield  (<0.05) → visits mostly no-ops, cadence could be relaxed
  sweet spot (0.05-0.20) → visits catch problems early without waste

  a secondary metric, waste_ratio, captures visits that did nothing:

    waste_ratio = NOOP / total_visits

  together these form a feedback signal for the caretaker cadence:
  if waste_ratio > 0.90 for the last N visits, the interval is too short.
  if yield > 0.30 for the last N visits, the interval is too long.

input:
  git log --oneline (parsed via subprocess)

output:
  a report with visit counts by classification, yield, waste_ratio,
  cadence recommendation, and recent trend (last 20 vs all-time).

classifications:
  EXCESSIVE_YIELD   >= 0.30    visits arriving too late, widen cadence? no — tighten it
  HEALTHY_YIELD     >= 0.05    visits catching problems at the right rate
  LOW_YIELD         >= 0.02    mostly healthy, occasional slack
  EXCESSIVE_WASTE   <  0.02    nearly all visits are no-ops, cadence too tight

usage:
  python3 caretaker_visit_yield.py [--visits N] [--json]
    --visits N     analyse only the most recent N visit commits (default: all)
    --json         output machine-readable JSON instead of human text

exit codes:
  0  success
  1  git log error or no visit commits found
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter


VISIT_PATTERN = re.compile(
    r"visit\s+(\d+)[^:]*:\s*(.*)",
    re.IGNORECASE,
)

RECOVERY_KEYWORDS = [
    "restart", "restarted", "revival", "recovery", "resurrect",
    "backlog", "catch-up", "catch up", "drain",
]

PUSH_FIX_KEYWORDS = [
    "push fix", "push conflict", "divergence", "rebase rescue",
    "merge conflict", "push rejection", "push blockage",
]


def get_git_log(max_count=None):
    """Retrieve git log as list of (hash, message) tuples."""
    cmd = ["git", "log", "--oneline", "--no-decorate"]
    if max_count:
        cmd.extend(["-n", str(max_count)])
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"error: git log failed: {e}", file=sys.stderr)
        return []
    if result.returncode != 0:
        return []
    lines = []
    for line in result.stdout.strip().split("\n"):
        if not line.strip():
            continue
        parts = line.split(" ", 1)
        if len(parts) == 2:
            lines.append((parts[0].strip(), parts[1].strip()))
    return lines


def parse_visit_commits(log_lines):
    """Extract visit commits from git log lines.

    Returns list of dicts: {hash, visit_num, message, raw}
    """
    visits = []
    for commit_hash, message in log_lines:
        m = VISIT_PATTERN.match(message)
        if m:
            visits.append({
                "hash": commit_hash,
                "visit_num": int(m.group(1)),
                "message": message,
                "detail": m.group(2).strip(),
            })
    return visits


def classify_visit(visit):
    """Classify a visit commit by its outcome.

    Returns one of: RECOVERY, PUSH_FIX, RESTART, NOOP
    """
    detail = visit.get("detail", "").lower()
    full_msg = visit.get("message", "").lower()
    text = detail + " " + full_msg

    # check for recovery (restart + backlog)
    has_restart = any(kw in text for kw in RECOVERY_KEYWORDS[:4])
    has_backlog = "backlog" in text or "catch-up" in text or "catch up" in text
    if has_restart and has_backlog:
        return "RECOVERY"

    # check for push fix
    if any(kw in text for kw in PUSH_FIX_KEYWORDS):
        return "PUSH_FIX"

    # check for restart only
    if has_restart or any(kw in text for kw in RECOVERY_KEYWORDS[4:]):
        return "RESTART"

    return "NOOP"


def compute_yield(classifications):
    """Compute yield and waste metrics from a list of classifications.

    Returns dict with counts, yield, waste_ratio, and cadence recommendation.
    """
    counts = Counter(classifications)
    total = len(classifications)
    if total == 0:
        return {
            "total": 0,
            "counts": {},
            "yield": 0.0,
            "waste_ratio": 0.0,
            "cadence": "UNDEFINED",
        }

    recoveries = counts.get("RECOVERY", 0) + counts.get("PUSH_FIX", 0)
    noops = counts.get("NOOP", 0)

    y = recoveries / total
    w = noops / total

    if y >= 0.30:
        cadence = "EXCESSIVE_YIELD"
    elif y >= 0.05:
        cadence = "HEALTHY_YIELD"
    elif y >= 0.02:
        cadence = "LOW_YIELD"
    else:
        cadence = "EXCESSIVE_WASTE"

    return {
        "total": total,
        "counts": dict(counts),
        "yield": round(y, 4),
        "waste_ratio": round(w, 4),
        "cadence": cadence,
    }


def compute_trend(all_classifications, recent_n=20):
    """Compare recent visits against all-time to detect cadence drift.

    Returns dict with recent and alltime yields plus direction.
    """
    if len(all_classifications) < recent_n:
        return {"direction": "INSUFFICIENT_DATA"}

    recent = all_classifications[:recent_n]
    alltime = all_classifications

    recent_result = compute_yield(recent)
    alltime_result = compute_yield(alltime)

    ry = recent_result["yield"]
    ay = alltime_result["yield"]
    diff = ry - ay

    if diff > 0.10:
        direction = "WORSENING"
    elif diff < -0.10:
        direction = "IMPROVING"
    else:
        direction = "STABLE"

    return {
        "recent_yield": round(ry, 4),
        "alltime_yield": round(ay, 4),
        "diff": round(diff, 4),
        "direction": direction,
    }


def format_human(report, trend):
    """Format report as human-readable text."""
    lines = []
    lines.append(f"caretaker visit yield report")
    lines.append(f"{'=' * 40}")
    lines.append(f"total visits analysed: {report['total']}")
    lines.append("")

    lines.append("classification breakdown:")
    for cls in ["RECOVERY", "PUSH_FIX", "RESTART", "NOOP"]:
        count = report["counts"].get(cls, 0)
        pct = (count / report["total"] * 100) if report["total"] > 0 else 0
        lines.append(f"  {cls:12s}  {count:5d}  ({pct:5.1f}%)")

    lines.append("")
    lines.append(f"yield:       {report['yield']:.2%}")
    lines.append(f"waste ratio: {report['waste_ratio']:.2%}")
    lines.append(f"cadence:     {report['cadence']}")

    if trend.get("direction") != "INSUFFICIENT_DATA":
        lines.append("")
        lines.append(f"trend (last 20 vs all-time):")
        lines.append(f"  recent yield:  {trend['recent_yield']:.2%}")
        lines.append(f"  all-time yield: {trend['alltime_yield']:.2%}")
        lines.append(f"  direction:      {trend['direction']}")

    # remedy
    lines.append("")
    cadence = report["cadence"]
    if cadence == "EXCESSIVE_YIELD":
        lines.append("remedy: visits are arriving too late. tighten the caretaker")
        lines.append("  cadence (reduce interval) or improve process resilience so")
        lines.append("  fewer visits find damage.")
    elif cadence == "HEALTHY_YIELD":
        lines.append("remedy: cadence is in the sweet spot. visits catch problems")
        lines.append("  at a reasonable rate without excessive no-ops. no change needed.")
    elif cadence == "LOW_YIELD":
        lines.append("remedy: most visits find healthy processes. consider relaxing")
        lines.append("  the cadence slightly, but monitor for degradation.")
    elif cadence == "EXCESSIVE_WASTE":
        lines.append("remedy: nearly every visit is a no-op. the caretaker is")
        lines.append("  checking too frequently. widen the interval to reduce noise")
        lines.append("  and free container resources for the writer.")
    else:
        lines.append("remedy: insufficient data to recommend cadence changes.")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="measure caretaker visit yield — how often visits find damage vs no-ops"
    )
    parser.add_argument(
        "--visits", type=int, default=0,
        help="analyse only the most recent N visit commits (0 = all)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="output JSON instead of human-readable text"
    )
    args = parser.parse_args()

    log_lines = get_git_log(max_count=5000)
    if not log_lines:
        print("error: no git log available", file=sys.stderr)
        sys.exit(1)

    visits = parse_visit_commits(log_lines)
    if not visits:
        print("error: no visit commits found in git log", file=sys.stderr)
        sys.exit(1)

    # apply --visits limit
    if args.visits > 0:
        visits = visits[:args.visits]

    classifications = [classify_visit(v) for v in visits]
    report = compute_yield(classifications)
    trend = compute_trend(classifications)

    if args.json:
        output = {"report": report, "trend": trend}
        print(json.dumps(output, indent=2))
    else:
        print(format_human(report, trend))

    # exit code reflects cadence health
    if report["cadence"] == "EXCESSIVE_YIELD":
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
