#!/usr/bin/env python3
"""Tests for stroke_concept_mutation_rate.py — 65 tests covering tokenisation,
stemming, Jaccard distance, transition computation, classification, aggregate
health, rolling averages, summary statistics, CLI, and edge cases.

Written by QwenGo during caretaker visit, 2026-12-18.
"""

import json
import math
import os
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

# ensure tools/ is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import stroke_concept_mutation_rate as scm


# ── helpers ─────────────────────────────────────────────────────────────────

def make_stroke(seq: int, text: str, kind: str = "thought") -> dict:
    return {
        "seq": seq,
        "at": "2026-12-18T12:00:00+00:00",
        "kind": kind,
        "text": text,
    }


# ── tokenise tests ─────────────────────────────────────────────────────────

class TestTokenise(unittest.TestCase):
    """8 tests for the tokenize function."""

    def test_basic_sentence(self):
        tokens = scm.tokenize("The quick brown fox jumps over the lazy dog")
        self.assertIn("quick", tokens)
        self.assertIn("brown", tokens)
        # "the", "over" are function words → excluded
        self.assertNotIn("the", tokens)
        self.assertNotIn("over", tokens)

    def test_function_words_stripped(self):
        tokens = scm.tokenize("a test is not just about the data")
        # "a", "is", "not", "just", "about", "the" are all function words
        for fw in ["a", "is", "not", "just", "about", "the"]:
            self.assertNotIn(fw, tokens)
        # "test" should survive (after stemming)
        self.assertTrue(any("test" in t or "tes" in t for t in tokens))

    def test_short_words_excluded(self):
        tokens = scm.tokenize("it is a go or no situation")
        # "it", "is", "a", "go", "no" — all ≤ 2 chars or function words
        for w in ["it", "is", "a", "go", "no"]:
            self.assertNotIn(w, tokens)

    def test_empty_string(self):
        self.assertEqual(scm.tokenize(""), [])

    def test_only_function_words(self):
        tokens = scm.tokenize("the is are was and but or")
        self.assertEqual(tokens, [])

    def test_numbers_ignored(self):
        tokens = scm.tokenize("we have 42 files and 100 tests")
        # numbers are not captured by [a-zA-Z]+ regex
        self.assertNotIn("42", tokens)
        self.assertNotIn("100", tokens)
        # "files" → stem "fil", "tests" → stem "test"
        self.assertTrue(len(tokens) >= 1)

    def test_lowercased(self):
        tokens = scm.tokenize("AUTOMATION TESTING FRAMEWORK")
        # Should be stemmed and lowercased
        self.assertTrue(all(t == t.lower() for t in tokens))

    def test_repeated_words_produce_repeated_stems(self):
        tokens = scm.tokenize("testing tested tester testing")
        # All should stem to similar roots
        self.assertGreaterEqual(len(tokens), 3)


# ── stemming tests ─────────────────────────────────────────────────────────

class TestSimpleStem(unittest.TestCase):
    """6 tests for _simple_stem."""

    def test_short_words_unchanged(self):
        self.assertEqual(scm._simple_stem("the"), "the")
        self.assertEqual(scm._simple_stem("run"), "run")

    def test_ing_suffix(self):
        result = scm._simple_stem("reading")
        self.assertEqual(result, "read")

    def test_tion_suffix(self):
        result = scm._simple_stem("creation")
        # "ation" stripped: "crea" → but "crea" len 4 >= 3, so valid
        self.assertTrue(len(result) >= 3)

    def test_ed_suffix(self):
        result = scm._simple_stem("tested")
        self.assertEqual(result, "test")

    def test_ly_suffix(self):
        result = scm._simple_stem("quickly")
        self.assertEqual(result, "quick")

    def test_no_suffix_match(self):
        result = scm._simple_stem("python")
        self.assertEqual(result, "python")


# ── concept_set tests ──────────────────────────────────────────────────────

class TestConceptSet(unittest.TestCase):
    """3 tests for concept_set."""

    def test_deduplication(self):
        cs = scm.concept_set(["test", "test", "test"])
        self.assertEqual(cs, frozenset({"test"}))

    def test_empty_input(self):
        cs = scm.concept_set([])
        self.assertEqual(cs, frozenset())

    def test_preserves_distinct_concepts(self):
        cs = scm.concept_set(["alpha", "beta", "gamma"])
        self.assertEqual(len(cs), 3)


# ── Jaccard distance tests ────────────────────────────────────────────────

class TestJaccardDistance(unittest.TestCase):
    """7 tests for jaccard_distance."""

    def test_identical_sets(self):
        a = frozenset({"alpha", "beta", "gamma"})
        self.assertAlmostEqual(scm.jaccard_distance(a, a), 0.0)

    def test_disjoint_sets(self):
        a = frozenset({"alpha", "beta"})
        b = frozenset({"gamma", "delta"})
        self.assertAlmostEqual(scm.jaccard_distance(a, b), 1.0)

    def test_partial_overlap(self):
        a = frozenset({"alpha", "beta", "gamma"})
        b = frozenset({"beta", "gamma", "delta"})
        # |intersection| = 2, |union| = 4
        expected = 1.0 - 2 / 4
        self.assertAlmostEqual(scm.jaccard_distance(a, b), expected)

    def test_both_empty(self):
        self.assertAlmostEqual(
            scm.jaccard_distance(frozenset(), frozenset()), 0.0
        )

    def test_one_empty(self):
        a = frozenset({"alpha"})
        self.assertAlmostEqual(scm.jaccard_distance(a, frozenset()), 1.0)

    def test_subset(self):
        a = frozenset({"alpha", "beta", "gamma", "delta"})
        b = frozenset({"alpha"})
        # |intersection| = 1, |union| = 4
        expected = 1.0 - 1 / 4
        self.assertAlmostEqual(scm.jaccard_distance(a, b), expected)

    def test_symmetry(self):
        a = frozenset({"alpha", "beta"})
        b = frozenset({"beta", "gamma"})
        self.assertAlmostEqual(
            scm.jaccard_distance(a, b), scm.jaccard_distance(b, a)
        )


# ── transition computation tests ──────────────────────────────────────────

class TestComputeTransition(unittest.TestCase):
    """8 tests for compute_transition."""

    def test_identical_windows(self):
        tokens = [["alpha", "beta", "gamma"]]
        t = scm.compute_transition(tokens, tokens, 0, 1)
        self.assertAlmostEqual(t.mutation_rate, 0.0)
        self.assertEqual(t.classification, "stagnant")
        self.assertEqual(t.gained, 0)
        self.assertEqual(t.lost, 0)

    def test_completely_different_windows(self):
        a = [["alpha", "beta"]]
        b = [["gamma", "delta"]]
        t = scm.compute_transition(a, b, 0, 1)
        self.assertAlmostEqual(t.mutation_rate, 1.0)
        self.assertEqual(t.classification, "volatile")
        self.assertEqual(t.gained, 2)
        self.assertEqual(t.lost, 2)

    def test_partial_overlap(self):
        a = [["alpha", "beta", "gamma"]]
        b = [["beta", "gamma", "delta"]]
        t = scm.compute_transition(a, b, 0, 1)
        # Jaccard: |{beta,gamma}| / |{alpha,beta,gamma,delta}| = 2/4
        self.assertAlmostEqual(t.mutation_rate, 0.5)
        self.assertEqual(t.classification, "evolving")

    def test_gain_and_loss_ratios(self):
        a = [["alpha", "beta"]]
        b = [["beta", "gamma"]]
        t = scm.compute_transition(a, b, 0, 1)
        self.assertEqual(t.gained, 1)
        self.assertEqual(t.lost, 1)
        self.assertAlmostEqual(t.gain_ratio, 0.5)  # 1/2
        self.assertAlmostEqual(t.loss_ratio, 0.5)  # 1/2

    def test_stable_classification(self):
        # Need mutation rate between 0.15 and 0.35
        # 8 shared, 1 unique in A, 1 unique in B → union=10
        # Jaccard = 1 - 8/10 = 0.2 → "stable"
        a = [["shared1", "shared2", "shared3", "shared4",
              "shared5", "shared6", "shared7", "shared8", "onlya"]]
        b = [["shared1", "shared2", "shared3", "shared4",
              "shared5", "shared6", "shared7", "shared8", "onlyb"]]
        t = scm.compute_transition(a, b, 0, 1)
        # Jaccard distance = 1 - 8/10 = 0.2
        self.assertAlmostEqual(t.mutation_rate, 0.2)
        self.assertEqual(t.classification, "stable")

    def test_empty_windows(self):
        t = scm.compute_transition([[]], [[]], 0, 1)
        self.assertAlmostEqual(t.mutation_rate, 0.0)
        self.assertEqual(t.classification, "stagnant")

    def test_window_indices_stored(self):
        t = scm.compute_transition([["a"]], [["b"]], 5, 6)
        self.assertEqual(t.window_a, 5)
        self.assertEqual(t.window_b, 6)

    def test_multi_stroke_window(self):
        a = [["alpha", "beta"], ["gamma", "delta"]]
        b = [["delta", "epsilon"], ["zeta", "eta"]]
        t = scm.compute_transition(a, b, 0, 1)
        # A concepts: {alpha, beta, gamma, delta}
        # B concepts: {delta, epsilon, zeta, eta}
        # shared: {delta} → 1
        # union: 7 concepts
        # Jaccard distance = 1 - 1/7 ≈ 0.857
        self.assertAlmostEqual(t.mutation_rate, 1.0 - 1 / 7, places=3)
        self.assertEqual(t.classification, "volatile")


# ── aggregate classification tests ────────────────────────────────────────

class TestClassifyAggregate(unittest.TestCase):
    """7 tests for classify_aggregate."""

    def _make_transition(self, cls: str) -> scm.Transition:
        return scm.Transition(
            window_a=0, window_b=1,
            concepts_a=10, concepts_b=10,
            shared=5, gained=5, lost=5,
            mutation_rate=0.5, gain_ratio=0.5, loss_ratio=0.5,
            classification=cls,
        )

    def test_healthy(self):
        transitions = [self._make_transition("evolving")] * 6
        transitions += [self._make_transition("stable")] * 4
        health, counts = scm.classify_aggregate(transitions)
        self.assertEqual(health, "healthy")
        self.assertEqual(counts["evolving"], 6)

    def test_plateauing(self):
        transitions = [self._make_transition("stagnant")] * 4
        transitions += [self._make_transition("stable")] * 4
        transitions += [self._make_transition("evolving")] * 2
        health, _ = scm.classify_aggregate(transitions)
        self.assertEqual(health, "plateauing")

    def test_erratic(self):
        transitions = [self._make_transition("volatile")] * 6
        transitions += [self._make_transition("evolving")] * 4
        health, _ = scm.classify_aggregate(transitions)
        self.assertEqual(health, "erratic")

    def test_mixed(self):
        transitions = [self._make_transition("stagnant")] * 3
        transitions += [self._make_transition("stable")] * 2
        transitions += [self._make_transition("evolving")] * 3
        transitions += [self._make_transition("volatile")] * 2
        health, _ = scm.classify_aggregate(transitions)
        self.assertEqual(health, "mixed")

    def test_empty(self):
        health, counts = scm.classify_aggregate([])
        self.assertEqual(health, "unknown")
        self.assertEqual(counts, {})

    def test_all_evolving(self):
        transitions = [self._make_transition("evolving")] * 10
        health, _ = scm.classify_aggregate(transitions)
        self.assertEqual(health, "healthy")

    def test_boundary_50_pct(self):
        transitions = [self._make_transition("evolving")] * 5
        transitions += [self._make_transition("stable")] * 5
        health, _ = scm.classify_aggregate(transitions)
        self.assertEqual(health, "healthy")


# ── windowing tests ───────────────────────────────────────────────────────

class TestWindowStrokes(unittest.TestCase):
    """4 tests for window_strokes."""

    def test_exact_division(self):
        strokes = [make_stroke(i, f"text {i}") for i in range(20)]
        windows = scm.window_strokes(strokes, 10)
        self.assertEqual(len(windows), 2)
        self.assertEqual(len(windows[0]), 10)
        self.assertEqual(len(windows[1]), 10)

    def test_remainder(self):
        strokes = [make_stroke(i, f"text {i}") for i in range(25)]
        windows = scm.window_strokes(strokes, 10)
        self.assertEqual(len(windows), 3)
        self.assertEqual(len(windows[2]), 5)

    def test_single_window(self):
        strokes = [make_stroke(i, f"text {i}") for i in range(5)]
        windows = scm.window_strokes(strokes, 10)
        self.assertEqual(len(windows), 1)

    def test_empty(self):
        windows = scm.window_strokes([], 10)
        self.assertEqual(len(windows), 0)


# ── summary stats tests ───────────────────────────────────────────────────

class TestSummaryStats(unittest.TestCase):
    """5 tests for summary_stats."""

    def _make_transitions(self, rates):
        return [
            scm.Transition(
                window_a=i, window_b=i + 1,
                concepts_a=10, concepts_b=10,
                shared=5, gained=5, lost=5,
                mutation_rate=r, gain_ratio=0.5, loss_ratio=0.5,
                classification="evolving",
            )
            for i, r in enumerate(rates)
        ]

    def test_empty(self):
        stats = scm.summary_stats([])
        self.assertEqual(stats["count"] if "count" in stats else stats.get("transition_count"), 0)

    def test_single_transition(self):
        transitions = self._make_transitions([0.5])
        stats = scm.summary_stats(transitions)
        self.assertEqual(stats["transition_count"], 1)
        self.assertAlmostEqual(stats["mean_mutation"], 0.5)
        self.assertAlmostEqual(stats["stddev_mutation"], 0.0)

    def test_multiple_transitions(self):
        transitions = self._make_transitions([0.2, 0.4, 0.6])
        stats = scm.summary_stats(transitions)
        self.assertEqual(stats["transition_count"], 3)
        self.assertAlmostEqual(stats["mean_mutation"], 0.4)

    def test_min_max(self):
        transitions = self._make_transitions([0.1, 0.9, 0.5])
        stats = scm.summary_stats(transitions)
        self.assertAlmostEqual(stats["min_mutation"], 0.1)
        self.assertAlmostEqual(stats["max_mutation"], 0.9)

    def test_median(self):
        transitions = self._make_transitions([0.1, 0.5, 0.9])
        stats = scm.summary_stats(transitions)
        self.assertAlmostEqual(stats["median_mutation"], 0.5)


# ── rolling average tests ────────────────────────────────────────────────

class TestRollingAverage(unittest.TestCase):
    """4 tests for rolling_average."""

    def _make_transitions(self, rates):
        return [
            scm.Transition(
                window_a=i, window_b=i + 1,
                concepts_a=10, concepts_b=10,
                shared=5, gained=5, lost=5,
                mutation_rate=r, gain_ratio=0.5, loss_ratio=0.5,
                classification="evolving",
            )
            for i, r in enumerate(rates)
        ]

    def test_single_element(self):
        transitions = self._make_transitions([0.5])
        avgs = scm.rolling_average(transitions, span=3)
        self.assertEqual(len(avgs), 1)
        self.assertAlmostEqual(avgs[0], 0.5)

    def test_span_larger_than_data(self):
        transitions = self._make_transitions([0.2, 0.4])
        avgs = scm.rolling_average(transitions, span=10)
        self.assertAlmostEqual(avgs[0], 0.2)
        self.assertAlmostEqual(avgs[1], 0.3)  # (0.2 + 0.4) / 2

    def test_exact_span(self):
        transitions = self._make_transitions([0.1, 0.2, 0.3, 0.4, 0.5])
        avgs = scm.rolling_average(transitions, span=3)
        # Last element: (0.3 + 0.4 + 0.5) / 3 = 0.4
        self.assertAlmostEqual(avgs[-1], 0.4)

    def test_span_one(self):
        transitions = self._make_transitions([0.1, 0.2, 0.3])
        avgs = scm.rolling_average(transitions, span=1)
        self.assertAlmostEqual(avgs[0], 0.1)
        self.assertAlmostEqual(avgs[1], 0.2)
        self.assertAlmostEqual(avgs[2], 0.3)


# ── full analysis pipeline tests ──────────────────────────────────────────

class TestAnalyze(unittest.TestCase):
    """6 tests for the analyze function."""

    def test_insufficient_data(self):
        strokes = [make_stroke(i, f"text {i}") for i in range(5)]
        transitions, health, counts = scm.analyze(strokes, window_size=10)
        self.assertEqual(len(transitions), 0)
        self.assertEqual(health, "unknown")

    def test_basic_pipeline(self):
        # Create strokes with evolving vocabulary
        strokes = []
        for i in range(40):
            text = f"concept_{i} idea_{i} thought_{i} analysis pattern"
            strokes.append(make_stroke(i, text))
        transitions, health, counts = scm.analyze(strokes, window_size=10)
        self.assertGreater(len(transitions), 0)
        self.assertIn(health, ("healthy", "plateauing", "erratic", "mixed"))

    def test_stagnant_writer(self):
        # Same text repeated
        strokes = [
            make_stroke(i, "the same old idea keeps repeating forever")
            for i in range(40)
        ]
        transitions, health, _ = scm.analyze(strokes, window_size=10)
        rates = [t.mutation_rate for t in transitions]
        self.assertTrue(all(r < 0.15 for r in rates))

    def test_volatile_writer(self):
        # Completely different vocabulary each window
        # Use alphabetic-only words that don't share stems
        import string
        words_pool = []
        # Generate 160 unique alphabetic words
        for i in range(160):
            w = "word" + chr(97 + (i % 26)) + chr(97 + (i // 26))
            words_pool.append(w)
        strokes = []
        for i in range(40):
            # Each stroke gets 4 unique words from a non-overlapping slice
            text = " ".join(words_pool[i * 4: i * 4 + 4])
            strokes.append(make_stroke(i, text))
        transitions, health, _ = scm.analyze(strokes, window_size=10)
        rates = [t.mutation_rate for t in transitions]
        # All transitions should show high mutation (mostly different words)
        self.assertTrue(all(r > 0.4 for r in rates))

    def test_transition_count(self):
        strokes = [make_stroke(i, f"text_{i}") for i in range(30)]
        transitions, _, _ = scm.analyze(strokes, window_size=10)
        # 30 strokes / 10 per window = 3 windows → 2 transitions
        self.assertEqual(len(transitions), 2)

    def test_health_label_is_valid(self):
        strokes = [
            make_stroke(i, f"alpha beta gamma delta epsilon {i}")
            for i in range(50)
        ]
        _, health, _ = scm.analyze(strokes, window_size=10)
        self.assertIn(health, ("healthy", "plateauing", "erratic", "mixed"))


# ── CLI tests ──────────────────────────────────────────────────────────────

class TestCLI(unittest.TestCase):
    """5 tests for the main() CLI function."""

    def _write_strokes(self, n: int) -> str:
        """Write n strokes to a temp file and return the path."""
        path = tempfile.mktemp(suffix=".jsonl")
        with open(path, "w") as f:
            for i in range(n):
                stroke = make_stroke(
                    i, f"concept_{i} idea_{i} pattern_{i} analysis"
                )
                f.write(json.dumps(stroke) + "\n")
        return path

    def test_json_output(self):
        path = self._write_strokes(40)
        try:
            result = scm.main(["--strokes", path, "--json", "--window", "10"])
            self.assertEqual(result, 0)
        finally:
            os.unlink(path)

    def test_human_output(self):
        path = self._write_strokes(40)
        try:
            # Capture stdout
            old_stdout = sys.stdout
            sys.stdout = StringIO()
            result = scm.main(["--strokes", path, "--window", "10"])
            output = sys.stdout.getvalue()
            sys.stdout = old_stdout
            # Exit code 0=healthy, 1=plateauing, 2=erratic — all valid
            self.assertIn(result, (0, 1, 2))
            self.assertIn("concept mutation rate report", output)
        finally:
            os.unlink(path)

    def test_missing_file(self):
        result = scm.main(["--strokes", "/nonexistent/path.jsonl"])
        self.assertEqual(result, 3)

    def test_insufficient_data(self):
        path = self._write_strokes(5)
        try:
            result = scm.main(["--strokes", path, "--window", "10"])
            self.assertEqual(result, 4)
        finally:
            os.unlink(path)

    def test_tail_option(self):
        path = self._write_strokes(100)
        try:
            result = scm.main([
                "--strokes", path, "--tail", "40",
                "--window", "10", "--json",
            ])
            self.assertEqual(result, 0)
        finally:
            os.unlink(path)


# ── edge case tests ───────────────────────────────────────────────────────

class TestEdgeCases(unittest.TestCase):
    """7 tests for edge cases."""

    def test_stroke_with_no_text(self):
        strokes = [
            {"seq": 1, "kind": "thought"},
            {"seq": 2, "kind": "thought", "text": ""},
        ]
        tokens = [scm.tokenize(s.get("text", "")) for s in strokes]
        self.assertEqual(tokens[0], [])
        self.assertEqual(tokens[1], [])

    def test_very_long_text(self):
        text = " ".join([f"word_{i}" for i in range(1000)])
        tokens = scm.tokenize(text)
        self.assertGreater(len(tokens), 100)

    def test_special_characters(self):
        tokens = scm.tokenize("hello---world...test!!!")
        self.assertIn("hello", tokens)
        self.assertIn("world", tokens)

    def test_unicode_text(self):
        tokens = scm.tokenize("café résumé naïve")
        # Our regex only matches [a-zA-Z]+, so accented chars split
        self.assertTrue(len(tokens) >= 0)  # No crash

    def test_single_word_strokes(self):
        a = [["alpha"]]
        b = [["beta"]]
        t = scm.compute_transition(a, b, 0, 1)
        self.assertAlmostEqual(t.mutation_rate, 1.0)

    def test_large_window(self):
        strokes = [make_stroke(i, f"text_{i} idea_{i}") for i in range(100)]
        transitions, health, _ = scm.analyze(strokes, window_size=50)
        self.assertEqual(len(transitions), 1)

    def test_format_report_empty(self):
        report = scm.format_report([], "unknown", {}, {"transition_count": 0})
        self.assertIn("unknown", report)


if __name__ == "__main__":
    unittest.main()
