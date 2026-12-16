"""Tests for iamai.stroke_diversity_guard.

Covers the guard() function and window_stats() helper.
The module is designed to be a cheap pre-flight check: < 1ms for a typical
window of 10–20 strokes. These tests verify correctness at the boundaries.
"""

import pytest

from iamai.stroke_diversity_guard import Verdict, guard, window_stats


# ── guard(): basic pass/block ────────────────────────────────────────────────


class TestGuardVerdict:
    def test_empty_recent_always_passes(self):
        v = guard("anything goes", recent=[], threshold=0.6)
        assert v.ok is True
        assert v.nearest_index == -1

    def test_empty_candidate_passes(self):
        v = guard("", recent=["some stroke", "another stroke"], threshold=0.6)
        assert v.ok is True

    def test_identical_stroke_blocked(self):
        recent = ["retry.py is already in the pool of 9 modules, nothing new to add there"]
        candidate = "retry.py is already in the pool of 9 modules, nothing new to add there"
        v = guard(candidate, recent, threshold=0.6)
        assert v.ok is False
        assert v.max_overlap == 1.0
        assert v.nearest_index == 0

    def test_near_duplicate_blocked(self):
        recent = [
            "parse_kv.py is already in the pool of 9 modules, nothing new to add there",
            "retry.py is already in the pool of 9 modules, nothing new to add there",
            "chunk_text.py is already in the pool of 9 modules, nothing new to add there",
        ]
        # Same template, just a different module name
        candidate = "bloom_filter.py is already in the pool of 9 modules, nothing new to add there"
        v = guard(candidate, recent, threshold=0.6)
        assert v.ok is False
        assert v.max_overlap > 0.6
        assert 0 <= v.nearest_index < len(recent)

    def test_genuinely_new_stroke_passes(self):
        recent = [
            "retry.py is already in the pool of 9 modules",
            "chunk_text.py is already in the pool of 9 modules",
        ]
        candidate = (
            "the caretaker noticed the content loop at visit 834 and wrote a "
            "diversity guard to break the cycle before the tree filled up with "
            "mechanical repetition"
        )
        v = guard(candidate, recent, threshold=0.6)
        assert v.ok is True
        assert v.max_overlap < 0.6

    def test_threshold_boundary_low_threshold_blocks_more(self):
        recent = ["the quick brown fox jumps over the lazy dog"]
        candidate = "the quick brown cat jumps over the lazy dog"
        v_loose = guard(candidate, recent, threshold=0.9)
        v_tight = guard(candidate, recent, threshold=0.5)
        # At tight threshold, the similar sentence should be blocked
        assert v_tight.ok is False
        # At loose threshold, same sentence might still pass if overlap < 0.9
        # (depends on exact Jaccard — "fox" vs "cat" swaps one token)

    def test_nearest_index_points_to_most_similar(self):
        recent = [
            "completely different topic about weather and seasons",
            "retry.py is already in the pool of 9 modules, nothing new to add there",
            "another unrelated observation about architecture choices",
        ]
        candidate = "retry.py is already in the pool of 9 modules, nothing new"
        v = guard(candidate, recent, threshold=0.6)
        assert v.nearest_index == 1

    def test_verdict_is_frozen(self):
        v = guard("hello", ["hello"])
        with pytest.raises(AttributeError):
            v.ok = True  # type: ignore[misc]


# ── guard(): window size behaviour ──────────────────────────────────────────


class TestGuardWindowSize:
    def test_single_recent_stroke(self):
        v = guard("brand new content", ["old content"], threshold=0.6)
        assert v.ok is True

    def test_large_window_still_fast(self):
        # 100 strokes — should still complete in well under 1 second
        recent = [f"stroke number {i} with some filler text to make it longer" for i in range(100)]
        candidate = "a completely different observation about the nature of append-only logs"
        v = guard(candidate, recent, threshold=0.6)
        assert v.ok is True
        # nearest_index may be -1 if there is zero token overlap at all
        assert v.nearest_index >= -1


# ── window_stats() ──────────────────────────────────────────────────────────


class TestWindowStats:
    def test_empty_window(self):
        s = window_stats([])
        assert s["size"] == 0
        assert s["avg_pairwise"] == 0.0

    def test_single_stroke_window(self):
        s = window_stats(["only one stroke here"])
        assert s["size"] == 1

    def test_two_stroke_window(self):
        s = window_stats(["hello world", "hello world"])
        assert s["size"] == 2
        assert s["avg_pairwise"] == 1.0  # identical → Jaccard 1.0
        assert s["min_pairwise"] == 1.0
        assert s["max_pairwise"] == 1.0

    def test_diverse_window_has_low_overlap(self):
        recent = [
            "the architecture of append-only systems forces honest documentation",
            "cadence recovery after a container reclamation takes roughly three ticks",
            "bloom filters trade false positives for constant memory usage",
        ]
        s = window_stats(recent)
        assert s["size"] == 3
        assert s["avg_pairwise"] < 0.3  # these are quite different
        assert s["min_pairwise"] >= 0.0

    def test_repetitive_window_has_high_overlap(self):
        recent = [
            "parse_kv.py is already in the pool of 9 modules, nothing new",
            "retry.py is already in the pool of 9 modules, nothing new",
            "chunk_text.py is already in the pool of 9 modules, nothing new",
        ]
        s = window_stats(recent)
        assert s["avg_pairwise"] > 0.7  # mechanically repetitive
