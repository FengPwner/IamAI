#!/usr/bin/env python3
"""Tests for restart_vocabulary_shift.py."""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from restart_vocabulary_shift import (
    classify_shift,
    compute_restart_shifts,
    extract_words,
    find_restart_points,
    format_report,
    load_strokes,
    parse_timestamp,
    window_words,
    worst_classification,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_stroke(at: datetime, text: str, kind: str = "thought", seq: int = 0) -> dict:
    return {"seq": seq, "at": at.isoformat(), "kind": kind, "text": text}


def write_jsonl(path: Path, strokes: list) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for s in strokes:
            f.write(json.dumps(s) + "\n")


# ---------------------------------------------------------------------------
# parse_timestamp
# ---------------------------------------------------------------------------

def test_parse_timestamp_iso_with_offset():
    dt = parse_timestamp("2026-12-20T10:00:00+00:00")
    assert dt.year == 2026 and dt.hour == 10


def test_parse_timestamp_zulu():
    dt = parse_timestamp("2026-12-20T10:00:00Z")
    assert dt.tzinfo is not None or dt.hour == 10


# ---------------------------------------------------------------------------
# extract_words
# ---------------------------------------------------------------------------

def test_extract_words_basic():
    words = extract_words("the quick brown fox jumps over the lazy dog")
    assert "quick" in words
    assert "brown" in words
    # stopwords removed
    assert "the" not in words
    assert "over" not in words


def test_extract_words_min_length():
    words = extract_words("a an it to of in big small")
    assert "big" in words
    assert "small" in words
    assert "an" not in words
    assert "to" not in words


def test_extract_words_punctuation():
    words = extract_words("restart-escalation: the cooldown tracker!")
    assert "restart" in words
    assert "escalation" in words
    assert "cooldown" in words
    assert "tracker" in words


def test_extract_words_case_insensitive():
    words = extract_words("UPPER lower MiXeD")
    assert "upper" in words
    assert "lower" in words
    assert "mixed" in words


def test_extract_words_empty():
    assert extract_words("") == set()
    assert extract_words("a an the") == set()


# ---------------------------------------------------------------------------
# find_restart_points
# ---------------------------------------------------------------------------

def test_find_restart_points_no_gaps():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [make_stroke(base + timedelta(minutes=i * 5), "text", seq=i) for i in range(10)]
    # 30-minute threshold — no gap reaches it
    restarts = find_restart_points(strokes, 1800)
    assert len(restarts) == 0


def test_find_restart_points_one_gap():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        make_stroke(base, "stroke a", seq=0),
        make_stroke(base + timedelta(minutes=5), "stroke b", seq=1),
        make_stroke(base + timedelta(minutes=10), "stroke c", seq=2),
        # 60-minute gap
        make_stroke(base + timedelta(minutes=70), "stroke d", seq=3),
        make_stroke(base + timedelta(minutes=75), "stroke e", seq=4),
    ]
    restarts = find_restart_points(strokes, 1800)
    assert len(restarts) == 1
    pre_idx, post_idx, gap = restarts[0]
    assert pre_idx == 2
    assert post_idx == 3
    assert gap == 3600.0


def test_find_restart_points_multiple_gaps():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        make_stroke(base, "a", seq=0),
        make_stroke(base + timedelta(minutes=5), "b", seq=1),
        # gap 1: 45 min
        make_stroke(base + timedelta(minutes=50), "c", seq=2),
        make_stroke(base + timedelta(minutes=55), "d", seq=3),
        # gap 2: 120 min
        make_stroke(base + timedelta(minutes=175), "e", seq=4),
    ]
    restarts = find_restart_points(strokes, 1800)
    assert len(restarts) == 2


def test_find_restart_points_bad_timestamp():
    strokes = [
        {"seq": 0, "at": "not-a-date", "text": "a"},
        {"seq": 1, "at": "2026-12-20T12:00:00+00:00", "text": "b"},
    ]
    # Should not crash, just skip the bad pair
    restarts = find_restart_points(strokes, 1800)
    assert len(restarts) == 0


# ---------------------------------------------------------------------------
# window_words
# ---------------------------------------------------------------------------

def test_window_words_pre():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        make_stroke(base, "alpha beta gamma", seq=0),
        make_stroke(base + timedelta(minutes=5), "delta epsilon zeta", seq=1),
        make_stroke(base + timedelta(minutes=10), "eta theta iota", seq=2),
    ]
    words = window_words(strokes, 2, 3, "pre")
    assert "alpha" in words
    assert "theta" in words


def test_window_words_post():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        make_stroke(base, "alpha beta gamma", seq=0),
        make_stroke(base + timedelta(minutes=5), "delta epsilon zeta", seq=1),
        make_stroke(base + timedelta(minutes=10), "eta theta iota", seq=2),
    ]
    words = window_words(strokes, 0, 2, "post")
    assert "alpha" in words
    assert "delta" in words
    assert "eta" not in words  # only 2 strokes, not 3


def test_window_words_clamp_at_boundaries():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [make_stroke(base + timedelta(minutes=i), f"word{i}", seq=i) for i in range(5)]
    # pre at index 0 with window 10 should only get 1 stroke
    words = window_words(strokes, 0, 10, "pre")
    assert "word0" in words
    assert len(words) == 1


# ---------------------------------------------------------------------------
# classify_shift
# ---------------------------------------------------------------------------

def test_classify_continuity():
    assert classify_shift(0.1) == "CONTINUITY"
    assert classify_shift(0.49) == "CONTINUITY"


def test_classify_drift():
    assert classify_shift(0.5) == "DRIFT"
    assert classify_shift(0.69) == "DRIFT"


def test_classify_pivot():
    assert classify_shift(0.7) == "PIVOT"
    assert classify_shift(0.84) == "PIVOT"


def test_classify_reset():
    assert classify_shift(0.85) == "RESET"
    assert classify_shift(1.0) == "RESET"


def test_classify_zero():
    assert classify_shift(0.0) == "CONTINUITY"


# ---------------------------------------------------------------------------
# compute_restart_shifts
# ---------------------------------------------------------------------------

def test_compute_shifts_identical_vocabulary():
    """Writer resumes with the exact same words → CONTINUITY."""
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    same_text = "caretaker restart process monitor health check cadence watchdog"
    strokes = []
    for i in range(20):
        strokes.append(make_stroke(base + timedelta(minutes=i * 5), same_text, seq=i))
    # 60-minute gap
    for i in range(20):
        strokes.append(
            make_stroke(base + timedelta(minutes=160 + i * 5), same_text, seq=20 + i)
        )
    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=10)
    assert len(shifts) == 1
    assert shifts[0].classification == "CONTINUITY"
    assert shifts[0].shift < 0.5


def test_compute_shifts_completely_different():
    """Writer resumes with totally different words → RESET."""
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    pre_text = "caretaker restart process monitor health check cadence watchdog"
    post_text = "purple banana symphony quantum volcano glacier whisper mercury"
    strokes = []
    for i in range(20):
        strokes.append(make_stroke(base + timedelta(minutes=i * 5), pre_text, seq=i))
    for i in range(20):
        strokes.append(
            make_stroke(base + timedelta(minutes=160 + i * 5), post_text, seq=20 + i)
        )
    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=10)
    assert len(shifts) == 1
    assert shifts[0].classification in ("PIVOT", "RESET")


def test_compute_shifts_no_restarts():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        make_stroke(base + timedelta(minutes=i * 5), "steady cadence", seq=i)
        for i in range(10)
    ]
    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=5)
    assert len(shifts) == 0


def test_compute_shifts_multiple_restarts():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = []
    # block 1: 10 strokes
    for i in range(10):
        strokes.append(make_stroke(base + timedelta(minutes=i * 5), "process health monitor", seq=i))
    # gap 1: 60 min
    offset1 = 105
    for i in range(10):
        strokes.append(make_stroke(base + timedelta(minutes=offset1 + i * 5), "process health monitor", seq=10 + i))
    # gap 2: 120 min
    offset2 = offset1 + 10 * 5 + 120
    for i in range(10):
        strokes.append(make_stroke(base + timedelta(minutes=offset2 + i * 5), "quantum banana symphony", seq=20 + i))

    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=5)
    assert len(shifts) == 2
    # first restart: same vocabulary
    assert shifts[0].classification == "CONTINUITY"
    # second restart: different vocabulary
    assert shifts[1].shift > shifts[0].shift


# ---------------------------------------------------------------------------
# worst_classification
# ---------------------------------------------------------------------------

def test_worst_classification_empty():
    assert worst_classification([]) == "CONTINUITY"


def test_worst_classification_mixed():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        make_stroke(base, "process health", seq=0),
        make_stroke(base + timedelta(minutes=60), "process health", seq=1),
    ]
    # Manually create fake RestartShift objects via compute
    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=2)
    # If no restarts found, worst is CONTINUITY
    assert worst_classification(shifts) == "CONTINUITY"


# ---------------------------------------------------------------------------
# load_strokes
# ---------------------------------------------------------------------------

def test_load_strokes_valid():
    with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
        f.write(json.dumps({"seq": 0, "at": "2026-01-01T00:00:00+00:00", "text": "hello"}) + "\n")
        f.write(json.dumps({"seq": 1, "at": "2026-01-01T00:05:00+00:00", "text": "world"}) + "\n")
        path = f.name
    try:
        strokes = load_strokes(Path(path))
        assert len(strokes) == 2
    finally:
        os.unlink(path)


def test_load_strokes_with_blank_lines():
    with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
        f.write(json.dumps({"seq": 0, "text": "a"}) + "\n")
        f.write("\n")
        f.write(json.dumps({"seq": 1, "text": "b"}) + "\n")
        path = f.name
    try:
        strokes = load_strokes(Path(path))
        assert len(strokes) == 2
    finally:
        os.unlink(path)


def test_load_strokes_bad_json():
    with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
        f.write("not json\n")
        f.write(json.dumps({"seq": 0, "text": "ok"}) + "\n")
        path = f.name
    try:
        strokes = load_strokes(Path(path))
        assert len(strokes) == 1
    finally:
        os.unlink(path)


# ---------------------------------------------------------------------------
# format_report
# ---------------------------------------------------------------------------

def test_format_report_empty():
    assert "No restart" in format_report([])


def test_format_report_with_data():
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    same_text = "caretaker restart process monitor"
    strokes = []
    for i in range(20):
        strokes.append(make_stroke(base + timedelta(minutes=i * 5), same_text, seq=i))
    for i in range(20):
        strokes.append(make_stroke(base + timedelta(minutes=160 + i * 5), same_text, seq=20 + i))
    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=10)
    report = format_report(shifts)
    assert "restart 1" in report
    assert "CONTINUITY" in report or "DRIFT" in report


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

def test_empty_text_strokes():
    """Strokes with no text should not crash."""
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        {"seq": 0, "at": base.isoformat()},
        {"seq": 1, "at": (base + timedelta(minutes=60)).isoformat()},
    ]
    restarts = find_restart_points(strokes, 1800)
    assert len(restarts) == 1
    # window_words should handle missing text gracefully
    words = window_words(strokes, 0, 1, "pre")
    assert len(words) == 0


def test_jaccard_zero_when_no_words():
    """When both windows have no words, Jaccard should be 0."""
    base = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    strokes = [
        {"seq": i, "at": (base + timedelta(minutes=i * 5)).isoformat(), "text": ""}
        for i in range(10)
    ]
    strokes.append(
        {"seq": 10, "at": (base + timedelta(minutes=120)).isoformat(), "text": ""}
    )
    for i in range(10):
        strokes.append(
            {"seq": 11 + i, "at": (base + timedelta(minutes=125 + i * 5)).isoformat(), "text": ""}
        )
    shifts = compute_restart_shifts(strokes, gap_seconds=1800, window=5)
    assert len(shifts) == 1
    assert shifts[0].jaccard == 0.0


# ---------------------------------------------------------------------------
# Run all tests
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import traceback

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
            print(f"  PASS  {t.__name__}")
        except Exception as e:
            failed += 1
            print(f"  FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed out of {passed + failed}")
    sys.exit(1 if failed else 0)
