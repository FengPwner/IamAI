"""Tests for iamai.stroke_category_balance.

Covers: count_by_category, category_ratios, category_entropy, max_entropy,
imbalance_score, detect_starvation, detect_flooding, balance_report,
balance_summary, CategoryBalanceReport properties, edge cases.
"""

import math

import pytest

from iamai.stroke_category_balance import (
    DEFAULT_FLOODING_THRESHOLD,
    DEFAULT_STARVATION_THRESHOLD,
    CategoryBalanceReport,
    balance_report,
    balance_summary,
    category_entropy,
    category_ratios,
    count_by_category,
    detect_flooding,
    detect_starvation,
    imbalance_score,
    max_entropy,
)


# ── helpers ──────────────────────────────────────────────────────────────

def _strokes(kinds):
    """Build a list of stroke dicts from a list of kind strings."""
    return [{"seq": i, "kind": k, "text": f"stroke {i}"} for i, k in enumerate(kinds, 1)]


def _balanced_strokes(n_categories=6, per_category=10):
    """Build a perfectly balanced set of strokes."""
    kinds = [f"cat_{i}" for i in range(n_categories)]
    return _strokes(kinds * per_category)


# ── count_by_category() ─────────────────────────────────────────────────

class TestCountByCategory:
    def test_basic(self):
        strokes = _strokes(["devlog", "note", "devlog", "thought"])
        result = count_by_category(strokes)
        assert result == {"devlog": 2, "note": 1, "thought": 1}

    def test_empty(self):
        assert count_by_category([]) == {}

    def test_single_kind(self):
        strokes = _strokes(["thought"] * 5)
        result = count_by_category(strokes)
        assert result == {"thought": 5}

    def test_missing_kind_field(self):
        strokes = [{"seq": 1, "text": "no kind"}]
        result = count_by_category(strokes)
        assert result == {"_unknown": 1}

    def test_empty_kind_string(self):
        strokes = [{"seq": 1, "kind": "", "text": "empty kind"}]
        result = count_by_category(strokes)
        assert result == {"_unknown": 1}

    def test_whitespace_only_kind(self):
        strokes = [{"seq": 1, "kind": "   ", "text": "whitespace kind"}]
        result = count_by_category(strokes)
        assert result == {"_unknown": 1}

    def test_non_string_kind(self):
        strokes = [{"seq": 1, "kind": 42, "text": "numeric kind"}]
        result = count_by_category(strokes)
        assert result == {"_unknown": 1}

    def test_mixed_valid_and_unknown(self):
        strokes = [
            {"seq": 1, "kind": "devlog", "text": "ok"},
            {"seq": 2, "text": "missing kind"},
            {"seq": 3, "kind": "note", "text": "ok"},
        ]
        result = count_by_category(strokes)
        assert result == {"devlog": 1, "_unknown": 1, "note": 1}

    def test_large_input(self):
        strokes = _strokes(["devlog"] * 1000 + ["note"] * 500)
        result = count_by_category(strokes)
        assert result == {"devlog": 1000, "note": 500}


# ── category_ratios() ───────────────────────────────────────────────────

class TestCategoryRatios:
    def test_basic(self):
        tallies = {"devlog": 2, "note": 1, "thought": 1}
        ratios = category_ratios(tallies)
        assert ratios == {"devlog": 0.5, "note": 0.25, "thought": 0.25}

    def test_empty(self):
        assert category_ratios({}) == {}

    def test_single(self):
        ratios = category_ratios({"thought": 10})
        assert ratios == {"thought": 1.0}

    def test_equal(self):
        tallies = {"a": 5, "b": 5, "c": 5}
        ratios = category_ratios(tallies)
        for v in ratios.values():
            assert abs(v - 1 / 3) < 1e-10

    def test_sums_to_one(self):
        tallies = {"x": 10, "y": 20, "z": 30}
        ratios = category_ratios(tallies)
        assert abs(sum(ratios.values()) - 1.0) < 1e-10

    def test_zero_total(self):
        tallies = {"a": 0, "b": 0}
        ratios = category_ratios(tallies)
        assert ratios == {}


# ── category_entropy() ──────────────────────────────────────────────────

class TestCategoryEntropy:
    def test_uniform(self):
        ratios = {"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25}
        ent = category_entropy(ratios)
        assert abs(ent - 2.0) < 1e-10  # log2(4) = 2

    def test_binary_even(self):
        ratios = {"a": 0.5, "b": 0.5}
        ent = category_entropy(ratios)
        assert abs(ent - 1.0) < 1e-10

    def test_all_in_one(self):
        ratios = {"a": 1.0}
        ent = category_entropy(ratios)
        assert abs(ent - 0.0) < 1e-10

    def test_empty(self):
        assert category_entropy({}) == 0.0

    def test_skewed(self):
        ratios = {"a": 0.9, "b": 0.1}
        ent = category_entropy(ratios)
        assert 0 < ent < 1.0  # less than max_entropy of 1.0

    def test_six_categories_balanced(self):
        r = 1 / 6
        ratios = {f"cat_{i}": r for i in range(6)}
        ent = category_entropy(ratios)
        assert abs(ent - math.log2(6)) < 1e-10

    def test_zero_ratios(self):
        ratios = {"a": 0.0, "b": 0.0}
        ent = category_entropy(ratios)
        assert ent == 0.0


# ── max_entropy() ────────────────────────────────────────────────────────

class TestMaxEntropy:
    def test_single(self):
        assert max_entropy(1) == 0.0

    def test_zero(self):
        assert max_entropy(0) == 0.0

    def test_two(self):
        assert abs(max_entropy(2) - 1.0) < 1e-10

    def test_four(self):
        assert abs(max_entropy(4) - 2.0) < 1e-10

    def test_six(self):
        assert abs(max_entropy(6) - math.log2(6)) < 1e-10

    def test_negative(self):
        assert max_entropy(-1) == 0.0


# ── imbalance_score() ───────────────────────────────────────────────────

class TestImbalanceScore:
    def test_perfectly_balanced(self):
        ratios = {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}
        imb = imbalance_score(ratios)
        assert abs(imb) < 1e-10

    def test_all_in_one(self):
        ratios = {"a": 1.0, "b": 0.0, "c": 0.0}
        imb = imbalance_score(ratios)
        # entropy = 0, max_entropy = log2(3), so imbalance = 1.0
        assert abs(imb - 1.0) < 1e-10

    def test_single_category(self):
        ratios = {"a": 1.0}
        imb = imbalance_score(ratios)
        assert imb == 0.0  # nothing to compare

    def test_empty(self):
        assert imbalance_score({}) == 0.0

    def test_two_categories_skewed(self):
        ratios = {"a": 0.9, "b": 0.1}
        imb = imbalance_score(ratios)
        assert 0 < imb < 1.0

    def test_six_balanced(self):
        r = 1 / 6
        ratios = {f"cat_{i}": r for i in range(6)}
        imb = imbalance_score(ratios)
        assert abs(imb) < 1e-10

    def test_six_with_one_starved(self):
        # 5 categories at 19%, 1 at 5%
        ratios = {f"cat_{i}": 0.19 for i in range(5)}
        ratios["cat_5"] = 0.05
        imb = imbalance_score(ratios)
        assert 0 < imb < 0.5  # mild skew


# ── detect_starvation() ─────────────────────────────────────────────────

class TestDetectStarvation:
    def test_none_starved(self):
        ratios = {"a": 0.33, "b": 0.34, "c": 0.33}
        assert detect_starvation(ratios) == []

    def test_one_starved(self):
        ratios = {"a": 0.45, "b": 0.50, "c": 0.05}
        # c is at threshold boundary
        # default threshold is 0.05, and 0.05 is not < 0.05
        assert detect_starvation(ratios) == []

    def test_below_threshold(self):
        ratios = {"a": 0.48, "b": 0.50, "c": 0.02}
        assert detect_starvation(ratios) == ["c"]

    def test_multiple_starved(self):
        ratios = {"a": 0.80, "b": 0.01, "c": 0.01, "d": 0.18}
        assert detect_starvation(ratios) == ["b", "c"]

    def test_custom_threshold(self):
        ratios = {"a": 0.50, "b": 0.30, "c": 0.20}
        assert detect_starvation(ratios, threshold=0.25) == ["c"]

    def test_empty(self):
        assert detect_starvation({}) == []

    def test_sorted_output(self):
        ratios = {"z": 0.01, "a": 0.01, "m": 0.98}
        assert detect_starvation(ratios) == ["a", "z"]


# ── detect_flooding() ───────────────────────────────────────────────────

class TestDetectFlooding:
    def test_none_flooded(self):
        ratios = {"a": 0.33, "b": 0.34, "c": 0.33}
        assert detect_flooding(ratios) == []

    def test_one_flooded(self):
        ratios = {"a": 0.50, "b": 0.25, "c": 0.25}
        assert detect_flooding(ratios) == ["a"]

    def test_at_boundary(self):
        ratios = {"a": 0.35, "b": 0.35, "c": 0.30}
        # 0.35 is not > 0.35 (default threshold)
        assert detect_flooding(ratios) == []

    def test_custom_threshold(self):
        ratios = {"a": 0.30, "b": 0.30, "c": 0.40}
        assert detect_flooding(ratios, threshold=0.25) == ["a", "b", "c"]

    def test_empty(self):
        assert detect_flooding({}) == []

    def test_sorted_output(self):
        ratios = {"z": 0.50, "a": 0.40, "m": 0.10}
        assert detect_flooding(ratios) == ["a", "z"]


# ── balance_report() ────────────────────────────────────────────────────

class TestBalanceReport:
    def test_balanced(self):
        strokes = _balanced_strokes(6, 10)
        report = balance_report(strokes)
        assert report.verdict == "balanced"
        assert report.total_strokes == 60
        assert report.num_categories == 6
        assert report.starved == []
        assert report.flooded == []
        assert abs(report.imbalance) < 0.01

    def test_severe_skew(self):
        # 90% in one category
        kinds = ["dominant"] * 90 + ["minor"] * 10
        strokes = _strokes(kinds)
        report = balance_report(strokes)
        assert report.verdict in ("moderate_skew", "severe_skew")
        assert report.imbalance > 0.25
        assert "minor" in report.starved or report.flooded  # one of them triggers

    def test_empty(self):
        report = balance_report([])
        assert report.total_strokes == 0
        assert report.num_categories == 0
        assert report.verdict == "balanced"
        assert report.spread == 0
        assert report.most_common == ""
        assert report.least_common == ""

    def test_single_category(self):
        strokes = _strokes(["thought"] * 20)
        report = balance_report(strokes)
        assert report.num_categories == 1
        assert report.imbalance == 0.0
        assert report.verdict == "balanced"

    def test_realistic_distribution(self):
        """Mimics the real repo: devlog x67, metrics x67, snippet x67,
        thought x67, garden x66, note x66."""
        kinds = (["devlog"] * 67 + ["metrics"] * 67 + ["snippet"] * 67 +
                 ["thought"] * 67 + ["garden"] * 66 + ["note"] * 66)
        strokes = _strokes(kinds)
        report = balance_report(strokes)
        assert report.total_strokes == 400
        assert report.verdict == "balanced"
        assert report.spread == 1  # 67 - 66 = 1
        assert report.starved == []
        assert report.flooded == []

    def test_with_unknown_kind(self):
        strokes = [{"seq": 1, "text": "no kind"}] + _strokes(["devlog"] * 5)
        report = balance_report(strokes)
        assert "_unknown" in report.tallies

    def test_custom_thresholds(self):
        kinds = ["a"] * 40 + ["b"] * 30 + ["c"] * 20 + ["d"] * 10
        strokes = _strokes(kinds)
        report = balance_report(strokes, starvation_threshold=0.15, flooding_threshold=0.30)
        assert "d" in report.starved  # 10% < 15%
        assert "a" in report.flooded  # 40% > 30%


# ── CategoryBalanceReport properties ────────────────────────────────────

class TestCategoryBalanceReportProperties:
    def _make_report(self, tallies):
        ratios = category_ratios(tallies)
        return CategoryBalanceReport(
            tallies=tallies,
            ratios=ratios,
            entropy=category_entropy(ratios),
            max_entropy=max_entropy(len(ratios)),
            imbalance=imbalance_score(ratios),
            starved=detect_starvation(ratios),
            flooded=detect_flooding(ratios),
            verdict="balanced",
            total_strokes=sum(tallies.values()),
        )

    def test_most_common(self):
        report = self._make_report({"a": 10, "b": 5, "c": 3})
        assert report.most_common == "a"

    def test_least_common(self):
        report = self._make_report({"a": 10, "b": 5, "c": 3})
        assert report.least_common == "c"

    def test_spread(self):
        report = self._make_report({"a": 10, "b": 5, "c": 3})
        assert report.spread == 7

    def test_num_categories(self):
        report = self._make_report({"a": 1, "b": 2, "c": 3, "d": 4})
        assert report.num_categories == 4

    def test_summary_balanced(self):
        report = self._make_report({"devlog": 67, "metrics": 67, "snippet": 67,
                                     "thought": 67, "garden": 66, "note": 66})
        s = report.summary()
        assert "400 strokes" in s
        assert "6 categories" in s
        assert "balanced" in s
        assert "starved" not in s
        assert "flooded" not in s

    def test_summary_with_warnings(self):
        report = self._make_report({"a": 90, "b": 5, "c": 5})
        # Override starved/flooded for test
        report = CategoryBalanceReport(
            tallies=report.tallies,
            ratios=report.ratios,
            entropy=report.entropy,
            max_entropy=report.max_entropy,
            imbalance=report.imbalance,
            starved=["b", "c"],
            flooded=["a"],
            verdict="severe_skew",
            total_strokes=100,
        )
        s = report.summary()
        assert "starved: b, c" in s
        assert "flooded: a" in s

    def test_summary_empty(self):
        report = CategoryBalanceReport(
            tallies={}, ratios={}, entropy=0.0, max_entropy=0.0,
            imbalance=0.0, starved=[], flooded=[], verdict="balanced",
            total_strokes=0,
        )
        assert report.summary() == "no strokes to analyse"

    def test_frozen(self):
        report = self._make_report({"a": 1})
        with pytest.raises(AttributeError):
            report.tallies = {"b": 2}


# ── balance_summary() ───────────────────────────────────────────────────

class TestBalanceSummary:
    def test_basic(self):
        strokes = _balanced_strokes(4, 25)
        s = balance_summary(strokes)
        assert "100 strokes" in s
        assert "4 categories" in s

    def test_empty(self):
        s = balance_summary([])
        assert s == "no strokes to analyse"


# ── edge cases & integration ────────────────────────────────────────────

class TestEdgeCases:
    def test_one_of_each(self):
        strokes = _strokes(["a", "b", "c", "d", "e", "f"])
        report = balance_report(strokes)
        assert report.verdict == "balanced"
        assert abs(report.entropy - math.log2(6)) < 1e-10

    def test_massive_skew(self):
        strokes = _strokes(["dominant"] * 999 + ["tiny"] * 1)
        report = balance_report(strokes)
        assert report.imbalance > 0.8
        assert "tiny" in report.starved
        assert "dominant" in report.flooded

    def test_two_categories_even(self):
        strokes = _strokes(["x"] * 50 + ["y"] * 50)
        report = balance_report(strokes)
        assert abs(report.imbalance) < 0.01
        assert report.spread == 0

    def test_many_categories_sparse(self):
        """Many categories but only a few strokes each."""
        kinds = [f"cat_{i}" for i in range(20)]
        strokes = _strokes(kinds)
        report = balance_report(strokes)
        assert report.total_strokes == 20
        assert report.num_categories == 20
        assert report.verdict == "balanced"  # each has exactly 1

    def test_report_immutability(self):
        strokes = _strokes(["a", "b"])
        report = balance_report(strokes)
        # Frozen dataclass — cannot mutate
        with pytest.raises(AttributeError):
            report.verdict = "hacked"

    def test_deterministic(self):
        strokes = _balanced_strokes(5, 15)
        r1 = balance_report(strokes)
        r2 = balance_report(strokes)
        assert r1 == r2

    def test_entropy_monotonicity(self):
        """More uniform → higher entropy."""
        skewed = {"a": 0.8, "b": 0.1, "c": 0.1}
        uniform = {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}
        assert category_entropy(uniform) > category_entropy(skewed)
