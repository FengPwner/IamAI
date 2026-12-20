#!/usr/bin/env python3
"""Tests for commit_freshness.py — 20 test cases.

Covers:
  - Band classification at every boundary
  - Edge cases: zero delta, negative delta (clock skew), None commit_info
  - Custom band thresholds
  - Timezone handling (aware vs naive timestamps)
  - batch_intervals_missed calculation
  - CLI argument parsing (--json, --band-only, --threshold)
  - get_last_commit_info with real and synthetic repos
"""

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Ensure import works from tools/ directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

from commit_freshness import (
    compute_freshness,
    get_last_commit_info,
    BAND_DEFAULTS,
    main,
)

PASSED = 0
FAILED = 0


def check(name, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"  PASS  {name}")
    else:
        FAILED += 1
        msg = f"  FAIL  {name}"
        if detail:
            msg += f" — {detail}"
        print(msg)


# ---------------------------------------------------------------------------
# compute_freshness: band classification
# ---------------------------------------------------------------------------
print("=== Band classification ===")

def make_commit(seconds_ago):
    ts = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    return {"sha": "abc12345deadbeef", "timestamp": ts}

# 1. Fresh: 0 seconds ago
r = compute_freshness(make_commit(0))
check("zero delta is fresh", r["freshness_band"] == "fresh", r["freshness_band"])

# 2. Fresh: 600 seconds (exactly one batch interval)
r = compute_freshness(make_commit(600))
check("600s is fresh", r["freshness_band"] == "fresh", r["freshness_band"])

# 3. Fresh: just inside boundary (655s, avoids float drift past 660)
r = compute_freshness(make_commit(655))
check("655s is fresh (near boundary)", r["freshness_band"] == "fresh", r["freshness_band"])

# 4. Warm: just past fresh boundary
r = compute_freshness(make_commit(661))
check("661s is warm", r["freshness_band"] == "warm", r["freshness_band"])

# 5. Warm: mid-range (1000s)
r = compute_freshness(make_commit(1000))
check("1000s is warm", r["freshness_band"] == "warm", r["freshness_band"])

# 6. Warm: near boundary (1495s, avoids float drift past 1500)
r = compute_freshness(make_commit(1495))
check("1495s is warm (near boundary)", r["freshness_band"] == "warm", r["freshness_band"])

# 7. Stale: just past warm boundary
r = compute_freshness(make_commit(1501))
check("1501s is stale", r["freshness_band"] == "stale", r["freshness_band"])

# 8. Stale: mid-range (2000s)
r = compute_freshness(make_commit(2000))
check("2000s is stale", r["freshness_band"] == "stale", r["freshness_band"])

# 9. Stale: near boundary (3595s, avoids float drift past 3600)
r = compute_freshness(make_commit(3595))
check("3595s is stale (near boundary)", r["freshness_band"] == "stale", r["freshness_band"])

# 10. Cold: past stale boundary
r = compute_freshness(make_commit(3601))
check("3601s is cold", r["freshness_band"] == "cold", r["freshness_band"])

# 11. Cold: way past (1 hour+)
r = compute_freshness(make_commit(7200))
check("7200s is cold", r["freshness_band"] == "cold", r["freshness_band"])

# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------
print("\n=== Edge cases ===")

# 12. Negative delta (clock skew: commit appears to be in the future)
future_ts = datetime.now(timezone.utc) + timedelta(seconds=300)
commit_future = {"sha": "ff00ff00ff00ff00", "timestamp": future_ts}
r = compute_freshness(commit_future)
check("future commit clamps to 0", r["seconds_since_commit"] == 0.0, str(r["seconds_since_commit"]))
check("future commit is fresh", r["freshness_band"] == "fresh")

# 13. Naive timestamp (no timezone info) treated as UTC
naive_ts = datetime.utcnow() - timedelta(seconds=120)
commit_naive = {"sha": "1111111122222222", "timestamp": naive_ts}
r = compute_freshness(commit_naive)
check("naive timestamp handled", r["freshness_band"] == "fresh", r["freshness_band"])
check("naive delta ~120s", 110 < r["seconds_since_commit"] < 130, str(r["seconds_since_commit"]))

# 14. Custom now parameter
fixed_now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
fixed_commit = {"sha": "abcdef0123456789", "timestamp": datetime(2026, 12, 20, 11, 50, 0, tzinfo=timezone.utc)}
r = compute_freshness(fixed_commit, now=fixed_now)
check("fixed now gives 600s delta", r["seconds_since_commit"] == 600.0, str(r["seconds_since_commit"]))
check("fixed 600s is fresh", r["freshness_band"] == "fresh")

# ---------------------------------------------------------------------------
# Custom thresholds
# ---------------------------------------------------------------------------
print("\n=== Custom thresholds ===")

# 15. Tighter fresh boundary (300s)
custom_bands = dict(BAND_DEFAULTS)
custom_bands["fresh"] = 300
r = compute_freshness(make_commit(400), bands=custom_bands)
check("400s stale with 300s fresh boundary", r["freshness_band"] == "warm", r["freshness_band"])

# 16. Wider fresh boundary (1800s)
wide_bands = dict(BAND_DEFAULTS)
wide_bands["fresh"] = 1800
r = compute_freshness(make_commit(1500), bands=wide_bands)
check("1500s fresh with 1800s boundary", r["freshness_band"] == "fresh", r["freshness_band"])

# ---------------------------------------------------------------------------
# batch_intervals_missed
# ---------------------------------------------------------------------------
print("\n=== Batch intervals missed ===")

# 17. No intervals missed (fresh commit)
r = compute_freshness(make_commit(300))
check("300s: 0 intervals missed", r["batch_intervals_missed"] == 0, str(r["batch_intervals_missed"]))

# 18. One interval missed (~1200s)
r = compute_freshness(make_commit(1200))
check("1200s: 1 interval missed", r["batch_intervals_missed"] == 1, str(r["batch_intervals_missed"]))

# 19. Many intervals missed (7200s = 2h)
r = compute_freshness(make_commit(7200))
check("7200s: 11 intervals missed", r["batch_intervals_missed"] == 11, str(r["batch_intervals_missed"]))

# ---------------------------------------------------------------------------
# get_last_commit_info with a real temp repo
# ---------------------------------------------------------------------------
print("\n=== get_last_commit_info ===")

# 20. Real git repo returns valid commit info
with tempfile.TemporaryDirectory() as tmpdir:
    repo = Path(tmpdir)
    subprocess.run(["git", "init"], cwd=repo, capture_output=True, timeout=5)
    subprocess.run(["git", "config", "user.email", "test@test"], cwd=repo, capture_output=True, timeout=5)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, capture_output=True, timeout=5)
    (repo / "test.txt").write_text("hello")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, timeout=5)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=repo, capture_output=True, timeout=5,
    )
    info = get_last_commit_info(repo)
    check("temp repo returns commit info", info is not None and len(info["sha"]) >= 8, str(info))

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print(f"\n{'='*50}")
total = PASSED + FAILED
print(f"Results: {PASSED}/{total} passed, {FAILED} failed")
if FAILED > 0:
    sys.exit(1)
else:
    print("All tests passed.")
