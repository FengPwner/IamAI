"""Tests for iamai.stroke_type_tunneling."""

from __future__ import annotations

import pytest

from iamai.stroke_type_tunneling import (
    consecutive_run,
    current_run_length,
    dominant_type,
    trend_direction,
    tunneling,
    tunneling_index,
    tunneling_report,
    tunneling_trend,
    type_fraction,
)


# ---------------------------------------------------------------------------
# type_fraction
# ---------------------------------------------------------------------------

class TestTypeFraction:
    def test_all_match(self):
        assert type_fraction(["garden", "garden", "garden"], "garden") == 1.0

    def test_none_match(self):
        assert type_fraction(["metrics", "note", "snippet"], "garden") == 0.0

    def test_some_match(self):
        assert type_fraction(["garden", "metrics", "garden", "note"], "garden") == 0.5

    def test_empty_input(self):
        assert type_fraction([], "garden") == 0.0

    def test_single_element_match(self):
        assert type_fraction(["garden"], "garden") == 1.0

    def test_single_element_no_match(self):
        assert type_fraction(["metrics"], "garden") == 0.0


# ---------------------------------------------------------------------------
# dominant_type
# ---------------------------------------------------------------------------

class TestDominantType:
    def test_clear_winner(self):
        name, count, frac = dominant_type(
            ["garden", "garden", "garden", "metrics", "note"]
        )
        assert name == "garden"
        assert count == 3
        assert frac == 0.6

    def test_tie_picks_first(self):
        # Counter.most_common returns one of the tied items
        name, count, frac = dominant_type(["garden", "metrics"])
        assert count == 1
        assert frac == 0.5

    def test_empty(self):
        assert dominant_type([]) == ("", 0, 0.0)

    def test_all_same(self):
        name, count, frac = dominant_type(["note"] * 10)
        assert name == "note"
        assert count == 10
        assert frac == 1.0

    def test_single_element(self):
        name, count, frac = dominant_type(["devlog"])
        assert name == "devlog"
        assert count == 1
        assert frac == 1.0


# ---------------------------------------------------------------------------
# tunneling_index
# ---------------------------------------------------------------------------

class TestTunnelingIndex:
    def test_all_same_type(self):
        assert tunneling_index(["garden"] * 10) == 1.0

    def test_perfectly_balanced_two_types(self):
        types = ["garden", "metrics"] * 10
        idx = tunneling_index(types)
        assert idx == pytest.approx(0.0, abs=0.01)

    def test_perfectly_balanced_six_types(self):
        types = ["garden", "metrics", "note", "snippet", "devlog", "thought"] * 5
        idx = tunneling_index(types)
        assert idx == pytest.approx(0.0, abs=0.01)

    def test_mostly_one_type(self):
        types = ["garden"] * 9 + ["metrics"]
        idx = tunneling_index(types)
        assert idx >= 0.8  # should be "locked"

    def test_slight_dominance(self):
        types = ["garden"] * 4 + ["metrics", "note", "snippet", "devlog", "thought"]
        idx = tunneling_index(types)
        assert 0.1 < idx < 0.5  # narrowing territory

    def test_empty_input(self):
        assert tunneling_index([]) == 0.0

    def test_single_element(self):
        assert tunneling_index(["garden"]) == 1.0

    def test_two_types_unequal(self):
        types = ["garden"] * 7 + ["metrics"] * 3
        idx = tunneling_index(types)
        # max_frac=0.7, expected=0.5, raw=0.2, normalised=0.2/0.5=0.4
        assert idx == pytest.approx(0.4, abs=0.01)

    def test_result_in_unit_interval(self):
        import random
        random.seed(42)
        types = random.choices(
            ["garden", "metrics", "note", "snippet", "devlog", "thought"],
            k=100,
        )
        idx = tunneling_index(types)
        assert 0.0 <= idx <= 1.0


# ---------------------------------------------------------------------------
# consecutive_run
# ---------------------------------------------------------------------------

class TestConsecutiveRun:
    def test_all_same(self):
        assert consecutive_run(["garden"] * 5) == 5

    def test_all_different(self):
        assert consecutive_run(["garden", "metrics", "note"]) == 1

    def test_run_in_middle(self):
        assert consecutive_run(["a", "b", "b", "b", "c"]) == 3

    def test_run_at_end(self):
        assert consecutive_run(["a", "b", "c", "c", "c"]) == 3

    def test_multiple_runs_takes_longest(self):
        assert consecutive_run(["a", "a", "b", "b", "b", "c"]) == 3

    def test_empty(self):
        assert consecutive_run([]) == 0

    def test_single(self):
        assert consecutive_run(["a"]) == 1

    def test_alternating(self):
        assert consecutive_run(["a", "b"] * 10) == 1


# ---------------------------------------------------------------------------
# current_run_length
# ---------------------------------------------------------------------------

class TestCurrentRunLength:
    def test_trailing_run(self):
        assert current_run_length(["a", "b", "c", "c", "c"]) == 3

    def test_no_trailing_run(self):
        # last element differs from second-to-last
        assert current_run_length(["a", "a", "b"]) == 1

    def test_all_same(self):
        assert current_run_length(["x"] * 7) == 7

    def test_empty(self):
        assert current_run_length([]) == 0

    def test_single(self):
        assert current_run_length(["a"]) == 1

    def test_long_trailing(self):
        seq = ["a", "b", "c"] + ["d"] * 12
        assert current_run_length(seq) == 12


# ---------------------------------------------------------------------------
# tunneling (full assessment)
# ---------------------------------------------------------------------------

class TestTunneling:
    def test_basic_structure(self):
        result = tunneling(["garden", "metrics", "note", "snippet"])
        assert "index" in result
        assert "grade" in result
        assert "dominant" in result
        assert "dominant_count" in result
        assert "dominant_fraction" in result
        assert "consecutive_run" in result
        assert "current_run" in result
        assert "sample_size" in result
        assert "num_types" in result

    def test_clear_grade(self):
        types = ["garden", "metrics", "note", "snippet", "devlog", "thought"] * 5
        result = tunneling(types)
        assert result["grade"] == "clear"
        assert result["index"] < 0.4

    def test_locked_grade(self):
        types = ["garden"] * 20
        result = tunneling(types)
        assert result["grade"] == "locked"
        assert result["index"] >= 0.8

    def test_tunneled_grade(self):
        # 8 garden out of 10 with 2 other types
        types = ["garden"] * 8 + ["metrics", "note"]
        result = tunneling(types)
        assert result["grade"] in ("tunneled", "locked")

    def test_window_limits_sample(self):
        types = ["garden"] * 50 + ["metrics", "note", "snippet", "devlog", "thought"]
        result = tunneling(types, window=6)
        assert result["sample_size"] == 6
        # last 6 are diverse, not tunneled
        assert result["grade"] in ("clear", "narrowing")

    def test_window_none_uses_all(self):
        types = ["garden", "metrics"] * 10
        result = tunneling(types, window=None)
        assert result["sample_size"] == 20

    def test_empty_input(self):
        result = tunneling([])
        assert result["index"] == 0.0
        assert result["grade"] == "clear"
        assert result["sample_size"] == 0

    def test_window_zero_uses_all(self):
        types = ["garden", "metrics"] * 5
        result = tunneling(types, window=0)
        assert result["sample_size"] == 10

    def test_dominant_count_correct(self):
        types = ["garden", "garden", "garden", "metrics", "note"]
        result = tunneling(types)
        assert result["dominant_count"] == 3
        assert result["dominant"] == "garden"

    def test_num_types(self):
        types = ["a", "b", "c", "a", "b"]
        result = tunneling(types)
        assert result["num_types"] == 3


# ---------------------------------------------------------------------------
# tunneling_report
# ---------------------------------------------------------------------------

class TestTunnelingReport:
    def test_basic_format(self):
        result = tunneling(["garden"] * 8 + ["metrics", "note"])
        report = tunneling_report(result)
        assert "tunneling" in report
        assert result["grade"] in report
        assert result["dominant"] in report

    def test_contains_percentage(self):
        result = tunneling(["garden", "metrics", "note"] * 3)
        report = tunneling_report(result)
        assert "%" in report

    def test_contains_counts(self):
        types = ["garden"] * 5 + ["metrics"] * 3
        result = tunneling(types)
        report = tunneling_report(result)
        assert "5/8" in report


# ---------------------------------------------------------------------------
# tunneling_trend
# ---------------------------------------------------------------------------

class TestTunnelingTrend:
    def test_single_result_when_short(self):
        types = ["garden", "metrics"]
        trend = tunneling_trend(types, window=10)
        assert len(trend) == 1

    def test_multiple_windows(self):
        types = ["garden"] * 30 + ["metrics", "note", "snippet"] * 10
        trend = tunneling_trend(types, window=20, step=10)
        assert len(trend) > 1

    def test_step_respects_length(self):
        types = ["garden", "metrics"] * 25
        trend = tunneling_trend(types, window=20, step=10)
        # should produce multiple windows
        assert len(trend) >= 2

    def test_returns_dicts_with_index(self):
        types = ["garden"] * 40
        trend = tunneling_trend(types, window=10, step=5)
        for item in trend:
            assert "index" in item
            assert "grade" in item


# ---------------------------------------------------------------------------
# trend_direction
# ---------------------------------------------------------------------------

class TestTrendDirection:
    def test_stable_when_single(self):
        trend = [{"index": 0.5}]
        assert trend_direction(trend) == "stable"

    def test_stable_when_empty(self):
        assert trend_direction([]) == "stable"

    def test_worsening(self):
        trend = [
            {"index": 0.2},
            {"index": 0.2},
            {"index": 0.8},
            {"index": 0.9},
        ]
        assert trend_direction(trend) == "worsening"

    def test_improving(self):
        trend = [
            {"index": 0.9},
            {"index": 0.8},
            {"index": 0.2},
            {"index": 0.1},
        ]
        assert trend_direction(trend) == "improving"

    def test_stable_flat(self):
        trend = [{"index": 0.5}] * 6
        assert trend_direction(trend) == "stable"

    def test_improving_from_real_data(self):
        # Start locked, end balanced
        start = ["garden"] * 20
        end = ["garden", "metrics", "note", "snippet", "devlog", "thought"] * 5
        combined = start + end
        trend = tunneling_trend(combined, window=15, step=5)
        direction = trend_direction(trend)
        assert direction == "improving"

    def test_worsening_from_real_data(self):
        # Start balanced, end locked
        start = ["garden", "metrics", "note", "snippet", "devlog", "thought"] * 5
        end = ["garden"] * 20
        combined = start + end
        trend = tunneling_trend(combined, window=15, step=5)
        direction = trend_direction(trend)
        assert direction == "worsening"
