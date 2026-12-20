"""Tests for iamai/commit_message_evolution.py — commit message evolution analysis.

Covers template extraction, diversity computation, emergence detection,
vocabulary growth, growth rate calculation, evolution classification,
full reports, and edge cases.

55 tests total.

Written by QwenGo during caretaker visit 940, 2026-12-21.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.commit_message_evolution import (
    classify_evolution,
    detect_emergence,
    evolution_report,
    extract_template,
    growth_rate,
    template_diversity,
    vocabulary_growth,
)


# ===========================================================================
# extract_template — 12 tests
# ===========================================================================

class TestExtractTemplate:
    def test_bare_integer(self):
        assert extract_template("visit 939") == "visit <N>"

    def test_multiple_integers(self):
        assert extract_template("added 63 tests in 5 files") == (
            "added <N> tests in <N> files"
        )

    def test_git_hash(self):
        assert extract_template("commit 6a65abc7 pushed") == (
            "commit <HASH> pushed"
        )

    def test_iso_date(self):
        assert extract_template("updated on 2026-12-21") == (
            "updated on <DATE>"
        )

    def test_semver(self):
        assert extract_template("bumped to 1.2.3") == "bumped to <SEMVER>"

    def test_uuid(self):
        msg = "key 550e8400-e29b-41d4-a716-446655440000 rotated"
        tpl = extract_template(msg)
        assert "<UUID>" in tpl

    def test_file_path(self):
        assert extract_template("modified src/main.py") == (
            "modified <PATH>"
        )

    def test_no_replacement_needed(self):
        assert extract_template("catch-up: hourly monitor auto-commit") == (
            "catch-up: hourly monitor auto-commit"
        )

    def test_whitespace_stripped(self):
        assert extract_template("  hello world  ") == "hello world"

    def test_decimal_number(self):
        assert extract_template("ratio 0.85 increased") == (
            "ratio <F> increased"
        )

    def test_mixed_replacements(self):
        msg = "visit 939: src/main.py with 63 tests"
        tpl = extract_template(msg)
        assert "<N>" in tpl
        assert "<PATH>" in tpl

    def test_empty_message(self):
        assert extract_template("") == ""


# ===========================================================================
# template_diversity — 8 tests
# ===========================================================================

class TestTemplateDiversity:
    def test_all_unique(self):
        msgs = ["add foo", "fix bar", "refactor baz"]
        assert template_diversity(msgs) == 1.0

    def test_all_same(self):
        msgs = ["commit 1", "commit 2", "commit 3"]
        assert template_diversity(msgs) == pytest.approx(1 / 3)

    def test_empty(self):
        assert template_diversity([]) == 0.0

    def test_single_message(self):
        assert template_diversity(["hello"]) == 1.0

    def test_two_unique_of_four(self):
        msgs = ["add 1", "add 2", "fix bug", "add 3"]
        # templates: "add <N>" x3, "fix bug" x1 → 2/4
        assert template_diversity(msgs) == 0.5

    def test_large_sequence_all_same_template(self):
        msgs = [f"stroke {i}" for i in range(100)]
        assert template_diversity(msgs) == pytest.approx(1 / 100)

    def test_two_messages_same(self):
        assert template_diversity(["x 1", "x 2"]) == 0.5

    def test_preserves_order_independence(self):
        msgs_a = ["add 1", "fix bug", "add 2"]
        msgs_b = ["fix bug", "add 2", "add 1"]
        assert template_diversity(msgs_a) == template_diversity(msgs_b)


# ===========================================================================
# detect_emergence — 8 tests
# ===========================================================================

class TestDetectEmergence:
    def test_basic_emergence(self):
        msgs = ["add 1", "fix bug", "add 2", "add 3"]
        events = detect_emergence(msgs, threshold=3)
        assert len(events) == 1
        assert events[0]["template"] == "add <N>"
        assert events[0]["index"] == 3

    def test_no_emergence_below_threshold(self):
        msgs = ["add 1", "fix bug", "add 2"]
        assert detect_emergence(msgs, threshold=3) == []

    def test_multiple_emergences(self):
        msgs = [
            "add 1", "fix error 1", "add 2", "fix error 2",
            "add 3", "fix error 3",
        ]
        events = detect_emergence(msgs, threshold=3)
        assert len(events) == 2
        templates = [e["template"] for e in events]
        assert "add <N>" in templates
        assert "fix error <N>" in templates

    def test_sorted_by_index(self):
        msgs = ["x 1", "y 1", "x 2", "y 2", "x 3", "y 3"]
        events = detect_emergence(msgs, threshold=3)
        indices = [e["index"] for e in events]
        assert indices == sorted(indices)

    def test_custom_threshold(self):
        msgs = ["add 1", "add 2"]
        assert detect_emergence(msgs, threshold=2)[0]["index"] == 1

    def test_emergence_count_matches_threshold(self):
        msgs = ["add 1", "add 2", "add 3"]
        events = detect_emergence(msgs, threshold=3)
        assert events[0]["count"] == 3

    def test_empty_messages(self):
        assert detect_emergence([], threshold=3) == []

    def test_no_duplicate_emergence(self):
        msgs = ["add 1", "add 2", "add 3", "add 4", "add 5"]
        events = detect_emergence(msgs, threshold=3)
        assert len(events) == 1


# ===========================================================================
# vocabulary_growth — 7 tests
# ===========================================================================

class TestVocabularyGrowth:
    def test_basic_windows(self):
        msgs = ["hello world", "hello earth"]
        sizes = vocabulary_growth(msgs, window_size=2)
        assert sizes == [3]

    def test_multiple_windows(self):
        msgs = ["a b", "c d", "e f", "g h"]
        sizes = vocabulary_growth(msgs, window_size=2)
        assert len(sizes) == 2

    def test_window_size_one(self):
        msgs = ["hello world", "goodbye"]
        sizes = vocabulary_growth(msgs, window_size=1)
        assert sizes == [2, 1]

    def test_empty(self):
        assert vocabulary_growth([], window_size=5) == []

    def test_case_insensitive(self):
        msgs = ["Hello World", "hello world"]
        sizes = vocabulary_growth(msgs, window_size=2)
        assert sizes == [2]  # hello and world

    def test_window_larger_than_messages(self):
        msgs = ["a b c"]
        sizes = vocabulary_growth(msgs, window_size=100)
        assert sizes == [3]

    def test_invalid_window_size(self):
        with pytest.raises(ValueError):
            vocabulary_growth(["a"], window_size=0)


# ===========================================================================
# growth_rate — 7 tests
# ===========================================================================

class TestGrowthRate:
    def test_linear_increase(self):
        assert growth_rate([10, 12, 14, 16]) == pytest.approx(2.0)

    def test_constant(self):
        assert growth_rate([5, 5, 5, 5]) == pytest.approx(0.0)

    def test_decrease(self):
        assert growth_rate([16, 14, 12, 10]) == pytest.approx(-2.0)

    def test_single_element(self):
        assert growth_rate([42]) == 0.0

    def test_empty(self):
        assert growth_rate([]) == 0.0

    def test_two_elements(self):
        assert growth_rate([3, 7]) == pytest.approx(4.0)

    def test_non_integer_sequence(self):
        # slope of [1, 3, 5] is 2.0
        assert growth_rate([1, 3, 5]) == pytest.approx(2.0)


# ===========================================================================
# classify_evolution — 8 tests
# ===========================================================================

class TestClassifyEvolution:
    def test_stable(self):
        # Same pattern in both halves
        msgs = ["a", "b", "c", "d", "e", "f", "g", "h"]
        assert classify_evolution(msgs) == "stable"

    def test_diversifying(self):
        # First half: repetitive; second half: diverse
        first = ["add 1"] * 8
        second = [f"unique_msg_{i}" for i in range(8)]
        assert classify_evolution(first + second) == "diversifying"

    def test_converging(self):
        # First half: all unique; second half: pairs (lower diversity but >0.15)
        first = [f"unique_msg_{i}" for i in range(10)]
        second = [f"repeat_{i // 2}" for i in range(10)]
        assert classify_evolution(first + second) == "converging"

    def test_formulaic(self):
        # Second half is very low diversity (< 0.15)
        first = [f"msg_{i}" for i in range(10)]
        second = ["add 1"] * 10  # all same template → diversity 0.1
        assert classify_evolution(first + second) == "formulaic"

    def test_too_short(self):
        assert classify_evolution(["a", "b"]) == "stable"

    def test_single_message(self):
        assert classify_evolution(["only"]) == "stable"

    def test_empty(self):
        assert classify_evolution([]) == "stable"

    def test_formulaic_overrides_converging(self):
        # Second half diversity < 0.15 triggers formulaic regardless
        first = [f"unique_msg_{i}" for i in range(10)]
        second = ["commit 1"] * 10  # all same template → diversity = 0.1
        assert classify_evolution(first + second) == "formulaic"


# ===========================================================================
# evolution_report — 5 tests
# ===========================================================================

class TestEvolutionReport:
    def test_basic_report(self):
        msgs = [f"commit {i}" for i in range(20)]
        rpt = evolution_report(msgs)
        assert rpt["total"] == 20
        assert rpt["evolution"] == "formulaic"
        assert isinstance(rpt["diversity"], float)
        assert isinstance(rpt["growth_rate"], float)
        assert isinstance(rpt["summary"], str)

    def test_top_templates_present(self):
        msgs = ["add 1", "fix bug", "add 2", "add 3", "fix bug"]
        rpt = evolution_report(msgs)
        assert len(rpt["top_templates"]) <= 5
        assert len(rpt["top_templates"]) > 0

    def test_emergence_in_report(self):
        msgs = ["add 1", "add 2", "add 3", "fix error 1", "fix error 2", "fix error 3"]
        rpt = evolution_report(msgs)
        assert len(rpt["emergence"]) == 2

    def test_vocab_sizes_match_windows(self):
        msgs = ["a b", "c d", "e f", "g h"]
        rpt = evolution_report(msgs, window_size=2)
        assert len(rpt["vocab_sizes"]) == 2

    def test_empty_report(self):
        rpt = evolution_report([])
        assert rpt["total"] == 0
        assert rpt["diversity"] == 0.0
        assert rpt["evolution"] == "stable"
