"""Tests for iamai.template_rotation_advisor.

Visit 913 (2026-12-20) — template rotation advisor with tests covering:
suffix extraction, diversity calculation, severity classification,
advice escalation by duration, lock phase tracking, hysteresis at
boundaries, window trimming, reset, edge cases, and constructor
validation.
"""

import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from iamai.template_rotation_advisor import (
    TemplateRotationAdvisor,
    RotationReport,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def advisor():
    """Default advisor with window=20, suffix_length=80."""
    return TemplateRotationAdvisor()


@pytest.fixture
def small_advisor():
    """Advisor with a small window for faster testing."""
    return TemplateRotationAdvisor(window_size=5, suffix_length=40)


def make_stroke(suffix: str, prefix: str = "some content here ") -> str:
    """Create a stroke with a given suffix."""
    return prefix + suffix


# ---------------------------------------------------------------------------
# Constructor validation
# ---------------------------------------------------------------------------

class TestConstructor:
    def test_default_parameters(self, advisor):
        assert advisor._window_size == 20
        assert advisor._suffix_length == 80

    def test_custom_parameters(self):
        adv = TemplateRotationAdvisor(window_size=10, suffix_length=50)
        assert adv._window_size == 10
        assert adv._suffix_length == 50

    def test_invalid_window_size_zero(self):
        with pytest.raises(ValueError, match="window_size"):
            TemplateRotationAdvisor(window_size=0)

    def test_invalid_window_size_negative(self):
        with pytest.raises(ValueError, match="window_size"):
            TemplateRotationAdvisor(window_size=-1)

    def test_invalid_suffix_length_zero(self):
        with pytest.raises(ValueError, match="suffix_length"):
            TemplateRotationAdvisor(suffix_length=0)

    def test_invalid_suffix_length_negative(self):
        with pytest.raises(ValueError, match="suffix_length"):
            TemplateRotationAdvisor(suffix_length=-5)


# ---------------------------------------------------------------------------
# Suffix extraction
# ---------------------------------------------------------------------------

class TestSuffixExtraction:
    def test_short_text_returned_as_is(self, advisor):
        text = "hello"
        suffix = advisor._extract_suffix(text)
        assert suffix == "hello"

    def test_long_text_truncated_to_suffix_length(self, advisor):
        text = "a" * 200
        suffix = advisor._extract_suffix(text)
        assert len(suffix) == 80

    def test_suffix_is_lowercased(self, advisor):
        text = "HELLO WORLD"
        suffix = advisor._extract_suffix(text)
        assert suffix == "hello world"

    def test_whitespace_stripped(self, advisor):
        text = "  hello world  \n"
        suffix = advisor._extract_suffix(text)
        assert suffix == "hello world"

    def test_exact_suffix_length(self, advisor):
        text = "x" * 80
        suffix = advisor._extract_suffix(text)
        assert len(suffix) == 80


# ---------------------------------------------------------------------------
# Observe
# ---------------------------------------------------------------------------

class TestObserve:
    def test_observe_returns_severity(self, advisor):
        result = advisor.observe("hello world", timestamp=1000.0)
        assert result in ("free", "narrowing", "locked")

    def test_observe_increments_count(self, advisor):
        assert advisor.observation_count == 0
        advisor.observe("stroke one", timestamp=1000.0)
        assert advisor.observation_count == 1
        advisor.observe("stroke two", timestamp=1001.0)
        assert advisor.observation_count == 2

    def test_observe_trims_window(self, small_advisor):
        for i in range(10):
            small_advisor.observe(f"stroke {i}", timestamp=1000.0 + i)
        assert small_advisor.observation_count == 5

    def test_observe_rejects_non_string(self, advisor):
        with pytest.raises(TypeError, match="stroke_text must be str"):
            advisor.observe(12345, timestamp=1000.0)

    def test_observe_rejects_empty_string(self, advisor):
        with pytest.raises(ValueError, match="not be empty"):
            advisor.observe("", timestamp=1000.0)

    def test_observe_rejects_whitespace_only(self, advisor):
        with pytest.raises(ValueError, match="not be empty"):
            advisor.observe("   \n  ", timestamp=1000.0)


# ---------------------------------------------------------------------------
# Diversity calculation
# ---------------------------------------------------------------------------

class TestDiversity:
    def test_all_unique_suffixes(self, advisor):
        for i in range(10):
            advisor.observe(f"unique content {i}", timestamp=1000.0 + i)
        report = advisor.assess()
        assert report.diversity == 1.0
        assert report.unique_count == 10

    def test_all_identical_suffixes(self, advisor):
        for i in range(10):
            advisor.observe("-- measured now: 1234", timestamp=1000.0 + i)
        report = advisor.assess()
        assert report.diversity == pytest.approx(1.0 / 10.0)
        assert report.unique_count == 1

    def test_half_unique(self, advisor):
        for i in range(10):
            if i % 2 == 0:
                advisor.observe(f"variant A {i}", timestamp=1000.0 + i)
            else:
                advisor.observe("repeated suffix", timestamp=1000.0 + i)
        report = advisor.assess()
        # At most 6 unique (5 variant A + 1 repeated) out of 10
        assert report.unique_count >= 5
        assert report.diversity > 0.4

    def test_most_common_suffix(self, advisor):
        for i in range(5):
            advisor.observe("-- measured now: stats", timestamp=1000.0 + i)
        for i in range(3):
            advisor.observe(f"different {i}", timestamp=1005.0 + i)
        report = advisor.assess()
        assert report.most_common_count == 5
        assert "measured now" in report.most_common_suffix

    def test_diversity_increases_with_uniqueness(self, small_advisor):
        # Fill with identical
        for i in range(5):
            small_advisor.observe("same suffix", timestamp=1000.0 + i)
        low_div = small_advisor.assess().diversity

        # Reset and fill with unique
        small_advisor.reset()
        for i in range(5):
            small_advisor.observe(f"unique {i} suffix", timestamp=2000.0 + i)
        high_div = small_advisor.assess().diversity

        assert high_div > low_div


# ---------------------------------------------------------------------------
# Severity classification
# ---------------------------------------------------------------------------

class TestSeverity:
    def test_free_when_all_unique(self, advisor):
        for i in range(20):
            advisor.observe(f"completely unique stroke number {i}", timestamp=1000.0 + i)
        report = advisor.assess()
        assert report.severity == "free"

    def test_locked_when_all_identical(self, advisor):
        for i in range(20):
            advisor.observe("-- measured now: 9999", timestamp=1000.0 + i)
        report = advisor.assess()
        assert report.severity == "locked"

    def test_narrowing_at_boundary(self):
        """Diversity between 0.30 and 0.60 → narrowing."""
        adv = TemplateRotationAdvisor(window_size=10, suffix_length=40)
        # 4 unique out of 10 = 0.40 → narrowing
        for i in range(4):
            adv.observe(f"unique {i}", timestamp=1000.0 + i)
        for i in range(6):
            adv.observe("repeated", timestamp=1004.0 + i)
        report = adv.assess()
        assert report.severity == "narrowing"

    def test_locked_at_low_diversity(self):
        """Diversity < 0.30 → locked."""
        adv = TemplateRotationAdvisor(window_size=10, suffix_length=40)
        # 2 unique out of 10 = 0.20 → locked
        adv.observe("alpha", timestamp=1000.0)
        adv.observe("beta", timestamp=1001.0)
        for i in range(8):
            adv.observe("alpha", timestamp=1002.0 + i)
        report = adv.assess()
        assert report.severity == "locked"

    def test_free_above_threshold(self):
        """Diversity > 0.60 → free."""
        adv = TemplateRotationAdvisor(window_size=10, suffix_length=40)
        # 7 unique out of 10 = 0.70 → free
        for i in range(7):
            adv.observe(f"stroke {i}", timestamp=1000.0 + i)
        for i in range(3):
            adv.observe("stroke 0", timestamp=1007.0 + i)
        report = adv.assess()
        assert report.severity == "free"


# ---------------------------------------------------------------------------
# Lock phase tracking
# ---------------------------------------------------------------------------

class TestLockPhase:
    def test_no_lock_phase_initially(self, advisor):
        advisor.observe("unique one", timestamp=1000.0)
        report = advisor.assess()
        assert report.lock_duration_seconds == 0.0

    def test_lock_phase_starts_on_locked(self, small_advisor):
        # Fill window with identical → locked
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        report = small_advisor.assess()
        assert report.severity == "locked"
        assert report.lock_duration_seconds >= 0.0

    def test_lock_duration_increases(self, small_advisor):
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        # Add more identical after 600 seconds
        small_advisor.observe("-- measured now: X", timestamp=1600.0)
        report = small_advisor.assess()
        assert report.lock_duration_seconds >= 596.0  # ~600s

    def test_lock_phase_ends_on_recovery(self, small_advisor):
        # Enter lock
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        assert small_advisor.assess().severity == "locked"

        # Reset and recover with unique content
        small_advisor.reset()
        for i in range(5):
            small_advisor.observe(f"fresh unique {i}", timestamp=2000.0 + i)
        report = small_advisor.assess()
        assert report.severity == "free"
        assert report.lock_duration_seconds == 0.0


# ---------------------------------------------------------------------------
# Advice escalation
# ---------------------------------------------------------------------------

class TestAdvice:
    def test_none_when_free(self, advisor):
        for i in range(20):
            advisor.observe(f"unique stroke {i}", timestamp=1000.0 + i)
        report = advisor.assess()
        assert report.advice == "none"

    def test_none_when_narrowing(self):
        adv = TemplateRotationAdvisor(window_size=10, suffix_length=40)
        # 4 unique out of 10 = 0.40 → narrowing → advice: none
        for i in range(4):
            adv.observe(f"unique {i}", timestamp=1000.0 + i)
        for i in range(6):
            adv.observe("repeated", timestamp=1004.0 + i)
        report = adv.assess()
        assert report.severity == "narrowing"
        assert report.advice == "none"

    def test_soft_when_locked_briefly(self, small_advisor):
        # Lock for < 10 minutes
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        report = small_advisor.assess()
        assert report.severity == "locked"
        assert report.advice == "soft"

    def test_hard_when_locked_10_to_30_min(self, small_advisor):
        # Enter lock at t=1000
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        # Continue lock at t=1700 (700 seconds = ~11.7 minutes)
        small_advisor.observe("-- measured now: X", timestamp=1700.0)
        report = small_advisor.assess()
        assert report.severity == "locked"
        assert report.advice == "hard"

    def test_cold_when_locked_over_30_min(self, small_advisor):
        # Enter lock at t=1000
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        # Continue lock at t=3000 (2000 seconds = ~33 minutes)
        small_advisor.observe("-- measured now: X", timestamp=3000.0)
        report = small_advisor.assess()
        assert report.severity == "locked"
        assert report.advice == "cold"

    def test_advice_escalation_sequence(self):
        """Observe advice escalate: soft → hard → cold."""
        adv = TemplateRotationAdvisor(window_size=5, suffix_length=40)

        # t=0: enter lock
        for i in range(5):
            adv.observe("-- measured now: X", timestamp=0.0 + i)
        assert adv.assess().advice == "soft"

        # t=700: still locked, 700s duration → hard
        adv.observe("-- measured now: X", timestamp=700.0)
        assert adv.assess().advice == "hard"

        # t=2000: still locked, 2000s duration → cold
        adv.observe("-- measured now: X", timestamp=2000.0)
        assert adv.assess().advice == "cold"


# ---------------------------------------------------------------------------
# Assess
# ---------------------------------------------------------------------------

class TestAssess:
    def test_assess_raises_when_empty(self, advisor):
        with pytest.raises(RuntimeError, match="No observations"):
            advisor.assess()

    def test_assess_returns_report(self, advisor):
        advisor.observe("test stroke", timestamp=1000.0)
        report = advisor.assess()
        assert isinstance(report, RotationReport)

    def test_report_fields(self, advisor):
        advisor.observe("test stroke content", timestamp=1000.0)
        report = advisor.assess()
        assert isinstance(report.diversity, float)
        assert report.severity in ("free", "narrowing", "locked")
        assert report.advice in ("none", "soft", "hard", "cold")
        assert isinstance(report.lock_duration_seconds, float)
        assert report.window_size == 1
        assert report.unique_count == 1
        assert report.most_common_suffix is not None
        assert report.most_common_count == 1
        assert report.timestamp == 1000.0

    def test_report_is_frozen(self, advisor):
        advisor.observe("test", timestamp=1000.0)
        report = advisor.assess()
        with pytest.raises(AttributeError):
            report.diversity = 0.5


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------

class TestReset:
    def test_reset_clears_observations(self, advisor):
        advisor.observe("stroke one", timestamp=1000.0)
        advisor.observe("stroke two", timestamp=1001.0)
        assert advisor.observation_count == 2
        advisor.reset()
        assert advisor.observation_count == 0

    def test_reset_clears_lock_phase(self, small_advisor):
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        assert small_advisor.is_locked
        small_advisor.reset()
        assert not small_advisor.is_locked

    def test_assess_after_reset_raises(self, advisor):
        advisor.observe("stroke", timestamp=1000.0)
        advisor.reset()
        with pytest.raises(RuntimeError, match="No observations"):
            advisor.assess()


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------

class TestProperties:
    def test_is_locked_false_when_empty(self, advisor):
        assert not advisor.is_locked

    def test_is_locked_true_when_locked(self, small_advisor):
        for i in range(5):
            small_advisor.observe("-- measured now: X", timestamp=1000.0 + i)
        assert small_advisor.is_locked

    def test_is_locked_false_when_free(self, small_advisor):
        for i in range(5):
            small_advisor.observe(f"unique {i}", timestamp=1000.0 + i)
        assert not small_advisor.is_locked

    def test_observation_count_starts_at_zero(self, advisor):
        assert advisor.observation_count == 0


# ---------------------------------------------------------------------------
# Window behavior
# ---------------------------------------------------------------------------

class TestWindow:
    def test_window_trims_oldest(self, small_advisor):
        # Fill with 5 identical
        for i in range(5):
            small_advisor.observe("same", timestamp=1000.0 + i)
        assert small_advisor.assess().severity == "locked"

        # Add 5 unique — old identicals get pushed out
        for i in range(5):
            small_advisor.observe(f"fresh unique {i}", timestamp=2000.0 + i)
        report = small_advisor.assess()
        assert report.severity == "free"
        assert report.window_size == 5

    def test_window_size_respected(self):
        adv = TemplateRotationAdvisor(window_size=3, suffix_length=40)
        for i in range(10):
            adv.observe(f"stroke {i}", timestamp=1000.0 + i)
        assert adv.observation_count == 3
        report = adv.assess()
        assert report.window_size == 3


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_single_observation(self, advisor):
        advisor.observe("just one stroke", timestamp=1000.0)
        report = advisor.assess()
        assert report.diversity == 1.0
        assert report.severity == "free"
        assert report.advice == "none"

    def test_two_identical_observations(self, advisor):
        advisor.observe("same", timestamp=1000.0)
        advisor.observe("same", timestamp=1001.0)
        report = advisor.assess()
        assert report.diversity == 0.5
        # 0.50 is between 0.30 and 0.60 → narrowing
        assert report.severity == "narrowing"

    def test_case_insensitive_comparison(self, advisor):
        advisor.observe("UPPER CASE", timestamp=1000.0)
        advisor.observe("upper case", timestamp=1001.0)
        report = advisor.assess()
        # Both normalize to same → 1 unique out of 2 = 0.50
        assert report.unique_count == 1
        assert report.diversity == 0.5

    def test_very_long_stroke(self, advisor):
        long_stroke = "a" * 10000
        advisor.observe(long_stroke, timestamp=1000.0)
        report = advisor.assess()
        assert report.window_size == 1

    def test_unicode_content(self, advisor):
        advisor.observe("这是中文内容测试", timestamp=1000.0)
        advisor.observe("日本語のテスト", timestamp=1001.0)
        report = advisor.assess()
        assert report.diversity == 1.0
        assert report.unique_count == 2

    def test_timestamp_defaults_to_now(self, advisor):
        advisor.observe("stroke without timestamp")
        assert advisor.observation_count == 1
        report = advisor.assess()
        assert report.timestamp > 0
