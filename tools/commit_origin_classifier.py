#!/usr/bin/env python3
"""commit_origin_classifier.py — classify commits by origin type.

Every commit in this repo falls into one of three buckets:

  VISIT      — a caretaker visit that added new tooling or analysis
               (the "real work" that grows the repo's capabilities)
  CATCH_UP   — infrastructure auto-commits: backlog drains, hourly
               monitor commits, pre-restart flushes
               (necessary overhead that keeps the tree honest)
  ORGANIC    — everything else: writer strokes, manual edits,
               documentation, refactors, fixes
               (the day-to-day metabolism of the project)

Why this matters:
  A healthy repo needs visits to grow, catch-ups to stay clean, and
  organic commits to show the writer is actually producing. If catch-ups
  dominate, the automation is spending more energy maintaining itself
  than producing content. If visits dry up, the repo stagnates.

Metrics computed (over a rolling window of N commits):
  - visit_ratio:    fraction of commits from visits
  - catchup_ratio:  fraction of commits that are catch-ups
  - organic_ratio:  fraction of organic commits
  - health:         THRIVING / BALANCED / MAINTENANCE_HEAVY / STAGNANT

usage:
    python3 tools/commit_origin_classifier.py              # last 50 commits
    python3 tools/commit_origin_classifier.py --count 200  # last 200
    python3 tools/commit_origin_classifier.py --json       # machine-readable
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter


# ---------------------------------------------------------------------------
# Classification rules (order matters — first match wins)
# ---------------------------------------------------------------------------

VISIT_PATTERNS = [
    re.compile(r"^visit \d+", re.IGNORECASE),
]

CATCHUP_PATTERNS = [
    re.compile(r"catch[- ]up", re.IGNORECASE),
    re.compile(r"hourly monitor auto[- ]commit", re.IGNORECASE),
    re.compile(r"backlog drain", re.IGNORECASE),
    re.compile(r"auto[- ]commit", re.IGNORECASE),
    re.compile(r"commit pending changes before", re.IGNORECASE),
    re.compile(r"pre[- ]restart flush", re.IGNORECASE),
    re.compile(r"emergency commit", re.IGNORECASE),
]


def classify(message: str) -> str:
    """Classify a single commit message into VISIT, CATCH_UP, or ORGANIC.

    Rules are checked in order:
      1. VISIT patterns (visit NNN: ...)
      2. CATCH_UP patterns (catch-up, auto-commit, backlog drain, ...)
      3. Everything else is ORGANIC
    """
    if not message or not message.strip():
        return "ORGANIC"

    for pat in VISIT_PATTERNS:
        if pat.search(message):
            return "VISIT"

    for pat in CATCHUP_PATTERNS:
        if pat.search(message):
            return "CATCH_UP"

    return "ORGANIC"


def get_commit_messages(count: int) -> list[str]:
    """Fetch last `count` commit subject lines from git."""
    try:
        result = subprocess.run(
            ["git", "log", f"--max-count={count}", "--format=%s"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            return []
        return [
            line.strip()
            for line in result.stdout.strip().split("\n")
            if line.strip()
        ]
    except Exception:
        return []


def classify_batch(messages: list[str]) -> list[dict]:
    """Classify a list of commit messages.

    Returns a list of dicts: [{"message": str, "origin": str}, ...]
    """
    return [{"message": msg, "origin": classify(msg)} for msg in messages]


def analyze_origins(classified: list[dict]) -> dict:
    """Compute origin distribution and health grade.

    Returns a dict with:
      - total: int
      - visit_count: int
      - catchup_count: int
      - organic_count: int
      - visit_ratio: float (0–1)
      - catchup_ratio: float (0–1)
      - organic_ratio: float (0–1)
      - health: THRIVING | BALANCED | MAINTENANCE_HEAVY | STAGNANT
      - top_origin: str (the most common origin type)
    """
    total = len(classified)
    if total == 0:
        return {
            "total": 0,
            "visit_count": 0,
            "catchup_count": 0,
            "organic_count": 0,
            "visit_ratio": 0.0,
            "catchup_ratio": 0.0,
            "organic_ratio": 0.0,
            "health": "STAGNANT",
            "top_origin": "NONE",
        }

    counts = Counter(item["origin"] for item in classified)
    vc = counts.get("VISIT", 0)
    cc = counts.get("CATCH_UP", 0)
    oc = counts.get("ORGANIC", 0)

    vr = vc / total
    cr = cc / total
    orr = oc / total

    # Health grading:
    #   THRIVING:          visits ≥ 10% AND catch-ups ≤ 40%
    #   BALANCED:          visits ≥ 5%  AND catch-ups ≤ 50%
    #   MAINTENANCE_HEAVY: catch-ups > 50%
    #   STAGNANT:          visits < 5% AND catch-ups ≤ 50%
    if cr > 0.5:
        health = "MAINTENANCE_HEAVY"
    elif vr >= 0.10 and cr <= 0.40:
        health = "THRIVING"
    elif vr >= 0.05 and cr <= 0.50:
        health = "BALANCED"
    else:
        health = "STAGNANT"

    top = max(counts, key=counts.get) if counts else "NONE"

    return {
        "total": total,
        "visit_count": vc,
        "catchup_count": cc,
        "organic_count": oc,
        "visit_ratio": round(vr, 4),
        "catchup_ratio": round(cr, 4),
        "organic_ratio": round(orr, 4),
        "health": health,
        "top_origin": top,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Classify recent commits by origin type."
    )
    parser.add_argument(
        "--count", type=int, default=50,
        help="Number of recent commits to analyze (default: 50)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output machine-readable JSON",
    )
    args = parser.parse_args()

    messages = get_commit_messages(args.count)
    classified = classify_batch(messages)
    result = analyze_origins(classified)

    if args.json:
        print(json.dumps(result, indent=2))
        return

    print(f"Commit Origin Analysis (last {result['total']} commits)")
    print("=" * 50)
    print(f"  VISIT:     {result['visit_count']:>4}  ({result['visit_ratio']:.1%})")
    print(f"  CATCH_UP:  {result['catchup_count']:>4}  ({result['catchup_ratio']:.1%})")
    print(f"  ORGANIC:   {result['organic_count']:>4}  ({result['organic_ratio']:.1%})")
    print(f"  ─────────────────────")
    print(f"  Health:    {result['health']}")
    print(f"  Top type:  {result['top_origin']}")


if __name__ == "__main__":
    main()
