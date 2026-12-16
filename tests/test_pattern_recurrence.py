"""Comprehensive tests for iamai.pattern_recurrence module."""

import pytest

from iamai.pattern_recurrence import (
    _tokenise,
    analyse,
    classify,
    sequence_score,
    token_overlap,
    window_score,
)


# ---------------------------------------------------------------------------
# _tokenise
# ---------------------------------------------------------------------------


class TestTokenise:
    def test_basic_words(self):
        assert _tokenise("hello world") == {"hello", "world"}

    def test_case_insensitive(self):
        assert _tokenise("Hello WORLD") == {"hello", "world"}

    def test_numbers_included(self):
        tokens = _tokenise("file42 data")
        assert "file42" in tokens
        assert "data" in tokens

    def test_empty_string(self):
        assert _tokenise("") == set()

    def test_punctuation_stripped(self):
        tokens = _tokenise("hello, world! foo-bar.")
        assert "hello" in tokens
        assert "world" in tokens
        assert "foo" in tokens
        assert "bar" in tokens

    def test_underscores_preserved(self):
        tokens = _tokenise("my_var test_case")
        assert "my_var" in tokens
        assert "test_case" in tokens


# ---------------------------------------------------------------------------
# token_overlap
# ---------------------------------------------------------------------------


class TestTokenOverlap:
    def test_identical_texts(self):
        assert token_overlap("hello world", "hello world") == 1.0

    def test_completely_different(self):
        assert token_overlap("hello world", "foo bar") == 0.0

    def test_partial_overlap(self):
        # "hello world" vs "hello moon" → {hello} / {hello, world, moon} = 1/3
        score = token_overlap("hello world", "hello moon")
        assert abs(score - 1 / 3) < 1e-9

    def test_both_empty(self):
        assert token_overlap("", "") == 0.0

    def test_one_empty(self):
        assert token_overlap("hello", "") == 0.0

    def test_symmetric(self):
        a, b = "the quick brown fox", "a lazy dog"
        assert token_overlap(a, b) == token_overlap(b, a)

    def test_subset(self):
        # "hello" vs "hello world" → {hello} / {hello, world} = 0.5
        assert token_overlap("hello", "hello world") == 0.5

    def test_case_insensitivity(self):
        assert token_overlap("Hello", "hello") == 1.0

    def test_realistic_strokes_high_overlap(self):
        a = "retry.py is already in the pool of 9 modules nothing new"
        b = "chunk_text.py is already in the pool of 9 modules nothing new"
        score = token_overlap(a, b)
        # Most tokens overlap; only the filename differs
        assert score > 0.7

    def test_realistic_strokes_low_overlap(self):
        a = "commit history is the only honest documentation"
        b = "deleting a file is progress too eventually"
        score = token_overlap(a, b)
        assert score < 0.4


# ---------------------------------------------------------------------------
# sequence_score
# ---------------------------------------------------------------------------


class TestSequenceScore:
    def test_identical_sequence(self):
        texts = ["hello world"] * 5
        assert sequence_score(texts) == 1.0

    def test_completely_diverse(self):
        texts = ["alpha", "bravo", "charlie", "delta", "echo"]
        assert sequence_score(texts) == 0.0

    def test_single_element(self):
        assert sequence_score(["only one"]) == 0.0

    def test_empty_list(self):
        assert sequence_score([]) == 0.0

    def test_two_elements(self):
        assert sequence_score(["a b", "a b"]) == 1.0
        assert sequence_score(["a b", "c d"]) == 0.0

    def test_repetitive_pattern(self):
        # The "already in the pool" pattern from IamAI history
        texts = [
            "retry.py is already in the pool of 9 modules",
            "chunk_text.py is already in the pool of 9 modules",
            "parse_kv.py is already in the pool of 9 modules",
            "retry.py is already in the pool of 9 modules",
            "chunk_text.py is already in the pool of 9 modules",
        ]
        score = sequence_score(texts)
        assert score > 0.7  # clearly repetitive

    def test_varied_writing(self):
        texts = [
            "commit history is the only honest documentation",
            "deleting a file is progress too eventually",
            "naming is hard because a bad name is cheap to type",
            "most architecture is choosing which coupling you will live with",
            "a repo that only accumulates is a landfill with a README",
        ]
        score = sequence_score(texts)
        assert score < 0.4  # clearly diverse


# ---------------------------------------------------------------------------
# window_score
# ---------------------------------------------------------------------------


class TestWindowScore:
    def test_small_window(self):
        texts = ["a b", "a b", "c d", "c d"]
        score = window_score(texts, window=2)
        # Pairs: (0,1)=1.0, (1,2)=0.0, (2,3)=1.0 → avg 0.667
        assert 0.6 < score < 0.7

    def test_full_window(self):
        texts = ["hello"] * 4
        score = window_score(texts, window=4)
        assert score == 1.0

    def test_single_element(self):
        assert window_score(["one"]) == 0.0

    def test_empty(self):
        assert window_score([]) == 0.0

    def test_window_larger_than_sequence(self):
        # Window clamped to sequence length
        score = window_score(["a", "b"], window=10)
        assert score == 0.0

    def test_alternating_pattern(self):
        texts = ["a b", "c d", "a b", "c d", "a b"]
        score = window_score(texts, window=3)
        # Should detect that every other element is identical
        assert score > 0.0

    def test_minimum_window_is_two(self):
        # Window=1 would mean no pairs; module clamps to 2
        score = window_score(["hello", "hello"], window=1)
        assert score == 1.0


# ---------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------


class TestClassify:
    def test_healthy(self):
        assert classify(0.0) == "healthy"
        assert classify(0.1) == "healthy"
        assert classify(0.39) == "healthy"

    def test_echo(self):
        assert classify(0.4) == "echo"
        assert classify(0.55) == "echo"
        assert classify(0.69) == "echo"

    def test_loop(self):
        assert classify(0.7) == "loop"
        assert classify(0.85) == "loop"
        assert classify(1.0) == "loop"

    def test_custom_thresholds(self):
        assert classify(0.3, echo_threshold=0.2, loop_threshold=0.5) == "echo"
        assert classify(0.6, echo_threshold=0.2, loop_threshold=0.5) == "loop"
        assert classify(0.1, echo_threshold=0.2, loop_threshold=0.5) == "healthy"

    def test_boundary_echo_equals(self):
        # Exactly at echo threshold → echo
        assert classify(0.4) == "echo"

    def test_boundary_loop_equals(self):
        # Exactly at loop threshold → loop
        assert classify(0.7) == "loop"


# ---------------------------------------------------------------------------
# analyse
# ---------------------------------------------------------------------------


class TestAnalyse:
    def test_basic_structure(self):
        result = analyse(["hello world"] * 5)
        assert "consecutive" in result
        assert "windowed" in result
        assert "combined" in result
        assert "label" in result
        assert "sample_size" in result
        assert result["sample_size"] == 5

    def test_healthy_writing(self):
        texts = [
            "commit history is the only honest documentation",
            "deleting a file is progress too eventually",
            "naming is hard because a bad name is cheap to type",
            "most architecture is choosing which coupling you will live with",
            "a repo that only accumulates is a landfill with a README",
        ]
        result = analyse(texts)
        assert result["label"] == "healthy"
        assert result["consecutive"] < 0.4

    def test_loop_detection(self):
        texts = [
            "retry.py is already in the pool of 9 modules",
            "chunk_text.py is already in the pool of 9 modules",
            "parse_kv.py is already in the pool of 9 modules",
            "retry.py is already in the pool of 9 modules",
            "chunk_text.py is already in the pool of 9 modules",
        ]
        result = analyse(texts)
        assert result["label"] == "loop"
        assert result["consecutive"] > 0.7

    def test_empty_input(self):
        result = analyse([])
        assert result["label"] == "healthy"
        assert result["combined"] == 0.0
        assert result["sample_size"] == 0

    def test_single_text(self):
        result = analyse(["just one stroke"])
        assert result["consecutive"] == 0.0
        assert result["windowed"] == 0.0

    def test_values_are_rounded(self):
        result = analyse(["a b c", "a b d", "a b e"])
        # All numeric fields should be rounded to 4 decimal places
        for key in ("consecutive", "windowed", "combined"):
            val = result[key]
            assert val == round(val, 4)


# ---------------------------------------------------------------------------
# edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_very_long_texts(self):
        a = " ".join(f"token{i}" for i in range(1000))
        b = " ".join(f"token{i}" for i in range(500, 1500))
        score = token_overlap(a, b)
        assert 0.0 < score < 1.0

    def test_unicode_handling(self):
        # Module uses ASCII regex, so non-ASCII is stripped
        score = token_overlap("hello 你好", "hello 世界")
        # Only "hello" is tokenised from each side
        assert score == 1.0

    def test_whitespace_only(self):
        assert token_overlap("   ", "   ") == 0.0

    def test_numbers_only(self):
        assert token_overlap("123 456", "123 789") == pytest.approx(1 / 3)
