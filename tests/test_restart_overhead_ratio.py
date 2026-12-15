"""tests for tools/restart_overhead_ratio.py"""

import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from restart_overhead_ratio import (
    RestartEvent,
    OverheadReport,
    _is_restart_commit,
    _find_restart_events,
    _compute_overhead,
    _classify,
    _exit_code,
    _format_duration,
    _format_time,
    analyze,
    format_report,
)


# ── restart commit detection ──────────────────────────────────


class TestIsRestartCommit:
    def test_catch_up_process_restart(self):
        assert _is_restart_commit("catch-up: commit pending changes before process restart")

    def test_process_restart_recovery(self):
        assert _is_restart_commit("process restart recovery completed")

    def test_post_restart(self):
        assert _is_restart_commit("post-restart settling period ended")

    def test_auto_restart(self):
        assert _is_restart_commit("auto-restart triggered by watchdog")

    def test_restart_boundary(self):
        assert _is_restart_commit("restart boundary commit")

    def test_restart_settling(self):
        assert _is_restart_commit("restart settling score: 0.85")

    def test_regular_stroke_not_restart(self):
        assert not _is_restart_commit("stroke 44100: garden update")

    def test_caretaker_visit_not_restart(self):
        assert not _is_restart_commit("caretaker visit 830: add new tool")

    def test_merge_not_restart(self):
        assert not _is_restart_commit("Merge branch 'main' of github.com:FengPwner/IamAI")

    def test_catch_up_hourly_not_restart(self):
        """Hourly auto-commit catch-ups without restart context are not restarts."""
        assert not _is_restart_commit("catch-up: hourly monitor auto-commit")

    def test_empty_string(self):
        assert not _is_restart_commit("")

    def test_case_insensitive(self):
        assert _is_restart_commit("CATCH-UP: COMMIT PENDING BEFORE PROCESS RESTART")

    def test_partial_match_recovery(self):
        assert _is_restart_commit("recovery: process restart at 03:00")


# ── finding restart events ────────────────────────────────────


class TestFindRestartEvents:
    def _make_dt(self, hours_ago: float) -> datetime:
        """Create a datetime N hours before now."""
        return datetime.now(timezone.utc) - timedelta(hours=hours_ago)

    def test_single_restart_with_strokes(self):
        commits = [
            (self._make_dt(2.0), "catch-up: commit pending changes before process restart"),
            (self._make_dt(4.0), "stroke 44000: garden update"),
        ]
        strokes = [
            self._make_dt(5.0),   # pre-restart stroke
            self._make_dt(2.5),   # pre-restart stroke (closer)
            self._make_dt(1.5),   # post-restart stroke
            self._make_dt(0.5),   # another post-restart stroke
        ]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 1
        assert events[0].index == 1
        assert events[0].classification == "recovery"
        assert events[0].recovery_seconds > 0

    def test_no_restart_commits(self):
        commits = [
            (self._make_dt(1.0), "stroke 44100: thought"),
            (self._make_dt(2.0), "stroke 44099: note"),
        ]
        strokes = [self._make_dt(0.5), self._make_dt(1.5)]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 0

    def test_restart_without_pre_stroke(self):
        """Restart at the beginning of the window — no strokes before it."""
        commits = [
            (self._make_dt(10.0), "catch-up: before process restart"),
        ]
        strokes = [
            self._make_dt(9.0),   # post-restart stroke
        ]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 1
        assert events[0].pre_restart_time is None
        assert events[0].recovery_seconds > 0

    def test_restart_without_post_stroke(self):
        """Restart happened but no strokes produced yet."""
        commits = [
            (self._make_dt(0.1), "catch-up: commit pending changes before process restart"),
        ]
        strokes = [
            self._make_dt(2.0),   # pre-restart stroke
        ]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 1
        assert events[0].post_restart_time is None
        assert events[0].recovery_seconds > 0

    def test_multiple_restarts(self):
        commits = [
            (self._make_dt(1.0), "catch-up: before process restart"),
            (self._make_dt(5.0), "catch-up: before process restart"),
            (self._make_dt(8.0), "process restart recovery"),
        ]
        strokes = [
            self._make_dt(9.0),
            self._make_dt(7.0),
            self._make_dt(4.0),
            self._make_dt(0.5),
        ]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 3

    def test_restart_boundary_classification(self):
        commits = [
            (self._make_dt(2.0), "restart boundary detected"),
        ]
        strokes = [self._make_dt(3.0), self._make_dt(1.0)]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 1
        assert events[0].classification == "restart_boundary"

    def test_recovery_classification(self):
        commits = [
            (self._make_dt(2.0), "catch-up: commit pending changes before process restart"),
        ]
        strokes = [self._make_dt(3.0), self._make_dt(1.0)]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 1
        assert events[0].classification == "recovery"

    def test_empty_commits(self):
        events = _find_restart_events([], [])
        assert len(events) == 0


# ── overhead computation ──────────────────────────────────────


class TestComputeOverhead:
    def test_zero_events(self):
        total, ratio = _compute_overhead([], 48.0)
        assert total == 0.0
        assert ratio == 0.0

    def test_single_event_small_overhead(self):
        events = [RestartEvent(
            index=1,
            pre_restart_time=None,
            post_restart_time=None,
            recovery_seconds=1800.0,  # 30 minutes
            commit_message="restart",
            classification="recovery",
        )]
        total, ratio = _compute_overhead(events, 48.0)
        assert total == 1800.0
        assert abs(ratio - 1800.0 / (48 * 3600)) < 0.001

    def test_multiple_events(self):
        events = [
            RestartEvent(1, None, None, 3600.0, "r1", "recovery"),
            RestartEvent(2, None, None, 7200.0, "r2", "recovery"),
        ]
        total, ratio = _compute_overhead(events, 48.0)
        assert total == 10800.0  # 3 hours
        expected_ratio = 10800.0 / (48 * 3600)
        assert abs(ratio - expected_ratio) < 0.001

    def test_ratio_capped_at_one(self):
        events = [RestartEvent(1, None, None, 999999.0, "r", "recovery")]
        total, ratio = _compute_overhead(events, 1.0)
        assert ratio == 1.0

    def test_zero_window(self):
        events = [RestartEvent(1, None, None, 100.0, "r", "recovery")]
        total, ratio = _compute_overhead(events, 0.0)
        assert total == 100.0
        assert ratio == 0.0


# ── classification ────────────────────────────────────────────


class TestClassify:
    def test_lean(self):
        assert _classify(0.0) == "lean"
        assert _classify(0.01) == "lean"
        assert _classify(0.049) == "lean"

    def test_moderate(self):
        assert _classify(0.05) == "moderate"
        assert _classify(0.10) == "moderate"
        assert _classify(0.149) == "moderate"

    def test_heavy(self):
        assert _classify(0.15) == "heavy"
        assert _classify(0.20) == "heavy"
        assert _classify(0.299) == "heavy"

    def test_critical(self):
        assert _classify(0.30) == "critical"
        assert _classify(0.50) == "critical"
        assert _classify(1.0) == "critical"


# ── exit codes ────────────────────────────────────────────────


class TestExitCode:
    def test_lean_is_zero(self):
        assert _exit_code("lean") == 0

    def test_moderate_is_one(self):
        assert _exit_code("moderate") == 1

    def test_heavy_is_two(self):
        assert _exit_code("heavy") == 2

    def test_critical_is_three(self):
        assert _exit_code("critical") == 3

    def test_unknown_is_four(self):
        assert _exit_code("unknown") == 4


# ── formatting ────────────────────────────────────────────────


class TestFormatDuration:
    def test_zero(self):
        assert _format_duration(0) == "0s"

    def test_negative(self):
        assert _format_duration(-10) == "0s"

    def test_seconds_only(self):
        assert _format_duration(45) == "45s"

    def test_minutes_and_seconds(self):
        assert _format_duration(125) == "2m 5s"

    def test_hours_minutes_seconds(self):
        assert _format_duration(3661) == "1h 1m 1s"

    def test_large_duration(self):
        assert _format_duration(86400) == "24h 0m 0s"


class TestFormatTime:
    def test_none_returns_dash(self):
        assert _format_time(None) == "—"

    def test_formats_datetime(self):
        dt = datetime(2026, 12, 16, 1, 5, 30, tzinfo=timezone.utc)
        result = _format_time(dt)
        assert result == "12-16 01:05:30"


# ── report formatting ─────────────────────────────────────────


class TestFormatReport:
    def test_empty_report(self):
        report = OverheadReport(
            window_hours=48.0,
            restart_events=0,
            total_recovery_seconds=0.0,
            overhead_ratio=0.0,
            classification="lean",
            events=[],
        )
        text = format_report(report)
        assert "Restart Overhead Report" in text
        assert "48 hours" in text
        assert "lean" in text
        assert "Restart events:         0" in text

    def test_report_with_events(self):
        events = [
            RestartEvent(
                index=1,
                pre_restart_time=datetime(2026, 12, 15, 22, 10, 0, tzinfo=timezone.utc),
                post_restart_time=datetime(2026, 12, 15, 22, 45, 0, tzinfo=timezone.utc),
                recovery_seconds=2100.0,
                commit_message="catch-up: restart",
                classification="recovery",
            ),
        ]
        report = OverheadReport(
            window_hours=48.0,
            restart_events=1,
            total_recovery_seconds=2100.0,
            overhead_ratio=0.0122,
            classification="lean",
            events=events,
        )
        text = format_report(report)
        assert "#1" in text
        assert "35m 0s" in text
        assert "12-15 22:10:00" in text
        assert "12-15 22:45:00" in text

    def test_report_header_line(self):
        report = OverheadReport(
            window_hours=24.0,
            restart_events=0,
            total_recovery_seconds=0.0,
            overhead_ratio=0.0,
            classification="lean",
            events=[],
        )
        text = format_report(report)
        assert "─" * 40 in text


# ── integration: analyze() ────────────────────────────────────


class TestAnalyze:
    def test_analyze_returns_report(self):
        """analyze() should return an OverheadReport regardless of data."""
        report = analyze(window_hours=48.0, commit_count=50)
        assert isinstance(report, OverheadReport)
        assert report.window_hours == 48.0
        assert report.overhead_ratio >= 0.0
        assert report.overhead_ratio <= 1.0
        assert report.classification in ("lean", "moderate", "heavy", "critical")

    def test_analyze_small_window(self):
        """Very small window should still produce a valid report."""
        report = analyze(window_hours=1.0, commit_count=10)
        assert isinstance(report, OverheadReport)

    def test_analyze_json_serializable(self):
        """Report dataclass should be serializable via asdict."""
        from dataclasses import asdict
        import json
        report = analyze(window_hours=24.0, commit_count=20)
        data = asdict(report)
        # Should not raise
        json.dumps(data, default=str)


# ── edge cases ────────────────────────────────────────────────


class TestEdgeCases:
    def test_recovery_seconds_never_negative(self):
        """Recovery window should always be non-negative."""
        commits = [
            (datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc),
             "catch-up: before process restart"),
        ]
        # Stroke AFTER the commit, but before it in the list
        strokes = [
            datetime(2026, 12, 15, 11, 0, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 15, 13, 0, 0, tzinfo=timezone.utc),
        ]
        events = _find_restart_events(commits, strokes)
        for evt in events:
            assert evt.recovery_seconds >= 0

    def test_many_restarts_in_short_window(self):
        """Stress test: many restarts should not crash."""
        base = datetime(2026, 12, 16, 0, 0, 0, tzinfo=timezone.utc)
        commits = [
            (base + timedelta(minutes=i * 5),
             "catch-up: before process restart")
            for i in range(20)
        ]
        strokes = [
            base + timedelta(minutes=i * 4)
            for i in range(25)
        ]
        events = _find_restart_events(commits, strokes)
        assert len(events) == 20
        for evt in events:
            assert evt.recovery_seconds >= 0

    def test_overhead_ratio_monotonic_with_events(self):
        """Adding more restart events should increase the overhead ratio."""
        base_events = [RestartEvent(1, None, None, 1800.0, "r", "recovery")]
        more_events = base_events + [RestartEvent(2, None, None, 1800.0, "r", "recovery")]

        _, ratio_base = _compute_overhead(base_events, 48.0)
        _, ratio_more = _compute_overhead(more_events, 48.0)

        assert ratio_more > ratio_base
