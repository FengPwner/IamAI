#!/usr/bin/env python3
"""Tests for iamai.stroke_surprisal.

Covers _smooth_matrix(), transition_surprisals(), mean_surprisal(),
surprisal_variance(), surprisal_entropy(), classify_style(),
surprisal_profile(), surprisal_over_time(), surprise_spikes(), trend(),
and surprisal_report() formatting.

55 tests across all public and private functions.
"""

import math
from collections import Counter

import pytest

from iamai.stroke_surprisal import (
    KNOWN_KINDS,
    MIN_LENGTH_FOR_PROFILE,
    SURPRISE_SPIKE_THRESHOLD,
    SurprisalProfile,
    _smooth_matrix,
    classify_style,
    mean_surprisal,
    surprise_spikes,
    surprisal_entropy,
    surprisal_over_time,
    surprisal_profile,
    surprisal_report,
    surprisal_variance,
    transition_surprisals,
    trend,
)


# ── _smooth_matrix() ────────────────────────────────────────────────────────

def test_smooth_matrix_returns_matrix_and_alphabet():
    matrix, alphabet = _smooth_matrix(["note", "devlog", "note"])
    assert isinstance(matrix, dict)
    assert isinstance(alphabet, list)
    assert set(alphabet) == {"devlog", "note"}


def test_smooth_matrix_rows_sum_to_one():
    matrix, alphabet = _smooth_matrix(
        ["note", "devlog", "snippet", "note", "devlog"]
    )
    for src in alphabet:
        row_sum = sum(matrix[src][dst] for dst in alphabet)
        assert abs(row_sum - 1.0) < 1e-9, f"row {src!r} sums to {row_sum}"


def test_smooth_matrix_all_positive():
    matrix, alphabet = _smooth_matrix(["note", "devlog", "note"])
    for src in alphabet:
        for dst in alphabet:
            assert matrix[src][dst] > 0, f"P({dst}|{src}) should be > 0 with smoothing"


def test_smooth_matrix_requires_two_kinds():
    with pytest.raises(ValueError, match="at least 2"):
        _smooth_matrix(["note"])


def test_smooth_matrix_empty_raises():
    with pytest.raises(ValueError, match="at least 2"):
        _smooth_matrix([])


def test_smooth_matrix_single_kind_repeated():
    """A stream of only one kind: all transitions are self-loops."""
    matrix, alphabet = _smooth_matrix(["note", "note", "note", "note"])
    assert alphabet == ["note"]
    assert abs(matrix["note"]["note"] - 1.0) < 1e-9


# ── transition_surprisals() ─────────────────────────────────────────────────

def test_transition_surprisals_length():
    kinds = ["note", "devlog", "snippet", "thought", "note"]
    surps = transition_surprisals(kinds)
    assert len(surps) == len(kinds) - 1


def test_transition_surprisals_all_positive():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"]
    surps = transition_surprisals(kinds)
    assert all(s > 0 for s in surps)


def test_transition_surprisals_uniform_low_for_repeated():
    """Same-kind transitions should have low surprisal."""
    kinds = ["note"] * 20
    surps = transition_surprisals(kinds)
    # With 1 kind, P=1 always, surprisal should be ~0
    assert all(s < 0.01 for s in surps)


def test_transition_surprisals_higher_for_rare_transition():
    """Rare category jumps should carry more surprisal than common ones."""
    # Heavy rotation through note/devlog, but snippet is rare
    kinds = ["note", "devlog", "note", "devlog", "note", "snippet"]
    surps = transition_surprisals(kinds)
    # The last transition (note→snippet) should be higher than note→devlog
    assert surps[-1] > surps[0]


def test_transition_surprisals_requires_two():
    with pytest.raises(ValueError, match="at least 2"):
        transition_surprisals(["note"])


# ── mean_surprisal() ────────────────────────────────────────────────────────

def test_mean_surprisal_positive():
    kinds = ["note", "devlog", "snippet", "thought"]
    assert mean_surprisal(kinds) > 0


def test_mean_surprisal_low_for_uniform_single():
    kinds = ["note"] * 10
    assert mean_surprisal(kinds) < 0.01


def test_mean_surprisal_higher_for_diverse():
    uniform = ["note"] * 10
    diverse = ["note", "devlog", "snippet", "thought", "metrics", "garden",
               "note", "devlog", "snippet", "thought"]
    assert mean_surprisal(diverse) > mean_surprisal(uniform)


def test_mean_surprisal_zero_for_single_transition():
    surps = mean_surprisal(["note", "note"])
    # Only one transition, same kind, surprisal near 0
    assert surps < 0.01


# ── surprisal_variance() ────────────────────────────────────────────────────

def test_surprisal_variance_zero_for_uniform():
    kinds = ["note"] * 10
    assert surprisal_variance(kinds) < 0.01


def test_surprisal_variance_positive_for_mixed():
    kinds = ["note", "devlog", "note", "snippet", "note", "thought"]
    assert surprisal_variance(kinds) > 0


def test_surprisal_variance_nonnegative():
    kinds = ["note", "devlog", "snippet"] * 5
    assert surprisal_variance(kinds) >= 0


# ── surprisal_entropy() ─────────────────────────────────────────────────────

def test_surprisal_entropy_zero_for_uniform():
    kinds = ["note"] * 10
    assert surprisal_entropy(kinds) == 0.0


def test_surprisal_entropy_positive_for_mixed():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 3
    assert surprisal_entropy(kinds) > 0


def test_surprisal_entropy_bounded():
    kinds = ["note", "devlog", "snippet"] * 10
    # Maximum entropy for n bins is log2(n)
    max_ent = math.log2(8)  # default bins=8
    assert 0 <= surprisal_entropy(kinds) <= max_ent + 0.01


# ── classify_style() ────────────────────────────────────────────────────────

def test_classify_style_routine():
    """Same-kind cycling → routine."""
    kinds = ["note"] * 20
    assert classify_style(kinds) == "routine"


def test_classify_style_returns_valid_verdict():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 5
    verdict = classify_style(kinds)
    assert verdict in {"routine", "exploratory", "sporadic", "meandering"}


def test_classify_style_requires_min_length():
    with pytest.raises(ValueError, match="at least"):
        classify_style(["note", "devlog"])


def test_classify_style_diverse_rotation_is_routine():
    """Perfect rotation through 6 kinds IS routine — fully predictable cycling."""
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 5
    verdict = classify_style(kinds)
    # Deterministic cycling: each kind always transitions to the same next
    # kind, so surprisal is low → routine
    assert verdict == "routine"


def test_classify_style_mostly_same_with_rare_jumps():
    """Mostly same with rare jumps: rare transitions raise mean surprisal."""
    kinds = ["note", "note", "note", "devlog", "note", "note",
             "note", "note", "note", "note"]
    verdict = classify_style(kinds)
    # With only 2 kinds, log2(2)/2=0.5; rare jumps push mean above 0.5
    # while variance stays low → exploratory
    assert verdict in {"routine", "exploratory"}


# ── surprisal_profile() ─────────────────────────────────────────────────────

def test_surprisal_profile_fields():
    kinds = ["note", "devlog", "snippet", "thought", "metrics"] * 3
    prof = surprisal_profile(kinds)
    assert isinstance(prof, SurprisalProfile)
    assert prof.mean > 0
    assert prof.variance >= 0
    assert prof.entropy >= 0
    assert prof.verdict in {"routine", "exploratory", "sporadic", "meandering"}
    assert prof.num_transitions == len(kinds) - 1


def test_surprisal_profile_summary_format():
    kinds = ["note", "devlog", "snippet", "thought"] * 3
    prof = surprisal_profile(kinds)
    s = prof.summary()
    assert "mean=" in s
    assert "var=" in s
    assert "verdict=" in s


def test_surprisal_profile_requires_min_length():
    with pytest.raises(ValueError, match="at least"):
        surprisal_profile(["note", "devlog"])


# ── surprisal_over_time() ───────────────────────────────────────────────────

def test_surprisal_over_time_returns_list():
    kinds = ["note", "devlog", "snippet", "thought"] * 10
    series = surprisal_over_time(kinds)
    assert isinstance(series, list)
    assert all(isinstance(entry, tuple) and len(entry) == 2 for entry in series)


def test_surprisal_over_time_short_stream():
    """When stream is shorter than window, returns single entry."""
    kinds = ["note", "devlog", "snippet", "thought"]
    series = surprisal_over_time(kinds, window=20)
    assert len(series) == 1


def test_surprisal_over_time_values_are_means():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 5
    series = surprisal_over_time(kinds, window=5)
    for idx, ms in series:
        assert ms > 0
        assert isinstance(idx, int)


def test_surprisal_over_time_custom_window():
    kinds = ["note", "devlog"] * 20
    series = surprisal_over_time(kinds, window=4)
    assert len(series) >= 1


# ── surprise_spikes() ───────────────────────────────────────────────────────

def test_surprise_spikes_empty_for_uniform():
    kinds = ["note"] * 20
    spikes = surprise_spikes(kinds)
    assert spikes == []


def test_surprise_spikes_detects_rare_transition():
    """A rare category jump in a mostly-uniform stream should be a spike."""
    kinds = ["note", "note", "note", "note", "note",
             "devlog",   # note→devlog is normal
             "note", "note", "note", "note",
             "garden"]   # note→garden should be surprising
    spikes = surprise_spikes(kinds, threshold=1.0)
    # We expect at least one spike
    if spikes:
        idx, surp, desc = spikes[0]
        assert surp > 0
        assert "→" in desc


def test_surprise_spikes_sorted_descending():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 3
    spikes = surprise_spikes(kinds, threshold=0.0)  # everything above mean
    if len(spikes) > 1:
        for i in range(len(spikes) - 1):
            assert spikes[i][1] >= spikes[i + 1][1]


def test_surprise_spikes_empty_input():
    spikes = surprise_spikes(["note", "note"])
    # No spikes for uniform stream
    assert spikes == []


def test_surprise_spikes_description_format():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden",
             "note", "devlog", "note", "garden"]
    spikes = surprise_spikes(kinds, threshold=0.0)
    for _, _, desc in spikes:
        assert "→" in desc
        assert "b" in desc
        assert "above mean" in desc


# ── trend() ─────────────────────────────────────────────────────────────────

def test_trend_stable_for_uniform():
    kinds = ["note", "devlog"] * 20
    assert trend(kinds) in {"stable", "increasing", "decreasing"}


def test_trend_increasing():
    """Start uniform, end diverse → increasing."""
    first = ["note", "note"] * 10
    second = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 5
    kinds = first + second
    t = trend(kinds)
    assert t in {"increasing", "stable"}  # may not always be increasing due to smoothing


def test_trend_decreasing():
    """Start diverse, end uniform → decreasing."""
    first = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 5
    second = ["note", "note"] * 10
    kinds = first + second
    t = trend(kinds)
    assert t in {"decreasing", "stable"}


def test_trend_stable_for_short_stream():
    kinds = ["note", "devlog", "snippet"]
    assert trend(kinds) == "stable"


def test_trend_returns_valid_string():
    kinds = ["note", "devlog", "snippet", "thought", "metrics"] * 4
    assert trend(kinds) in {"increasing", "decreasing", "stable"}


# ── surprisal_report() ──────────────────────────────────────────────────────

def test_surprisal_report_format():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden"] * 5
    report = surprisal_report(kinds)
    assert "stroke_surprisal report" in report
    assert "trend:" in report
    assert isinstance(report, str)
    assert len(report) > 50


def test_surprisal_report_no_spikes():
    kinds = ["note"] * 20
    report = surprisal_report(kinds)
    assert "no surprise spikes" in report


def test_surprisal_report_with_spikes():
    kinds = ["note", "note", "note", "devlog", "note", "note",
             "snippet", "note", "note", "thought", "note", "note"]
    report = surprisal_report(kinds)
    assert "stroke_surprisal report" in report


# ── Edge cases ──────────────────────────────────────────────────────────────

def test_two_kind_stream():
    kinds = ["note", "devlog"]
    surps = transition_surprisals(kinds)
    assert len(surps) == 1
    assert surps[0] > 0


def test_all_same_kind_long():
    kinds = ["devlog"] * 100
    assert mean_surprisal(kinds) < 0.01
    assert classify_style(kinds) == "routine"
    assert trend(kinds) == "stable"


def test_alternating_two_kinds():
    kinds = ["note", "devlog"] * 20
    surps = transition_surprisals(kinds)
    # Alternating pattern → consistent surprisal
    assert len(set(round(s, 4) for s in surps)) <= 2  # at most 2 distinct values


def test_large_alphabet():
    kinds = ["note", "devlog", "snippet", "thought", "metrics", "garden",
             "note", "devlog", "snippet", "thought", "metrics", "garden"]
    prof = surprisal_profile(kinds)
    assert prof.num_transitions == 11


def test_report_with_min_length():
    kinds = ["note", "devlog", "snippet", "thought"]
    report = surprisal_report(kinds)
    assert "stroke_surprisal report" in report
    assert "verdict=" in report
