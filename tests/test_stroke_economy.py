#!/usr/bin/env python3
"""Tests for stroke_economy.py — 55 tests covering stroke classification,
economy classification, window computation, analysis, trend detection,
edge cases, and report formatting."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import stroke_economy as se


# ---------------------------------------------------------------------------
# classify_stroke
# ---------------------------------------------------------------------------

class TestClassifyStroke:
    def test_note_is_content(self):
        assert se.classify_stroke("note") == "content"

    def test_thought_is_content(self):
        assert se.classify_stroke("thought") == "content"

    def test_garden_is_content(self):
        assert se.classify_stroke("garden") == "content"

    def test_snippet_is_content(self):
        assert se.classify_stroke("snippet") == "content"

    def test_devlog_is_content(self):
        assert se.classify_stroke("devlog") == "content"

    def test_visit_is_content(self):
        assert se.classify_stroke("visit") == "content"

    def test_reading_is_content(self):
        assert se.classify_stroke("reading") == "content"

    def test_convention_is_content(self):
        assert se.classify_stroke("convention") == "content"

    def test_history_is_content(self):
        assert se.classify_stroke("history") == "content"

    def test_limit_is_content(self):
        assert se.classify_stroke("limit") == "content"

    def test_catch_up_is_overhead(self):
        assert se.classify_stroke("catch-up") == "overhead"

    def test_restart_is_overhead(self):
        assert se.classify_stroke("restart") == "overhead"

    def test_caretaker_is_overhead(self):
        assert se.classify_stroke("caretaker") == "overhead"

    def test_push_is_overhead(self):
        assert se.classify_stroke("push") == "overhead"

    def test_sync_is_overhead(self):
        assert se.classify_stroke("sync") == "overhead"

    def test_bloom_is_overhead(self):
        assert se.classify_stroke("bloom") == "overhead"

    def test_metrics_table_is_overhead(self):
        assert se.classify_stroke("metrics-table") == "overhead"

    def test_heartbeat_is_overhead(self):
        assert se.classify_stroke("heartbeat") == "overhead"

    def test_stall_is_overhead(self):
        assert se.classify_stroke("stall") == "overhead"

    def test_unknown_kind(self):
        assert se.classify_stroke("quantum_flux") == "unknown"

    def test_empty_kind(self):
        assert se.classify_stroke("") == "unknown"

    def test_case_insensitive(self):
        assert se.classify_stroke("NOTE") == "content"

    def test_whitespace_trimmed(self):
        assert se.classify_stroke("  note  ") == "content"

    def test_all_content_kinds_recognized(self):
        for kind in se.CONTENT_KINDS:
            assert se.classify_stroke(kind) == "content"

    def test_all_overhead_kinds_recognized(self):
        for kind in se.OVERHEAD_KINDS:
            assert se.classify_stroke(kind) == "overhead"


# ---------------------------------------------------------------------------
# classify_economy
# ---------------------------------------------------------------------------

class TestClassifyEconomy:
    def test_lean_at_boundary(self):
        assert se.classify_economy(0.80) == "lean"

    def test_lean_above(self):
        assert se.classify_economy(0.95) == "lean"

    def test_lean_at_one(self):
        assert se.classify_economy(1.0) == "lean"

    def test_healthy_upper(self):
        assert se.classify_economy(0.79) == "healthy"

    def test_healthy_at_boundary(self):
        assert se.classify_economy(0.60) == "healthy"

    def test_healthy_mid(self):
        assert se.classify_economy(0.70) == "healthy"

    def test_bloated_upper(self):
        assert se.classify_economy(0.59) == "bloated"

    def test_bloated_at_boundary(self):
        assert se.classify_economy(0.40) == "bloated"

    def test_bloated_mid(self):
        assert se.classify_economy(0.50) == "bloated"

    def test_wasteful_upper(self):
        assert se.classify_economy(0.39) == "wasteful"

    def test_wasteful_at_zero(self):
        assert se.classify_economy(0.0) == "wasteful"

    def test_wasteful_low(self):
        assert se.classify_economy(0.10) == "wasteful"


# ---------------------------------------------------------------------------
# classify_strokes
# ---------------------------------------------------------------------------

class TestClassifyStrokes:
    def test_basic_dict_strokes(self):
        strokes = [
            {"kind": "note", "text": "hello"},
            {"kind": "catch-up", "text": "overhead"},
            {"kind": "mystery", "text": "unknown"},
        ]
        result = se.classify_strokes(strokes)
        assert len(result) == 3
        assert result[0].label == "content"
        assert result[1].label == "overhead"
        assert result[2].label == "unknown"

    def test_preserves_index(self):
        strokes = [{"kind": "note"}, {"kind": "note"}]
        result = se.classify_strokes(strokes)
        assert result[0].index == 0
        assert result[1].index == 1

    def test_text_preview_truncated(self):
        long_text = "x" * 200
        strokes = [{"kind": "note", "text": long_text}]
        result = se.classify_strokes(strokes)
        assert len(result[0].text_preview) == 80

    def test_empty_text(self):
        strokes = [{"kind": "note"}]
        result = se.classify_strokes(strokes)
        assert result[0].text_preview == ""

    def test_object_strokes(self):
        class Stroke:
            def __init__(self, kind, text=""):
                self.kind = kind
                self.text = text

        strokes = [Stroke("thought", "thinking"), Stroke("push")]
        result = se.classify_strokes(strokes)
        assert result[0].label == "content"
        assert result[1].label == "overhead"

    def test_empty_input(self):
        assert se.classify_strokes([]) == []

    def test_is_content_property(self):
        c = se.StrokeClassification(index=0, kind="note", label="content")
        assert c.is_content is True
        assert c.is_overhead is False

    def test_is_overhead_property(self):
        c = se.StrokeClassification(index=0, kind="push", label="overhead")
        assert c.is_content is False
        assert c.is_overhead is True


# ---------------------------------------------------------------------------
# compute_window
# ---------------------------------------------------------------------------

class TestComputeWindow:
    def test_full_window(self):
        classifications = [
            se.StrokeClassification(index=i, kind="note", label="content")
            for i in range(10)
        ]
        w = se.compute_window(classifications, 0, 10)
        assert w.content_count == 10
        assert w.overhead_count == 0
        assert w.unknown_count == 0
        assert w.total == 10
        assert w.economy_score == 1.0

    def test_mixed_window(self):
        classifications = [
            se.StrokeClassification(index=0, kind="note", label="content"),
            se.StrokeClassification(index=1, kind="catch-up", label="overhead"),
            se.StrokeClassification(index=2, kind="note", label="content"),
            se.StrokeClassification(index=3, kind="push", label="overhead"),
        ]
        w = se.compute_window(classifications, 0, 4)
        assert w.content_count == 2
        assert w.overhead_count == 2
        assert w.economy_score == 0.5
        assert w.classification == "bloated"

    def test_partial_window_at_end(self):
        classifications = [
            se.StrokeClassification(index=i, kind="note", label="content")
            for i in range(5)
        ]
        w = se.compute_window(classifications, 3, 10)
        assert w.total == 2  # only 2 left
        assert w.start_index == 3
        assert w.end_index == 5

    def test_window_with_unknown(self):
        classifications = [
            se.StrokeClassification(index=0, kind="note", label="content"),
            se.StrokeClassification(index=1, kind="mystery", label="unknown"),
            se.StrokeClassification(index=2, kind="push", label="overhead"),
        ]
        w = se.compute_window(classifications, 0, 3)
        assert w.unknown_count == 1
        assert w.economy_score == 0.5  # 1 content / (1 content + 1 overhead)

    def test_all_unknown_window(self):
        classifications = [
            se.StrokeClassification(index=0, kind="mystery", label="unknown"),
            se.StrokeClassification(index=1, kind="mystery", label="unknown"),
        ]
        w = se.compute_window(classifications, 0, 2)
        assert w.economy_score == 0.0  # denominator is 0


# ---------------------------------------------------------------------------
# detect_trend
# ---------------------------------------------------------------------------

class TestDetectTrend:
    def test_stable_few_windows(self):
        assert se.detect_trend([]) == "stable"
        assert se.detect_trend([se.EconomyWindow(0, 10, 8, 2, 0)]) == "stable"
        assert se.detect_trend([
            se.EconomyWindow(0, 10, 8, 2, 0),
            se.EconomyWindow(10, 20, 7, 3, 0),
        ]) == "stable"

    def test_improving(self):
        windows = [
            se.EconomyWindow(0, 10, 4, 6, 0),   # 0.4
            se.EconomyWindow(10, 20, 5, 5, 0),   # 0.5
            se.EconomyWindow(20, 30, 6, 4, 0),   # 0.6
            se.EconomyWindow(30, 40, 7, 3, 0),   # 0.7
            se.EconomyWindow(40, 50, 8, 2, 0),   # 0.8
            se.EconomyWindow(50, 60, 9, 1, 0),   # 0.9
        ]
        assert se.detect_trend(windows) == "improving"

    def test_declining(self):
        windows = [
            se.EconomyWindow(0, 10, 9, 1, 0),    # 0.9
            se.EconomyWindow(10, 20, 8, 2, 0),   # 0.8
            se.EconomyWindow(20, 30, 7, 3, 0),   # 0.7
            se.EconomyWindow(30, 40, 6, 4, 0),   # 0.6
            se.EconomyWindow(40, 50, 5, 5, 0),   # 0.5
            se.EconomyWindow(50, 60, 4, 6, 0),   # 0.4
        ]
        assert se.detect_trend(windows) == "declining"

    def test_stable_flat(self):
        windows = [
            se.EconomyWindow(0, 10, 7, 3, 0),    # 0.7
            se.EconomyWindow(10, 20, 7, 3, 0),   # 0.7
            se.EconomyWindow(20, 30, 7, 3, 0),   # 0.7
            se.EconomyWindow(30, 40, 7, 3, 0),   # 0.7
            se.EconomyWindow(40, 50, 7, 3, 0),   # 0.7
            se.EconomyWindow(50, 60, 7, 3, 0),   # 0.7
        ]
        assert se.detect_trend(windows) == "stable"


# ---------------------------------------------------------------------------
# analyse
# ---------------------------------------------------------------------------

class TestAnalyse:
    def test_empty_strokes(self):
        result = se.analyse([])
        assert result.overall_score == 0.0
        assert result.overall_label == "wasteful"
        assert result.trend == "stable"

    def test_all_content(self):
        strokes = [{"kind": "note", "text": f"s{i}"} for i in range(100)]
        result = se.analyse(strokes)
        assert result.overall_score == 1.0
        assert result.overall_label == "lean"
        assert result.total_content == 100
        assert result.total_overhead == 0

    def test_all_overhead(self):
        strokes = [{"kind": "catch-up", "text": f"s{i}"} for i in range(100)]
        result = se.analyse(strokes)
        assert result.overall_score == 0.0
        assert result.overall_label == "wasteful"
        assert result.total_content == 0
        assert result.total_overhead == 100

    def test_balanced_mix(self):
        strokes = []
        for i in range(100):
            kind = "note" if i % 2 == 0 else "catch-up"
            strokes.append({"kind": kind, "text": f"s{i}"})
        result = se.analyse(strokes)
        assert result.overall_score == 0.5
        assert result.overall_label == "bloated"

    def test_window_count(self):
        strokes = [{"kind": "note", "text": f"s{i}"} for i in range(120)]
        result = se.analyse(strokes, window_size=50)
        assert len(result.windows) == 3  # 120 / 50 = 2.4 -> 3 windows

    def test_custom_window_size(self):
        strokes = [{"kind": "note", "text": f"s{i}"} for i in range(30)]
        result = se.analyse(strokes, window_size=10)
        assert len(result.windows) == 3

    def test_unknown_excluded_from_score(self):
        strokes = [
            {"kind": "note", "text": "content"},
            {"kind": "mystery", "text": "unknown"},
            {"kind": "catch-up", "text": "overhead"},
        ]
        result = se.analyse(strokes)
        # score = 1 / (1 + 1) = 0.5 (unknown excluded)
        assert result.overall_score == 0.5
        assert result.total_unknown == 1

    def test_classifications_list_complete(self):
        strokes = [{"kind": "note"}, {"kind": "push"}, {"kind": "xyz"}]
        result = se.analyse(strokes)
        assert len(result.classifications) == 3
        labels = [c.label for c in result.classifications]
        assert labels == ["content", "overhead", "unknown"]


# ---------------------------------------------------------------------------
# economy_report
# ---------------------------------------------------------------------------

class TestEconomyReport:
    def test_basic_report(self):
        result = se.EconomyResult(
            overall_score=0.75,
            overall_label="healthy",
            trend="stable",
            classifications=[
                se.StrokeClassification(0, "note", "content"),
                se.StrokeClassification(1, "push", "overhead"),
                se.StrokeClassification(2, "note", "content"),
                se.StrokeClassification(3, "note", "content"),
            ],
        )
        report = se.economy_report(result)
        assert "healthy" in report
        assert "75" in report
        assert "stable" in report
        assert "content:  3" in report
        assert "overhead: 1" in report

    def test_report_with_windows(self):
        windows = [
            se.EconomyWindow(0, 50, 40, 10, 0),
            se.EconomyWindow(50, 100, 35, 15, 0),
        ]
        result = se.EconomyResult(
            windows=windows,
            overall_score=0.75,
            overall_label="healthy",
            trend="improving",
            classifications=[],
        )
        report = se.economy_report(result)
        assert "windows:  2" in report
        assert "[0]" in report
        assert "[1]" in report
        assert "improving" in report

    def test_report_zero_unknown(self):
        result = se.EconomyResult(
            overall_score=1.0,
            overall_label="lean",
            trend="stable",
            classifications=[
                se.StrokeClassification(0, "note", "content"),
            ],
        )
        report = se.economy_report(result)
        assert "unknown:  0" in report


# ---------------------------------------------------------------------------
# main (smoke test)
# ---------------------------------------------------------------------------

class TestMain:
    def test_main_runs_without_error(self, capsys):
        se.main()
        captured = capsys.readouterr()
        assert "stroke economy" in captured.out


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class TestConstants:
    def test_content_kinds_frozen(self):
        assert isinstance(se.CONTENT_KINDS, frozenset)

    def test_overhead_kinds_frozen(self):
        assert isinstance(se.OVERHEAD_KINDS, frozenset)

    def test_no_overlap_between_kinds(self):
        assert se.CONTENT_KINDS & se.OVERHEAD_KINDS == frozenset()

    def test_default_window_size(self):
        assert se.DEFAULT_WINDOW_SIZE == 50
