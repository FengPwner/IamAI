#!/usr/bin/env python3
"""Tests for iamai.writer_autonomy — 62 tests covering intervention detection,
autonomy classification, window analysis, overall analysis, edge cases,
report formatting, and constants."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import writer_autonomy as wa


# ---------------------------------------------------------------------------
# is_intervention
# ---------------------------------------------------------------------------

class TestIsIntervention:
    def test_catch_up(self):
        assert wa.is_intervention("catch-up") is True

    def test_restart(self):
        assert wa.is_intervention("restart") is True

    def test_caretaker(self):
        assert wa.is_intervention("caretaker") is True

    def test_push_recovery(self):
        assert wa.is_intervention("push-recovery") is True

    def test_stall(self):
        assert wa.is_intervention("stall") is True

    def test_lock_recovery(self):
        assert wa.is_intervention("lock-recovery") is True

    def test_force_push(self):
        assert wa.is_intervention("force-push") is True

    def test_note_is_not(self):
        assert wa.is_intervention("note") is False

    def test_thought_is_not(self):
        assert wa.is_intervention("thought") is False

    def test_garden_is_not(self):
        assert wa.is_intervention("garden") is False

    def test_snippet_is_not(self):
        assert wa.is_intervention("snippet") is False

    def test_devlog_is_not(self):
        assert wa.is_intervention("devlog") is False

    def test_empty_string(self):
        assert wa.is_intervention("") is False

    def test_none_like(self):
        assert wa.is_intervention(None) is False

    def test_case_insensitive_catch_up(self):
        assert wa.is_intervention("Catch-Up") is True

    def test_case_insensitive_restart(self):
        assert wa.is_intervention("RESTART") is True

    def test_whitespace_trimmed(self):
        assert wa.is_intervention("  restart  ") is True

    def test_unknown_kind(self):
        assert wa.is_intervention("banana") is False


# ---------------------------------------------------------------------------
# classify_autonomy
# ---------------------------------------------------------------------------

class TestClassifyAutonomy:
    def test_perfect_score(self):
        assert wa.classify_autonomy(1.0) == "self-sustaining"

    def test_just_above_self_sustaining_threshold(self):
        assert wa.classify_autonomy(0.95) == "self-sustaining"

    def test_just_below_self_sustaining(self):
        assert wa.classify_autonomy(0.949) == "low-maintenance"

    def test_low_maintenance_midpoint(self):
        assert wa.classify_autonomy(0.87) == "low-maintenance"

    def test_low_maintenance_lower_bound(self):
        assert wa.classify_autonomy(0.80) == "low-maintenance"

    def test_just_below_low_maintenance(self):
        assert wa.classify_autonomy(0.799) == "needy"

    def test_needy_midpoint(self):
        assert wa.classify_autonomy(0.70) == "needy"

    def test_needy_lower_bound(self):
        assert wa.classify_autonomy(0.60) == "needy"

    def test_just_below_needy(self):
        assert wa.classify_autonomy(0.599) == "dependent"

    def test_dependent_zero(self):
        assert wa.classify_autonomy(0.0) == "dependent"

    def test_dependent_low(self):
        assert wa.classify_autonomy(0.1) == "dependent"


# ---------------------------------------------------------------------------
# detect_interventions
# ---------------------------------------------------------------------------

class TestDetectInterventions:
    def test_empty_list(self):
        assert wa.detect_interventions([]) == []

    def test_no_interventions(self):
        strokes = [{"kind": "note"}, {"kind": "thought"}, {"kind": "garden"}]
        assert wa.detect_interventions(strokes) == []

    def test_single_intervention_at_start(self):
        strokes = [{"kind": "restart"}, {"kind": "note"}, {"kind": "thought"}]
        events = wa.detect_interventions(strokes)
        assert len(events) == 1
        assert events[0].index == 0
        assert events[0].kind == "restart"
        assert events[0].gap_before == 0

    def test_single_intervention_middle(self):
        strokes = [{"kind": "note"}, {"kind": "thought"}, {"kind": "catch-up"}, {"kind": "garden"}]
        events = wa.detect_interventions(strokes)
        assert len(events) == 1
        assert events[0].index == 2
        assert events[0].gap_before == 2

    def test_multiple_interventions(self):
        strokes = [
            {"kind": "note"}, {"kind": "restart"},
            {"kind": "thought"}, {"kind": "garden"}, {"kind": "catch-up"},
        ]
        events = wa.detect_interventions(strokes)
        assert len(events) == 2
        assert events[0].gap_before == 1
        assert events[1].gap_before == 2

    def test_consecutive_interventions(self):
        strokes = [{"kind": "restart"}, {"kind": "catch-up"}, {"kind": "note"}]
        events = wa.detect_interventions(strokes)
        assert len(events) == 2
        assert events[0].gap_before == 0
        assert events[1].gap_before == 0

    def test_object_style_strokes(self):
        class Stroke:
            def __init__(self, kind):
                self.kind = kind
        strokes = [Stroke("note"), Stroke("restart"), Stroke("thought")]
        events = wa.detect_interventions(strokes)
        assert len(events) == 1
        assert events[0].index == 1

    def test_all_interventions(self):
        strokes = [{"kind": "restart"}, {"kind": "catch-up"}, {"kind": "stall"}]
        events = wa.detect_interventions(strokes)
        assert len(events) == 3

    def test_description_property(self):
        events = wa.detect_interventions([
            {"kind": "note"}, {"kind": "note"}, {"kind": "restart"}
        ])
        assert "#2" in events[0].description
        assert "restart" in events[0].description
        assert "2 clean" in events[0].description


# ---------------------------------------------------------------------------
# analyse_window
# ---------------------------------------------------------------------------

class TestAnalyseWindow:
    def test_empty_window(self):
        w = wa.analyse_window([], 0, 0)
        assert w.total_strokes == 0
        assert w.score == 1.0
        assert w.label == "self-sustaining"

    def test_all_clean(self):
        strokes = [{"kind": "note"}, {"kind": "thought"}, {"kind": "garden"}]
        w = wa.analyse_window(strokes, 0, 3)
        assert w.total_strokes == 3
        assert w.interventions == 0
        assert w.score == 1.0
        assert w.label == "self-sustaining"
        assert w.mean_free_path == 3.0

    def test_all_interventions(self):
        strokes = [{"kind": "restart"}, {"kind": "catch-up"}, {"kind": "stall"}]
        w = wa.analyse_window(strokes, 0, 3)
        assert w.total_strokes == 3
        assert w.interventions == 3
        assert w.score == 0.0
        assert w.label == "dependent"

    def test_mixed_window(self):
        strokes = [
            {"kind": "note"}, {"kind": "thought"}, {"kind": "restart"},
            {"kind": "garden"}, {"kind": "snippet"},
        ]
        w = wa.analyse_window(strokes, 0, 5)
        assert w.total_strokes == 5
        assert w.interventions == 1
        assert w.score == 0.8
        assert w.label == "low-maintenance"

    def test_partial_range(self):
        strokes = [
            {"kind": "restart"}, {"kind": "note"},
            {"kind": "thought"}, {"kind": "garden"},
        ]
        w = wa.analyse_window(strokes, 1, 4)
        assert w.total_strokes == 3
        assert w.interventions == 0
        assert w.score == 1.0

    def test_mean_free_path_single_intervention(self):
        strokes = [
            {"kind": "note"}, {"kind": "note"}, {"kind": "restart"},
            {"kind": "note"}, {"kind": "note"},
        ]
        w = wa.analyse_window(strokes, 0, 5)
        # gaps: [2 before intervention, 2 trailing] → mean 2.0
        assert w.mean_free_path == 2.0


# ---------------------------------------------------------------------------
# analyse
# ---------------------------------------------------------------------------

class TestAnalyse:
    def test_empty_strokes(self):
        result = wa.analyse([])
        assert result.total_strokes == 0
        assert result.overall_score == 1.0
        assert result.overall_label == "self-sustaining"
        assert result.windows == []

    def test_all_clean(self):
        strokes = [{"kind": "note"} for _ in range(200)]
        result = wa.analyse(strokes, window_size=100)
        assert result.total_strokes == 200
        assert result.total_interventions == 0
        assert result.overall_score == 1.0
        assert result.overall_label == "self-sustaining"
        assert len(result.windows) == 2

    def test_all_interventions(self):
        strokes = [{"kind": "restart"} for _ in range(50)]
        result = wa.analyse(strokes)
        assert result.total_interventions == 50
        assert result.overall_score == 0.0
        assert result.overall_label == "dependent"

    def test_realistic_mix(self):
        # 95 clean + 5 interventions in 100 strokes
        strokes = []
        for i in range(100):
            if i % 20 == 19:
                strokes.append({"kind": "catch-up"})
            else:
                strokes.append({"kind": "note"})
        result = wa.analyse(strokes)
        assert result.total_strokes == 100
        assert result.total_interventions == 5
        assert result.overall_score == 0.95
        assert result.overall_label == "self-sustaining"

    def test_window_count(self):
        strokes = [{"kind": "note"} for _ in range(250)]
        result = wa.analyse(strokes, window_size=100)
        assert len(result.windows) == 3  # 100 + 100 + 50

    def test_custom_window_size(self):
        strokes = [{"kind": "note"} for _ in range(50)]
        result = wa.analyse(strokes, window_size=25)
        assert len(result.windows) == 2

    def test_mean_free_path_property_no_events(self):
        strokes = [{"kind": "note"} for _ in range(10)]
        result = wa.analyse(strokes)
        assert result.mean_free_path == 10.0

    def test_mean_free_path_property_with_events(self):
        strokes = [{"kind": "note"}] * 5 + [{"kind": "restart"}] + [{"kind": "note"}] * 5
        result = wa.analyse(strokes)
        # gap before restart: 5, trailing: 5 → mean 5.0
        assert result.mean_free_path == 5.0


# ---------------------------------------------------------------------------
# autonomy_report
# ---------------------------------------------------------------------------

class TestAutonomyReport:
    def test_empty_result(self):
        result = wa.AutonomyResult()
        report = wa.autonomy_report(result)
        assert "Writer Autonomy Report" in report
        assert "Total strokes: 0" in report
        assert "self-sustaining" in report

    def test_with_windows(self):
        strokes = [{"kind": "note"}] * 50 + [{"kind": "restart"}] + [{"kind": "note"}] * 49
        result = wa.analyse(strokes, window_size=50)
        report = wa.autonomy_report(result)
        assert "Window breakdown:" in report
        assert "[0:50]" in report

    def test_with_interventions(self):
        strokes = [{"kind": "note"}, {"kind": "restart"}, {"kind": "note"}]
        result = wa.analyse(strokes)
        report = wa.autonomy_report(result)
        assert "Interventions:" in report
        assert "restart" in report

    def test_truncation_at_20(self):
        strokes = []
        for _ in range(50):
            strokes.append({"kind": "note"})
            strokes.append({"kind": "restart"})
        result = wa.analyse(strokes)
        report = wa.autonomy_report(result)
        assert "more" in report


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class TestConstants:
    def test_intervention_kinds_frozen(self):
        assert isinstance(wa.INTERVENTION_KINDS, frozenset)

    def test_catch_up_in_interventions(self):
        assert "catch-up" in wa.INTERVENTION_KINDS

    def test_restart_in_interventions(self):
        assert "restart" in wa.INTERVENTION_KINDS

    def test_stall_in_interventions(self):
        assert "stall" in wa.INTERVENTION_KINDS

    def test_note_not_in_interventions(self):
        assert "note" not in wa.INTERVENTION_KINDS

    def test_default_window_size(self):
        assert wa.DEFAULT_WINDOW_SIZE == 100

    def test_autonomy_labels_order(self):
        # highest threshold first
        thresholds = [t for t, _ in wa.AUTONOMY_LABELS]
        assert thresholds == sorted(thresholds, reverse=True)
