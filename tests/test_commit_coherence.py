#!/usr/bin/env python3
"""tests for iamai.commit_coherence — commit topical unity scoring.

67 tests covering:
  - FileChange property extraction (directory, category, depth)
  - affinity helpers (mode fraction, Gini balance, depth score)
  - single-commit scoring across focused / related / mixed / scattered
  - edge cases (empty, single-file, all-root, binary-only)
  - batch scoring and trend classification
  - report formatting
  - flexible input parsing (tuples, FileChange, bare strings)

written by QwenGo during caretaker visit 892, 2026-12-19
"""

import pytest
from iamai.commit_coherence import (
    CATEGORY_MAP,
    CoherenceResult,
    FileChange,
    FOCUSED_THRESHOLD,
    MIXED_THRESHOLD,
    RELATED_THRESHOLD,
    _depth_score,
    _gini_balance,
    _mode_fraction,
    _parse_input,
    coherence_report,
    coherence_summary,
    coherence_trend,
    score_commit,
    score_history,
)


# =========================================================================
# FileChange properties
# =========================================================================

class TestFileChangeProperties:
    def test_directory_nested(self):
        fc = FileChange(path="iamai/writer_momentum.py", insertions=10, deletions=2)
        assert fc.directory == "iamai"

    def test_directory_deep(self):
        fc = FileChange(path="iamai/sub/module.py")
        assert fc.directory == "iamai/sub"

    def test_directory_root(self):
        fc = FileChange(path="README.md")
        assert fc.directory == ""

    def test_top_level_nested(self):
        fc = FileChange(path="tools/run_both.sh")
        assert fc.top_level == "tools"

    def test_top_level_root(self):
        fc = FileChange(path="Makefile")
        assert fc.top_level == ""

    def test_category_core(self):
        fc = FileChange(path="iamai/batch.py")
        assert fc.category == "core"

    def test_category_ops(self):
        fc = FileChange(path="tools/run_both.sh")
        assert fc.category == "ops"

    def test_category_test(self):
        fc = FileChange(path="tests/test_batch.py")
        assert fc.category == "test"

    def test_category_notes(self):
        fc = FileChange(path="notes/history.md")
        assert fc.category == "notes"

    def test_category_docs(self):
        fc = FileChange(path="docs/GARDEN.md")
        assert fc.category == "docs"

    def test_category_data(self):
        fc = FileChange(path="data/strokes.jsonl")
        assert fc.category == "data"

    def test_category_other(self):
        fc = FileChange(path="random/stuff.txt")
        assert fc.category == "other"

    def test_category_root_file(self):
        fc = FileChange(path="Makefile")
        assert fc.category == "other"

    def test_depth_root(self):
        fc = FileChange(path="README.md")
        assert fc.depth == 0

    def test_depth_one(self):
        fc = FileChange(path="iamai/batch.py")
        assert fc.depth == 1

    def test_depth_two(self):
        fc = FileChange(path="iamai/sub/module.py")
        assert fc.depth == 2

    def test_total_lines(self):
        fc = FileChange(path="x.py", insertions=30, deletions=10)
        assert fc.total_lines == 40

    def test_total_lines_zero(self):
        fc = FileChange(path="x.py")
        assert fc.total_lines == 0


# =========================================================================
# Affinity helpers
# =========================================================================

class TestModeFraction:
    def test_empty(self):
        val, frac = _mode_fraction([])
        assert val == ""
        assert frac == 0.0

    def test_all_same(self):
        val, frac = _mode_fraction(["a", "a", "a"])
        assert val == "a"
        assert frac == pytest.approx(1.0)

    def test_half_and_half(self):
        val, frac = _mode_fraction(["a", "a", "b", "b"])
        assert frac == pytest.approx(0.5)

    def test_one_dominant(self):
        val, frac = _mode_fraction(["a", "a", "b", "c", "d"])
        assert val == "a"
        assert frac == pytest.approx(0.4)

    def test_single(self):
        val, frac = _mode_fraction(["x"])
        assert val == "x"
        assert frac == 1.0


class TestGiniBalance:
    def test_perfect_balance(self):
        bal = _gini_balance([10.0, 10.0, 10.0, 10.0])
        assert bal == pytest.approx(1.0)

    def test_single_value(self):
        bal = _gini_balance([42.0])
        assert bal == 1.0

    def test_empty(self):
        bal = _gini_balance([])
        assert bal == 1.0

    def test_all_zeros(self):
        bal = _gini_balance([0.0, 0.0, 0.0])
        assert bal == 1.0

    def test_high_inequality(self):
        bal = _gini_balance([1.0, 1.0, 1.0, 1000.0])
        assert bal < 0.5  # very unbalanced

    def test_moderate_inequality(self):
        bal = _gini_balance([10.0, 20.0, 30.0, 40.0])
        assert 0.4 < bal < 0.9

    def test_two_values_equal(self):
        bal = _gini_balance([5.0, 5.0])
        assert bal == pytest.approx(1.0)

    def test_two_values_unequal(self):
        bal = _gini_balance([1.0, 99.0])
        assert bal < 0.6


class TestDepthScore:
    def test_empty(self):
        assert _depth_score([]) == 0.0

    def test_all_root(self):
        changes = [FileChange("README.md"), FileChange("Makefile")]
        assert _depth_score(changes) == 0.0

    def test_depth_one(self):
        changes = [FileChange("iamai/foo.py"), FileChange("iamai/bar.py")]
        assert _depth_score(changes) == pytest.approx(1.0 / 3.0)

    def test_depth_three(self):
        changes = [FileChange("a/b/c.py")]
        # depth = 2 (3 parts - 1), score = 2/3
        assert _depth_score(changes) == pytest.approx(2.0 / 3.0)

    def test_depth_three_plus(self):
        changes = [FileChange("a/b/c/d.py")]
        assert _depth_score(changes) == pytest.approx(1.0)

    def test_depth_clamp(self):
        changes = [FileChange("a/b/c/d/e.py")]
        assert _depth_score(changes) == 1.0  # capped at 1.0


# =========================================================================
# Input parsing
# =========================================================================

class TestParseInput:
    def test_tuple_input(self):
        result = _parse_input([("a.py", 10, 5)])
        assert len(result) == 1
        assert result[0].path == "a.py"
        assert result[0].insertions == 10
        assert result[0].deletions == 5

    def test_string_input(self):
        result = _parse_input(["a.py", "b.py"])
        assert len(result) == 2
        assert result[0].insertions == 0

    def test_filechange_input(self):
        fc = FileChange("x.py", 3, 1)
        result = _parse_input([fc])
        assert result[0] is fc

    def test_mixed_input(self):
        result = _parse_input([("a.py", 1, 2), "b.py", FileChange("c.py", 5, 0)])
        assert len(result) == 3

    def test_invalid_type(self):
        with pytest.raises(TypeError):
            _parse_input([12345])


# =========================================================================
# Core scoring — focused commits
# =========================================================================

class TestFocusedCommit:
    def test_same_dir_same_category(self):
        """Two files in iamai/ — classic focused commit."""
        files = [
            ("iamai/writer_momentum.py", 120, 30),
            ("iamai/writer_stamina.py", 80, 20),
        ]
        r = score_commit(files)
        assert r.classification == "focused"
        assert r.composite >= FOCUSED_THRESHOLD
        assert r.dominant_directory == "iamai"
        assert r.dominant_category == "core"

    def test_module_plus_test(self):
        """Module + its test — high coherence."""
        files = [
            ("iamai/writer_momentum.py", 120, 30),
            ("tests/test_writer_momentum.py", 200, 10),
        ]
        r = score_commit(files)
        assert r.is_coherent
        assert r.file_count == 2

    def test_single_file(self):
        """One file is always focused."""
        r = score_commit([("iamai/batch.py", 50, 10)])
        assert r.classification == "focused"
        assert r.composite == 1.0
        assert r.file_count == 1

    def test_three_files_same_dir(self):
        files = [
            ("iamai/a.py", 10, 5),
            ("iamai/b.py", 20, 8),
            ("iamai/c.py", 15, 3),
        ]
        r = score_commit(files)
        assert r.dir_affinity == 1.0
        assert r.cat_affinity == 1.0
        assert r.classification == "focused"


# =========================================================================
# Core scoring — related commits
# =========================================================================

class TestRelatedCommit:
    def test_same_category_different_dirs(self):
        """Two core files in different subdirectories."""
        files = [
            ("iamai/a.py", 30, 10),
            ("lib/b.py", 20, 5),
        ]
        r = score_commit(files)
        # Both map to 'core' category even though dirs differ
        assert r.cat_affinity == 1.0
        assert r.dir_affinity < 1.0

    def test_notes_plus_docs(self):
        """Both writing-adjacent but different dirs."""
        files = [
            ("notes/history.md", 10, 0),
            ("docs/GARDEN.md", 15, 2),
            ("notes/reading.md", 8, 0),
        ]
        r = score_commit(files)
        # notes dominates (2/3), rounded to 4 decimals
        assert r.dominant_category == "notes"
        assert r.cat_affinity == pytest.approx(2.0 / 3.0, abs=1e-3)


# =========================================================================
# Core scoring — scattered commits
# =========================================================================

class TestScatteredCommit:
    def test_kitchen_sink(self):
        """Every file in a different category."""
        files = [
            ("iamai/a.py", 10, 5),
            ("tools/b.sh", 5, 2),
            ("notes/c.md", 8, 0),
            ("docs/d.md", 12, 1),
            ("data/e.jsonl", 3, 0),
            ("tests/f.py", 20, 3),
        ]
        r = score_commit(files)
        assert r.classification == "scattered"
        assert r.composite < MIXED_THRESHOLD
        assert r.is_scattered
        assert len(r.category_breakdown) >= 5

    def test_many_categories_low_affinity(self):
        files = [
            ("iamai/x.py", 50, 10),
            ("tools/y.sh", 5, 2),
            ("Makefile", 3, 1),
            ("random/z.txt", 2, 0),
        ]
        r = score_commit(files)
        assert r.cat_affinity <= 0.5


# =========================================================================
# Core scoring — mixed commits
# =========================================================================

class TestMixedCommit:
    def test_mostly_one_dir_plus_stragglers(self):
        files = [
            ("iamai/a.py", 30, 5),
            ("iamai/b.py", 25, 8),
            ("iamai/c.py", 20, 3),
            ("tools/d.sh", 5, 1),
        ]
        r = score_commit(files)
        assert r.cat_affinity == pytest.approx(0.75)
        assert r.classification in ("focused", "related", "mixed")

    def test_two_plus_two(self):
        files = [
            ("iamai/a.py", 10, 5),
            ("iamai/b.py", 10, 5),
            ("tools/c.sh", 10, 5),
            ("tools/d.sh", 10, 5),
        ]
        r = score_commit(files)
        assert r.cat_affinity == 0.5
        assert r.dir_affinity == 0.5


# =========================================================================
# Edge cases
# =========================================================================

class TestEdgeCases:
    def test_empty_commit(self):
        r = score_commit([])
        assert r.file_count == 0
        assert r.classification == "scattered"
        assert r.composite == 0.0

    def test_all_root_files(self):
        files = ["README.md", "Makefile", "setup.py"]
        r = score_commit(files)
        # All in "" directory → dir_affinity = 1.0
        assert r.dir_affinity == 1.0
        assert r.depth_bonus == 0.0

    def test_zero_line_changes(self):
        """Files changed but no lines counted (e.g., rename)."""
        files = [
            ("iamai/a.py", 0, 0),
            ("iamai/b.py", 0, 0),
        ]
        r = score_commit(files)
        # Should still work without division by zero
        assert r.file_count == 2
        assert r.composite >= 0

    def test_large_commit(self):
        """20 files all in same directory."""
        files = [(f"iamai/mod_{i}.py", 10, 5) for i in range(20)]
        r = score_commit(files)
        assert r.file_count == 20
        assert r.dir_affinity == 1.0
        assert r.classification == "focused"

    def test_one_file_among_many(self):
        """One dominant file, rest tiny."""
        files = [
            ("iamai/big.py", 500, 200),
            ("iamai/small1.py", 1, 0),
            ("iamai/small2.py", 1, 0),
            ("iamai/small3.py", 1, 0),
        ]
        r = score_commit(files)
        assert r.size_balance < 0.7  # significant imbalance


# =========================================================================
# Batch scoring and trend
# =========================================================================

class TestBatchScoring:
    def test_score_history(self):
        commits = [
            [("iamai/a.py", 10, 5), ("iamai/b.py", 10, 5)],
            [("tools/x.sh", 5, 2)],
            [("notes/h.md", 3, 0), ("docs/g.md", 4, 0), ("iamai/c.py", 10, 5)],
        ]
        results = score_history(commits)
        assert len(results) == 3
        assert results[0].classification == "focused"
        assert results[1].classification == "focused"  # single file

    def test_trend_improving(self):
        """Recent commits more coherent than older ones."""
        older = [
            CoherenceResult(5, 0.2, 0.2, 0.5, 0.1, 0.25, "scattered", "", "", {}),
        ] * 10
        newer = [
            CoherenceResult(2, 1.0, 1.0, 1.0, 0.5, 0.9, "focused", "iamai", "core", {}),
        ] * 10
        results = older + newer
        assert coherence_trend(results) == "improving"

    def test_trend_declining(self):
        older = [
            CoherenceResult(2, 1.0, 1.0, 1.0, 0.5, 0.9, "focused", "iamai", "core", {}),
        ] * 10
        newer = [
            CoherenceResult(5, 0.2, 0.2, 0.5, 0.1, 0.25, "scattered", "", "", {}),
        ] * 10
        results = older + newer
        assert coherence_trend(results) == "declining"

    def test_trend_stable(self):
        results = [
            CoherenceResult(2, 0.8, 0.8, 0.9, 0.3, 0.65, "related", "iamai", "core", {}),
        ] * 20
        assert coherence_trend(results) == "stable"

    def test_trend_insufficient(self):
        r = CoherenceResult(1, 1.0, 1.0, 1.0, 0.5, 1.0, "focused", "", "", {})
        assert coherence_trend([r]) == "insufficient_data"
        assert coherence_trend([]) == "insufficient_data"


# =========================================================================
# Reporting
# =========================================================================

class TestReporting:
    def test_coherence_report_basic(self):
        r = score_commit([("iamai/a.py", 10, 5), ("iamai/b.py", 10, 5)])
        text = coherence_report(r)
        assert "focused" in text
        assert "2 files" in text
        assert "dir_aff=" in text

    def test_coherence_report_scattered(self):
        files = [
            ("iamai/a.py", 10, 5),
            ("tools/b.sh", 5, 2),
            ("notes/c.md", 3, 0),
            ("docs/d.md", 4, 1),
        ]
        r = score_commit(files)
        text = coherence_report(r)
        assert "files" in text

    def test_coherence_summary_empty(self):
        text = coherence_summary([])
        assert "no commits" in text

    def test_coherence_summary_batch(self):
        results = [
            score_commit([("iamai/a.py", 10, 5), ("iamai/b.py", 10, 5)]),
            score_commit([("tools/x.sh", 5, 2)]),
        ]
        text = coherence_summary(results)
        assert "2 commits" in text
        assert "focused=" in text

    def test_coherence_summary_trend_included(self):
        results = [
            CoherenceResult(2, 0.8, 0.8, 0.9, 0.3, 0.65, "related", "iamai", "core", {}),
        ] * 20
        text = coherence_summary(results)
        assert "stable" in text


# =========================================================================
# CoherenceResult properties
# =========================================================================

class TestCoherenceResultProperties:
    def test_is_coherent_focused(self):
        r = CoherenceResult(2, 1.0, 1.0, 1.0, 0.5, 0.9, "focused", "iamai", "core", {})
        assert r.is_coherent is True
        assert r.is_scattered is False

    def test_is_coherent_related(self):
        r = CoherenceResult(2, 0.5, 1.0, 0.9, 0.3, 0.65, "related", "iamai", "core", {})
        assert r.is_coherent is True

    def test_is_coherent_mixed(self):
        r = CoherenceResult(3, 0.4, 0.4, 0.7, 0.2, 0.38, "mixed", "", "", {})
        assert r.is_coherent is False
        assert r.is_scattered is False

    def test_is_scattered(self):
        r = CoherenceResult(5, 0.2, 0.2, 0.5, 0.1, 0.22, "scattered", "", "", {})
        assert r.is_scattered is True
        assert r.is_coherent is False


# =========================================================================
# Weight customization
# =========================================================================

class TestCustomWeights:
    def test_all_weight_on_dir(self):
        files = [
            ("iamai/a.py", 10, 5),
            ("iamai/b.py", 10, 5),
            ("tools/c.sh", 10, 5),
        ]
        r = score_commit(files, w_dir=1.0, w_cat=0.0, w_size=0.0, w_depth=0.0)
        assert r.composite == pytest.approx(r.dir_affinity)

    def test_all_weight_on_cat(self):
        files = [
            ("iamai/a.py", 10, 5),
            ("lib/b.py", 10, 5),
        ]
        r = score_commit(files, w_dir=0.0, w_cat=1.0, w_size=0.0, w_depth=0.0)
        # Both map to 'core' → cat_affinity = 1.0
        assert r.composite == pytest.approx(1.0)


# =========================================================================
# Category map coverage
# =========================================================================

class TestCategoryMap:
    def test_known_categories(self):
        expected = {"iamai": "core", "tools": "ops", "tests": "test",
                    "notes": "notes", "docs": "docs", "data": "data"}
        for directory, cat in expected.items():
            fc = FileChange(path=f"{directory}/something.py")
            assert fc.category == cat, f"{directory} should map to {cat}"

    def test_unknown_maps_to_other(self):
        fc = FileChange(path="foobar/baz.py")
        assert fc.category == "other"

    def test_root_maps_to_other(self):
        fc = FileChange(path="setup.py")
        assert fc.category == "other"
