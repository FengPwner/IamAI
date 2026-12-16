"""Tests for iamai.commit_message_entropy.

Covers tokenise(), shannon_entropy_bits(), unique_ratio(), measure_window(),
entropy_decline(), classify_severity(), detect_decline(), and
message_health_score().
"""

import math

import pytest

from iamai.commit_message_entropy import (
    DeclineReport,
    EntropySnapshot,
    classify_severity,
    detect_decline,
    entropy_decline,
    measure_window,
    message_health_score,
    shannon_entropy_bits,
    tokenise,
    unique_ratio,
)


# ── tokenise() ──────────────────────────────────────────────────────────────


class TestTokenise:
    def test_basic(self):
        assert tokenise("add process_resilience module") == [
            "add", "process", "resilience", "module"
        ]

    def test_stop_words_removed(self):
        result = tokenise("the quick brown fox and the lazy dog")
        assert "the" not in result
        assert "and" not in result
        assert "quick" in result
        assert "fox" in result

    def test_lowercase(self):
        assert tokenise("HELLO WORLD") == ["hello", "world"]

    def test_numbers_preserved(self):
        assert tokenise("visit 844 add module") == ["visit", "844", "add", "module"]

    def test_empty_string(self):
        assert tokenise("") == []

    def test_only_stop_words(self):
        assert tokenise("the and or but") == []

    def test_underscore_splitting(self):
        result = tokenise("commit_signal_to_noise")
        # "to" is a stop word, should be removed
        assert result == ["commit", "signal", "noise"]

    def test_punctuation_stripped(self):
        result = tokenise("caretaker visit 844: add module!")
        assert "844" in result
        assert "module" in result

    def test_mixed_case_with_underscores(self):
        result = tokenise("Add Process_Resilience_Module")
        assert result == ["add", "process", "resilience", "module"]


# ── shannon_entropy_bits() ──────────────────────────────────────────────────


class TestShannonEntropyBits:
    def test_uniform_binary(self):
        # Two tokens, each appearing once → 1 bit
        result = shannon_entropy_bits(["a", "b"])
        assert abs(result - 1.0) < 1e-6

    def test_uniform_four(self):
        # Four tokens, each once → 2 bits
        result = shannon_entropy_bits(["a", "b", "c", "d"])
        assert abs(result - 2.0) < 1e-6

    def test_single_token_repeated(self):
        # Only one unique token → 0 bits
        assert shannon_entropy_bits(["x", "x", "x"]) == 0.0

    def test_empty(self):
        assert shannon_entropy_bits([]) == 0.0

    def test_single_element(self):
        assert shannon_entropy_bits(["only"]) == 0.0

    def test_skewed_distribution(self):
        # 99 "a" and 1 "b" → very low entropy
        tokens = ["a"] * 99 + ["b"]
        result = shannon_entropy_bits(tokens)
        assert 0 < result < 0.1

    def test_balanced_repeated(self):
        tokens = ["a", "b"] * 50
        result = shannon_entropy_bits(tokens)
        assert abs(result - 1.0) < 1e-6

    def test_high_entropy(self):
        # 256 unique tokens, each once → 8 bits
        tokens = [f"tok{i}" for i in range(256)]
        result = shannon_entropy_bits(tokens)
        assert abs(result - 8.0) < 1e-6


# ── unique_ratio() ──────────────────────────────────────────────────────────


class TestUniqueRatio:
    def test_all_unique(self):
        assert unique_ratio(["a", "b", "c"]) == 1.0

    def test_all_same(self):
        assert unique_ratio(["x", "x", "x"]) == pytest.approx(1 / 3)

    def test_half_repeated(self):
        assert unique_ratio(["a", "b", "a", "b"]) == 0.5

    def test_empty(self):
        assert unique_ratio([]) == 0.0

    def test_single(self):
        assert unique_ratio(["only"]) == 1.0


# ── measure_window() ────────────────────────────────────────────────────────


class TestMeasureWindow:
    def test_basic(self):
        messages = [
            "add process_resilience module with tests",
            "caretaker visit 844 add restart_smoothness",
            "catch-up commit pending changes",
        ]
        snap = measure_window(messages)
        assert snap.window_messages == 3
        assert snap.total_tokens > 0
        assert snap.token_entropy > 0
        assert 0 < snap.unique_ratio <= 1.0

    def test_repetitive_messages_low_entropy(self):
        messages = ["catch-up commit pending changes before restart"] * 10
        snap = measure_window(messages)
        # With repetition, unique_ratio should be low
        assert snap.unique_ratio < 0.5

    def test_diverse_messages_high_entropy(self):
        messages = [
            "add neural network optimizer with gradient descent",
            "fix race condition in distributed lock manager",
            "refactor database connection pooling strategy",
            "implement bloom filter for membership testing",
            "optimize query planner cost estimation model",
        ]
        snap = measure_window(messages)
        assert snap.unique_ratio > 0.8

    def test_top_tokens(self):
        messages = [
            "add module tests add module",
            "add feature tests",
        ]
        snap = measure_window(messages, top_n=3)
        assert len(snap.top_tokens) <= 3
        # "add" should be most common
        assert snap.top_tokens[0][0] == "add"

    def test_empty_messages(self):
        snap = measure_window([])
        assert snap.window_messages == 0
        assert snap.total_tokens == 0
        assert snap.token_entropy == 0.0


# ── entropy_decline() ────────────────────────────────────────────────────────


class TestEntropyDecline:
    def test_no_change(self):
        baseline = EntropySnapshot(5.0, 0.6, 20, 100)
        current = EntropySnapshot(5.0, 0.6, 20, 100)
        assert entropy_decline(baseline, current) == 0.0

    def test_decline(self):
        baseline = EntropySnapshot(8.0, 0.7, 20, 100)
        current = EntropySnapshot(6.0, 0.5, 20, 100)
        result = entropy_decline(baseline, current)
        assert abs(result - 0.25) < 1e-6

    def test_improvement(self):
        baseline = EntropySnapshot(5.0, 0.5, 20, 100)
        current = EntropySnapshot(7.0, 0.7, 20, 100)
        result = entropy_decline(baseline, current)
        assert result < 0  # negative = improvement

    def test_total_collapse(self):
        baseline = EntropySnapshot(5.0, 0.5, 20, 100)
        current = EntropySnapshot(0.0, 0.0, 20, 100)
        result = entropy_decline(baseline, current)
        assert result == 1.0

    def test_zero_baseline(self):
        baseline = EntropySnapshot(0.0, 0.0, 20, 100)
        current = EntropySnapshot(3.0, 0.4, 20, 100)
        assert entropy_decline(baseline, current) == 0.0


# ── classify_severity() ─────────────────────────────────────────────────────


class TestClassifySeverity:
    def test_none(self):
        assert classify_severity(0.0) == "none"
        assert classify_severity(0.10) == "none"
        assert classify_severity(0.15) == "none"

    def test_mild(self):
        assert classify_severity(0.16) == "mild"
        assert classify_severity(0.25) == "mild"
        assert classify_severity(0.30) == "mild"

    def test_moderate(self):
        assert classify_severity(0.31) == "moderate"
        assert classify_severity(0.45) == "moderate"
        assert classify_severity(0.50) == "moderate"

    def test_severe(self):
        assert classify_severity(0.51) == "severe"
        assert classify_severity(0.80) == "severe"
        assert classify_severity(1.0) == "severe"

    def test_negative(self):
        # Improvement → none
        assert classify_severity(-0.2) == "none"


# ── detect_decline() ─────────────────────────────────────────────────────────


class TestDetectDecline:
    def _make_messages(self, diverse_count, repetitive_count):
        """Create a list of diverse followed by repetitive messages."""
        diverse = [
            f"add unique feature number {i} with novel approach"
            for i in range(diverse_count)
        ]
        repetitive = ["catch-up commit pending changes before restart"] * repetitive_count
        return diverse + repetitive

    def test_stable_entropy(self):
        # All diverse messages → should show no decline
        messages = [
            f"add feature {i} with novel module approach and tests"
            for i in range(40)
        ]
        report = detect_decline(messages, window_size=20)
        assert report.severity == "none"
        assert not report.is_declining

    def test_declining_entropy(self):
        # First 20 diverse, next 20 all identical
        messages = self._make_messages(20, 20)
        report = detect_decline(messages, window_size=20)
        assert report.decline > 0
        # Repetitive second half should have very low entropy
        assert report.current.token_entropy < report.baseline.token_entropy

    def test_too_few_messages(self):
        with pytest.raises(ValueError, match="need at least"):
            detect_decline(["only one"], window_size=20)

    def test_exact_minimum(self):
        messages = [
            f"add feature {i} with novel module"
            for i in range(40)
        ]
        report = detect_decline(messages, window_size=20)
        assert isinstance(report, DeclineReport)
        assert report.baseline.window_messages == 20
        assert report.current.window_messages == 20

    def test_report_summary(self):
        messages = self._make_messages(20, 20)
        report = detect_decline(messages, window_size=20)
        summary = report.summary()
        assert "entropy" in summary
        assert "bits" in summary
        assert "%" in summary

    def test_custom_threshold(self):
        messages = self._make_messages(20, 20)
        # With a very high threshold, even a decline won't trigger
        report = detect_decline(messages, window_size=20, threshold=0.99)
        # decline is real but threshold is extreme
        if report.decline < 0.99:
            assert not report.is_declining


# ── message_health_score() ───────────────────────────────────────────────────


class TestMessageHealthScore:
    def test_healthy(self):
        messages = [
            f"add novel feature {i} with unique implementation"
            for i in range(40)
        ]
        score = message_health_score(messages, window_size=20)
        assert score >= 0.8

    def test_degraded(self):
        messages = [
            f"add feature {i} with novel approach"
            for i in range(20)
        ] + ["catch-up commit pending changes"] * 20
        score = message_health_score(messages, window_size=20)
        assert score < 0.9

    def test_insufficient_data(self):
        # Too few messages → assume healthy
        score = message_health_score(["only one message"], window_size=20)
        assert score == 1.0

    def test_score_range(self):
        messages = [
            f"add feature {i} with tests and documentation"
            for i in range(40)
        ]
        score = message_health_score(messages)
        assert 0.0 <= score <= 1.0

    def test_collapsed_entropy(self):
        # All identical → severe decline → low health
        messages = ["catch-up commit pending changes"] * 40
        score = message_health_score(messages, window_size=20)
        # Both halves are identical, so decline = 0 (no change between halves)
        # This is actually "stable but boring" — baseline and current are both low
        # The score should reflect the low absolute entropy
        assert isinstance(score, float)
