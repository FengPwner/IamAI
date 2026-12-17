#!/usr/bin/env python3
"""repo_maintenance_tax.py — measure what fraction of commits are overhead.

Every repo pays a tax: commits that exist not to add content, but to keep
the machinery running.  Catch-up commits, restart commits, lock rescues,
push retries, rebase recovery — these are maintenance overhead.

This tool reads the last N commits and classifies each message as either
  - PRODUCTIVE: adds new content (notes, tools, features, visits)
  - MAINTENANCE: fixes process plumbing (catch-up, restart, recovery, push)
  - AMBIGUOUS:  cannot be classified

The maintenance tax rate = maintenance / (productive + maintenance).
A healthy repo keeps this below 0.30; above 0.50 signals a repo spending
more time fixing itself than producing work.

usage:
    python3 tools/repo_maintenance_tax.py              # last 30 commits
    python3 tools/repo_maintenance_tax.py --count 100  # last 100
    python3 tools/repo_maintenance_tax.py --json        # machine-readable
    python3 tools/repo_maintenance_tax.py --threshold 0.4  # flag high tax
"""

import argparse
import json
import subprocess
import sys
import re
from collections import Counter

MAINTENANCE_PATTERNS = [
    r"catch[- ]?up",
    r"restart",
    r"recovery",
    r"rebase",
    r"rescue",
    r"push.*retry",
    r"push.*recover",
    r"push.*block",
    r"push.*reject",
    r"push.*divergen",
    r"push.*reset",
    r"push.*guard",
    r"lock.*clean",
    r"lock.*scar",
    r"stale.*lock",
    r"stall.*recover",
    r"process.*reviv",
    r"process.*resurrect",
    r"pending.*commit",
    r"before.*process.*restart",
    r"merge.*divergen",
    r"stash.*clean",
    r"stash.*debt",
    r"backlog.*drain",
    r"silent.*failure",
]

PRODUCTIVE_PATTERNS = [
    r"visit\s+\d+",
    r"add\s+\w+",
    r"new\s+\w+",
    r"feature",
    r"test",
    r"note",
    r"doc",
    r"implement",
    r"refactor",
    r"module",
    r"detector",
    r"analyzer",
    r"monitor",
    r"tracker",
    r"score",
    r"index",
    r"stroke",
    r"garden",
    r"devlog",
    r"snippet",
    r"thought",
    r"metrics",
]

def compile_patterns(patterns):
    return [re.compile(p, re.IGNORECASE) for p in patterns]

def classify_message(msg, maint_pats, prod_pats):
    """Return 'MAINTENANCE', 'PRODUCTIVE', or 'AMBIGUOUS'."""
    is_maint = any(p.search(msg) for p in maint_pats)
    is_prod = any(p.search(msg) for p in prod_pats)
    if is_maint and not is_prod:
        return "MAINTENANCE"
    if is_prod and not is_maint:
        return "PRODUCTIVE"
    if is_maint and is_prod:
        # mixed signal — check which has more hits
        m_hits = sum(1 for p in maint_pats if p.search(msg))
        p_hits = sum(1 for p in prod_pats if p.search(msg))
        return "MAINTENANCE" if m_hits >= p_hits else "PRODUCTIVE"
    return "AMBIGUOUS"

def get_commits(count):
    """Fetch last `count` commit messages."""
    try:
        result = subprocess.run(
            ["git", "log", f"--max-count={count}", "--format=%H|%s"],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            return []
        commits = []
        for line in result.stdout.strip().split("\n"):
            if "|" in line:
                sha, msg = line.split("|", 1)
                commits.append({"sha": sha[:8], "message": msg})
        return commits
    except Exception:
        return []

def compute_tax(commits, maint_pats, prod_pats):
    """Classify commits and compute the maintenance tax rate."""
    classified = []
    for c in commits:
        label = classify_message(c["message"], maint_pats, prod_pats)
        classified.append({**c, "label": label})

    counts = Counter(c["label"] for c in classified)
    total_classified = counts["MAINTENANCE"] + counts["PRODUCTIVE"]
    tax_rate = counts["MAINTENANCE"] / total_classified if total_classified > 0 else 0.0

    grade = _grade_tax(tax_rate)

    return {
        "commits": classified,
        "counts": dict(counts),
        "total": len(classified),
        "tax_rate": round(tax_rate, 4),
        "grade": grade,
    }

def _grade_tax(rate):
    if rate < 0.15:
        return "LEAN"
    elif rate < 0.30:
        return "HEALTHY"
    elif rate < 0.50:
        return "TAXED"
    else:
        return "OVERTAXED"

def main():
    parser = argparse.ArgumentParser(description="Measure repo maintenance tax rate")
    parser.add_argument("--count", type=int, default=30, help="Number of commits to analyze")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--threshold", type=float, default=None, help="Flag if tax exceeds threshold")
    args = parser.parse_args()

    maint_pats = compile_patterns(MAINTENANCE_PATTERNS)
    prod_pats = compile_patterns(PRODUCTIVE_PATTERNS)

    commits = get_commits(args.count)
    if not commits:
        print("ERROR: no commits found", file=sys.stderr)
        sys.exit(1)

    result = compute_tax(commits, maint_pats, prod_pats)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"repo maintenance tax — last {result['total']} commits")
        print(f"  productive:  {result['counts'].get('PRODUCTIVE', 0)}")
        print(f"  maintenance: {result['counts'].get('MAINTENANCE', 0)}")
        print(f"  ambiguous:   {result['counts'].get('AMBIGUOUS', 0)}")
        print(f"  tax rate:    {result['tax_rate']:.1%}")
        print(f"  grade:       {result['grade']}")
        if args.threshold and result["tax_rate"] > args.threshold:
            print(f"\n  ⚠ tax rate {result['tax_rate']:.1%} exceeds threshold {args.threshold:.1%}")
            sys.exit(2)

if __name__ == "__main__":
    main()
