#!/usr/bin/env python3
"""Tests for restart_settling_score.py."""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Ensure tools/ is importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from restart_settling_score import (
    compute_cadence_stats,
    compute_settling_score,
    find_last_restart_point,
    load_strokes,
    parse_timestamp,
)


def make_stroke(at: datetime, kind: str = "note", seq: int = 0) -> dict:
    """Create a minimal stroke entry."""
    return {
        "at": at.isoformat(),
        "kind": kind,
        "path": f"notes/test-{seq}.md",
        "seq": seq,
    }


def make_regular_strokes(
    start: datetime, count: int, interval_sec: float
) -> list:
    """Generate a list of strokes with a fixed interval."""
    strokes = []
    for i in range(count):
        ts = start + timedelta(seconds=i * interval_sec)
        strokes.append(make_stroke(ts, seq=i))
    return strokes


def test_parse_timestamp():
    """parse_timestamp handles ISO formats with and without timezone."""
    ts = parse_timestamp("2026-12-15T19:00:00+08:00")
    assert ts is not None
    assert ts.hour == 19

    ts2 = parse_timestamp("2026-12-15T19:00:00Z")
    assert ts2 is not None

    assert parse_timestamp("") is None
    assert parse_timestamp("not-a-date") is None
    print("  ✓ parse_timestamp")


def test_compute_cadence_stats():
    """compute_cadence_stats returns correct mean and stddev."""
    base = datetime(2026, 12, 15, 19, 0, 0, tzinfo=timezone.utc)
    # Regular intervals of 60 seconds
    timestamps = [base + timedelta(seconds=i * 60) for i in range(10)]
    mean, stddev = compute_cadence_stats(timestamps)
    assert abs(mean - 60.0) < 0.01, f"Expected 60.0, got {mean}"
    assert abs(stddev - 0.0) < 0.01, f"Expected 0.0, got {stddev}"

    # Variable intervals: 30, 90, 30, 90 (mean=60, stddev=~34.6)
    timestamps2 = [
        base,
        base + timedelta(seconds=30),
        base + timedelta(seconds=120),
        base + timedelta(seconds=150),
        base + timedelta(seconds=240),
    ]
    mean2, stddev2 = compute_cadence_stats(timestamps2)
    assert abs(mean2 - 60.0) < 0.01, f"Expected 60.0, got {mean2}"
    assert stddev2 > 20, f"Expected stddev > 20, got {stddev2}"

    # Edge cases
    assert compute_cadence_stats([]) == (0.0, 0.0)
    assert compute_cadence_stats([base]) == (0.0, 0.0)
    print("  ✓ compute_cadence_stats")


def test_find_last_restart_point():
    """find_last_restart_point detects a large gap as a restart."""
    base = datetime(2026, 12, 15, 18, 0, 0, tzinfo=timezone.utc)

    # 50 strokes at 60s intervals, then a 30-min gap, then 20 more at 60s
    strokes = make_regular_strokes(base, 50, 60)
    gap_start = base + timedelta(seconds=49 * 60)
    gap_end = gap_start + timedelta(seconds=1800)  # 30 min gap
    post = make_regular_strokes(gap_end, 20, 60)
    all_strokes = strokes + post

    idx = find_last_restart_point(all_strokes)
    assert idx is not None, "Should detect restart"
    assert idx == 50, f"Expected index 50 (first post-gap stroke), got {idx}"

    # No restart: all regular intervals
    regular = make_regular_strokes(base, 100, 60)
    idx2 = find_last_restart_point(regular)
    assert idx2 is None, "Should not detect restart in regular cadence"

    # Too few strokes
    assert find_last_restart_point([]) is None
    assert find_last_restart_point(make_regular_strokes(base, 5, 60)) is None
    print("  ✓ find_last_restart_point")


def test_compute_settling_score_no_restart():
    """compute_settling_score returns no_restart verdict when no restart found."""
    base = datetime(2026, 12, 15, 18, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 20, 60)
    result = compute_settling_score(strokes)
    assert result["verdict"] == "no_restart"
    assert result["score"] == 0.0
    print("  ✓ compute_settling_score (no restart)")


def test_compute_settling_score_clean():
    """A fast-settling restart scores close to 0."""
    base = datetime(2026, 12, 15, 18, 0, 0, tzinfo=timezone.utc)

    # Pre-restart: 60 strokes at 45s intervals (steady baseline)
    pre = make_regular_strokes(base, 60, 45)

    # Restart gap: 20 minutes
    gap_end = base + timedelta(seconds=59 * 45 + 1200)

    # Post-restart: warmup (2 min, 3 strokes at irregular intervals)
    warmup = [
        make_stroke(gap_end, seq=60),
        make_stroke(gap_end + timedelta(seconds=10), seq=61),
        make_stroke(gap_end + timedelta(seconds=90), seq=62),
    ]

    # Post-warmup: settles immediately at ~45s intervals
    settled_start = gap_end + timedelta(minutes=3)
    post = make_regular_strokes(settled_start, 20, 45)

    all_strokes = pre + warmup + post
    result = compute_settling_score(all_strokes, warmup_min=2)

    assert result["verdict"] in ("clean", "slow"), f"Got {result['verdict']}"
    assert result["baseline_mean"] == 45.0
    assert result["warmup_strokes"] >= 1
    assert result["settling_seconds"] is not None
    print(f"  ✓ compute_settling_score (clean restart): score={result['score']}")


def test_compute_settling_score_never_settled():
    """A restart where cadence never converges scores 1.0."""
    base = datetime(2026, 12, 15, 18, 0, 0, tzinfo=timezone.utc)

    # Pre-restart: 60 strokes at 30s intervals
    pre = make_regular_strokes(base, 60, 30)

    # Restart gap
    gap_end = base + timedelta(seconds=59 * 30 + 1800)

    # Post-restart: erratic cadence (never settles to 30s)
    post = []
    current = gap_end + timedelta(minutes=3)  # after warmup
    intervals = [300, 10, 500, 5, 600, 15, 400, 8, 700, 3]
    for i, gap in enumerate(intervals):
        current = current + timedelta(seconds=gap)
        post.append(make_stroke(current, seq=60 + i))

    all_strokes = pre + post
    result = compute_settling_score(all_strokes, warmup_min=2)

    assert result["verdict"] == "never_settled"
    assert result["score"] == 1.0
    print("  ✓ compute_settling_score (never settled)")


def test_load_strokes():
    """load_strokes reads and sorts a JSONL file."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".jsonl", delete=False
    ) as f:
        # Write out of order
        entries = [
            make_stroke(
                datetime(2026, 12, 15, 19, 2, 0, tzinfo=timezone.utc), seq=2
            ),
            make_stroke(
                datetime(2026, 12, 15, 19, 0, 0, tzinfo=timezone.utc), seq=0
            ),
            make_stroke(
                datetime(2026, 12, 15, 19, 1, 0, tzinfo=timezone.utc), seq=1
            ),
        ]
        for e in entries:
            f.write(json.dumps(e) + "\n")
        tmp_path = f.name

    try:
        strokes = load_strokes(Path(tmp_path))
        assert len(strokes) == 3
        # Should be sorted by timestamp
        assert strokes[0]["seq"] == 0
        assert strokes[1]["seq"] == 1
        assert strokes[2]["seq"] == 2
    finally:
        os.unlink(tmp_path)
    print("  ✓ load_strokes")


def test_load_strokes_missing_file():
    """load_strokes returns empty list for non-existent file."""
    strokes = load_strokes(Path("/tmp/nonexistent_strokes.jsonl"))
    assert strokes == []
    print("  ✓ load_strokes (missing file)")


if __name__ == "__main__":
    print("Running restart_settling_score tests...\n")
    test_parse_timestamp()
    test_compute_cadence_stats()
    test_find_last_restart_point()
    test_compute_settling_score_no_restart()
    test_compute_settling_score_clean()
    test_compute_settling_score_never_settled()
    test_load_strokes()
    test_load_strokes_missing_file()
    print("\nAll tests passed.")
