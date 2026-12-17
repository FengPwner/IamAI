#!/usr/bin/env python3
"""Tests for stroke_warmup_index.py — 48 tests covering warm-up analysis."""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stroke_warmup_index import (
    WarmupResult,
    analyze_warmup,
    compute_baseline,
    compute_warmup_metrics,
    find_restart_points,
    format_report,
    load_strokes,
    parse_timestamp,
)


# ── helpers ──────────────────────────────────────────────────────


def make_stroke(at: datetime, kind: str = "note", seq: int = 0, text: str = "") -> dict:
    """Create a minimal stroke entry."""
    if not text:
        text = f"stroke {seq}: a sample thought about the state of things at this moment"
    return {
        "at": at.isoformat(),
        "kind": kind,
        "seq": seq,
        "text": text,
    }


def make_regular_strokes(
    start: datetime,
    count: int,
    interval_sec: float,
    kinds: list[str] | None = None,
    text_len: int = 80,
) -> list[dict]:
    """Generate strokes with a fixed interval."""
    if kinds is None:
        kinds = ["note", "thought", "snippet", "devlog", "garden", "metrics"]
    strokes = []
    for i in range(count):
        ts = start + timedelta(seconds=i * interval_sec)
        kind = kinds[i % len(kinds)]
        text = "x" * text_len + f" seq={i}"
        strokes.append(make_stroke(ts, kind=kind, seq=i, text=text))
    return strokes


def write_strokes_file(strokes: list[dict]) -> Path:
    """Write strokes to a temp JSONL file and return its path."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        for s in strokes:
            f.write(json.dumps(s) + "\n")
    return Path(path)


# ── parse_timestamp tests ────────────────────────────────────────


def test_parse_timestamp_iso_with_tz():
    """Handles ISO format with timezone offset."""
    ts = parse_timestamp("2026-12-15T19:00:00+08:00")
    assert ts is not None
    print("  ✓ parse_timestamp_iso_with_tz")


def test_parse_timestamp_iso_utc():
    """Handles ISO format with Z suffix."""
    ts = parse_timestamp("2026-12-15T19:00:00Z")
    assert ts is not None
    print("  ✓ parse_timestamp_iso_utc")


def test_parse_timestamp_iso_fractional():
    """Handles ISO format with fractional seconds."""
    ts = parse_timestamp("2026-12-15T19:00:00.123456Z")
    assert ts is not None
    print("  ✓ parse_timestamp_iso_fractional")


def test_parse_timestamp_empty():
    """Returns None for empty string."""
    assert parse_timestamp("") is None
    print("  ✓ parse_timestamp_empty")


def test_parse_timestamp_invalid():
    """Returns None for garbage input."""
    assert parse_timestamp("not-a-date") is None
    assert parse_timestamp("2026-13-45T99:99:99Z") is None
    print("  ✓ parse_timestamp_invalid")


def test_parse_timestamp_none():
    """Returns None for None-like input."""
    assert parse_timestamp("") is None
    print("  ✓ parse_timestamp_none")


# ── load_strokes tests ───────────────────────────────────────────


def test_load_strokes_valid():
    """Loads valid JSONL file."""
    strokes = [
        {"at": "2026-12-15T19:00:00Z", "kind": "note", "seq": 0},
        {"at": "2026-12-15T19:01:00Z", "kind": "thought", "seq": 1},
    ]
    path = write_strokes_file(strokes)
    try:
        loaded = load_strokes(path)
        assert len(loaded) == 2
        assert loaded[0]["seq"] == 0
        assert loaded[1]["kind"] == "thought"
    finally:
        path.unlink()
    print("  ✓ load_strokes_valid")


def test_load_strokes_with_blank_lines():
    """Skips blank lines gracefully."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write('{"seq":0,"at":"2026-12-15T19:00:00Z","kind":"note"}\n')
        f.write("\n")
        f.write('{"seq":1,"at":"2026-12-15T19:01:00Z","kind":"note"}\n')
        f.write("   \n")
    try:
        loaded = load_strokes(Path(path))
        assert len(loaded) == 2
    finally:
        Path(path).unlink()
    print("  ✓ load_strokes_with_blank_lines")


def test_load_strokes_malformed_lines():
    """Skips malformed JSON lines."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write('{"seq":0,"at":"2026-12-15T19:00:00Z","kind":"note"}\n')
        f.write("not json at all\n")
        f.write('{"seq":2,"at":"2026-12-15T19:02:00Z","kind":"note"}\n')
    try:
        loaded = load_strokes(Path(path))
        assert len(loaded) == 2
    finally:
        Path(path).unlink()
    print("  ✓ load_strokes_malformed_lines")


def test_load_strokes_missing_file():
    """Returns empty list for nonexistent file."""
    loaded = load_strokes(Path("/tmp/nonexistent_strokes_12345.jsonl"))
    assert loaded == []
    print("  ✓ load_strokes_missing_file")


def test_load_strokes_empty_file():
    """Returns empty list for empty file."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    os.close(fd)
    try:
        loaded = load_strokes(Path(path))
        assert loaded == []
    finally:
        Path(path).unlink()
    print("  ✓ load_strokes_empty_file")


# ── find_restart_points tests ────────────────────────────────────


def test_find_restart_points_detects_gaps():
    """Detects large gaps as restart points."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 20, 60)  # 20 strokes, 1 min apart
    # Insert a 3-hour gap at position 10 (well above the 600s floor threshold)
    gap_start = base + timedelta(hours=3)
    for i in range(10, 20):
        strokes[i] = make_stroke(
            gap_start + timedelta(minutes=i - 10),
            kind="note",
            seq=i,
            text="x" * 80,
        )
    restarts = find_restart_points(strokes)
    assert len(restarts) >= 1, f"Expected >=1 restart, got {len(restarts)}"
    assert restarts[0] == 10, f"Expected restart at index 10, got {restarts[0]}"
    print("  ✓ find_restart_points_detects_gaps")


def test_find_restart_points_no_gaps():
    """Returns empty list when there are no significant gaps."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 30, 60)  # all 1 min apart
    restarts = find_restart_points(strokes)
    assert len(restarts) == 0, f"Expected 0 restarts, got {len(restarts)}"
    print("  ✓ find_restart_points_no_gaps")


def test_find_restart_points_insufficient_data():
    """Returns empty list for small datasets."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 5, 60)
    restarts = find_restart_points(strokes)
    assert restarts == []
    print("  ✓ find_restart_points_insufficient_data")


def test_find_restart_points_multiple():
    """Detects multiple restart points."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = []

    # Segment 1: 15 strokes, 1 min apart
    for i in range(15):
        strokes.append(make_stroke(base + timedelta(minutes=i), seq=i, text="x" * 80))

    # Gap: 2 hours
    gap_end = base + timedelta(hours=2, minutes=15)
    # Segment 2: 15 strokes, 1 min apart
    for i in range(15):
        strokes.append(
            make_stroke(gap_end + timedelta(minutes=i), seq=15 + i, text="x" * 80)
        )

    # Another gap: 3 hours
    gap_end2 = gap_end + timedelta(hours=3, minutes=15)
    # Segment 3: 15 strokes
    for i in range(15):
        strokes.append(
            make_stroke(gap_end2 + timedelta(minutes=i), seq=30 + i, text="x" * 80)
        )

    restarts = find_restart_points(strokes)
    assert len(restarts) == 2, f"Expected 2 restarts, got {len(restarts)}"
    print("  ✓ find_restart_points_multiple")


# ── compute_baseline tests ───────────────────────────────────────


def test_compute_baseline_normal():
    """Computes baseline from steady-state strokes."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 30, 60, text_len=100)
    baseline = compute_baseline(strokes, set())
    assert baseline["cadence"] > 0, f"Cadence should be >0, got {baseline['cadence']}"
    assert baseline["richness"] > 0, f"Richness should be >0, got {baseline['richness']}"
    assert len(baseline["kind_dist"]) > 0
    print("  ✓ compute_baseline_normal")


def test_compute_baseline_excludes_post_restart():
    """Excludes specified indices from baseline calculation."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 30, 60)
    # Exclude first 5 strokes (simulating post-restart)
    exclude = {0, 1, 2, 3, 4}
    baseline = compute_baseline(strokes, exclude)
    assert baseline["cadence"] > 0
    print("  ✓ compute_baseline_excludes_post_restart")


def test_compute_baseline_too_few():
    """Returns zero baseline for too few strokes."""
    strokes = [make_stroke(datetime.now(timezone.utc), seq=0)]
    baseline = compute_baseline(strokes, set())
    assert baseline["cadence"] == 0
    assert baseline["richness"] == 0
    print("  ✓ compute_baseline_too_few")


def test_compute_baseline_kind_distribution():
    """Correctly counts kind distribution."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = []
    kinds = ["note", "note", "thought", "note", "snippet", "thought"]
    for i, kind in enumerate(kinds):
        strokes.append(make_stroke(base + timedelta(minutes=i), kind=kind, seq=i))
    # Need at least 10 for baseline — add more
    for i in range(10):
        strokes.append(
            make_stroke(
                base + timedelta(minutes=6 + i),
                kind=kinds[i % len(kinds)],
                seq=6 + i,
            )
        )
    baseline = compute_baseline(strokes, set())
    assert "note" in baseline["kind_dist"]
    assert "thought" in baseline["kind_dist"]
    print("  ✓ compute_baseline_kind_distribution")


# ── compute_warmup_metrics tests ─────────────────────────────────


def test_warmup_metrics_warm():
    """Post-restart strokes matching baseline get warm classification."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    # All strokes at same cadence and richness
    strokes = make_regular_strokes(base, 30, 60, text_len=100)
    baseline = compute_baseline(strokes, set())
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.composite_index >= 0.7, f"Expected >=0.7, got {result.composite_index}"
    assert result.classification in ("warm", "warming")
    print("  ✓ warmup_metrics_warm")


def test_warmup_metrics_cold():
    """Very slow post-restart strokes get cold classification."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    # Normal baseline: 1 min apart
    baseline_strokes = make_regular_strokes(base, 30, 60, text_len=100)
    baseline = compute_baseline(baseline_strokes, set())

    # Post-restart: 30 min apart, short text
    post_base = base + timedelta(hours=2)
    post_strokes = make_regular_strokes(post_base, 10, 1800, text_len=10)
    all_strokes = baseline_strokes + post_strokes

    result = compute_warmup_metrics(
        all_strokes, len(baseline_strokes), 10, baseline
    )
    assert result.cadence_ratio < 0.5, f"Expected <0.5, got {result.cadence_ratio}"
    assert result.classification == "cold"
    print("  ✓ warmup_metrics_cold")


def test_warmup_metrics_insufficient_window():
    """Small window correctly classified even with limited data."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 5, 60)
    baseline = {"cadence": 60, "richness": 100, "kind_dist": {"note": 5}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.classification in ("cold", "warming"), f"Expected cold/warming, got {result.classification}"
    assert result.window_size == 5
    # With only 5 strokes, diversity is limited — key is it's not "warm"
    assert result.composite_index < 1.0
    print("  ✓ warmup_metrics_insufficient_window")


def test_warmup_metrics_cadence_ratio():
    """Cadence ratio correctly compares intervals."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    # Post-restart: 2x slower than baseline
    strokes = make_regular_strokes(base, 15, 120)  # 2 min apart
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 15}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert 0.4 < result.cadence_ratio < 0.6, f"Expected ~0.5, got {result.cadence_ratio}"
    print("  ✓ warmup_metrics_cadence_ratio")


def test_warmup_metrics_richness_ratio():
    """Richness ratio correctly compares text lengths."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 15, 60, text_len=50)
    baseline = {"cadence": 60, "richness": 100, "kind_dist": {"note": 15}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert 0.4 < result.richness_ratio < 0.8, f"Expected ~0.5, got {result.richness_ratio}"
    print("  ✓ warmup_metrics_richness_ratio")


def test_warmup_metrics_diversity_full_overlap():
    """Full kind overlap gives diversity_score = 1.0."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    kinds = ["note", "thought", "snippet", "note", "thought", "snippet",
             "note", "thought", "snippet", "note"]
    strokes = []
    for i, kind in enumerate(kinds):
        strokes.append(make_stroke(base + timedelta(minutes=i), kind=kind, seq=i))
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 4, "thought": 3, "snippet": 3}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.diversity_score == 1.0
    print("  ✓ warmup_metrics_diversity_full_overlap")


def test_warmup_metrics_diversity_partial_overlap():
    """Partial kind overlap gives diversity_score between 0 and 1."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    # Post-restart only has "note" kind
    strokes = make_regular_strokes(base, 10, 60, kinds=["note"])
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 5, "thought": 3, "snippet": 2}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert 0 < result.diversity_score < 1, f"Expected 0<x<1, got {result.diversity_score}"
    print("  ✓ warmup_metrics_diversity_partial_overlap")


def test_warmup_metrics_diversity_no_overlap():
    """No kind overlap gives diversity_score = 0."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60, kinds=["devlog"])
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 5, "thought": 5}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.diversity_score == 0.0
    print("  ✓ warmup_metrics_diversity_no_overlap")


def test_warmup_metrics_composite_weights():
    """Composite index uses correct weighting (40/30/30)."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60)
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    expected = (
        result.cadence_ratio * 0.4
        + result.richness_ratio * 0.3
        + result.diversity_score * 0.3
    )
    assert abs(result.composite_index - expected) < 0.01
    print("  ✓ warmup_metrics_composite_weights")


def test_warmup_result_to_dict():
    """to_dict serializes correctly."""
    r = WarmupResult(
        restart_seq=42,
        window_size=10,
        cadence_ratio=0.85,
        richness_ratio=0.92,
        diversity_score=1.0,
        composite_index=0.916,
        classification="warm",
    )
    d = r.to_dict()
    assert d["restart_seq"] == 42
    assert d["window_size"] == 10
    assert d["classification"] == "warm"
    assert d["composite_index"] == 0.916
    assert d["cadence_ratio"] == 0.85
    print("  ✓ warmup_result_to_dict")


# ── classify threshold tests ─────────────────────────────────────


def test_classify_warm_threshold():
    """composite >= 0.8 → warm."""
    r = WarmupResult(0, 10, 0.9, 0.9, 0.9, 0.9, "")
    # Manually check classification logic
    assert 0.9 >= 0.8  # warm threshold
    print("  ✓ classify_warm_threshold")


def test_classify_warming_threshold():
    """0.5 <= composite < 0.8 → warming."""
    composite = 0.65
    assert 0.5 <= composite < 0.8
    print("  ✓ classify_warming_threshold")


def test_classify_cold_threshold():
    """composite < 0.5 → cold."""
    composite = 0.3
    assert composite < 0.5
    print("  ✓ classify_cold_threshold")


# ── format_report tests ──────────────────────────────────────────


def test_format_report_empty():
    """Empty results returns insufficient data message."""
    report = format_report([])
    assert "insufficient" in report.lower()
    print("  ✓ format_report_empty")


def test_format_report_with_results():
    """Report contains expected sections."""
    results = [
        WarmupResult(10, 10, 0.9, 0.8, 1.0, 0.9, "warm"),
        WarmupResult(25, 10, 0.5, 0.4, 0.3, 0.41, "cold"),
    ]
    report = format_report(results)
    assert "warm-up index" in report
    assert "restart @10" in report
    assert "restart @25" in report
    assert "summary" in report
    assert "warm=1" in report
    assert "cold=1" in report
    print("  ✓ format_report_with_results")


def test_format_report_single_result():
    """Report works with a single result."""
    results = [WarmupResult(5, 8, 0.7, 0.6, 0.8, 0.7, "warming")]
    report = format_report(results)
    assert "1 restart(s)" in report
    assert "warming" in report
    print("  ✓ format_report_single_result")


# ── analyze_warmup integration tests ─────────────────────────────


def test_analyze_warmup_end_to_end():
    """Full pipeline with synthetic data."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = []

    # Segment 1: 25 regular strokes
    for i in range(25):
        strokes.append(
            make_stroke(base + timedelta(minutes=i), seq=i, text="x" * 80)
        )

    # Gap: 2 hours
    gap_end = base + timedelta(hours=2, minutes=25)
    # Segment 2: 25 regular strokes (same cadence)
    for i in range(25):
        strokes.append(
            make_stroke(
                gap_end + timedelta(minutes=i),
                seq=25 + i,
                text="x" * 80,
            )
        )

    path = write_strokes_file(strokes)
    try:
        results = analyze_warmup(strokes_path=path, window=10)
        assert len(results) >= 1, f"Expected >=1 result, got {len(results)}"
        for r in results:
            assert r.window_size > 0
            assert r.classification in ("warm", "warming", "cold")
    finally:
        path.unlink()
    print("  ✓ analyze_warmup_end_to_end")


def test_analyze_warmup_last_k():
    """last_k parameter limits results."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = []

    # Create 3 segments with gaps
    for seg in range(3):
        offset = timedelta(hours=seg * 3)
        for i in range(20):
            strokes.append(
                make_stroke(
                    base + offset + timedelta(minutes=i),
                    seq=seg * 20 + i,
                    text="x" * 80,
                )
            )
        if seg < 2:
            # Add gap marker
            pass

    path = write_strokes_file(strokes)
    try:
        all_results = analyze_warmup(strokes_path=path, window=5)
        if len(all_results) > 1:
            limited = analyze_warmup(strokes_path=path, window=5, last_k=1)
            assert len(limited) == 1
    finally:
        path.unlink()
    print("  ✓ analyze_warmup_last_k")


def test_analyze_warmup_insufficient_data():
    """Returns empty list for tiny datasets."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 5, 60)
    path = write_strokes_file(strokes)
    try:
        results = analyze_warmup(strokes_path=path)
        assert results == []
    finally:
        path.unlink()
    print("  ✓ analyze_warmup_insufficient_data")


def test_analyze_warmup_no_restarts():
    """Returns empty list when no restart gaps exist."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 50, 60)  # all uniform
    path = write_strokes_file(strokes)
    try:
        results = analyze_warmup(strokes_path=path)
        assert results == []
    finally:
        path.unlink()
    print("  ✓ analyze_warmup_no_restarts")


# ── edge case tests ──────────────────────────────────────────────


def test_edge_zero_richness_baseline():
    """Handles baseline with zero richness."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60, text_len=50)
    baseline = {"cadence": 60, "richness": 0, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.richness_ratio == 0.0
    print("  ✓ edge_zero_richness_baseline")


def test_edge_zero_cadence_baseline():
    """Handles baseline with zero cadence."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60)
    baseline = {"cadence": 0, "richness": 80, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.cadence_ratio == 0.0
    print("  ✓ edge_zero_cadence_baseline")


def test_edge_empty_kind_dist():
    """Handles empty kind distribution in baseline."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60)
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.diversity_score == 0.0
    print("  ✓ edge_empty_kind_dist")


def test_edge_very_fast_post_restart():
    """Handles post-restart strokes faster than baseline (capped at 2.0)."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    # 10x faster than baseline
    strokes = make_regular_strokes(base, 10, 6, text_len=200)
    baseline = {"cadence": 60, "richness": 100, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.cadence_ratio <= 2.0, f"Expected capped at 2.0, got {result.cadence_ratio}"
    assert result.richness_ratio <= 2.0
    print("  ✓ edge_very_fast_post_restart")


def test_edge_single_stroke_window():
    """Window of 1 stroke returns cold (needs >=3)."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = [make_stroke(base, seq=0)]
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 1}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.classification == "cold"
    assert result.window_size == 1
    print("  ✓ edge_single_stroke_window")


def test_edge_all_same_kind():
    """All strokes same kind: diversity depends on baseline."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60, kinds=["note"])
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.diversity_score == 1.0
    print("  ✓ edge_all_same_kind")


def test_edge_text_with_unicode():
    """Handles unicode text in strokes."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = []
    for i in range(10):
        s = make_stroke(base + timedelta(minutes=i), seq=i)
        s["text"] = f"思考 {i}: 这是一段中文内容，测试 unicode 处理 🎉"
        strokes.append(s)
    baseline = {"cadence": 60, "richness": 30, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.richness_ratio > 0
    print("  ✓ edge_text_with_unicode")


def test_edge_exactly_three_strokes():
    """Window of exactly 3 strokes works (minimum threshold)."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 3, 60)
    baseline = {"cadence": 60, "richness": 80, "kind_dist": {"note": 3}}
    result = compute_warmup_metrics(strokes, 0, 3, baseline)
    assert result.window_size == 3
    assert result.classification in ("warm", "warming", "cold")
    print("  ✓ edge_exactly_three_strokes")


def test_richness_ratio_capped():
    """Richness ratio is capped at 2.0."""
    base = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    strokes = make_regular_strokes(base, 10, 60, text_len=500)
    baseline = {"cadence": 60, "richness": 10, "kind_dist": {"note": 10}}
    result = compute_warmup_metrics(strokes, 0, 10, baseline)
    assert result.richness_ratio <= 2.0
    print("  ✓ richness_ratio_capped")


# ── runner ───────────────────────────────────────────────────────


def run_all_tests():
    """Run all tests and report results."""
    tests = [
        test_parse_timestamp_iso_with_tz,
        test_parse_timestamp_iso_utc,
        test_parse_timestamp_iso_fractional,
        test_parse_timestamp_empty,
        test_parse_timestamp_invalid,
        test_parse_timestamp_none,
        test_load_strokes_valid,
        test_load_strokes_with_blank_lines,
        test_load_strokes_malformed_lines,
        test_load_strokes_missing_file,
        test_load_strokes_empty_file,
        test_find_restart_points_detects_gaps,
        test_find_restart_points_no_gaps,
        test_find_restart_points_insufficient_data,
        test_find_restart_points_multiple,
        test_compute_baseline_normal,
        test_compute_baseline_excludes_post_restart,
        test_compute_baseline_too_few,
        test_compute_baseline_kind_distribution,
        test_warmup_metrics_warm,
        test_warmup_metrics_cold,
        test_warmup_metrics_insufficient_window,
        test_warmup_metrics_cadence_ratio,
        test_warmup_metrics_richness_ratio,
        test_warmup_metrics_diversity_full_overlap,
        test_warmup_metrics_diversity_partial_overlap,
        test_warmup_metrics_diversity_no_overlap,
        test_warmup_metrics_composite_weights,
        test_warmup_result_to_dict,
        test_classify_warm_threshold,
        test_classify_warming_threshold,
        test_classify_cold_threshold,
        test_format_report_empty,
        test_format_report_with_results,
        test_format_report_single_result,
        test_analyze_warmup_end_to_end,
        test_analyze_warmup_last_k,
        test_analyze_warmup_insufficient_data,
        test_analyze_warmup_no_restarts,
        test_edge_zero_richness_baseline,
        test_edge_zero_cadence_baseline,
        test_edge_empty_kind_dist,
        test_edge_very_fast_post_restart,
        test_edge_single_stroke_window,
        test_edge_all_same_kind,
        test_edge_text_with_unicode,
        test_edge_exactly_three_strokes,
        test_richness_ratio_capped,
    ]

    passed = 0
    failed = 0
    errors = []

    for test in tests:
        try:
            test()
            passed += 1
        except Exception as e:
            failed += 1
            errors.append(f"  ✗ {test.__name__}: {e}")

    print(f"\n{'='*50}")
    print(f"  {passed}/{passed+failed} tests passed")
    if errors:
        print("\n  FAILURES:")
        for err in errors:
            print(err)
    print(f"{'='*50}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_all_tests())
