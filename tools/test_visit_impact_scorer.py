"""
Tests for visit_impact_scorer module.

Covers: visit extraction, window measurement, impact scoring,
composite computation, band classification, edge cases, and reporting.
"""

import json
import math
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, MagicMock

from visit_impact_scorer import (
    VisitRecord,
    WindowMetrics,
    ImpactScore,
    VisitImpactScorer,
    classify_band,
    _extract_visit_number,
    _tokenize,
    _parse_stat_number,
    _compute_composite,
    BAND_THRESHOLDS,
)


# ---------------------------------------------------------------------------
# WindowMetrics tests
# ---------------------------------------------------------------------------

class TestWindowMetrics(unittest.TestCase):
    """Tests for WindowMetrics data class and its computed properties."""

    def test_empty_metrics(self):
        m = WindowMetrics()
        self.assertEqual(m.commit_count, 0)
        self.assertEqual(m.stroke_count, 0)
        self.assertEqual(m.stall_count, 0)
        self.assertAlmostEqual(m.commit_entropy, 0.0)
        self.assertAlmostEqual(m.productivity_index, 0.0)

    def test_productivity_index_weights(self):
        m = WindowMetrics(stroke_count=10, commit_count=4)
        # 10 * 1.0 + 4 * 0.5 = 12.0
        self.assertAlmostEqual(m.productivity_index, 12.0)

    def test_productivity_index_strokes_only(self):
        m = WindowMetrics(stroke_count=5)
        self.assertAlmostEqual(m.productivity_index, 5.0)

    def test_productivity_index_commits_only(self):
        m = WindowMetrics(commit_count=8)
        self.assertAlmostEqual(m.productivity_index, 4.0)

    def test_commit_entropy_zero_unique(self):
        m = WindowMetrics(unique_commit_tokens=0, total_commit_tokens=0)
        self.assertAlmostEqual(m.commit_entropy, 0.0)

    def test_commit_entropy_one_unique(self):
        m = WindowMetrics(unique_commit_tokens=1, total_commit_tokens=5)
        self.assertAlmostEqual(m.commit_entropy, 0.0)

    def test_commit_entropy_multiple_unique(self):
        m = WindowMetrics(unique_commit_tokens=8, total_commit_tokens=20)
        expected = -8 * (1.0 / 8) * math.log2(1.0 / 8)
        self.assertAlmostEqual(m.commit_entropy, expected, places=3)

    def test_as_dict_keys(self):
        m = WindowMetrics(commit_count=3, stroke_count=7)
        d = m.as_dict()
        expected_keys = {
            "commit_count", "stroke_count", "stall_count",
            "unique_commit_tokens", "total_commit_tokens",
            "bytes_changed", "productivity_index", "commit_entropy",
        }
        self.assertEqual(set(d.keys()), expected_keys)

    def test_as_dict_values_rounded(self):
        m = WindowMetrics(
            commit_count=3, stroke_count=7,
            unique_commit_tokens=10, total_commit_tokens=30,
        )
        d = m.as_dict()
        self.assertEqual(d["commit_count"], 3)
        self.assertEqual(d["stroke_count"], 7)
        # productivity_index should be rounded to 2 decimals
        self.assertEqual(d["productivity_index"], 8.5)


# ---------------------------------------------------------------------------
# Band classification tests
# ---------------------------------------------------------------------------

class TestClassifyBand(unittest.TestCase):
    """Tests for the classify_band function."""

    def test_transformative(self):
        self.assertEqual(classify_band(2.0), "transformative")
        self.assertEqual(classify_band(1.5), "transformative")
        self.assertEqual(classify_band(1.51), "transformative")

    def test_helpful(self):
        self.assertEqual(classify_band(1.1), "helpful")
        self.assertEqual(classify_band(1.3), "helpful")
        self.assertEqual(classify_band(1.49), "helpful")

    def test_neutral(self):
        self.assertEqual(classify_band(0.9), "neutral")
        self.assertEqual(classify_band(1.0), "neutral")
        self.assertEqual(classify_band(1.09), "neutral")

    def test_noise(self):
        self.assertEqual(classify_band(0.5), "noise")
        self.assertEqual(classify_band(0.89), "noise")
        self.assertEqual(classify_band(0.0), "noise")

    def test_boundary_values(self):
        # Exactly at threshold boundaries
        self.assertEqual(classify_band(1.5), "transformative")
        self.assertEqual(classify_band(1.1), "helpful")
        self.assertEqual(classify_band(0.9), "neutral")

    def test_very_high_score(self):
        self.assertEqual(classify_band(10.0), "transformative")

    def test_negative_like_score(self):
        # Shouldn't happen in practice, but be safe
        self.assertEqual(classify_band(-1.0), "noise")


# ---------------------------------------------------------------------------
# Visit number extraction tests
# ---------------------------------------------------------------------------

class TestExtractVisitNumber(unittest.TestCase):
    """Tests for _extract_visit_number helper."""

    def test_standard_format(self):
        self.assertEqual(
            _extract_visit_number("caretaker visit 845: add module"), 845
        )

    def test_no_colon(self):
        self.assertEqual(
            _extract_visit_number("caretaker visit 845 add module"), 845
        )

    def test_visit_only(self):
        self.assertEqual(
            _extract_visit_number("visit 42: some note"), 42
        )

    def test_visit_hyphen(self):
        self.assertEqual(
            _extract_visit_number("visit-123: note"), 123
        )

    def test_large_number(self):
        self.assertEqual(
            _extract_visit_number("caretaker visit 9999: test"), 9999
        )

    def test_no_visit_number(self):
        self.assertIsNone(
            _extract_visit_number("catch-up: commit pending changes")
        )

    def test_empty_string(self):
        self.assertIsNone(_extract_visit_number(""))

    def test_case_insensitive(self):
        self.assertEqual(
            _extract_visit_number("Caretaker Visit 100: foo"), 100
        )

    def test_visit_with_extra_text(self):
        msg = "caretaker visit 845: add commit_message_entropy module with 48 tests"
        self.assertEqual(_extract_visit_number(msg), 845)


# ---------------------------------------------------------------------------
# Tokenizer tests
# ---------------------------------------------------------------------------

class TestTokenize(unittest.TestCase):
    """Tests for the _tokenize helper."""

    def test_basic_split(self):
        tokens = _tokenize("add process resilience module")
        # "process", "add", "module" are stop words; only "resilience" remains
        self.assertIn("resilience", tokens)

    def test_underscore_split(self):
        tokens = _tokenize("detect stall_recovery drift pattern")
        # "add", "process" are stop words; "stall", "recovery", "drift", "pattern" remain
        self.assertIn("stall", tokens)
        self.assertIn("recovery", tokens)

    def test_hyphen_split(self):
        tokens = _tokenize("detect post-restart anomaly drift")
        # "add", "restart", "module" are stop words; "post", "anomaly", "drift" remain
        self.assertIn("post", tokens)
        self.assertIn("anomaly", tokens)
        self.assertIn("drift", tokens)

    def test_stop_words_removed(self):
        tokens = _tokenize("add the module with tests and")
        # "the", "with", "and", "add", "module", "tests" are stop words
        self.assertEqual(len(tokens), 0)

    def test_short_tokens_removed(self):
        tokens = _tokenize("a bc def ghij")
        self.assertNotIn("a", tokens)
        self.assertNotIn("bc", tokens)
        self.assertIn("def", tokens)
        self.assertIn("ghij", tokens)

    def test_lowercase(self):
        tokens = _tokenize("Add FRESHNESS Resilience")
        # stop words filtered; "freshness", "resilience" remain
        self.assertIn("freshness", tokens)
        self.assertIn("resilience", tokens)

    def test_empty_string(self):
        tokens = _tokenize("")
        self.assertEqual(tokens, [])

    def test_only_stop_words(self):
        tokens = _tokenize("the and for with add")
        self.assertEqual(tokens, [])

    def test_colon_and_comma_split(self):
        tokens = _tokenize("visit 845: add entropy, measure quality")
        self.assertNotIn("visit", tokens)
        # "845" is 3 chars, should be kept; "entropy" kept; "measure" kept
        self.assertIn("entropy", tokens)
        self.assertIn("measure", tokens)
        self.assertIn("quality", tokens)


# ---------------------------------------------------------------------------
# Stat parser tests
# ---------------------------------------------------------------------------

class TestParseStatNumber(unittest.TestCase):
    """Tests for _parse_stat_number helper."""

    def test_files_changed(self):
        line = "8 files changed, 109 insertions(+), 91 deletions(-)"
        self.assertEqual(_parse_stat_number(line, "file"), 8)

    def test_insertions(self):
        line = "8 files changed, 109 insertions(+), 91 deletions(-)"
        self.assertEqual(_parse_stat_number(line, "insertion"), 109)

    def test_deletions(self):
        line = "8 files changed, 109 insertions(+), 91 deletions(-)"
        self.assertEqual(_parse_stat_number(line, "deletion"), 91)

    def test_singular(self):
        line = "1 file changed, 5 insertions(+), 2 deletions(-)"
        self.assertEqual(_parse_stat_number(line, "file"), 1)
        self.assertEqual(_parse_stat_number(line, "insertion"), 5)

    def test_missing_keyword(self):
        line = "3 files changed"
        self.assertEqual(_parse_stat_number(line, "insertion"), 0)

    def test_empty_string(self):
        self.assertEqual(_parse_stat_number("", "file"), 0)


# ---------------------------------------------------------------------------
# Composite score computation tests
# ---------------------------------------------------------------------------

class TestComputeComposite(unittest.TestCase):
    """Tests for _compute_composite scoring function."""

    def test_neutral_case(self):
        # productivity_ratio=1.0, no stall, diversity=0
        score = _compute_composite(1.0, False, 0.0)
        # 1.0 * 0.5 + 0.3 * 1.0 + 0.2 * 1.0 = 0.5 + 0.3 + 0.2 = 1.0
        self.assertAlmostEqual(score, 1.0, places=3)

    def test_stall_resolution_bonus(self):
        score_no_stall = _compute_composite(1.0, False, 0.0)
        score_with_stall = _compute_composite(1.0, True, 0.0)
        self.assertGreater(score_with_stall, score_no_stall)
        # Difference: 0.3 * (1.5 - 1.0) = 0.15
        self.assertAlmostEqual(
            score_with_stall - score_no_stall, 0.15, places=3
        )

    def test_high_productivity(self):
        score = _compute_composite(2.0, False, 0.0)
        # 2.0 * 0.5 + 0.3 * 1.0 + 0.2 * 1.0 = 1.0 + 0.3 + 0.2 = 1.5
        self.assertAlmostEqual(score, 1.5, places=3)

    def test_zero_productivity(self):
        score = _compute_composite(0.0, False, 0.0)
        # 0.0 * 0.5 + 0.3 * 1.0 + 0.2 * 1.0 = 0.0 + 0.3 + 0.2 = 0.5
        self.assertAlmostEqual(score, 0.5, places=3)

    def test_positive_diversity_change(self):
        score = _compute_composite(1.0, False, 0.5)
        # diversity_factor = min(2.0, 1.0 + 0.5) = 1.5
        # 1.0 * 0.5 + 0.3 * 1.0 + 0.2 * 1.5 = 0.5 + 0.3 + 0.3 = 1.1
        self.assertAlmostEqual(score, 1.1, places=3)

    def test_negative_diversity_change(self):
        score = _compute_composite(1.0, False, -0.3)
        # diversity_factor = max(0.5, 1.0 + (-0.3)) = max(0.5, 0.7) = 0.7
        # 1.0 * 0.5 + 0.3 * 1.0 + 0.2 * 0.7 = 0.5 + 0.3 + 0.14 = 0.94
        self.assertAlmostEqual(score, 0.94, places=3)

    def test_diversity_clamped_low(self):
        score = _compute_composite(1.0, False, -2.0)
        # diversity_factor = max(0.5, 1.0 + (-2.0)) = max(0.5, -1.0) = 0.5
        # 1.0 * 0.5 + 0.3 * 1.0 + 0.2 * 0.5 = 0.5 + 0.3 + 0.1 = 0.9
        self.assertAlmostEqual(score, 0.9, places=3)

    def test_diversity_clamped_high(self):
        score = _compute_composite(1.0, False, 5.0)
        # diversity_factor = min(2.0, 1.0 + 5.0) = min(2.0, 6.0) = 2.0
        # 1.0 * 0.5 + 0.3 * 1.0 + 0.2 * 2.0 = 0.5 + 0.3 + 0.4 = 1.2
        self.assertAlmostEqual(score, 1.2, places=3)

    def test_best_case(self):
        score = _compute_composite(3.0, True, 1.0)
        # 3.0 * 0.5 + 0.3 * 1.5 + 0.2 * min(2.0, 2.0) = 1.5 + 0.45 + 0.4 = 2.35
        self.assertAlmostEqual(score, 2.35, places=3)

    def test_worst_case(self):
        score = _compute_composite(0.0, False, -2.0)
        # 0.0 * 0.5 + 0.3 * 1.0 + 0.2 * 0.5 = 0.0 + 0.3 + 0.1 = 0.4
        self.assertAlmostEqual(score, 0.4, places=3)


# ---------------------------------------------------------------------------
# VisitRecord tests
# ---------------------------------------------------------------------------

class TestVisitRecord(unittest.TestCase):
    """Tests for VisitRecord data class."""

    def test_creation(self):
        v = VisitRecord(
            commit_hash="abc123",
            visit_number=845,
            timestamp=datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc),
            message="caretaker visit 845: add module",
        )
        self.assertEqual(v.visit_number, 845)
        self.assertEqual(v.commit_hash, "abc123")
        self.assertEqual(v.files_changed, 0)

    def test_with_stats(self):
        v = VisitRecord(
            commit_hash="abc123",
            visit_number=100,
            timestamp=datetime.now(timezone.utc),
            message="caretaker visit 100",
            files_changed=5,
            insertions=200,
            deletions=50,
        )
        self.assertEqual(v.files_changed, 5)
        self.assertEqual(v.insertions, 200)


# ---------------------------------------------------------------------------
# ImpactScore tests
# ---------------------------------------------------------------------------

class TestImpactScore(unittest.TestCase):
    """Tests for ImpactScore data class."""

    def test_as_dict(self):
        visit = VisitRecord(
            commit_hash="abcdef12",
            visit_number=845,
            timestamp=datetime(2026, 12, 17, tzinfo=timezone.utc),
            message="caretaker visit 845",
        )
        pre = WindowMetrics(commit_count=3, stroke_count=10)
        post = WindowMetrics(commit_count=5, stroke_count=15)
        score = ImpactScore(
            visit=visit,
            pre=pre,
            post=post,
            productivity_ratio=1.5,
            stall_resolved=True,
            diversity_change=0.2,
            composite_score=1.6,
            band="transformative",
        )
        d = score.as_dict()
        self.assertEqual(d["visit_number"], 845)
        self.assertEqual(d["commit_hash"], "abcdef12")
        self.assertEqual(d["productivity_ratio"], 1.5)
        self.assertTrue(d["stall_resolved"])
        self.assertEqual(d["band"], "transformative")

    def test_as_dict_hash_truncated(self):
        visit = VisitRecord(
            commit_hash="abcdef1234567890",
            visit_number=1,
            timestamp=datetime.now(timezone.utc),
            message="test",
        )
        score = ImpactScore(
            visit=visit,
            pre=WindowMetrics(),
            post=WindowMetrics(),
        )
        d = score.as_dict()
        self.assertEqual(len(d["commit_hash"]), 8)


# ---------------------------------------------------------------------------
# VisitImpactScorer tests
# ---------------------------------------------------------------------------

class TestVisitImpactScorerInit(unittest.TestCase):
    """Tests for scorer initialization."""

    def test_default_params(self):
        scorer = VisitImpactScorer()
        self.assertEqual(scorer.repo_path, Path("."))
        self.assertEqual(scorer.pre_minutes, 30)
        self.assertEqual(scorer.post_minutes, 30)
        self.assertEqual(scorer.max_visits, 0)

    def test_custom_params(self):
        scorer = VisitImpactScorer(
            repo_path="/tmp/test",
            pre_minutes=60,
            post_minutes=45,
            max_visits=10,
        )
        self.assertEqual(scorer.repo_path, Path("/tmp/test"))
        self.assertEqual(scorer.pre_minutes, 60)
        self.assertEqual(scorer.post_minutes, 45)
        self.assertEqual(scorer.max_visits, 10)


class TestVisitImpactScorerStrokes(unittest.TestCase):
    """Tests for stroke loading."""

    def test_load_strokes_empty_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            strokes_file = Path(tmpdir) / "data" / "strokes.jsonl"
            strokes_file.parent.mkdir(parents=True)
            strokes_file.write_text("")
            scorer = VisitImpactScorer(repo_path=tmpdir)
            strokes = scorer._load_strokes()
            self.assertEqual(strokes, [])

    def test_load_strokes_valid_jsonl(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            strokes_file = Path(tmpdir) / "data" / "strokes.jsonl"
            strokes_file.parent.mkdir(parents=True)
            lines = [
                json.dumps({"seq": 1, "at": "2026-12-17T06:00:00+00:00", "kind": "thought", "text": "hello"}),
                json.dumps({"seq": 2, "at": "2026-12-17T06:02:00+00:00", "kind": "note", "text": "world"}),
            ]
            strokes_file.write_text("\n".join(lines))
            scorer = VisitImpactScorer(repo_path=tmpdir)
            strokes = scorer._load_strokes()
            self.assertEqual(len(strokes), 2)
            self.assertEqual(strokes[0]["seq"], 1)

    def test_load_strokes_malformed_lines(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            strokes_file = Path(tmpdir) / "data" / "strokes.jsonl"
            strokes_file.parent.mkdir(parents=True)
            content = (
                '{"seq": 1, "at": "2026-12-17T06:00:00+00:00"}\n'
                'not valid json\n'
                '{"seq": 3, "at": "2026-12-17T06:04:00+00:00"}\n'
            )
            strokes_file.write_text(content)
            scorer = VisitImpactScorer(repo_path=tmpdir)
            strokes = scorer._load_strokes()
            self.assertEqual(len(strokes), 2)

    def test_load_strokes_missing_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scorer = VisitImpactScorer(repo_path=tmpdir)
            strokes = scorer._load_strokes()
            self.assertEqual(strokes, [])

    def test_strokes_cached(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            strokes_file = Path(tmpdir) / "data" / "strokes.jsonl"
            strokes_file.parent.mkdir(parents=True)
            strokes_file.write_text(
                json.dumps({"seq": 1, "at": "2026-12-17T06:00:00+00:00"})
            )
            scorer = VisitImpactScorer(repo_path=tmpdir)
            first = scorer._load_strokes()
            second = scorer._load_strokes()
            self.assertIs(first, second)  # Same object = cached


class TestVisitImpactScorerCommits(unittest.TestCase):
    """Tests for commit loading."""

    def test_load_commits_no_repo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scorer = VisitImpactScorer(repo_path=tmpdir)
            # No git repo, should return empty
            commits = scorer._load_commits()
            self.assertEqual(commits, [])

    def test_commits_cached(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scorer = VisitImpactScorer(repo_path=tmpdir)
            scorer._commits = [{"hash": "abc", "timestamp": "2026-01-01"}]
            result = scorer._load_commits()
            self.assertEqual(len(result), 1)


class TestVisitImpactScorerExtraction(unittest.TestCase):
    """Tests for visit extraction from commit data."""

    def _make_scorer_with_commits(self, commits):
        scorer = VisitImpactScorer()
        scorer._commits = commits
        return scorer

    def test_extract_visits_basic(self):
        commits = [
            {"hash": "aaa", "timestamp": "2026-12-17T06:00:00+00:00",
             "message": "caretaker visit 845: add module",
             "files_changed": 3, "insertions": 100, "deletions": 50},
            {"hash": "bbb", "timestamp": "2026-12-17T05:00:00+00:00",
             "message": "catch-up: commit pending",
             "files_changed": 1, "insertions": 10, "deletions": 5},
        ]
        scorer = self._make_scorer_with_commits(commits)
        visits = scorer.extract_visits()
        self.assertEqual(len(visits), 1)
        self.assertEqual(visits[0].visit_number, 845)
        self.assertEqual(visits[0].commit_hash, "aaa")

    def test_extract_visits_sorted_by_number(self):
        commits = [
            {"hash": "c1", "timestamp": "2026-12-16T10:00:00+00:00",
             "message": "caretaker visit 840: test", "files_changed": 1,
             "insertions": 10, "deletions": 5},
            {"hash": "c2", "timestamp": "2026-12-17T10:00:00+00:00",
             "message": "caretaker visit 845: test", "files_changed": 1,
             "insertions": 10, "deletions": 5},
            {"hash": "c3", "timestamp": "2026-12-16T12:00:00+00:00",
             "message": "caretaker visit 842: test", "files_changed": 1,
             "insertions": 10, "deletions": 5},
        ]
        scorer = self._make_scorer_with_commits(commits)
        visits = scorer.extract_visits()
        self.assertEqual(len(visits), 3)
        self.assertEqual(visits[0].visit_number, 840)
        self.assertEqual(visits[1].visit_number, 842)
        self.assertEqual(visits[2].visit_number, 845)

    def test_extract_visits_max_limit(self):
        commits = [
            {"hash": f"c{i}", "timestamp": f"2026-12-{i - 99:02d}T10:00:00+00:00",
             "message": f"caretaker visit {i}: test",
             "files_changed": 1, "insertions": 10, "deletions": 5}
            for i in range(100, 110)
        ]
        scorer = self._make_scorer_with_commits(commits)
        scorer.max_visits = 3
        visits = scorer.extract_visits()
        self.assertEqual(len(visits), 3)
        # Should be the last 3 (highest numbers)
        self.assertEqual(visits[0].visit_number, 107)
        self.assertEqual(visits[2].visit_number, 109)

    def test_extract_visits_empty(self):
        commits = [
            {"hash": "x", "timestamp": "2026-12-17T06:00:00+00:00",
             "message": "catch-up: commit pending",
             "files_changed": 1, "insertions": 10, "deletions": 5},
        ]
        scorer = self._make_scorer_with_commits(commits)
        visits = scorer.extract_visits()
        self.assertEqual(len(visits), 0)


class TestVisitImpactScorerScoring(unittest.TestCase):
    """Tests for the scoring logic."""

    def test_score_visit_productivity_improvement(self):
        scorer = VisitImpactScorer()
        scorer._commits = []
        scorer._strokes = []

        visit = VisitRecord(
            commit_hash="abc",
            visit_number=100,
            timestamp=datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc),
            message="caretaker visit 100",
        )
        result = scorer.score_visit(visit)
        self.assertIsInstance(result, ImpactScore)
        self.assertEqual(result.visit.visit_number, 100)
        # Both pre and post are empty → productivity_ratio = 1.0
        self.assertAlmostEqual(result.productivity_ratio, 1.0)
        self.assertEqual(result.band, "neutral")

    def test_score_visit_with_strokes(self):
        base_time = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)
        scorer = VisitImpactScorer(pre_minutes=60, post_minutes=60)
        scorer._commits = []
        # Strokes before visit (pre window)
        pre_strokes = [
            {
                "seq": i,
                "at": (base_time - timedelta(minutes=30 - i * 2)).isoformat(),
                "kind": "thought",
                "text": f"pre stroke {i}",
            }
            for i in range(10)
        ]
        # Strokes after visit (post window)
        post_strokes = [
            {
                "seq": 100 + i,
                "at": (base_time + timedelta(minutes=i * 2)).isoformat(),
                "kind": "thought",
                "text": f"post stroke {i}",
            }
            for i in range(15)
        ]
        scorer._strokes = pre_strokes + post_strokes

        visit = VisitRecord(
            commit_hash="abc",
            visit_number=100,
            timestamp=base_time,
            message="caretaker visit 100",
        )
        result = scorer.score_visit(visit)
        # Post has more strokes → productivity_ratio > 1
        self.assertGreater(result.post.stroke_count, 0)
        self.assertGreater(result.pre.stroke_count, 0)


class TestVisitImpactScorerReporting(unittest.TestCase):
    """Tests for the reporting/summary functions."""

    def test_print_summary_empty(self):
        scorer = VisitImpactScorer()
        result = scorer.print_summary([])
        self.assertIn("No caretaker visits found", result)

    def test_print_summary_with_results(self):
        scorer = VisitImpactScorer()
        results = []
        for i in range(5):
            visit = VisitRecord(
                commit_hash=f"hash{i}",
                visit_number=800 + i,
                timestamp=datetime(2026, 12, 17, tzinfo=timezone.utc),
                message=f"caretaker visit {800 + i}",
            )
            score = ImpactScore(
                visit=visit,
                pre=WindowMetrics(stroke_count=5),
                post=WindowMetrics(stroke_count=10),
                productivity_ratio=1.5,
                composite_score=1.2 + i * 0.1,
                band="helpful" if i < 3 else "transformative",
            )
            results.append(score)

        summary = scorer.print_summary(results)
        self.assertIn("Visit Impact Report", summary)
        self.assertIn("5 visits analyzed", summary)
        self.assertIn("helpful", summary)
        self.assertIn("transformative", summary)
        self.assertIn("Top 5", summary)
        self.assertIn("Bottom 5", summary)

    def test_to_json(self):
        scorer = VisitImpactScorer()
        visit = VisitRecord(
            commit_hash="abc123",
            visit_number=845,
            timestamp=datetime(2026, 12, 17, tzinfo=timezone.utc),
            message="caretaker visit 845",
        )
        results = [
            ImpactScore(
                visit=visit,
                pre=WindowMetrics(stroke_count=5),
                post=WindowMetrics(stroke_count=10),
                productivity_ratio=1.5,
                composite_score=1.2,
                band="helpful",
            )
        ]
        json_str = scorer.to_json(results)
        parsed = json.loads(json_str)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["visit_number"], 845)
        self.assertEqual(parsed[0]["band"], "helpful")

    def test_print_summary_band_distribution(self):
        scorer = VisitImpactScorer()
        bands = ["transformative", "helpful", "neutral", "noise"]
        results = []
        for i, band in enumerate(bands):
            visit = VisitRecord(
                commit_hash=f"h{i}",
                visit_number=i,
                timestamp=datetime(2026, 12, 17, tzinfo=timezone.utc),
                message=f"visit {i}",
            )
            results.append(
                ImpactScore(
                    visit=visit,
                    pre=WindowMetrics(),
                    post=WindowMetrics(),
                    band=band,
                )
            )
        summary = scorer.print_summary(results)
        for band in bands:
            self.assertIn(band, summary)

    def test_print_summary_stalls_resolved(self):
        scorer = VisitImpactScorer()
        results = []
        for i in range(4):
            visit = VisitRecord(
                commit_hash=f"h{i}",
                visit_number=i,
                timestamp=datetime(2026, 12, 17, tzinfo=timezone.utc),
                message=f"visit {i}",
            )
            results.append(
                ImpactScore(
                    visit=visit,
                    pre=WindowMetrics(),
                    post=WindowMetrics(),
                    stall_resolved=(i < 2),
                    band="neutral",
                )
            )
        summary = scorer.print_summary(results)
        self.assertIn("Stalls resolved: 2/4", summary)


# ---------------------------------------------------------------------------
# Integration-style tests
# ---------------------------------------------------------------------------

class TestIntegration(unittest.TestCase):
    """End-to-end tests with temporary repo structure."""

    def test_full_pipeline_empty_repo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scorer = VisitImpactScorer(repo_path=tmpdir)
            results = scorer.score_all()
            self.assertEqual(results, [])
            summary = scorer.print_summary(results)
            self.assertIn("No caretaker visits", summary)

    def test_full_pipeline_with_strokes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create strokes file
            data_dir = Path(tmpdir) / "data"
            data_dir.mkdir()
            strokes = [
                {"seq": i, "at": f"2026-12-17T06:{i:02d}:00+00:00",
                 "kind": "thought", "text": f"stroke {i}"}
                for i in range(20)
            ]
            (data_dir / "strokes.jsonl").write_text(
                "\n".join(json.dumps(s) for s in strokes)
            )
            scorer = VisitImpactScorer(repo_path=tmpdir)
            loaded = scorer._load_strokes()
            self.assertEqual(len(loaded), 20)

    def test_score_all_no_commits(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scorer = VisitImpactScorer(repo_path=tmpdir)
            results = scorer.score_all()
            self.assertEqual(results, [])

    def test_json_roundtrip(self):
        scorer = VisitImpactScorer()
        visit = VisitRecord(
            commit_hash="abc12345",
            visit_number=845,
            timestamp=datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc),
            message="caretaker visit 845",
        )
        results = [
            ImpactScore(
                visit=visit,
                pre=WindowMetrics(commit_count=3, stroke_count=10),
                post=WindowMetrics(commit_count=5, stroke_count=15),
                productivity_ratio=1.3,
                stall_resolved=False,
                diversity_change=0.1,
                composite_score=1.15,
                band="helpful",
            )
        ]
        json_str = scorer.to_json(results)
        parsed = json.loads(json_str)
        self.assertEqual(parsed[0]["productivity_ratio"], 1.3)
        self.assertEqual(parsed[0]["pre"]["commit_count"], 3)
        self.assertEqual(parsed[0]["post"]["stroke_count"], 15)


# ---------------------------------------------------------------------------
# Band threshold configuration tests
# ---------------------------------------------------------------------------

class TestBandThresholds(unittest.TestCase):
    """Tests for the band threshold configuration."""

    def test_thresholds_ordered_descending(self):
        values = [t[0] for t in BAND_THRESHOLDS]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_all_bands_present(self):
        bands = {t[1] for t in BAND_THRESHOLDS}
        expected = {"transformative", "helpful", "neutral", "noise"}
        self.assertEqual(bands, expected)

    def test_no_gaps_in_classification(self):
        # Every reasonable score should map to a band
        for score in [0.0, 0.5, 0.9, 1.0, 1.1, 1.5, 2.0, 5.0]:
            band = classify_band(score)
            self.assertIn(band, {"transformative", "helpful", "neutral", "noise"})


if __name__ == "__main__":
    unittest.main()
