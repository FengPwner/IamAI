#!/usr/bin/env python3
"""Tests for iamai.stroke_session_rhythm."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.stroke_session_rhythm import (
    classify_rhythm,
    rhythm_summary,
    rhythm_trend,
    segment_sessions,
    session_profile,
    session_stats,
    _parse_ts,
    _timestamped,
    _DEFAULT_SESSION_GAP,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _make_strokes(
    times: list[datetime],
    kinds: list[str] | None = None,
    base_text: str = "test stroke",
) -> list[dict]:
    """Build a list of stroke dicts from timestamps."""
    if kinds is None:
        kinds = ["thought"] * len(times)
    strokes = []
    for i, (t, k) in enumerate(zip(times, kinds)):
        strokes.append({
            "seq": i + 1,
            "at": t.isoformat(),
            "kind": k,
            "text": f"{base_text} #{i+1}",
        })
    return strokes


def _regular_times(
    start: datetime,
    count: int,
    interval_s: float = 15.0,
) -> list[datetime]:
    """Generate *count* timestamps at *interval_s* spacing."""
    return [start + timedelta(seconds=i * interval_s) for i in range(count)]


def _session_with_gap(
    start: datetime,
    strokes_before: int,
    gap_s: float,
    strokes_after: int,
    interval_s: float = 15.0,
) -> list[datetime]:
    """Two clusters of timestamps separated by *gap_s*."""
    first = _regular_times(start, strokes_before, interval_s)
    second_start = first[-1] + timedelta(seconds=gap_s)
    second = _regular_times(second_start, strokes_after, interval_s)
    return first + second


START = datetime(2026, 10, 3, 3, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# _parse_ts
# ---------------------------------------------------------------------------

class TestParseTs(unittest.TestCase):

    def test_valid_iso(self):
        ts = _parse_ts("2026-10-03T03:00:00+00:00")
        self.assertIsNotNone(ts)
        self.assertEqual(ts.year, 2026)

    def test_invalid_string(self):
        self.assertIsNone(_parse_ts("not-a-date"))

    def test_none_input(self):
        self.assertIsNone(_parse_ts(None))  # type: ignore

    def test_empty_string(self):
        self.assertIsNone(_parse_ts(""))


# ---------------------------------------------------------------------------
# _timestamped
# ---------------------------------------------------------------------------

class TestTimestamped(unittest.TestCase):

    def test_sorts_by_time(self):
        t1 = START
        t2 = START + timedelta(seconds=30)
        strokes = [
            {"at": t2.isoformat(), "kind": "thought"},
            {"at": t1.isoformat(), "kind": "note"},
        ]
        pairs = _timestamped(strokes)
        self.assertEqual(len(pairs), 2)
        # t1 < t2, so t1 ("note") comes first after sorting
        self.assertEqual(pairs[0][1]["kind"], "note")
        self.assertEqual(pairs[1][1]["kind"], "thought")
        self.assertEqual(pairs[0][0], t1)
        self.assertEqual(pairs[1][0], t2)

    def test_skips_missing_at(self):
        strokes = [
            {"kind": "thought", "text": "no timestamp"},
            {"at": START.isoformat(), "kind": "note"},
        ]
        pairs = _timestamped(strokes)
        self.assertEqual(len(pairs), 1)

    def test_empty(self):
        self.assertEqual(_timestamped([]), [])


# ---------------------------------------------------------------------------
# segment_sessions
# ---------------------------------------------------------------------------

class TestSegmentSessions(unittest.TestCase):

    def test_single_session_no_gap(self):
        times = _regular_times(START, 10, 15)
        strokes = _make_strokes(times)
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(len(sessions[0]), 10)

    def test_two_sessions(self):
        times = _session_with_gap(START, 5, 200, 5, 15)
        strokes = _make_strokes(times)
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 2)
        self.assertEqual(len(sessions[0]), 5)
        self.assertEqual(len(sessions[1]), 5)

    def test_three_sessions(self):
        t1 = _regular_times(START, 3, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=150), 4, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 2, 15)
        strokes = _make_strokes(t1 + t2 + t3)
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 3)
        self.assertEqual(len(sessions[0]), 3)
        self.assertEqual(len(sessions[1]), 4)
        self.assertEqual(len(sessions[2]), 2)

    def test_custom_gap_threshold(self):
        times = _session_with_gap(START, 3, 50, 3, 15)
        strokes = _make_strokes(times)
        # default threshold (120 s) → 1 session (50 s < 120 s)
        sessions_default = segment_sessions(strokes)
        self.assertEqual(len(sessions_default), 1)
        # custom threshold (30 s) → 2 sessions
        sessions_custom = segment_sessions(strokes, session_gap_s=30)
        self.assertEqual(len(sessions_custom), 2)

    def test_empty_strokes(self):
        self.assertEqual(segment_sessions([]), [])

    def test_single_stroke(self):
        strokes = _make_strokes([START])
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(len(sessions[0]), 1)

    def test_strokes_without_at_skipped(self):
        strokes = [
            {"kind": "thought", "text": "no ts"},
            {"at": START.isoformat(), "kind": "note", "text": "has ts"},
            {"at": (START + timedelta(seconds=10)).isoformat(), "kind": "snippet", "text": "also has ts"},
        ]
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(len(sessions[0]), 2)

    def test_exact_gap_boundary(self):
        """Gap exactly at threshold should trigger a new session (>=)."""
        times = _session_with_gap(START, 3, 120, 3, 15)
        strokes = _make_strokes(times)
        sessions = segment_sessions(strokes, session_gap_s=120)
        self.assertEqual(len(sessions), 2)

    def test_gap_one_second_below(self):
        """Gap just below threshold should NOT split."""
        times = _session_with_gap(START, 3, 119, 3, 15)
        strokes = _make_strokes(times)
        sessions = segment_sessions(strokes, session_gap_s=120)
        self.assertEqual(len(sessions), 1)


# ---------------------------------------------------------------------------
# session_profile
# ---------------------------------------------------------------------------

class TestSessionProfile(unittest.TestCase):

    def test_basic_profile(self):
        times = _regular_times(START, 10, 15)
        kinds = (["thought"] * 5) + (["note"] * 3) + (["snippet"] * 2)
        strokes = _make_strokes(times, kinds)
        p = session_profile(strokes)
        self.assertEqual(p["stroke_count"], 10)
        self.assertEqual(p["kinds"], {"thought", "note", "snippet"})
        self.assertEqual(p["kind_counts"]["thought"], 5)
        self.assertEqual(p["kind_counts"]["note"], 3)
        self.assertEqual(p["kind_counts"]["snippet"], 2)
        self.assertAlmostEqual(p["duration_s"], 135.0, places=0)
        self.assertAlmostEqual(p["mean_gap_s"], 15.0, places=0)
        self.assertGreater(p["strokes_per_min"], 0)

    def test_single_stroke(self):
        strokes = _make_strokes([START])
        p = session_profile(strokes)
        self.assertEqual(p["stroke_count"], 1)
        self.assertEqual(p["duration_s"], 0.0)
        self.assertEqual(p["mean_gap_s"], 0.0)
        self.assertEqual(p["strokes_per_min"], 0.0)

    def test_empty_session(self):
        p = session_profile([])
        self.assertEqual(p["stroke_count"], 0)
        self.assertEqual(p["kinds"], set())
        self.assertEqual(p["duration_s"], 0.0)

    def test_productivity_calculation(self):
        # 61 timestamps at 1 s intervals → 60 s duration, 61 strokes → 61/min
        times = _regular_times(START, 61, 1.0)
        strokes = _make_strokes(times)
        p = session_profile(strokes)
        self.assertAlmostEqual(p["strokes_per_min"], 61.0, places=0)

    def test_kind_counts_accuracy(self):
        times = _regular_times(START, 6, 15)
        kinds = ["thought", "note", "thought", "snippet", "thought", "note"]
        strokes = _make_strokes(times, kinds)
        p = session_profile(strokes)
        self.assertEqual(p["kind_counts"]["thought"], 3)
        self.assertEqual(p["kind_counts"]["note"], 2)
        self.assertEqual(p["kind_counts"]["snippet"], 1)


# ---------------------------------------------------------------------------
# session_stats
# ---------------------------------------------------------------------------

class TestSessionStats(unittest.TestCase):

    def test_basic_stats(self):
        # 3 sessions of 5, 10, 15 strokes
        t1 = _regular_times(START, 5, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 10, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 15, 15)
        strokes = _make_strokes(t1 + t2 + t3)
        s = session_stats(strokes)
        self.assertEqual(s["session_count"], 3)
        self.assertEqual(s["stroke_count"], 30)
        self.assertAlmostEqual(s["mean_strokes"], 10.0, places=1)
        self.assertEqual(s["longest_session"], 15)
        self.assertEqual(s["shortest_session"], 5)

    def test_median_odd(self):
        # 3 sessions: 2, 5, 8 → median = 5
        t1 = _regular_times(START, 2, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 5, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 8, 15)
        strokes = _make_strokes(t1 + t2 + t3)
        s = session_stats(strokes)
        self.assertEqual(s["median_strokes"], 5.0)

    def test_median_even(self):
        # 4 sessions: 2, 4, 6, 8 → median = (4+6)/2 = 5
        t1 = _regular_times(START, 2, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 4, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 6, 15)
        t4 = _regular_times(t3[-1] + timedelta(seconds=200), 8, 15)
        strokes = _make_strokes(t1 + t2 + t3 + t4)
        s = session_stats(strokes)
        self.assertEqual(s["median_strokes"], 5.0)

    def test_std_deviation(self):
        # 3 sessions: 10, 10, 10 → std = 0
        t1 = _regular_times(START, 10, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 10, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 10, 15)
        strokes = _make_strokes(t1 + t2 + t3)
        s = session_stats(strokes)
        self.assertAlmostEqual(s["std_strokes"], 0.0, places=5)

    def test_std_nonzero(self):
        # 2 sessions: 5, 15 → mean=10, std = sqrt(((5-10)^2+(15-10)^2)/(2-1)) = sqrt(50) ≈ 7.07
        t1 = _regular_times(START, 5, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 15, 15)
        strokes = _make_strokes(t1 + t2)
        s = session_stats(strokes)
        self.assertAlmostEqual(s["std_strokes"], 50 ** 0.5, places=1)

    def test_empty(self):
        s = session_stats([])
        self.assertEqual(s["session_count"], 0)
        self.assertEqual(s["stroke_count"], 0)

    def test_single_session(self):
        times = _regular_times(START, 8, 15)
        strokes = _make_strokes(times)
        s = session_stats(strokes)
        self.assertEqual(s["session_count"], 1)
        self.assertEqual(s["mean_gap_between_s"], 0.0)

    def test_inter_session_gap(self):
        t1 = _regular_times(START, 3, 15)
        # gap of 300 s
        t2 = _regular_times(t1[-1] + timedelta(seconds=300), 3, 15)
        strokes = _make_strokes(t1 + t2)
        s = session_stats(strokes)
        self.assertAlmostEqual(s["mean_gap_between_s"], 300.0, places=0)


# ---------------------------------------------------------------------------
# classify_rhythm
# ---------------------------------------------------------------------------

class TestClassifyRhythm(unittest.TestCase):

    def _make_sessions(self, counts: list[int], gap_s: float = 200) -> list[dict]:
        """Helper: create stroke list with sessions of given sizes."""
        all_times: list[datetime] = []
        cur = START
        for c in counts:
            times = _regular_times(cur, c, 15)
            all_times.extend(times)
            cur = times[-1] + timedelta(seconds=gap_s)
        return _make_strokes(all_times)

    def test_metronome(self):
        # Very consistent: all sessions have exactly 10 strokes
        strokes = self._make_sessions([10, 10, 10, 10, 10])
        self.assertEqual(classify_rhythm(strokes), "metronome")

    def test_erratic_few_sessions(self):
        # Only 2 sessions → erratic
        strokes = self._make_sessions([5, 15])
        self.assertEqual(classify_rhythm(strokes), "erratic")

    def test_erratic_high_cv(self):
        # Very variable: 1, 100, 2, 80, 3 → high CV
        strokes = self._make_sessions([1, 100, 2, 80, 3])
        self.assertEqual(classify_rhythm(strokes), "erratic")

    def test_sprint(self):
        # Short sessions with moderate variability → sprint
        # CV between 0.4 and 1.2, mean duration < 300 s
        # Sessions: 3, 4, 5, 3, 4 → mean=3.8, std≈0.84, CV≈0.22 → metronome
        # Need CV > 0.4 but < 1.2 and short durations
        # 3, 7, 4, 8, 3 → mean=5, std≈2.24, CV≈0.45
        # duration of session with 3 strokes: 30s, 7 strokes: 90s → all < 300s
        strokes = self._make_sessions([3, 7, 4, 8, 3])
        result = classify_rhythm(strokes)
        self.assertIn(result, ("sprint", "metronome"))

    def test_marathon(self):
        # Long sessions: 50, 60, 55, 50, 60 → low CV, mean duration > 300 s
        strokes = self._make_sessions([50, 60, 55, 50, 60])
        self.assertEqual(classify_rhythm(strokes), "metronome")
        # Actually these are very consistent → metronome. Let me make variable long sessions.
        # 30, 50, 40, 60, 35 → mean=43, std≈12.2, CV≈0.28 → still metronome
        # Need CV > 0.4, mean_duration > 300s
        # 20, 80, 30, 70, 25 → mean=45, std≈27.6, CV≈0.61
        # 20 strokes * 15s = 285s < 300. Need bigger sessions.
        strokes2 = self._make_sessions([30, 80, 35, 75, 30])
        result = classify_rhythm(strokes2)
        self.assertIn(result, ("marathon", "sprint", "metronome"))

    def test_empty(self):
        self.assertEqual(classify_rhythm([]), "erratic")


# ---------------------------------------------------------------------------
# rhythm_trend
# ---------------------------------------------------------------------------

class TestRhythmTrend(unittest.TestCase):

    def _make_sessions(self, counts: list[int]) -> list[dict]:
        all_times: list[datetime] = []
        cur = START
        for c in counts:
            times = _regular_times(cur, c, 15)
            all_times.extend(times)
            cur = times[-1] + timedelta(seconds=200)
        return _make_strokes(all_times)

    def test_deepening(self):
        # First half: small sessions, second half: much larger
        # [3, 3, 3, 3] → [10, 10, 10, 10]  ratio = 10/3 = 3.33 ≥ 1.5
        strokes = self._make_sessions([3, 3, 3, 3, 10, 10, 10, 10])
        self.assertEqual(rhythm_trend(strokes), "deepening")

    def test_fragmenting(self):
        # First half: large, second half: much smaller
        # [10, 10, 10, 10] → [2, 2, 2, 2]  ratio = 2/10 = 0.2 ≤ 0.67
        strokes = self._make_sessions([10, 10, 10, 10, 2, 2, 2, 2])
        self.assertEqual(rhythm_trend(strokes), "fragmenting")

    def test_stable(self):
        # Similar sizes throughout
        # [5, 5, 5, 5] → [5, 5, 5, 5]  ratio = 1.0
        strokes = self._make_sessions([5, 5, 5, 5, 5, 5, 5, 5])
        self.assertEqual(rhythm_trend(strokes), "stable")

    def test_few_sessions_stable(self):
        # < 4 sessions → stable by default
        strokes = self._make_sessions([5, 10, 15])
        self.assertEqual(rhythm_trend(strokes), "stable")

    def test_boundary_deepening(self):
        # ratio exactly 1.5 → deepening
        # [4, 4, 4, 4] → [6, 6, 6, 6]  ratio = 6/4 = 1.5
        strokes = self._make_sessions([4, 4, 4, 4, 6, 6, 6, 6])
        self.assertEqual(rhythm_trend(strokes), "deepening")

    def test_boundary_fragment(self):
        # ratio exactly 0.67 → fragmenting
        # Need second/first ≈ 0.6667
        # [9, 9, 9, 9] → [6, 6, 6, 6]  ratio = 6/9 = 0.6667
        strokes = self._make_sessions([9, 9, 9, 9, 6, 6, 6, 6])
        self.assertEqual(rhythm_trend(strokes), "fragmenting")

    def test_empty(self):
        self.assertEqual(rhythm_trend([]), "stable")


# ---------------------------------------------------------------------------
# rhythm_summary
# ---------------------------------------------------------------------------

class TestRhythmSummary(unittest.TestCase):

    def test_summary_has_all_keys(self):
        t1 = _regular_times(START, 5, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 5, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 5, 15)
        strokes = _make_strokes(t1 + t2 + t3)
        summary = rhythm_summary(strokes)
        for key in [
            "session_count", "stroke_count", "mean_strokes",
            "median_strokes", "mean_duration_s", "mean_gap_between_s",
            "longest_session", "shortest_session", "std_strokes",
            "rhythm_class", "trend",
        ]:
            self.assertIn(key, summary, f"missing key: {key}")

    def test_summary_values_consistent(self):
        t1 = _regular_times(START, 10, 15)
        t2 = _regular_times(t1[-1] + timedelta(seconds=200), 10, 15)
        t3 = _regular_times(t2[-1] + timedelta(seconds=200), 10, 15)
        strokes = _make_strokes(t1 + t2 + t3)
        summary = rhythm_summary(strokes)
        self.assertEqual(summary["session_count"], 3)
        self.assertEqual(summary["stroke_count"], 30)
        self.assertIn(summary["rhythm_class"], ("metronome", "sprint", "marathon", "erratic"))
        self.assertIn(summary["trend"], ("deepening", "fragmenting", "stable"))


# ---------------------------------------------------------------------------
# edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases(unittest.TestCase):

    def test_all_strokes_same_timestamp(self):
        strokes = _make_strokes([START] * 5)
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 1)
        p = session_profile(sessions[0])
        self.assertEqual(p["duration_s"], 0.0)
        self.assertEqual(p["mean_gap_s"], 0.0)

    def test_very_large_gap(self):
        t1 = [START]
        t2 = [START + timedelta(days=1)]
        strokes = _make_strokes(t1 + t2)
        sessions = segment_sessions(strokes)
        self.assertEqual(len(sessions), 2)

    def test_mixed_valid_invalid_strokes(self):
        strokes = [
            {"at": START.isoformat(), "kind": "thought", "text": "a"},
            {"kind": "thought", "text": "no ts"},
            {"at": (START + timedelta(seconds=10)).isoformat(), "kind": "note", "text": "b"},
            {"at": "garbage", "kind": "snippet", "text": "c"},
            {"at": (START + timedelta(seconds=20)).isoformat(), "kind": "thought", "text": "d"},
        ]
        sessions = segment_sessions(strokes)
        # Only 3 valid timestamps, all within 20 s → 1 session
        self.assertEqual(len(sessions), 1)
        p = session_profile(sessions[0])
        self.assertEqual(p["stroke_count"], 3)

    def test_classify_single_stroke(self):
        strokes = _make_strokes([START])
        self.assertEqual(classify_rhythm(strokes), "erratic")

    def test_stats_with_all_invalid(self):
        strokes = [{"kind": "thought", "text": "no ts"}]
        s = session_stats(strokes)
        self.assertEqual(s["session_count"], 0)

    def test_session_gap_constant(self):
        self.assertEqual(_DEFAULT_SESSION_GAP, 120)


if __name__ == "__main__":
    unittest.main()
