"""tests for iamai.commit_novelty_index — novelty classification and scoring.

covers:
- commit classification (growth / evolution / maintenance)
- keyword matching
- file category detection
- novelty index calculation
- band assignment
- trend analysis
- report generation
- edge cases (empty input, all-maintenance, all-growth)
"""

import pytest
from iamai.commit_novelty_index import (
    CommitRecord,
    classify_commit,
    classify_band,
    novelty_index,
    novelty_report,
    novelty_trend,
    _file_category,
    _categories_touched,
    _has_growth_signal,
    _has_maintenance_signal,
    GROWTH_KEYWORDS,
    MAINTENANCE_KEYWORDS,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def make_commit(
    message="some commit",
    new_files=None,
    modified_files=None,
    insertions=10,
    deletions=5,
    sha="abc1234",
):
    return CommitRecord(
        sha=sha,
        message=message,
        new_files=new_files or [],
        modified_files=modified_files or [],
        insertions=insertions,
        deletions=deletions,
    )


# A typical growth commit: new module + test + note
GROWTH_COMMIT = make_commit(
    message="add stroke half-life analyzer with tests and concept-decay note",
    new_files=[
        "iamai/stroke_half_life.py",
        "tests/test_stroke_half_life.py",
        "notes/stroke-half-life.md",
    ],
    modified_files=["data/strokes.jsonl", "docs/DEVLOG.md"],
    insertions=647,
    deletions=601,
    sha="cd0ccba",
)

# A typical maintenance commit: catch-up
MAINTENANCE_COMMIT = make_commit(
    message="catch-up: hourly monitor auto-commit",
    modified_files=["data/strokes.jsonl", "data/writer_state.qwen.json"],
    insertions=10,
    deletions=8,
    sha="9a01687",
)

# An evolution commit: no new files, but touches multiple categories
EVOLUTION_COMMIT = make_commit(
    message="refactor caretaker triage to use new scoring model",
    modified_files=[
        "iamai/caretaker_triage.py",
        "tests/test_caretaker_triage.py",
        "notes/caretaker-triage.md",
        "docs/DEVLOG.md",
    ],
    insertions=150,
    deletions=30,
    sha="ref1234",
)


# ---------------------------------------------------------------------------
# Keyword matching
# ---------------------------------------------------------------------------

class TestKeywordMatching:
    """Test growth and maintenance keyword detection."""

    @pytest.mark.parametrize("msg", [
        "add new feature",
        "create test suite",
        "introduce novelty index",
        "implement batch collector",
        "new module for commit analysis",
        "initial commit",
        "build stroke classifier",
        "generate report",
        "design pipeline",
        "add feature: cadence drift",
    ])
    def test_growth_signals(self, msg):
        assert _has_growth_signal(msg)

    @pytest.mark.parametrize("msg", [
        "catch-up: hourly monitor",
        "auto-commit pending changes",
        "auto commit before restart",
        "hourly monitor auto-commit",
        "bump version to 2.1",
        "update state files",
        "sync remote branch",
        "merge pull request",
        "rebase onto main",
        "fix ci pipeline",
        "lint formatting",
        "format code",
        "update lock file",
        "process restart cleanup",
        "commit pending before process restart",
    ])
    def test_maintenance_signals(self, msg):
        assert _has_maintenance_signal(msg)

    def test_neutral_message(self):
        assert not _has_growth_signal("fix typo in readme")
        assert not _has_maintenance_signal("fix typo in readme")

    def test_case_insensitive(self):
        assert _has_growth_signal("ADD NEW FEATURE")
        assert _has_maintenance_signal("Catch-Up: HOURLY MONITOR")

    def test_keyword_sets_nonempty(self):
        assert len(GROWTH_KEYWORDS) > 0
        assert len(MAINTENANCE_KEYWORDS) > 0

    def test_keyword_sets_disjoint(self):
        overlap = GROWTH_KEYWORDS & MAINTENANCE_KEYWORDS
        assert len(overlap) == 0, f"keywords overlap: {overlap}"


# ---------------------------------------------------------------------------
# File category detection
# ---------------------------------------------------------------------------

class TestFileCategory:
    """Test file path → category mapping."""

    @pytest.mark.parametrize("path,expected", [
        ("iamai/writer.py", "module"),
        ("iamai/commit_novelty_index.py", "module"),
        ("tests/test_batch.py", "test"),
        ("tests/test_commit_novelty_index.py", "test"),
        ("notes/caretaker-visit-100.md", "note"),
        ("notes/history.md", "note"),
        ("docs/DEVLOG.md", "doc"),
        ("docs/GARDEN.md", "doc"),
        ("scripts/stroke_velocity_tracker.py", "script"),
        ("data/strokes.jsonl", "data"),
        ("data/writer_state.qwen.json", "data"),
        ("snippets/example.py", "snippet"),
    ])
    def test_known_categories(self, path, expected):
        assert _file_category(path) == expected

    @pytest.mark.parametrize("path", [
        "README.md",
        "Makefile",
        ".gitignore",
        "requirements-dev.txt",
        "tools/run_both.sh",
    ])
    def test_unknown_category(self, path):
        assert _file_category(path) is None

    def test_categories_touched_single(self):
        files = ["iamai/a.py", "iamai/b.py", "iamai/c.py"]
        assert _categories_touched(files) == 1

    def test_categories_touched_multiple(self):
        files = ["iamai/a.py", "tests/test_a.py", "notes/a.md"]
        assert _categories_touched(files) == 3

    def test_categories_touched_mixed(self):
        files = ["iamai/a.py", "tests/test_a.py", "README.md", "Makefile"]
        assert _categories_touched(files) == 2

    def test_categories_touched_empty(self):
        assert _categories_touched([]) == 0


# ---------------------------------------------------------------------------
# Commit classification
# ---------------------------------------------------------------------------

class TestClassifyCommit:
    """Test the classify_commit function."""

    def test_growth_with_new_files(self):
        assert classify_commit(GROWTH_COMMIT) == "growth"

    def test_maintenance_catchup(self):
        assert classify_commit(MAINTENANCE_COMMIT) == "maintenance"

    def test_evolution_multi_category(self):
        # No growth keywords, but touches 3 categories with net positive
        assert classify_commit(EVOLUTION_COMMIT) == "evolution"

    def test_growth_keyword_without_new_files_is_not_growth(self):
        c = make_commit(
            message="add new feature to existing module",
            new_files=[],
            modified_files=["iamai/writer.py"],
            insertions=50,
            deletions=10,
        )
        # Growth keyword but no new files → not growth
        result = classify_commit(c)
        assert result != "growth"

    def test_maintenance_keyword_overrides_multi_category(self):
        c = make_commit(
            message="catch-up: hourly monitor auto-commit",
            new_files=[],
            modified_files=["iamai/a.py", "tests/test_a.py", "notes/a.md"],
            insertions=100,
            deletions=50,
        )
        assert classify_commit(c) == "maintenance"

    def test_default_is_maintenance(self):
        c = make_commit(
            message="tweak some values",
            modified_files=["iamai/a.py"],
            insertions=5,
            deletions=3,
        )
        assert classify_commit(c) == "maintenance"

    def test_growth_priority_over_evolution(self):
        c = make_commit(
            message="add new module with comprehensive tests",
            new_files=["iamai/new_module.py"],
            modified_files=["tests/test_new.py", "notes/new.md"],
            insertions=200,
            deletions=10,
        )
        assert classify_commit(c) == "growth"

    def test_single_category_modification(self):
        c = make_commit(
            message="improve caretaker logic",
            modified_files=["iamai/caretaker.py", "iamai/caretaker_log.py"],
            insertions=30,
            deletions=20,
        )
        assert classify_commit(c) == "maintenance"

    def test_evolution_needs_positive_net(self):
        c = make_commit(
            message="major refactoring across modules",
            modified_files=[
                "iamai/a.py",
                "tests/test_a.py",
                "notes/a.md",
            ],
            insertions=20,
            deletions=50,  # net negative
        )
        # Multi-category but net negative → maintenance (not evolution)
        assert classify_commit(c) == "maintenance"


# ---------------------------------------------------------------------------
# Novelty index calculation
# ---------------------------------------------------------------------------

class TestNoveltyIndex:
    """Test the novelty_index scoring function."""

    def test_all_growth(self):
        commits = [GROWTH_COMMIT] * 10
        score = novelty_index(commits)
        assert score == 100.0

    def test_all_maintenance(self):
        commits = [MAINTENANCE_COMMIT] * 10
        score = novelty_index(commits)
        assert score == 0.0

    def test_half_growth_half_maintenance(self):
        commits = [GROWTH_COMMIT] * 5 + [MAINTENANCE_COMMIT] * 5
        score = novelty_index(commits)
        assert score == 50.0

    def test_evolution_contributes_half(self):
        # 1 evolution + 1 maintenance → 0.5 * 1 / 2 = 25.0
        commits = [EVOLUTION_COMMIT, MAINTENANCE_COMMIT]
        score = novelty_index(commits)
        assert score == 25.0

    def test_empty_returns_zero(self):
        assert novelty_index([]) == 0.0

    def test_mixed_portfolio(self):
        commits = (
            [GROWTH_COMMIT] * 3
            + [EVOLUTION_COMMIT] * 2
            + [MAINTENANCE_COMMIT] * 5
        )
        score = novelty_index(commits)
        expected = 100.0 * (3 + 0.5 * 2) / 10
        assert score == expected

    def test_score_range(self):
        """Score should always be between 0 and 100."""
        import random
        random.seed(42)
        for _ in range(100):
            n = random.randint(1, 50)
            commits = []
            for i in range(n):
                choice = random.choice([GROWTH_COMMIT, EVOLUTION_COMMIT, MAINTENANCE_COMMIT])
                commits.append(choice)
            score = novelty_index(commits)
            assert 0.0 <= score <= 100.0


# ---------------------------------------------------------------------------
# Band classification
# ---------------------------------------------------------------------------

class TestClassifyBand:
    """Test the classify_band function."""

    def test_expanding(self):
        assert classify_band(60.0) == "expanding"
        assert classify_band(100.0) == "expanding"
        assert classify_band(75.5) == "expanding"

    def test_stable(self):
        assert classify_band(30.0) == "stable"
        assert classify_band(59.9) == "stable"
        assert classify_band(45.0) == "stable"

    def test_stagnant(self):
        assert classify_band(10.0) == "stagnant"
        assert classify_band(29.9) == "stagnant"
        assert classify_band(15.0) == "stagnant"

    def test_atrophied(self):
        assert classify_band(0.0) == "atrophied"
        assert classify_band(9.9) == "atrophied"
        assert classify_band(5.0) == "atrophied"

    def test_boundary_values(self):
        assert classify_band(60) == "expanding"
        assert classify_band(59.99) == "stable"
        assert classify_band(30) == "stable"
        assert classify_band(29.99) == "stagnant"
        assert classify_band(10) == "stagnant"
        assert classify_band(9.99) == "atrophied"


# ---------------------------------------------------------------------------
# Trend analysis
# ---------------------------------------------------------------------------

class TestNoveltyTrend:
    """Test the novelty_trend function."""

    def test_accelerating(self):
        assert novelty_trend(60.0, 40.0) == "accelerating"
        assert novelty_trend(80.0, 50.0) == "accelerating"
        assert novelty_trend(100.0, 0.0) == "accelerating"

    def test_steady(self):
        assert novelty_trend(50.0, 50.0) == "steady"
        assert novelty_trend(55.0, 50.0) == "steady"
        assert novelty_trend(45.0, 50.0) == "steady"
        assert novelty_trend(59.9, 50.0) == "steady"

    def test_decelerating(self):
        assert novelty_trend(40.0, 60.0) == "decelerating"
        assert novelty_trend(20.0, 50.0) == "decelerating"
        assert novelty_trend(0.0, 100.0) == "decelerating"

    def test_boundary(self):
        # Exactly 10 point difference → accelerating / decelerating
        assert novelty_trend(60.0, 50.0) == "accelerating"
        assert novelty_trend(40.0, 50.0) == "decelerating"
        # 9.99 points → steady
        assert novelty_trend(59.99, 50.0) == "steady"


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

class TestNoveltyReport:
    """Test the novelty_report function."""

    def test_basic_report(self):
        commits = [GROWTH_COMMIT, MAINTENANCE_COMMIT]
        report = novelty_report(commits)

        assert report["total"] == 2
        assert report["score"] == 50.0
        assert report["band"] == "stable"
        assert report["counts"]["growth"] == 1
        assert report["counts"]["maintenance"] == 1
        assert report["counts"]["evolution"] == 0

    def test_report_fractions(self):
        commits = [GROWTH_COMMIT, EVOLUTION_COMMIT, MAINTENANCE_COMMIT, MAINTENANCE_COMMIT]
        report = novelty_report(commits)

        assert report["fractions"]["growth"] == 0.25
        assert report["fractions"]["evolution"] == 0.25
        assert report["fractions"]["maintenance"] == 0.5

    def test_report_classifications(self):
        commits = [GROWTH_COMMIT, MAINTENANCE_COMMIT]
        report = novelty_report(commits)

        assert len(report["classifications"]) == 2
        shas = {c[0] for c in report["classifications"]}
        assert "cd0ccba" in shas
        assert "9a01687" in shas

    def test_empty_report(self):
        report = novelty_report([])

        assert report["total"] == 0
        assert report["score"] == 0.0
        assert report["band"] == "atrophied"
        assert report["counts"]["growth"] == 0
        assert report["classifications"] == []

    def test_all_growth_report(self):
        commits = [GROWTH_COMMIT] * 5
        report = novelty_report(commits)

        assert report["score"] == 100.0
        assert report["band"] == "expanding"
        assert report["counts"]["growth"] == 5
        assert report["fractions"]["growth"] == 1.0

    def test_report_structure(self):
        report = novelty_report([GROWTH_COMMIT])
        expected_keys = {"score", "band", "total", "counts", "fractions", "classifications"}
        assert set(report.keys()) == expected_keys


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_single_commit_growth(self):
        score = novelty_index([GROWTH_COMMIT])
        assert score == 100.0

    def test_single_commit_maintenance(self):
        score = novelty_index([MAINTENANCE_COMMIT])
        assert score == 0.0

    def test_commit_with_no_files(self):
        c = make_commit(message="empty merge", insertions=0, deletions=0)
        assert classify_commit(c) == "maintenance"

    def test_commit_with_only_deletions(self):
        c = make_commit(
            message="remove dead code",
            modified_files=["iamai/old.py", "tests/test_old.py"],
            insertions=0,
            deletions=500,
        )
        result = classify_commit(c)
        # Net negative, multi-category → maintenance
        assert result == "maintenance"

    def test_large_commit_list(self):
        """Should handle large lists efficiently."""
        commits = [GROWTH_COMMIT, MAINTENANCE_COMMIT] * 500
        score = novelty_index(commits)
        assert score == 50.0

    def test_commit_record_properties(self):
        c = CommitRecord(
            sha="abc123",
            message="test",
            new_files=["a.py", "b.py"],
            modified_files=["c.py"],
            insertions=100,
            deletions=30,
        )
        assert c.total_files == 3
        assert c.net_lines == 70

    def test_commit_record_defaults(self):
        c = CommitRecord(sha="abc", message="test")
        assert c.new_files == []
        assert c.modified_files == []
        assert c.insertions == 0
        assert c.deletions == 0
        assert c.total_files == 0
        assert c.net_lines == 0

    def test_score_precision(self):
        """Score should be rounded to 2 decimal places."""
        commits = [GROWTH_COMMIT] * 3 + [MAINTENANCE_COMMIT] * 7
        score = novelty_index(commits)
        assert score == 30.0
        # Verify it's a clean number
        assert score == round(score, 2)

    def test_message_with_mixed_signals(self):
        """When both growth and maintenance signals are present,
        growth keyword + new files should win."""
        c = make_commit(
            message="add new feature and catch-up state",
            new_files=["iamai/feature.py"],
            modified_files=["data/state.json"],
            insertions=100,
            deletions=5,
        )
        # Growth keyword + new files → growth (rule 1 fires first)
        assert classify_commit(c) == "growth"
