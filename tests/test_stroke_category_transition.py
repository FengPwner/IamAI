"""Tests for iamai.stroke_category_transition.

Covers build_matrix(), transition_probs(), hub_category(), flow_entropy(),
classify_pattern(), predict_next(), _self_loop_ratio(), _max_off_diagonal(),
_distinct_kinds_in_transitions(), and flow_report() formatting.
"""

import math

import pytest

from iamai.stroke_category_transition import (
    MIN_STROKES_FOR_PATTERN,
    FlowReport,
    _distinct_kinds_in_transitions,
    _max_off_diagonal,
    _self_loop_ratio,
    build_matrix,
    classify_pattern,
    flow_entropy,
    flow_report,
    hub_category,
    predict_next,
    transition_probs,
)


# ── build_matrix() ─────────────────────────────────────────────────────────


class TestBuildMatrix:
    def test_basic(self):
        m = build_matrix(["a", "b", "a", "b"])
        assert m["a"]["b"] == 2
        assert m["b"]["a"] == 1

    def test_single_transition(self):
        m = build_matrix(["x", "y"])
        assert m == {"x": {"y": 1}}

    def test_self_loop(self):
        m = build_matrix(["a", "a", "a"])
        assert m["a"]["a"] == 2

    def test_empty(self):
        assert build_matrix([]) == {}

    def test_single_element(self):
        assert build_matrix(["a"]) == {}

    def test_three_way(self):
        m = build_matrix(["a", "b", "c", "a"])
        assert m["a"]["b"] == 1
        assert m["b"]["c"] == 1
        assert m["c"]["a"] == 1

    def test_repeated_pairs(self):
        kinds = ["a", "b"] * 10
        m = build_matrix(kinds)
        assert m["a"]["b"] == 10
        assert m["b"]["a"] == 9

    def test_returns_plain_dict(self):
        """Ensure result is dict-of-dict, not defaultdict."""
        m = build_matrix(["a", "b"])
        assert type(m) is dict
        assert type(m["a"]) is dict


# ── transition_probs() ─────────────────────────────────────────────────────


class TestTransitionProbs:
    def test_uniform(self):
        m = {"a": {"b": 1, "c": 1}}
        p = transition_probs(m)
        assert p["a"]["b"] == pytest.approx(0.5)
        assert p["a"]["c"] == pytest.approx(0.5)

    def test_skewed(self):
        m = {"a": {"b": 3, "a": 1}}
        p = transition_probs(m)
        assert p["a"]["b"] == pytest.approx(0.75)
        assert p["a"]["a"] == pytest.approx(0.25)

    def test_single_target(self):
        m = {"x": {"y": 5}}
        p = transition_probs(m)
        assert p["x"]["y"] == pytest.approx(1.0)

    def test_empty(self):
        assert transition_probs({}) == {}

    def test_rows_sum_to_one(self):
        m = build_matrix(["a", "b", "c", "a", "b", "c", "a"])
        p = transition_probs(m)
        for src, row in p.items():
            assert sum(row.values()) == pytest.approx(1.0)


# ── hub_category() ─────────────────────────────────────────────────────────


class TestHubCategory:
    def test_basic(self):
        m = {"a": {"b": 5}, "b": {"a": 3}}
        assert hub_category(m) == "b"

    def test_tie_alphabetical(self):
        m = {"a": {"b": 3, "c": 3}}
        # b and c both have in-degree 3; 'b' comes first alphabetically
        assert hub_category(m) == "b"

    def test_empty(self):
        assert hub_category({}) == ""

    def test_self_loop_counts(self):
        m = {"a": {"a": 10}, "b": {"a": 1}}
        assert hub_category(m) == "a"

    def test_many_sources(self):
        m = {"x": {"z": 1}, "y": {"z": 1}, "w": {"z": 1}, "z": {"x": 1}}
        assert hub_category(m) == "z"


# ── flow_entropy() ─────────────────────────────────────────────────────────


class TestFlowEntropy:
    def test_deterministic(self):
        """One transition → entropy = 0."""
        p = {"a": {"b": 1.0}}
        assert flow_entropy(p) == pytest.approx(0.0)

    def test_uniform_binary(self):
        p = {"a": {"b": 0.5, "c": 0.5}}
        assert flow_entropy(p) == pytest.approx(1.0)

    def test_uniform_quad(self):
        p = {"a": {"b": 0.25, "c": 0.25, "d": 0.25, "e": 0.25}}
        assert flow_entropy(p) == pytest.approx(2.0)

    def test_empty(self):
        assert flow_entropy({}) == pytest.approx(0.0)

    def test_skewed_is_lower_than_uniform(self):
        skewed = {"a": {"b": 0.9, "c": 0.1}}
        uniform = {"a": {"b": 0.5, "c": 0.5}}
        assert flow_entropy(skewed) < flow_entropy(uniform)

    def test_weighted_rows(self):
        """Entropy accounts for row frequency."""
        # Each row sums to 1.0, so weights are equal (0.5 each)
        p = {"a": {"c": 1.0}, "b": {"c": 0.5, "d": 0.5}}
        ent = flow_entropy(p)
        # a→c: weight=0.5, p=1.0 → contribution = 0
        # b→c: weight=0.5, p=0.5 → contribution = -0.5 * 0.5 * log2(0.5) = 0.25
        # b→d: weight=0.5, p=0.5 → contribution = 0.25
        expected = 0.5
        assert ent == pytest.approx(expected, abs=1e-9)


# ── _self_loop_ratio() ─────────────────────────────────────────────────────


class TestSelfLoopRatio:
    def test_no_self_loops(self):
        p = {"a": {"b": 0.6, "c": 0.4}, "b": {"a": 1.0}}
        assert _self_loop_ratio(p) == pytest.approx(0.0)

    def test_all_self_loops(self):
        p = {"a": {"a": 1.0}}
        assert _self_loop_ratio(p) == pytest.approx(1.0)

    def test_mixed(self):
        p = {"a": {"a": 0.5, "b": 0.5}}
        # total = 0.5 + 0.5 = 1.0, self = 0.5
        assert _self_loop_ratio(p) == pytest.approx(0.5)

    def test_empty(self):
        assert _self_loop_ratio({}) == pytest.approx(0.0)


# ── _max_off_diagonal() ────────────────────────────────────────────────────


class TestMaxOffDiagonal:
    def test_basic(self):
        p = {"a": {"b": 0.7, "c": 0.3}}
        src, dst, prob = _max_off_diagonal(p)
        assert (src, dst) == ("a", "b")
        assert prob == pytest.approx(0.7)

    def test_self_loop_excluded(self):
        p = {"a": {"a": 0.9, "b": 0.1}}
        src, dst, prob = _max_off_diagonal(p)
        assert (src, dst) == ("a", "b")
        assert prob == pytest.approx(0.1)

    def test_empty(self):
        src, dst, prob = _max_off_diagonal({})
        assert src == "" and dst == "" and prob == 0.0

    def test_all_self_loops(self):
        p = {"a": {"a": 1.0}}
        src, dst, prob = _max_off_diagonal(p)
        assert src == "" and prob == 0.0


# ── _distinct_kinds_in_transitions() ───────────────────────────────────────


class TestDistinctKinds:
    def test_two(self):
        p = {"a": {"b": 1.0}}
        assert _distinct_kinds_in_transitions(p) == 2

    def test_three(self):
        p = {"a": {"b": 0.5, "c": 0.5}, "b": {"c": 1.0}}
        assert _distinct_kinds_in_transitions(p) == 3

    def test_empty(self):
        assert _distinct_kinds_in_transitions({}) == 0


# ── classify_pattern() ─────────────────────────────────────────────────────


class TestClassifyPattern:
    def test_insufficient_data(self):
        p = {"a": {"b": 1.0}}
        assert classify_pattern(p, total_transitions=2) == "insufficient"

    def test_tunneling(self):
        """Self-loop ratio > 0.5."""
        p = {"a": {"a": 0.7, "b": 0.3}}
        assert classify_pattern(p, total_transitions=20) == "tunneling"

    def test_alternating(self):
        """Two categories dominate."""
        p = {"a": {"b": 1.0}, "b": {"a": 1.0}}
        assert classify_pattern(p, total_transitions=20) == "alternating"

    def test_cyclic(self):
        """Low entropy with ≥3 kinds."""
        p = {"a": {"b": 1.0}, "b": {"c": 1.0}, "c": {"a": 1.0}}
        assert classify_pattern(p, total_transitions=20) == "cyclic"

    def test_balanced(self):
        """High entropy with ≥4 kinds."""
        p = {
            "a": {"b": 0.25, "c": 0.25, "d": 0.25, "e": 0.25},
            "b": {"a": 0.25, "c": 0.25, "d": 0.25, "e": 0.25},
            "c": {"a": 0.25, "b": 0.25, "d": 0.25, "e": 0.25},
            "d": {"a": 0.25, "b": 0.25, "c": 0.25, "e": 0.25},
        }
        assert classify_pattern(p, total_transitions=20) == "balanced"

    def test_drifting(self):
        """Moderate entropy with 3 kinds → drifting (not cyclic, not balanced)."""
        # Each row has entropy ~1.57 with 3 kinds → flow entropy > 1.5
        # so "cyclic" doesn't apply.  Only 3 kinds → "balanced" doesn't apply.
        p = {
            "a": {"b": 0.4, "c": 0.3, "d": 0.3},
            "b": {"c": 0.4, "d": 0.3, "a": 0.3},
            "c": {"d": 0.4, "a": 0.3, "b": 0.3},
        }
        assert classify_pattern(p, total_transitions=20) == "drifting"

    def test_min_strokes_default(self):
        assert classify_pattern({}, total_transitions=0) == "insufficient"
        assert classify_pattern(
            {"a": {"a": 0.8, "b": 0.2}},
            total_transitions=MIN_STROKES_FOR_PATTERN,
        ) != "insufficient"


# ── predict_next() ─────────────────────────────────────────────────────────


class TestPredictNext:
    def test_basic(self):
        p = {"a": {"b": 0.8, "c": 0.2}}
        assert predict_next(p, "a") == "b"

    def test_unknown_source(self):
        p = {"a": {"b": 1.0}}
        assert predict_next(p, "z") is None

    def test_single_transition(self):
        p = {"x": {"y": 1.0}}
        assert predict_next(p, "x") == "y"

    def test_empty_probs(self):
        assert predict_next({}, "a") is None

    def test_tie_breaks_arbitrarily(self):
        """Both are valid; just ensure no crash."""
        p = {"a": {"b": 0.5, "c": 0.5}}
        result = predict_next(p, "a")
        assert result in ("b", "c")


# ── flow_report() ──────────────────────────────────────────────────────────


class TestFlowReport:
    def test_basic_report(self):
        kinds = ["a", "b", "a", "b", "a", "b", "c"]
        r = flow_report(kinds)
        assert isinstance(r, FlowReport)
        assert r.total_transitions == 6
        assert r.hub in ("a", "b", "c")
        assert r.verdict in (
            "alternating",
            "drifting",
            "cyclic",
            "tunneling",
            "balanced",
            "insufficient",
        )

    def test_kind_counts(self):
        kinds = ["dev", "note", "dev", "note", "dev"]
        r = flow_report(kinds)
        assert r.kind_counts["dev"] == 3
        assert r.kind_counts["note"] == 2

    def test_empty_input(self):
        r = flow_report([])
        assert r.total_transitions == 0
        assert r.hub == ""
        assert r.entropy == 0.0

    def test_format_output(self):
        kinds = ["a", "b", "a", "b", "a", "b", "c"]
        r = flow_report(kinds)
        text = r.format()
        assert "Category flow:" in text
        assert "hub:" in text
        assert "entropy:" in text

    def test_realistic_categories(self):
        """Simulate a realistic stroke category sequence."""
        kinds = (
            ["thought"] * 3
            + ["devlog"] * 2
            + ["garden"] * 2
            + ["snippet"] * 2
            + ["metrics"] * 2
            + ["note"] * 2
            + ["thought"] * 2
        )
        r = flow_report(kinds)
        assert r.total_transitions == len(kinds) - 1
        assert r.kind_counts["thought"] == 5

    def test_pure_tunneling(self):
        kinds = ["a"] * 20
        r = flow_report(kinds)
        assert r.verdict == "tunneling"
        assert r.hub == "a"

    def test_pure_alternating(self):
        kinds = ["a", "b"] * 15
        r = flow_report(kinds)
        assert r.verdict == "alternating"

    def test_entropy_increases_with_diversity(self):
        """More diverse transitions → higher entropy."""
        simple = ["a", "b"] * 10
        # Non-deterministic: each category transitions to several others
        diverse = [
            "a", "c", "b", "d", "c", "a", "d", "b",
            "a", "d", "b", "c", "d", "a", "c", "b",
            "a", "b", "c", "d",
        ]
        r_simple = flow_report(simple)
        r_diverse = flow_report(diverse)
        assert r_diverse.entropy > r_simple.entropy
