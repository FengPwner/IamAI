"""Tests for iamai.suffix_anchor_detector."""

from __future__ import annotations

import pytest

from iamai.suffix_anchor_detector import (
    DEFAULT_ANCHOR,
    MIN_STROKES_FOR_VERDICT,
    SuffixAnchorReport,
    detect_suffix_anchor,
)


# ── helpers ──────────────────────────────────────────────────────────────

def _make_strokes(n: int, anchor: str = DEFAULT_ANCHOR, ratio: float = 1.0) -> list[str]:
    """Generate n stroke texts; `ratio` fraction of them contain `anchor`."""
    result = []
    for i in range(n):
        if i < int(n * ratio):
            result.append(f"observation number {i} {anchor} {i * 100} lines")
        else:
            result.append(f"observation number {i} without the suffix pattern")
    return result


# ── empty / edge input ───────────────────────────────────────────────────

class TestEdgeInput:
    def test_empty_list(self):
        r = detect_suffix_anchor([])
        assert r.verdict == "clean"
        assert r.total_strokes == 0
        assert r.anchor_count == 0
        assert r.anchor_ratio == 0.0
        assert r.sample_matches == ()

    def test_single_stroke_with_anchor(self):
        r = detect_suffix_anchor([f"hello {DEFAULT_ANCHOR} 42"])
        # below MIN_STROKES_FOR_VERDICT → clean
        assert r.verdict == "clean"
        assert r.anchor_count == 1

    def test_single_stroke_without_anchor(self):
        r = detect_suffix_anchor(["just a normal thought"])
        assert r.verdict == "clean"
        assert r.anchor_count == 0

    def test_below_minimum_strokes(self):
        strokes = [f"text {DEFAULT_ANCHOR} {i}" for i in range(MIN_STROKES_FOR_VERDICT - 1)]
        r = detect_suffix_anchor(strokes)
        assert r.verdict == "clean"  # not enough data

    def test_exactly_minimum_strokes(self):
        strokes = [f"text {DEFAULT_ANCHOR} {i}" for i in range(MIN_STROKES_FOR_VERDICT)]
        r = detect_suffix_anchor(strokes)
        assert r.verdict == "locked"


# ── verdict classification ───────────────────────────────────────────────

class TestVerdicts:
    def test_locked_at_100_percent(self):
        strokes = _make_strokes(20, ratio=1.0)
        r = detect_suffix_anchor(strokes)
        assert r.verdict == "locked"
        assert r.anchor_ratio == 1.0
        assert r.anchor_count == 20

    def test_locked_at_threshold_boundary(self):
        strokes = _make_strokes(10, ratio=0.8)
        r = detect_suffix_anchor(strokes, threshold=0.8)
        assert r.verdict == "locked"
        assert r.anchor_ratio == 0.8

    def test_mild_at_half_threshold(self):
        strokes = _make_strokes(10, ratio=0.4)
        r = detect_suffix_anchor(strokes, threshold=0.8)
        assert r.verdict == "mild"

    def test_clean_below_half_threshold(self):
        strokes = _make_strokes(10, ratio=0.2)
        r = detect_suffix_anchor(strokes, threshold=0.8)
        assert r.verdict == "clean"

    def test_clean_at_zero_anchor(self):
        strokes = ["no anchor here", "nor here", "clean thought",
                    "another clean one", "still clean"]
        r = detect_suffix_anchor(strokes)
        assert r.verdict == "clean"
        assert r.anchor_count == 0


# ── custom anchor ────────────────────────────────────────────────────────

class TestCustomAnchor:
    def test_custom_anchor_string(self):
        anchor = "|| STAT:"
        strokes = [f"thought {i} {anchor} {i*10}" for i in range(10)]
        r = detect_suffix_anchor(strokes, anchor=anchor)
        assert r.verdict == "locked"
        assert r.anchor == anchor

    def test_unicode_anchor(self):
        anchor = "—— 当前："
        strokes = [f"想法 {i} {anchor} {i*10}行" for i in range(10)]
        r = detect_suffix_anchor(strokes, anchor=anchor)
        assert r.verdict == "locked"

    def test_anchor_not_present(self):
        strokes = [f"thought {i} -- measured now: {i}" for i in range(10)]
        r = detect_suffix_anchor(strokes, anchor="|| DIFFERENT:")
        assert r.verdict == "clean"
        assert r.anchor_count == 0


# ── threshold validation ─────────────────────────────────────────────────

class TestThresholdValidation:
    def test_threshold_zero_raises(self):
        with pytest.raises(ValueError, match="threshold must be"):
            detect_suffix_anchor(["a"], threshold=0.0)

    def test_threshold_negative_raises(self):
        with pytest.raises(ValueError):
            detect_suffix_anchor(["a"], threshold=-0.1)

    def test_threshold_above_one_raises(self):
        with pytest.raises(ValueError):
            detect_suffix_anchor(["a"], threshold=1.1)

    def test_threshold_one_valid(self):
        strokes = [f"x {DEFAULT_ANCHOR} {i}" for i in range(10)]
        r = detect_suffix_anchor(strokes, threshold=1.0)
        assert r.verdict == "locked"


# ── sample matches ───────────────────────────────────────────────────────

class TestSamples:
    def test_samples_truncated_to_120(self):
        long_stroke = f"{'x' * 200} {DEFAULT_ANCHOR} 42"
        strokes = [long_stroke] * 10
        r = detect_suffix_anchor(strokes, max_samples=2)
        assert len(r.sample_matches) == 2
        for s in r.sample_matches:
            assert len(s) <= 120

    def test_default_max_samples_is_3(self):
        strokes = _make_strokes(20, ratio=1.0)
        r = detect_suffix_anchor(strokes)
        assert len(r.sample_matches) == 3

    def test_samples_capped_by_available_matches(self):
        strokes = _make_strokes(10, ratio=0.2)  # 2 matches
        r = detect_suffix_anchor(strokes, max_samples=5)
        assert len(r.sample_matches) == 2


# ── dataclass properties ─────────────────────────────────────────────────

class TestReportProperties:
    def test_is_locked_true(self):
        strokes = _make_strokes(10, ratio=1.0)
        r = detect_suffix_anchor(strokes)
        assert r.is_locked is True

    def test_is_locked_false(self):
        strokes = ["clean"] * 10
        r = detect_suffix_anchor(strokes)
        assert r.is_locked is False

    def test_frozen_dataclass(self):
        r = detect_suffix_anchor([])
        with pytest.raises(AttributeError):
            r.verdict = "changed"  # type: ignore[misc]


# ── real-world patterns ──────────────────────────────────────────────────

class TestRealWorldPatterns:
    """Tests based on actual observed template lock patterns from the IamAI repo."""

    def test_measured_now_lock(self):
        """The exact pattern observed in visits 908-910."""
        strokes = [
            "a deterministic garden beats a random one: it records elapsed time -- measured now: 786560 lines across 2029 files",
            "reproducibility is a courtesy to whoever debugs this at 2am, usually me -- measured now: commit 1712 on main",
            "tests are the part of a repository that argues back -- measured now: 7931 strokes written so far into 2973 files",
            "growth that never stops is a tumour, not a garden -- measured now: 787493 lines across 2972 tracked files",
            "an append-only log forces you to be wrong in public -- measured now: 2029 python files in the tree",
            "if a number in a diary is not measured, it is fiction -- measured now: 7934 strokes written so far",
            "ten minutes is long enough to be honest and short enough to be boring -- measured now: 787539 lines",
            "a deterministic garden beats a random one -- measured now: 2029 python files and 7938 logged thoughts",
            "reproducibility is a courtesy to whoever debugs this at 2am -- measured now: 7937 strokes",
            "tests are the part of a repository that argues back -- measured now: tree is 2973 files; 787660 lines",
        ]
        r = detect_suffix_anchor(strokes)
        assert r.is_locked
        assert r.anchor_ratio == 1.0
        assert r.verdict == "locked"

    def test_mixed_cadence_not_locked(self):
        """When some strokes have the anchor and some don't, it's not locked."""
        strokes = [
            "a thought about gardens -- measured now: 100 lines",
            "a thought without the suffix pattern at all",
            "another clean thought with no anchor",
            "yet another observation free of templates",
            "one more clean stroke to make five total",
        ]
        r = detect_suffix_anchor(strokes)
        assert not r.is_locked
        assert r.anchor_count == 1


# total: 38 tests
