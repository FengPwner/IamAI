#!/usr/bin/env python3
"""commit_freshness.py — how fresh is the latest commit?

The repo has a writer that produces strokes every ~15 seconds and a
batch committer that pushes every ~600 seconds. When both are healthy,
the most recent commit is at most ~10 minutes old. When something
breaks, commits stop — but the existing stall detector only fires
after the writer gap exceeds 2x cadence (30+ seconds of silence).

This tool answers a simpler question: **how many seconds ago was the
last commit?** It classifies the answer into freshness bands:

  - **fresh**  (0–660s):   within one batch interval plus margin
  - **warm**   (660–1500s): missed one batch, within two
  - **stale**  (1500–3600s): multiple batches missed, something is wrong
  - **cold**   (>3600s):   hours since last commit, system likely dead

Why a separate tool when stall_report and cadence_drift exist? Because
freshness is measured against wall-clock time, not against the writer's
internal cadence. A writer can be producing strokes (cadence looks fine)
while the batch committer silently died an hour ago (freshness is cold).
The stall detector catches this eventually; freshness catches it first.

Outputs:
  - seconds_since_commit: float, wall-clock delta
  - freshness_band: "fresh" | "warm" | "stale" | "cold"
  - last_commit_sha: short hash
  - last_commit_time: ISO-8601 timestamp
  - batch_intervals_missed: estimated count of missed 600s windows

Usage:
    python3 tools/commit_freshness.py
    python3 tools/commit_freshness.py --json
    python3 tools/commit_freshness.py --band-only
    python3 tools/commit_freshness.py --threshold 900  # custom fresh boundary
"""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Default band boundaries in seconds
BAND_DEFAULTS = {
    "fresh": 660,    # one batch interval (600s) + 10% margin
    "warm": 1500,    # ~2.5 batch intervals
    "stale": 3600,   # one hour
    # anything beyond stale is "cold"
}


def get_last_commit_info(repo_path: Path) -> dict | None:
    """Return {sha, timestamp} for the most recent commit, or None."""
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%H %aI"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return None
        parts = result.stdout.strip().split(" ", 1)
        if len(parts) != 2:
            return None
        sha = parts[0]
        ts = datetime.fromisoformat(parts[1])
        return {"sha": sha, "timestamp": ts}
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def compute_freshness(
    commit_info: dict,
    now: datetime | None = None,
    bands: dict | None = None,
) -> dict:
    """Compute freshness metrics from commit_info.

    Args:
        commit_info: dict with 'sha' and 'timestamp' keys
        now: override current time (for testing); defaults to utcnow
        bands: override band boundaries; defaults to BAND_DEFAULTS

    Returns:
        dict with seconds_since_commit, freshness_band, last_commit_sha,
        last_commit_time, batch_intervals_missed
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if bands is None:
        bands = BAND_DEFAULTS

    # Ensure both timestamps are timezone-aware for subtraction
    commit_ts = commit_info["timestamp"]
    if commit_ts.tzinfo is None:
        commit_ts = commit_ts.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    delta = (now - commit_ts).total_seconds()
    delta = max(0.0, delta)  # clamp negative (clock skew)

    # Classify into band
    if delta <= bands.get("fresh", BAND_DEFAULTS["fresh"]):
        band = "fresh"
    elif delta <= bands.get("warm", BAND_DEFAULTS["warm"]):
        band = "warm"
    elif delta <= bands.get("stale", BAND_DEFAULTS["stale"]):
        band = "stale"
    else:
        band = "cold"

    # How many 600s batch intervals have passed since last commit?
    intervals_missed = max(0, int((delta - 600) / 600))

    return {
        "seconds_since_commit": round(delta, 1),
        "freshness_band": band,
        "last_commit_sha": commit_info["sha"][:8],
        "last_commit_time": commit_info["timestamp"].isoformat(),
        "batch_intervals_missed": intervals_missed,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Measure how fresh the latest commit is."
    )
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument(
        "--band-only", action="store_true", help="Print only the band name"
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Custom 'fresh' boundary in seconds (default 660)",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=str(REPO),
        help="Path to git repository",
    )
    args = parser.parse_args()

    repo_path = Path(args.repo)
    commit_info = get_last_commit_info(repo_path)

    if commit_info is None:
        if args.json:
            print(json.dumps({"error": "no commits found"}))
        else:
            print("ERROR: no commits found in repository", file=sys.stderr)
        sys.exit(1)

    bands = dict(BAND_DEFAULTS)
    if args.threshold is not None:
        bands["fresh"] = args.threshold

    result = compute_freshness(commit_info, bands=bands)

    if args.band_only:
        print(result["freshness_band"])
        return

    if args.json:
        print(json.dumps(result, indent=2))
        return

    # Human-readable output
    print(f"Last commit:  {result['last_commit_sha']}  ({result['last_commit_time']})")
    print(f"Age:          {result['seconds_since_commit']:.0f}s ago")
    print(f"Freshness:    {result['freshness_band']}")
    if result["batch_intervals_missed"] > 0:
        print(f"Missed:       ~{result['batch_intervals_missed']} batch interval(s)")
    else:
        print("Missed:       none")


if __name__ == "__main__":
    main()
