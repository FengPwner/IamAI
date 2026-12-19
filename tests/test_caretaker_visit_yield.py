"""Tests for caretaker_visit_yield module.

Visit 914 — caretaker visit yield tracker.
Covers: construction validation, artifact recording, classification
hierarchy, rolling ratio, streak tracking, alert firing, snapshot
report, reset, edge cases, and summary formatting.

Written by QwenGo during caretaker visit, 2026-12-20.
"""

import time
import pytest

from iamai.caretaker_visit_yield import (
    CaretakerVisitYield,
    YieldReport,
    ARTIFACT_RANK,
    VALID_ARTIFACTS,
    DEFAULT_WINDOW_SIZE,
    DEFAULT_YIELD_THRESHOLD,
    DEFAULT_STREAK_ALERT_THRESHOLD,
)


# ── construction ─────────────────────────────────────────────────────────

class TestConstruction:
    """Test CaretakerVisitYield constructor and validation."""

    def test_default_construction(self):
        tracker = CaretakerVisitYield()
        assert tracker._window_size == DEFAULT_WINDOW_SIZE
        assert tracker._yield_threshold == DEFAULT_YIELD_THRESHOLD
        assert tracker.visit_count == 0

    def test_custom_parameters(self):
        tracker = CaretakerVisitYield(
            window_size=10,
            yield_threshold=0.50,
            streak_alert_threshold=3,
        )
        assert tracker._window_size == 10
        assert tracker._yield_threshold == 0.50
        assert tracker._streak_alert_threshold == 3

    def test_window_size_zero_raises(self):
        with pytest.raises(ValueError, match="window_size must be >= 1"):
            CaretakerVisitYield(window_size=0)

    def test_window_size_negative_raises(self):
        with pytest.raises(ValueError, match="window_size must be >= 1"):
            CaretakerVisitYield(window_size=-5)

    def test_yield_threshold_below_zero_raises(self):
        with pytest.raises(ValueError, match="yield_threshold must be in"):
            CaretakerVisitYield(yield_threshold=-0.1)

    def test_yield_threshold_above_one_raises(self):
        with pytest.raises(ValueError, match="yield_threshold must be in"):
            CaretakerVisitYield(yield_threshold=1.5)

    def test_yield_threshold_zero_allowed(self):
        tracker = CaretakerVisitYield(yield_threshold=0.0)
        assert tracker._yield_threshold == 0.0

    def test_yield_threshold_one_allowed(self):
        tracker = CaretakerVisitYield(yield_threshold=1.0)
        assert tracker._yield_threshold == 1.0

    def test_streak_alert_threshold_zero_raises(self):
        with pytest.raises(ValueError, match="streak_alert_threshold"):
            CaretakerVisitYield(streak_alert_threshold=0)


# ── artifact recording ──────────────────────────────────────────────────

class TestRecording:
    """Test visit recording and artifact validation."""

    def test_record_productive_visit(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"code_module", "tests"})
        assert result == "productive"
        assert tracker.visit_count == 1

    def test_record_observational_visit(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"note"})
        assert result == "observational"

    def test_record_docs_only_is_observational(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"docs"})
        assert result == "observational"

    def test_record_tooling_only_is_observational(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"tooling"})
        assert result == "observational"

    def test_record_empty_visit(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts=None)
        assert result == "empty"

    def test_record_empty_set(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts=set())
        assert result == "empty"

    def test_record_with_timestamp(self):
        tracker = CaretakerVisitYield()
        ts = 1703040000.0
        tracker.record(visit=1, artifacts={"note"}, timestamp=ts)
        report = tracker.snapshot()
        assert report.last_visit == 1

    def test_duplicate_visit_raises(self):
        tracker = CaretakerVisitYield()
        tracker.record(visit=1, artifacts={"note"})
        with pytest.raises(ValueError, match="already recorded"):
            tracker.record(visit=1, artifacts={"tests"})

    def test_zero_visit_raises(self):
        tracker = CaretakerVisitYield()
        with pytest.raises(ValueError, match="visit must be >= 1"):
            tracker.record(visit=0, artifacts={"note"})

    def test_negative_visit_raises(self):
        tracker = CaretakerVisitYield()
        with pytest.raises(ValueError, match="visit must be >= 1"):
            tracker.record(visit=-3, artifacts={"note"})

    def test_invalid_artifact_raises(self):
        tracker = CaretakerVisitYield()
        with pytest.raises(ValueError, match="invalid artifact types"):
            tracker.record(visit=1, artifacts={"banana"})

    def test_mixed_valid_and_invalid_raises(self):
        tracker = CaretakerVisitYield()
        with pytest.raises(ValueError, match="invalid artifact types"):
            tracker.record(visit=1, artifacts={"code_module", "banana"})


# ── classification hierarchy ─────────────────────────────────────────────

class TestClassification:
    """Test the artifact value hierarchy for classification."""

    def test_code_module_overrides_note(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(
            visit=1, artifacts={"code_module", "note"}
        )
        assert result == "productive"

    def test_tests_override_note(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"tests", "note"})
        assert result == "productive"

    def test_tests_alone_is_productive(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"tests"})
        assert result == "productive"

    def test_code_module_and_tests_is_productive(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(
            visit=1, artifacts={"code_module", "tests", "note"}
        )
        assert result == "productive"

    def test_note_and_docs_is_observational(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"note", "docs"})
        assert result == "observational"

    def test_tooling_and_note_is_observational(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(visit=1, artifacts={"tooling", "note"})
        assert result == "observational"

    def test_all_artifacts_is_productive(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(
            visit=1, artifacts={"code_module", "tests", "note", "docs", "tooling"}
        )
        assert result == "productive"


# ── rolling ratio ────────────────────────────────────────────────────────

class TestRollingRatio:
    """Test the rolling yield ratio calculation."""

    def test_all_productive(self):
        tracker = CaretakerVisitYield(window_size=5)
        for i in range(1, 6):
            tracker.record(visit=i, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.rolling_ratio == 1.0

    def test_all_observational(self):
        tracker = CaretakerVisitYield(window_size=5)
        for i in range(1, 6):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.rolling_ratio == 0.0

    def test_mixed_ratio(self):
        tracker = CaretakerVisitYield(window_size=10)
        # 3 productive, 7 observational
        for i in range(1, 11):
            if i <= 3:
                tracker.record(visit=i, artifacts={"code_module"})
            else:
                tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.rolling_ratio == pytest.approx(0.3)

    def test_window_trims_old_visits(self):
        tracker = CaretakerVisitYield(window_size=5)
        # first 5 visits: all observational
        for i in range(1, 6):
            tracker.record(visit=i, artifacts={"note"})
        # next 5 visits: all productive
        for i in range(6, 11):
            tracker.record(visit=i, artifacts={"tests"})
        report = tracker.snapshot()
        # window should contain visits 6-10, all productive
        assert report.rolling_ratio == 1.0

    def test_fewer_visits_than_window(self):
        tracker = CaretakerVisitYield(window_size=20)
        tracker.record(visit=1, artifacts={"code_module"})
        tracker.record(visit=2, artifacts={"note"})
        report = tracker.snapshot()
        assert report.rolling_ratio == pytest.approx(0.5)
        assert report.window_size == 2

    def test_empty_tracker_has_zero_ratio(self):
        tracker = CaretakerVisitYield()
        report = tracker.snapshot()
        assert report.rolling_ratio == 0.0
        assert report.window_size == 0

    def test_empty_visits_count_against_ratio(self):
        tracker = CaretakerVisitYield(window_size=4)
        tracker.record(visit=1, artifacts={"code_module"})
        tracker.record(visit=2, artifacts=None)  # empty
        tracker.record(visit=3, artifacts={"note"})
        tracker.record(visit=4, artifacts=None)  # empty
        report = tracker.snapshot()
        # 1 productive out of 4 = 0.25
        assert report.rolling_ratio == pytest.approx(0.25)


# ── streak tracking ─────────────────────────────────────────────────────

class TestStreakTracking:
    """Test observational streak detection."""

    def test_no_streak_when_all_productive(self):
        tracker = CaretakerVisitYield()
        for i in range(1, 6):
            tracker.record(visit=i, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.streak == 0

    def test_streak_increments_on_observational(self):
        tracker = CaretakerVisitYield()
        for i in range(1, 4):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.streak == 3

    def test_streak_increments_on_empty(self):
        tracker = CaretakerVisitYield()
        tracker.record(visit=1, artifacts=None)
        tracker.record(visit=2, artifacts={"note"})
        tracker.record(visit=3, artifacts=None)
        report = tracker.snapshot()
        assert report.streak == 3

    def test_streak_resets_on_productive(self):
        tracker = CaretakerVisitYield()
        tracker.record(visit=1, artifacts={"note"})
        tracker.record(visit=2, artifacts={"note"})
        tracker.record(visit=3, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.streak == 0

    def test_longest_streak_preserved(self):
        tracker = CaretakerVisitYield()
        # streak of 4
        for i in range(1, 5):
            tracker.record(visit=i, artifacts={"note"})
        # break
        tracker.record(visit=5, artifacts={"tests"})
        # streak of 2
        tracker.record(visit=6, artifacts={"note"})
        tracker.record(visit=7, artifacts={"note"})
        report = tracker.snapshot()
        assert report.streak == 2
        assert report.longest_streak == 4

    def test_single_observational_streak(self):
        tracker = CaretakerVisitYield()
        tracker.record(visit=1, artifacts={"note"})
        tracker.record(visit=2, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.streak == 0
        assert report.longest_streak == 1


# ── alert ────────────────────────────────────────────────────────────────

class TestAlert:
    """Test alert firing based on streak threshold."""

    def test_no_alert_below_threshold(self):
        tracker = CaretakerVisitYield(streak_alert_threshold=5)
        for i in range(1, 5):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.alert is False

    def test_alert_at_threshold(self):
        tracker = CaretakerVisitYield(streak_alert_threshold=5)
        for i in range(1, 6):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.alert is True

    def test_alert_above_threshold(self):
        tracker = CaretakerVisitYield(streak_alert_threshold=3)
        for i in range(1, 8):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.alert is True

    def test_alert_clears_after_productive(self):
        tracker = CaretakerVisitYield(streak_alert_threshold=3)
        for i in range(1, 4):
            tracker.record(visit=i, artifacts={"note"})
        tracker.record(visit=4, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.alert is False

    def test_threshold_one(self):
        tracker = CaretakerVisitYield(streak_alert_threshold=1)
        tracker.record(visit=1, artifacts={"note"})
        report = tracker.snapshot()
        assert report.alert is True


# ── health classification ────────────────────────────────────────────────

class TestHealthClassification:
    """Test yield ratio health classification."""

    def test_healthy_above_threshold(self):
        tracker = CaretakerVisitYield(
            window_size=5, yield_threshold=0.40
        )
        # 3/5 productive = 0.60 > 0.40
        for i in range(1, 4):
            tracker.record(visit=i, artifacts={"code_module"})
        for i in range(4, 6):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.classification == "healthy"

    def test_warning_between_half_and_threshold(self):
        tracker = CaretakerVisitYield(
            window_size=10, yield_threshold=0.40
        )
        # 1/10 productive = 0.10, threshold*0.5 = 0.20, 0.10 < 0.20 → critical
        # 2/10 productive = 0.20, at boundary → warning
        for i in range(1, 3):
            tracker.record(visit=i, artifacts={"tests"})
        for i in range(3, 11):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.classification == "warning"

    def test_critical_below_half_threshold(self):
        tracker = CaretakerVisitYield(
            window_size=10, yield_threshold=0.40
        )
        # 0/10 productive = 0.0 < 0.20 → critical
        for i in range(1, 11):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.classification == "critical"

    def test_exactly_at_threshold_is_healthy(self):
        tracker = CaretakerVisitYield(
            window_size=5, yield_threshold=0.40
        )
        # 2/5 = 0.40
        tracker.record(visit=1, artifacts={"code_module"})
        tracker.record(visit=2, artifacts={"tests"})
        for i in range(3, 6):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.classification == "healthy"


# ── lifetime counters ───────────────────────────────────────────────────

class TestLifetimeCounters:
    """Test all-time visit counters."""

    def test_counters_empty(self):
        tracker = CaretakerVisitYield()
        report = tracker.snapshot()
        assert report.total_visits == 0
        assert report.total_productive == 0
        assert report.total_observational == 0
        assert report.total_empty == 0

    def test_counters_mixed(self):
        tracker = CaretakerVisitYield(window_size=3)
        tracker.record(visit=1, artifacts={"code_module"})
        tracker.record(visit=2, artifacts={"note"})
        tracker.record(visit=3, artifacts=None)
        tracker.record(visit=4, artifacts={"tests"})
        tracker.record(visit=5, artifacts={"docs"})
        report = tracker.snapshot()
        assert report.total_visits == 5
        assert report.total_productive == 2
        assert report.total_observational == 2  # note + docs
        assert report.total_empty == 1

    def test_lifetime_ratio(self):
        tracker = CaretakerVisitYield()
        # 4 productive out of 10 total
        for i in range(1, 5):
            tracker.record(visit=i, artifacts={"code_module"})
        for i in range(5, 11):
            tracker.record(visit=i, artifacts={"note"})
        report = tracker.snapshot()
        assert report.lifetime_ratio == pytest.approx(0.4)

    def test_lifetime_ratio_vs_rolling(self):
        """Lifetime ratio can differ from rolling ratio."""
        tracker = CaretakerVisitYield(window_size=3)
        # first 7 visits: all observational
        for i in range(1, 8):
            tracker.record(visit=i, artifacts={"note"})
        # last 3 visits: all productive
        for i in range(8, 11):
            tracker.record(visit=i, artifacts={"code_module"})
        report = tracker.snapshot()
        # rolling: 3/3 = 1.0
        assert report.rolling_ratio == 1.0
        # lifetime: 3/10 = 0.3
        assert report.lifetime_ratio == pytest.approx(0.3)


# ── snapshot report ──────────────────────────────────────────────────────

class TestSnapshot:
    """Test the YieldReport dataclass."""

    def test_report_fields(self):
        tracker = CaretakerVisitYield(window_size=5)
        tracker.record(visit=1, artifacts={"code_module"})
        tracker.record(visit=2, artifacts={"note"})
        report = tracker.snapshot()
        assert isinstance(report, YieldReport)
        assert report.total_visits == 2
        assert report.last_visit == 2
        assert report.window_size == 2

    def test_report_is_frozen(self):
        tracker = CaretakerVisitYield()
        report = tracker.snapshot()
        with pytest.raises(AttributeError):
            report.rolling_ratio = 0.5

    def test_summary_format(self):
        tracker = CaretakerVisitYield(window_size=5)
        tracker.record(visit=1, artifacts={"code_module"})
        tracker.record(visit=2, artifacts={"code_module"})
        tracker.record(visit=3, artifacts={"note"})
        tracker.record(visit=4, artifacts={"note"})
        tracker.record(visit=5, artifacts={"note"})
        report = tracker.snapshot()
        s = report.summary()
        assert "yield" in s
        assert "40%" in s
        assert "streak" in s
        assert "healthy" in s or "warning" in s or "critical" in s

    def test_empty_summary(self):
        tracker = CaretakerVisitYield()
        report = tracker.snapshot()
        s = report.summary()
        assert "yield" in s
        assert "0%" in s


# ── reset ────────────────────────────────────────────────────────────────

class TestReset:
    """Test resetting the tracker."""

    def test_reset_clears_all(self):
        tracker = CaretakerVisitYield()
        for i in range(1, 11):
            tracker.record(visit=i, artifacts={"code_module"})
        tracker.reset()
        assert tracker.visit_count == 0
        report = tracker.snapshot()
        assert report.total_visits == 0
        assert report.rolling_ratio == 0.0
        assert report.streak == 0
        assert report.last_visit is None

    def test_record_after_reset(self):
        tracker = CaretakerVisitYield()
        tracker.record(visit=1, artifacts={"note"})
        tracker.reset()
        # visit 1 can be recorded again after reset
        result = tracker.record(visit=1, artifacts={"code_module"})
        assert result == "productive"
        assert tracker.visit_count == 1


# ── edge cases ───────────────────────────────────────────────────────────

class TestEdgeCases:
    """Test boundary conditions and unusual scenarios."""

    def test_single_productive_visit(self):
        tracker = CaretakerVisitYield(window_size=20)
        tracker.record(visit=1, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.rolling_ratio == 1.0
        assert report.window_size == 1

    def test_large_visit_numbers(self):
        tracker = CaretakerVisitYield()
        tracker.record(visit=99999, artifacts={"tests"})
        report = tracker.snapshot()
        assert report.last_visit == 99999

    def test_non_sequential_visits(self):
        tracker = CaretakerVisitYield(window_size=5)
        tracker.record(visit=100, artifacts={"code_module"})
        tracker.record(visit=200, artifacts={"note"})
        tracker.record(visit=500, artifacts={"tests"})
        report = tracker.snapshot()
        assert report.total_visits == 3
        assert report.last_visit == 500

    def test_all_artifact_types_at_once(self):
        tracker = CaretakerVisitYield()
        result = tracker.record(
            visit=1,
            artifacts={"code_module", "tests", "note", "docs", "tooling"},
        )
        assert result == "productive"

    def test_constant_ratio_at_threshold(self):
        """Verify no flapping at exact boundary."""
        tracker = CaretakerVisitYield(
            window_size=5, yield_threshold=0.40
        )
        # exactly 2/5 = 0.40 each window
        pattern = ["code_module", "note", "note", "tests", "note"]
        for round_num in range(3):
            for j, art in enumerate(pattern):
                visit = round_num * 5 + j + 1
                tracker.record(visit=visit, artifacts={art})
        report = tracker.snapshot()
        assert report.rolling_ratio == pytest.approx(0.40)
        assert report.classification == "healthy"

    def test_valid_artifacts_constant(self):
        """VALID_ARTIFACTS should contain expected types."""
        assert "code_module" in VALID_ARTIFACTS
        assert "tests" in VALID_ARTIFACTS
        assert "note" in VALID_ARTIFACTS
        assert "docs" in VALID_ARTIFACTS
        assert "tooling" in VALID_ARTIFACTS
        assert len(VALID_ARTIFACTS) == 5

    def test_artifact_rank_ordering(self):
        """Higher rank = more valuable artifact."""
        assert ARTIFACT_RANK["code_module"] > ARTIFACT_RANK["tests"]
        assert ARTIFACT_RANK["tests"] > ARTIFACT_RANK["tooling"]
        assert ARTIFACT_RANK["tooling"] > ARTIFACT_RANK["docs"]
        assert ARTIFACT_RANK["docs"] > ARTIFACT_RANK["note"]

    def test_window_size_one(self):
        tracker = CaretakerVisitYield(window_size=1)
        tracker.record(visit=1, artifacts={"note"})
        report = tracker.snapshot()
        assert report.rolling_ratio == 0.0  # last visit is observational
        tracker.record(visit=2, artifacts={"code_module"})
        report = tracker.snapshot()
        assert report.rolling_ratio == 1.0  # last visit is productive
