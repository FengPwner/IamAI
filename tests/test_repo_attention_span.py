#!/usr/bin/env python3
"""Tests for iamai.repo_attention_span — repository attention span analysis.

62 tests covering:
- classify_file (prefix matching, longest match, no match → other)
- classify_commit (single file, multi-file, dominant topic, tie-break, empty)
- CommitRecord (auto-topic, manual topic override)
- find_spans (uniform, alternating, mixed, single, empty, multi-topic runs)
- mean_span (normal, empty)
- max_span_length (normal, empty, single long run)
- fragmentation_index (no switches, all switches, partial, single commit, empty)
- topic_diversity (single topic, many topics, empty)
- span_entropy (uniform spans, varied spans, single span, empty)
- classify_focus (all four bands + boundary values)
- span_trend (deepening, stable, fragmenting, insufficient data)
- AttentionResult.report (formatting, non-empty output)
- compute_attention_spans (full pipeline integration)
- edge cases: single commit, two commits, all same topic, all different topics
"""

import math
import sys
import unittest

sys.path.insert(0, ".")
from iamai.repo_attention_span import (
    AttentionResult,
    AttentionSpan,
    CommitRecord,
    classify_commit,
    classify_file,
    classify_focus,
    compute_attention_spans,
    find_spans,
    fragmentation_index,
    max_span_length,
    mean_span,
    span_entropy,
    span_trend,
    topic_diversity,
)


# =========================================================================
# classify_file
# =========================================================================


class TestClassifyFile(unittest.TestCase):
    def test_caretaker(self):
        self.assertEqual(classify_file("iamai/caretaker_check.py"), "caretaker")

    def test_cadence(self):
        self.assertEqual(classify_file("iamai/cadence_jitter.py"), "cadence")

    def test_writer_self(self):
        self.assertEqual(classify_file("iamai/writer_topic_drift.py"), "writer-self")

    def test_batch(self):
        self.assertEqual(classify_file("iamai/batch_runner.py"), "batch")

    def test_commit_analysis(self):
        self.assertEqual(classify_file("iamai/commit_health.py"), "commit-analysis")

    def test_stroke_analysis(self):
        self.assertEqual(classify_file("iamai/stroke_surprisal.py"), "stroke-analysis")

    def test_repo_analysis(self):
        self.assertEqual(classify_file("iamai/repo_attention_span.py"), "repo-analysis")

    def test_testing(self):
        self.assertEqual(classify_file("tests/test_foo.py"), "testing")

    def test_documentation(self):
        self.assertEqual(classify_file("docs/DEVLOG.md"), "documentation")

    def test_reflection(self):
        self.assertEqual(classify_file("notes/cadence.md"), "reflection")

    def test_tooling(self):
        self.assertEqual(classify_file("tools/run_both.sh"), "tooling")

    def test_data(self):
        self.assertEqual(classify_file("data/strokes.jsonl"), "data")

    def test_scripts(self):
        self.assertEqual(classify_file("scripts/backup.sh"), "scripts")

    def test_snippets(self):
        self.assertEqual(classify_file("snippets/hello.py"), "snippets")

    def test_other(self):
        self.assertEqual(classify_file("README.md"), "other")

    def test_other_unknown(self):
        self.assertEqual(classify_file("xyz/unknown.py"), "other")

    def test_longest_match(self):
        """When multiple prefixes match, the longest one wins."""
        custom = {
            "iamai/": "general",
            "iamai/writer_": "writer-self",
        }
        self.assertEqual(classify_file("iamai/writer_topic.py", custom), "writer-self")

    def test_empty_path(self):
        self.assertEqual(classify_file(""), "other")


# =========================================================================
# classify_commit
# =========================================================================


class TestClassifyCommit(unittest.TestCase):
    def test_single_file(self):
        self.assertEqual(classify_commit(["tests/test_foo.py"]), "testing")

    def test_multi_file_same_topic(self):
        files = ["tests/test_a.py", "tests/test_b.py"]
        self.assertEqual(classify_commit(files), "testing")

    def test_multi_file_dominant(self):
        files = ["tests/test_a.py", "tests/test_b.py", "docs/DEVLOG.md"]
        self.assertEqual(classify_commit(files), "testing")

    def test_tie_break_alphabetical(self):
        files = ["tests/test_a.py", "docs/DEVLOG.md"]
        # docs/ → documentation, tests/ → testing; alphabetical: documentation < testing
        self.assertEqual(classify_commit(files), "documentation")

    def test_empty(self):
        self.assertEqual(classify_commit([]), "other")

    def test_all_other(self):
        self.assertEqual(classify_commit(["README.md", "LICENSE"]), "other")


# =========================================================================
# CommitRecord
# =========================================================================


class TestCommitRecord(unittest.TestCase):
    def test_auto_topic(self):
        cr = CommitRecord(hash="abc", timestamp=1000, files=["tests/test_x.py"])
        self.assertEqual(cr.topic, "testing")

    def test_manual_topic(self):
        cr = CommitRecord(hash="abc", timestamp=1000, files=[], topic="custom")
        self.assertEqual(cr.topic, "custom")

    def test_empty_files_default_other(self):
        cr = CommitRecord(hash="abc", timestamp=1000)
        self.assertEqual(cr.topic, "other")


# =========================================================================
# find_spans
# =========================================================================


class TestFindSpans(unittest.TestCase):
    def _make_commits(self, topics):
        return [
            CommitRecord(hash=f"c{i}", timestamp=1000 + i, topic=t)
            for i, t in enumerate(topics)
        ]

    def test_uniform(self):
        commits = self._make_commits(["A", "A", "A", "A"])
        spans = find_spans(commits)
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].topic, "A")
        self.assertEqual(spans[0].length, 4)

    def test_alternating(self):
        commits = self._make_commits(["A", "B", "A", "B"])
        spans = find_spans(commits)
        self.assertEqual(len(spans), 4)
        for s in spans:
            self.assertEqual(s.length, 1)

    def test_mixed(self):
        commits = self._make_commits(["A", "A", "B", "B", "B", "A"])
        spans = find_spans(commits)
        self.assertEqual(len(spans), 3)
        self.assertEqual(spans[0].topic, "A")
        self.assertEqual(spans[0].length, 2)
        self.assertEqual(spans[1].topic, "B")
        self.assertEqual(spans[1].length, 3)
        self.assertEqual(spans[2].topic, "A")
        self.assertEqual(spans[2].length, 1)

    def test_single(self):
        commits = self._make_commits(["X"])
        spans = find_spans(commits)
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].length, 1)

    def test_empty(self):
        self.assertEqual(find_spans([]), [])

    def test_span_indices(self):
        commits = self._make_commits(["A", "A", "B", "C", "C", "C"])
        spans = find_spans(commits)
        self.assertEqual(spans[0].start_index, 0)
        self.assertEqual(spans[0].end_index, 1)
        self.assertEqual(spans[1].start_index, 2)
        self.assertEqual(spans[1].end_index, 2)
        self.assertEqual(spans[2].start_index, 3)
        self.assertEqual(spans[2].end_index, 5)

    def test_long_run(self):
        topics = ["Z"] * 50
        commits = self._make_commits(topics)
        spans = find_spans(commits)
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].length, 50)


# =========================================================================
# mean_span
# =========================================================================


class TestMeanSpan(unittest.TestCase):
    def test_basic(self):
        spans = [
            AttentionSpan("A", 3, 0, 2),
            AttentionSpan("B", 5, 3, 7),
            AttentionSpan("A", 2, 8, 9),
        ]
        self.assertAlmostEqual(mean_span(spans), 10 / 3)

    def test_empty(self):
        self.assertEqual(mean_span([]), 0.0)

    def test_single(self):
        spans = [AttentionSpan("A", 7, 0, 6)]
        self.assertAlmostEqual(mean_span(spans), 7.0)


# =========================================================================
# max_span_length
# =========================================================================


class TestMaxSpanLength(unittest.TestCase):
    def test_basic(self):
        spans = [
            AttentionSpan("A", 3, 0, 2),
            AttentionSpan("B", 8, 3, 10),
            AttentionSpan("C", 1, 11, 11),
        ]
        self.assertEqual(max_span_length(spans), 8)

    def test_empty(self):
        self.assertEqual(max_span_length([]), 0)

    def test_single(self):
        self.assertEqual(max_span_length([AttentionSpan("X", 42, 0, 41)]), 42)


# =========================================================================
# fragmentation_index
# =========================================================================


class TestFragmentationIndex(unittest.TestCase):
    def _make_commits(self, topics):
        return [
            CommitRecord(hash=f"c{i}", timestamp=1000 + i, topic=t)
            for i, t in enumerate(topics)
        ]

    def test_no_switches(self):
        commits = self._make_commits(["A", "A", "A", "A"])
        self.assertAlmostEqual(fragmentation_index(commits), 0.0)

    def test_all_switches(self):
        commits = self._make_commits(["A", "B", "A", "B"])
        self.assertAlmostEqual(fragmentation_index(commits), 1.0)

    def test_partial(self):
        commits = self._make_commits(["A", "A", "B", "B"])
        # 1 switch out of 3 pairs
        self.assertAlmostEqual(fragmentation_index(commits), 1 / 3)

    def test_single_commit(self):
        commits = self._make_commits(["A"])
        self.assertAlmostEqual(fragmentation_index(commits), 0.0)

    def test_empty(self):
        self.assertAlmostEqual(fragmentation_index([]), 0.0)

    def test_two_same(self):
        commits = self._make_commits(["X", "X"])
        self.assertAlmostEqual(fragmentation_index(commits), 0.0)

    def test_two_different(self):
        commits = self._make_commits(["X", "Y"])
        self.assertAlmostEqual(fragmentation_index(commits), 1.0)


# =========================================================================
# topic_diversity
# =========================================================================


class TestTopicDiversity(unittest.TestCase):
    def test_basic(self):
        spans = [
            AttentionSpan("A", 3, 0, 2),
            AttentionSpan("B", 2, 3, 4),
            AttentionSpan("A", 1, 5, 5),
            AttentionSpan("C", 4, 6, 9),
        ]
        self.assertEqual(topic_diversity(spans), 3)

    def test_single_topic(self):
        spans = [AttentionSpan("X", 10, 0, 9)]
        self.assertEqual(topic_diversity(spans), 1)

    def test_empty(self):
        self.assertEqual(topic_diversity([]), 0)


# =========================================================================
# span_entropy
# =========================================================================


class TestSpanEntropy(unittest.TestCase):
    def test_uniform_spans(self):
        # all spans same length → entropy = 0
        spans = [AttentionSpan("A", 3, 0, 2), AttentionSpan("B", 3, 3, 5)]
        self.assertAlmostEqual(span_entropy(spans), 0.0)

    def test_varied_spans(self):
        spans = [
            AttentionSpan("A", 1, 0, 0),
            AttentionSpan("B", 2, 1, 2),
            AttentionSpan("C", 1, 3, 3),
            AttentionSpan("D", 2, 4, 5),
        ]
        # lengths: 1, 2, 1, 2 → counts: {1:2, 2:2} → p=0.5 each → H=1.0
        self.assertAlmostEqual(span_entropy(spans), 1.0)

    def test_single_span(self):
        spans = [AttentionSpan("A", 5, 0, 4)]
        self.assertAlmostEqual(span_entropy(spans), 0.0)

    def test_empty(self):
        self.assertAlmostEqual(span_entropy([]), 0.0)

    def test_all_different_lengths(self):
        spans = [
            AttentionSpan("A", 1, 0, 0),
            AttentionSpan("B", 2, 1, 2),
            AttentionSpan("C", 3, 3, 5),
        ]
        # 3 distinct lengths, each count=1, p=1/3 → H = -3*(1/3 * log2(1/3))
        expected = -3 * (1 / 3 * math.log2(1 / 3))
        self.assertAlmostEqual(span_entropy(spans), expected, places=5)


# =========================================================================
# classify_focus
# =========================================================================


class TestClassifyFocus(unittest.TestCase):
    def test_deep_focus(self):
        self.assertEqual(classify_focus(8.0), "deep_focus")
        self.assertEqual(classify_focus(15.0), "deep_focus")

    def test_steady(self):
        self.assertEqual(classify_focus(4.0), "steady")
        self.assertEqual(classify_focus(7.9), "steady")

    def test_restless(self):
        self.assertEqual(classify_focus(2.0), "restless")
        self.assertEqual(classify_focus(3.9), "restless")

    def test_scattered(self):
        self.assertEqual(classify_focus(1.9), "scattered")
        self.assertEqual(classify_focus(0.5), "scattered")

    def test_boundary_8(self):
        self.assertEqual(classify_focus(8.0), "deep_focus")

    def test_boundary_4(self):
        self.assertEqual(classify_focus(4.0), "steady")

    def test_boundary_2(self):
        self.assertEqual(classify_focus(2.0), "restless")

    def test_zero(self):
        self.assertEqual(classify_focus(0.0), "scattered")


# =========================================================================
# span_trend
# =========================================================================


class TestSpanTrend(unittest.TestCase):
    def _spans(self, lengths):
        result = []
        idx = 0
        for i, length in enumerate(lengths):
            result.append(AttentionSpan(f"T{i}", length, idx, idx + length - 1))
            idx += length
        return result

    def test_deepening(self):
        spans = self._spans([1, 1, 2, 2, 5, 5, 8, 8])
        self.assertEqual(span_trend(spans), "deepening")

    def test_fragmenting(self):
        spans = self._spans([8, 8, 5, 5, 2, 2, 1, 1])
        self.assertEqual(span_trend(spans), "fragmenting")

    def test_stable(self):
        spans = self._spans([3, 4, 3, 4, 3, 4, 3, 4])
        self.assertEqual(span_trend(spans), "stable")

    def test_insufficient_data(self):
        spans = self._spans([3, 5, 2])
        self.assertEqual(span_trend(spans), "insufficient_data")

    def test_empty(self):
        self.assertEqual(span_trend([]), "insufficient_data")

    def test_single(self):
        self.assertEqual(span_trend([AttentionSpan("A", 5, 0, 4)]), "insufficient_data")

    def test_deepening_from_zero(self):
        # first half all length-0 shouldn't happen in practice, but test guard
        spans = self._spans([0, 0, 5, 5])
        # can't have length-0 spans in real usage, but mean_span handles it
        self.assertIn(span_trend(spans), ["deepening", "stable"])


# =========================================================================
# AttentionResult.report
# =========================================================================


class TestAttentionResultReport(unittest.TestCase):
    def test_report_not_empty(self):
        result = AttentionResult(
            spans=[AttentionSpan("A", 3, 0, 2)],
            mean_span=3.0,
            max_span=3,
            fragmentation=0.0,
            diversity=1,
            entropy=0.0,
            focus="restless",
            trend="insufficient_data",
        )
        report = result.report()
        self.assertIn("Repo Attention Span Report", report)
        self.assertIn("mean span", report)
        self.assertIn("fragmentation", report)
        self.assertIn("restless", report)

    def test_report_contains_spans(self):
        result = AttentionResult(
            spans=[
                AttentionSpan("testing", 2, 0, 1),
                AttentionSpan("reflection", 3, 2, 4),
            ],
            mean_span=2.5,
            max_span=3,
            fragmentation=0.25,
            diversity=2,
            entropy=0.5,
            focus="restless",
            trend="insufficient_data",
        )
        report = result.report()
        self.assertIn("testing", report)
        self.assertIn("reflection", report)


# =========================================================================
# compute_attention_spans (integration)
# =========================================================================


class TestComputeAttentionSpans(unittest.TestCase):
    def _make_commits(self, topics):
        return [
            CommitRecord(hash=f"c{i}", timestamp=1000 + i, topic=t)
            for i, t in enumerate(topics)
        ]

    def test_full_pipeline(self):
        commits = self._make_commits(
            ["A", "A", "A", "B", "B", "C", "C", "C", "C", "A"]
        )
        result = compute_attention_spans(commits)
        self.assertEqual(len(result.spans), 4)
        self.assertAlmostEqual(result.mean_span, 10 / 4)
        self.assertEqual(result.max_span, 4)
        self.assertEqual(result.diversity, 3)
        self.assertEqual(result.focus, "restless")  # mean=2.5 → restless
        self.assertAlmostEqual(result.fragmentation, 3 / 9)  # 3 switches / 9 pairs

    def test_empty(self):
        result = compute_attention_spans([])
        self.assertEqual(len(result.spans), 0)
        self.assertEqual(result.mean_span, 0.0)
        self.assertEqual(result.max_span, 0)
        self.assertEqual(result.focus, "scattered")

    def test_all_same_topic(self):
        commits = self._make_commits(["X"] * 20)
        result = compute_attention_spans(commits)
        self.assertEqual(len(result.spans), 1)
        self.assertEqual(result.mean_span, 20.0)
        self.assertEqual(result.focus, "deep_focus")
        self.assertAlmostEqual(result.fragmentation, 0.0)

    def test_all_different(self):
        commits = self._make_commits(["A", "B", "C", "D", "E"])
        result = compute_attention_spans(commits)
        self.assertEqual(len(result.spans), 5)
        self.assertEqual(result.mean_span, 1.0)
        self.assertEqual(result.focus, "scattered")
        self.assertAlmostEqual(result.fragmentation, 1.0)

    def test_two_commits_same(self):
        commits = self._make_commits(["A", "A"])
        result = compute_attention_spans(commits)
        self.assertEqual(len(result.spans), 1)
        self.assertAlmostEqual(result.mean_span, 2.0)

    def test_two_commits_different(self):
        commits = self._make_commits(["A", "B"])
        result = compute_attention_spans(commits)
        self.assertEqual(len(result.spans), 2)
        self.assertAlmostEqual(result.mean_span, 1.0)


if __name__ == "__main__":
    unittest.main()
