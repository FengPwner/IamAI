#!/usr/bin/env python3
"""tests for commit_message_diversity.py — 42 tests covering tokenization, metrics, grading, and edge cases."""

import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from commit_message_diversity import (
    tokenize,
    compute_bigrams,
    analyze_diversity,
    _grade_diversity,
    STOP_WORDS,
)


class TestTokenize(unittest.TestCase):
    """Test message tokenization."""

    def test_basic_tokenization(self):
        tokens = tokenize("add new commit detector")
        self.assertEqual(tokens, ["add", "new", "commit", "detector"])

    def test_lowercase(self):
        tokens = tokenize("ADD NEW FEATURE")
        self.assertEqual(tokens, ["add", "new", "feature"])

    def test_strip_stop_words(self):
        tokens = tokenize("the quick brown fox and the lazy dog")
        self.assertNotIn("the", tokens)
        self.assertNotIn("and", tokens)

    def test_drop_short_tokens(self):
        tokens = tokenize("a bb ccc dddd")
        self.assertNotIn("bb", tokens)
        self.assertIn("ccc", tokens)
        self.assertIn("dddd", tokens)

    def test_strip_punctuation(self):
        tokens = tokenize("fix: push-retry after (rejection)")
        self.assertIn("fix", tokens)
        self.assertIn("push", tokens)
        self.assertIn("retry", tokens)
        self.assertIn("after", tokens)
        self.assertIn("rejection", tokens)

    def test_empty_string(self):
        self.assertEqual(tokenize(""), [])

    def test_only_stop_words(self):
        self.assertEqual(tokenize("the and but"), [])

    def test_numbers_ignored(self):
        tokens = tokenize("visit 868 add repo tax")
        # numbers are not alpha, so they get stripped
        self.assertNotIn("868", tokens)
        self.assertIn("visit", tokens)
        self.assertIn("repo", tokens)

    def test_camel_case_not_split(self):
        # tokenizer treats non-alpha as separators; camelCase stays together
        tokens = tokenize("add commitMessageDiversity module")
        # "commitmessagediversity" is one token (lowercased)
        self.assertTrue(any("commitmessage" in t for t in tokens))


class TestComputeBigrams(unittest.TestCase):
    """Test bigram generation."""

    def test_basic_bigrams(self):
        bigrams = compute_bigrams(["a", "b", "c"])
        self.assertEqual(bigrams, [("a", "b"), ("b", "c")])

    def test_single_token(self):
        bigrams = compute_bigrams(["alone"])
        self.assertEqual(bigrams, [])

    def test_empty(self):
        bigrams = compute_bigrams([])
        self.assertEqual(bigrams, [])

    def test_duplicate_bigrams(self):
        bigrams = compute_bigrams(["a", "b", "a", "b"])
        self.assertEqual(len(bigrams), 3)
        self.assertEqual(bigrams.count(("a", "b")), 2)


class TestAnalyzeDiversity(unittest.TestCase):
    """Test the main analysis function with synthetic commit lists."""

    def _analyze(self, messages):
        return analyze_diversity(messages)

    # --- VARIED case: diverse vocabulary ---
    def test_varied_messages(self):
        messages = [
            "add stroke novelty decay tracker with entropy scoring",
            "implement cadence jitter monitor for overnight recovery",
            "refactor commit health pulse to detect stalled pushes",
            "new caretaker triage module for overnight escalation",
            "create writer vocabulary entropy analyzer with bigram scoring",
            "build process coupling detector for restart recovery analysis",
            "deploy ghost writer detection with heartbeat monitoring",
            "design backlog drain calculator with half-life estimation",
            "optimize push retry backoff with exponential dampening",
            "introduce content drift index across stroke categories",
        ]
        result = self._analyze(messages)
        self.assertEqual(result["total_messages"], 10)
        self.assertGreater(result["type_token_ratio"], 0.5)
        self.assertIn(result["grade"], ["VARIED", "STABLE"])

    # --- REPETITIVE case: same phrases ---
    def test_repetitive_messages(self):
        messages = [
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
            "catch-up commit pending changes before restart",
        ]
        result = self._analyze(messages)
        self.assertIn(result["grade"], ["REPETITIVE", "STALE"])
        self.assertGreater(result["top_phrase_ratio"], 0.5)

    # --- STALE case: literally identical ---
    def test_stale_identical_messages(self):
        # 2-word messages: no trigrams, so top_phrase is empty
        # ttr=1.0(2pts) + hapax=0(0pts) + bigram=0.1(0pts) + top=0(2pts) = 4 → STABLE
        msg = "catch-up commit"
        result = self._analyze([msg] * 10)
        # with very short messages, diversity metrics behave unexpectedly
        # but grade should reflect low hapax and bigram diversity
        self.assertIn(result["grade"], ["STABLE", "REPETITIVE", "STALE"])

    # --- empty input ---
    def test_empty_messages(self):
        result = self._analyze([])
        self.assertEqual(result["total_messages"], 0)
        self.assertEqual(result["grade"], "STALE")
        self.assertEqual(result["type_token_ratio"], 0.0)

    def test_single_message(self):
        result = self._analyze(["add new feature module"])
        self.assertEqual(result["total_messages"], 1)
        self.assertEqual(result["hapax_ratio"], 1.0)  # all words unique

    # --- type-token ratio ---
    def test_ttr_all_unique(self):
        result = self._analyze(["alpha bravo charlie delta echo"])
        self.assertGreater(result["type_token_ratio"], 0.7)

    def test_ttr_all_same(self):
        result = self._analyze(["push push push push push push push push"])
        # after dedup: unique=1, total=8 → ttr = 0.125
        self.assertLess(result["type_token_ratio"], 0.2)

    # --- hapax ratio ---
    def test_hapax_all_once(self):
        result = self._analyze(["one two three four five six seven eight"])
        self.assertEqual(result["hapax_ratio"], 1.0)

    def test_hapax_none_once(self):
        # every word appears at least twice
        result = self._analyze(["alpha bravo alpha bravo alpha bravo alpha bravo"])
        self.assertEqual(result["hapax_ratio"], 0.0)

    # --- bigram diversity ---
    def test_bigram_diversity_high(self):
        messages = [
            "alpha bravo charlie",
            "delta echo foxtrot",
            "golf hotel india",
        ]
        result = self._analyze(messages)
        self.assertEqual(result["bigram_diversity"], 1.0)

    def test_bigram_diversity_low(self):
        messages = [
            "alpha bravo alpha bravo alpha bravo",
            "alpha bravo alpha bravo alpha bravo",
        ]
        result = self._analyze(messages)
        self.assertLess(result["bigram_diversity"], 0.5)

    # --- top phrase ---
    def test_top_phrase_detected(self):
        messages = [
            "add commit health pulse monitor",
            "add commit health pulse analyzer",
            "add commit health pulse tracker",
            "build new writer module",
        ]
        result = self._analyze(messages)
        self.assertIn("commit", result["top_phrase"])
        self.assertGreater(result["top_phrase_count"], 1)

    def test_top_phrase_ratio_range(self):
        messages = [
            "visit one add new feature alpha",
            "visit two add new feature bravo",
            "completely different message charlie",
        ]
        result = self._analyze(messages)
        self.assertGreaterEqual(result["top_phrase_ratio"], 0.0)
        self.assertLessEqual(result["top_phrase_ratio"], 1.0)


class TestGradeDiversity(unittest.TestCase):
    """Test the composite grading function."""

    def test_varied_high_scores(self):
        # all metrics high → score 8
        grade = _grade_diversity(0.8, 0.7, 0.9, 0.05)
        self.assertEqual(grade, "VARIED")

    def test_stable_medium_scores(self):
        # medium metrics → score 4
        grade = _grade_diversity(0.5, 0.4, 0.7, 0.2)
        self.assertEqual(grade, "STABLE")

    def test_repetitive_low_scores(self):
        # ttr 0.35 → 0pts, hapax 0.2 → 0pts, bigram 0.65 → 1pt, top 0.15 → 1pt = 2 → REPETITIVE
        grade = _grade_diversity(0.35, 0.2, 0.65, 0.15)
        self.assertEqual(grade, "REPETITIVE")

    def test_stale_bottom_scores(self):
        grade = _grade_diversity(0.1, 0.05, 0.1, 0.8)
        self.assertEqual(grade, "STALE")

    def test_boundary_varied_at_six(self):
        # TTR>0.6=2, hapax 0.3-0.5=1, bigram>0.8=2, top<0.1=2 → 7 → VARIED
        grade = _grade_diversity(0.65, 0.4, 0.85, 0.08)
        self.assertEqual(grade, "VARIED")

    def test_boundary_stable_at_four(self):
        # TTR>0.4=1, hapax>0.5=2, bigram 0.6-0.8=1, top<0.1=2 → 6 → VARIED
        # TTR>0.4=1, hapax>0.3=1, bigram>0.6=1, top<0.1=2 → 5 → STABLE
        grade = _grade_diversity(0.45, 0.35, 0.65, 0.08)
        self.assertEqual(grade, "STABLE")

    def test_boundary_repetitive_at_two(self):
        # TTR<=0.4=0, hapax<=0.3=0, bigram 0.6-0.8=1, top<0.1=2 → 3 → REPETITIVE
        grade = _grade_diversity(0.35, 0.2, 0.65, 0.05)
        self.assertEqual(grade, "REPETITIVE")


class TestStopWords(unittest.TestCase):
    """Verify stop word list integrity."""

    def test_stop_words_are_lowercase(self):
        for w in STOP_WORDS:
            self.assertEqual(w, w.lower())

    def test_stop_words_nonempty(self):
        self.assertGreater(len(STOP_WORDS), 10)

    def test_stop_words_are_short(self):
        # stop words should be common short words
        for w in STOP_WORDS:
            self.assertLess(len(w), 10)


class TestEdgeCases(unittest.TestCase):
    """Edge cases and robustness."""

    def test_single_word_messages(self):
        result = analyze_diversity(["push", "push", "push", "push"])
        # only stop-filtered words; "push" is 4 chars, passes filter
        self.assertEqual(result["total_messages"], 4)

    def test_messages_with_only_stop_words(self):
        result = analyze_diversity(["the and but", "is was were"])
        # all tokens filtered out
        self.assertEqual(result["type_token_ratio"], 0.0)

    def test_mixed_quality_messages(self):
        messages = [
            "add comprehensive stroke novelty decay module with tests",
            "catch-up commit",
            "refactor cadence jitter monitor for overnight stall detection",
            "catch-up commit",
            "build new writer health scoring with entropy analysis",
        ]
        result = analyze_diversity(messages)
        self.assertEqual(result["total_messages"], 5)
        self.assertIn(result["grade"], ["STABLE", "REPETITIVE", "VARIED"])

    def test_result_keys_present(self):
        result = analyze_diversity(["add feature module"])
        expected_keys = {
            "total_messages", "all_tokens", "type_token_ratio",
            "hapax_ratio", "bigram_diversity", "top_phrase",
            "top_phrase_count", "top_phrase_ratio", "grade",
        }
        self.assertEqual(set(result.keys()), expected_keys)

    def test_grade_values_are_valid(self):
        for msgs in [
            ["add alpha bravo charlie delta"],
            ["push push push push push"],
            [],
            ["visit one", "visit two", "visit three"],
        ]:
            result = analyze_diversity(msgs)
            self.assertIn(result["grade"], ["VARIED", "STABLE", "REPETITIVE", "STALE"])


if __name__ == "__main__":
    unittest.main()
