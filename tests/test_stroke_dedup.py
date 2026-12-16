"""Tests for iamai.stroke_dedup.

Covers normalise(), trigrams(), jaccard(), DedupFilter streaming API,
find_duplicates() batch scan, and dedup_report() formatting.
"""

import pytest

from iamai.stroke_dedup import (
    DEFAULT_THRESHOLD,
    DEFAULT_WINDOW,
    DedupFilter,
    DuplicateHit,
    dedup_report,
    find_duplicates,
    jaccard,
    normalise,
    trigrams,
)


# ── normalise() ─────────────────────────────────────────────────────────────


class TestNormalise:
    def test_lowercase(self):
        assert normalise("Hello WORLD") == "hello world"

    def test_collapse_whitespace(self):
        assert normalise("  too   many   spaces  ") == "too many spaces"

    def test_strip_stats_tail(self):
        text = "a repo that accumulates At this moment: 7601 strokes"
        assert normalise(text) == "a repo that accumulates"

    def test_strip_stats_tail_case_insensitive(self):
        text = "some thought AT THIS MOMENT: 42 files"
        assert normalise(text) == "some thought"

    def test_empty(self):
        assert normalise("") == ""

    def test_only_stats(self):
        text = "At this moment: 100 files"
        assert normalise(text) == ""

    def test_newlines_collapsed(self):
        assert normalise("line\none\nline\ntwo") == "line one line two"


# ── trigrams() ──────────────────────────────────────────────────────────────


class TestTrigrams:
    def test_basic(self):
        result = trigrams("hello")
        assert result == {"hel", "ell", "llo"}

    def test_short_text(self):
        assert trigrams("ab") == {"ab"}

    def test_single_char(self):
        assert trigrams("a") == {"a"}

    def test_empty(self):
        assert trigrams("") == set()

    def test_exact_three(self):
        assert trigrams("abc") == {"abc"}


# ── jaccard() ───────────────────────────────────────────────────────────────


class TestJaccard:
    def test_identical_sets(self):
        assert jaccard({"a", "b", "c"}, {"a", "b", "c"}) == 1.0

    def test_disjoint(self):
        assert jaccard({"a", "b"}, {"c", "d"}) == 0.0

    def test_partial_overlap(self):
        a = {"a", "b", "c", "d"}
        b = {"c", "d", "e", "f"}
        # intersection = {c, d} = 2, union = {a,b,c,d,e,f} = 6
        assert abs(jaccard(a, b) - 2 / 6) < 1e-9

    def test_empty_both(self):
        assert jaccard(set(), set()) == 1.0

    def test_one_empty(self):
        assert jaccard({"a"}, set()) == 0.0
        assert jaccard(set(), {"a"}) == 0.0


# ── DuplicateHit ────────────────────────────────────────────────────────────


class TestDuplicateHit:
    def test_is_exact_at_100(self):
        h = DuplicateHit(index=5, original=2, similarity=1.0, text="dup")
        assert h.is_exact is True

    def test_not_exact_below_100(self):
        h = DuplicateHit(index=5, original=2, similarity=0.85, text="dup")
        assert h.is_exact is False

    def test_frozen(self):
        h = DuplicateHit(index=5, original=2, similarity=0.9, text="dup")
        with pytest.raises(AttributeError):
            h.index = 10


# ── DedupFilter: basic streaming ────────────────────────────────────────────


class TestDedupFilterBasic:
    def test_novel_strokes_not_flagged(self):
        f = DedupFilter(window_size=10, threshold=0.65)
        assert f.is_duplicate("the sky is blue today") is False
        assert f.is_duplicate("automation requires vigilance") is False
        assert f.is_duplicate("naming things is the hardest part") is False

    def test_exact_duplicate_flagged(self):
        f = DedupFilter(window_size=10, threshold=0.65)
        text = "a repo that only accumulates is a landfill"
        f.accept(text)
        assert f.is_duplicate(text) is True

    def test_near_duplicate_flagged(self):
        f = DedupFilter(window_size=10, threshold=0.65)
        f.accept("automation fails quietly so the log has to say something")
        # slight variation
        assert (
            f.is_duplicate("automation fails silently so the log has to say something")
            is True
        )

    def test_different_strokes_not_flagged(self):
        f = DedupFilter(window_size=10, threshold=0.65)
        f.accept("the quick brown fox jumps over the lazy dog")
        assert f.is_duplicate("completely different thought about architecture") is False

    def test_empty_text_never_duplicate(self):
        f = DedupFilter()
        f.accept("something real")
        assert f.is_duplicate("") is False
        assert f.is_duplicate("   ") is False


# ── DedupFilter: check_and_accept ───────────────────────────────────────────


class TestCheckAndAccept:
    def test_novel_returns_false_and_adds(self):
        f = DedupFilter()
        assert f.check_and_accept("first thought") is False
        assert f.accepted == 1

    def test_duplicate_returns_true_and_skips(self):
        f = DedupFilter()
        f.check_and_accept("first thought")
        assert f.check_and_accept("first thought") is True
        assert f.rejected == 1
        assert f.accepted == 1  # not incremented

    def test_sequence(self):
        f = DedupFilter()
        strokes = ["alpha", "beta", "alpha", "gamma", "alpha", "beta"]
        results = [f.check_and_accept(s) for s in strokes]
        # alpha(accept), beta(accept), alpha(dup), gamma(accept), alpha(dup), beta(dup)
        assert results == [False, False, True, False, True, True]
        assert f.accepted == 3
        assert f.rejected == 3


# ── DedupFilter: window behaviour ───────────────────────────────────────────


class TestDedupFilterWindow:
    def test_window_eviction(self):
        f = DedupFilter(window_size=3, threshold=0.65)
        f.accept("stroke alpha")
        f.accept("stroke beta")
        f.accept("stroke gamma")
        # alpha is still in window
        assert f.is_duplicate("stroke alpha") is True
        # push one more to evict alpha
        f.accept("stroke delta")
        # alpha should now be gone from the window
        assert f.is_duplicate("stroke alpha") is False

    def test_default_window_size(self):
        f = DedupFilter()
        assert f.window_size == DEFAULT_WINDOW
        assert f.threshold == DEFAULT_THRESHOLD


# ── DedupFilter: counters and reset ─────────────────────────────────────────


class TestDedupFilterCounters:
    def test_dup_rate_zero_initially(self):
        f = DedupFilter()
        assert f.dup_rate == 0.0

    def test_dup_rate_calculation(self):
        f = DedupFilter()
        f.check_and_accept("one")
        f.check_and_accept("two")
        f.check_and_accept("one")  # dup
        f.check_and_accept("three")
        f.check_and_accept("one")  # dup
        # accepted=3, rejected=2, total=5, rate=0.4
        assert abs(f.dup_rate - 0.4) < 1e-9

    def test_reset(self):
        f = DedupFilter()
        f.check_and_accept("hello")
        f.check_and_accept("hello")
        f.reset()
        assert f.accepted == 0
        assert f.rejected == 0
        assert f.is_duplicate("hello") is False  # window cleared


# ── find_duplicates() ───────────────────────────────────────────────────────


class TestFindDuplicates:
    def test_no_duplicates(self):
        strokes = ["alpha thought", "beta thinking", "gamma idea"]
        hits = find_duplicates(strokes)
        assert len(hits) == 0

    def test_detects_exact_duplicate(self):
        strokes = ["hello world", "something else", "hello world"]
        hits = find_duplicates(strokes)
        assert len(hits) == 1
        assert hits[0].index == 2
        assert hits[0].original == 0
        assert hits[0].is_exact is True

    def test_detects_near_duplicate(self):
        strokes = [
            "the log must say something even when nothing happened",
            "a completely different sentence",
            "the log must say something even when nothing occurs",
        ]
        hits = find_duplicates(strokes, threshold=0.50)
        assert len(hits) >= 1
        assert hits[0].index == 2

    def test_window_respected(self):
        # with window=1, only the immediately preceding stroke is compared
        strokes = ["alpha", "beta", "gamma", "alpha"]
        hits = find_duplicates(strokes, window_size=1, threshold=0.65)
        # "alpha" at index 3: window only contains "gamma", no match
        assert len(hits) == 0

    def test_empty_input(self):
        assert find_duplicates([]) == []

    def test_multiple_duplicates_sorted(self):
        strokes = ["aaa", "bbb", "aaa", "bbb", "ccc"]
        hits = find_duplicates(strokes, threshold=0.65)
        indices = [h.index for h in hits]
        assert indices == sorted(indices)

    def test_stats_tail_stripped(self):
        strokes = [
            "naming is hard because a bad name is cheap to type. At this moment: 100 files",
            "totally unrelated thought about something",
            "naming is hard because a bad name is cheap to type. At this moment: 200 files",
        ]
        # After stripping "At this moment: …", strokes 0 and 2 are identical
        hits = find_duplicates(strokes, threshold=0.65)
        assert len(hits) == 1
        assert hits[0].index == 2


# ── dedup_report() ──────────────────────────────────────────────────────────


class TestDedupReport:
    def test_clean_stream(self):
        report = dedup_report(["alpha", "beta", "gamma"])
        assert "0 duplicates" in report
        assert "clean" in report

    def test_with_duplicates(self):
        strokes = ["same thought", "other", "same thought", "same thought"]
        report = dedup_report(strokes, threshold=0.65)
        assert "4 strokes" in report
        assert "duplicates" in report

    def test_exact_vs_near(self):
        strokes = ["hello world", "hello world", "hallo world"]
        report = dedup_report(strokes, threshold=0.50)
        assert "exact" in report or "near" in report

    def test_empty(self):
        report = dedup_report([])
        assert "0 strokes" in report
