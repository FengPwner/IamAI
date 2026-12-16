"""Tests for iamai.commit_surface_tension.

Covers:
  - _clamp: within range, below min, above max, boundary, zero-range
  - _safe_div: normal, zero denominator, custom default
  - _top_dir: nested paths, root files, backslash paths
  - parse_diff_stat: normal lines, binary files, renames, empty input
  - breadth_score: empty tree, small commit, expected coverage, over-coverage
  - concentration_index: single file, uniform spread, skewed, empty
  - churn_score: zero lines, small churn, max churn, over-churn
  - dispersion_score: single dir, many dirs, all dirs, empty
  - analyze_commit: composite scoring and verdict mapping
  - TensionResult: properties, summary, exit codes
  - analyze_trend: empty, single, multi-commit trends, direction detection
  - tension_report: string output formatting
  - trend_report: string output formatting
  - edge cases: all-same changes, two-file minimum, weight customization
"""

import pytest

from iamai.commit_surface_tension import (
    DEFAULT_EXPECTED_BREADTH,
    DEFAULT_MAX_CHURN,
    DEFAULT_W_BREADTH,
    DEFAULT_W_CONCENTRATION,
    DEFAULT_W_CHURN,
    DEFAULT_W_DISPERSION,
    TensionResult,
    _clamp,
    _safe_div,
    _top_dir,
    analyze_commit,
    analyze_trend,
    breadth_score,
    concentration_index,
    churn_score,
    dispersion_score,
    parse_diff_stat,
    tension_report,
    trend_report,
)


# ── helpers ───────────────────────────────────────────────────────────────


def _make_result(**overrides) -> TensionResult:
    """Build a TensionResult with sensible defaults, overridable per field."""
    defaults = dict(
        breadth=0.5,
        concentration=0.3,
        churn=0.2,
        dispersion=0.4,
        files_touched=10,
        total_changed=500,
        dirs_touched=3,
        top_dirs=["docs", "iamai", "tools"],
    )
    defaults.update(overrides)
    return TensionResult(**defaults)


# ── _clamp ───────────────────────────────────────────────────────────────


class TestClamp:
    def test_within_range(self):
        assert _clamp(0.5) == 0.5

    def test_below_min(self):
        assert _clamp(-1.0) == 0.0

    def test_above_max(self):
        assert _clamp(2.0) == 1.0

    def test_at_lower_boundary(self):
        assert _clamp(0.0) == 0.0

    def test_at_upper_boundary(self):
        assert _clamp(1.0) == 1.0

    def test_custom_range(self):
        assert _clamp(5.0, 0.0, 10.0) == 5.0
        assert _clamp(-1.0, 0.0, 10.0) == 0.0
        assert _clamp(15.0, 0.0, 10.0) == 10.0

    def test_zero_range(self):
        assert _clamp(0.5, 0.3, 0.3) == 0.3


# ── _safe_div ────────────────────────────────────────────────────────────


class TestSafeDiv:
    def test_normal_division(self):
        assert _safe_div(10.0, 4.0) == 2.5

    def test_zero_denominator_returns_default(self):
        assert _safe_div(10.0, 0.0) == 0.0

    def test_zero_denominator_custom_default(self):
        assert _safe_div(10.0, 0.0, -1.0) == -1.0

    def test_zero_numerator(self):
        assert _safe_div(0.0, 5.0) == 0.0

    def test_both_zero(self):
        assert _safe_div(0.0, 0.0) == 0.0


# ── _top_dir ─────────────────────────────────────────────────────────────


class TestTopDir:
    def test_nested_path(self):
        assert _top_dir("iamai/writer.py") == "iamai"

    def test_deep_path(self):
        assert _top_dir("a/b/c/d.txt") == "a"

    def test_root_file(self):
        assert _top_dir("README.md") == "."

    def test_backslash_path(self):
        assert _top_dir("tools\\script.py") == "tools"

    def test_empty_string(self):
        assert _top_dir("") == "."


# ── parse_diff_stat ─────────────────────────────────────────────────────


class TestParseDiffStat:
    def test_normal_lines(self):
        lines = [
            "10\t5\tiamai/writer.py",
            "3\t1\tdocs/README.md",
        ]
        result = parse_diff_stat(lines)
        assert result == {"iamai/writer.py": 15, "docs/README.md": 4}

    def test_binary_file(self):
        lines = ["-\t-\timages/logo.png"]
        result = parse_diff_stat(lines)
        assert result == {"images/logo.png": 0}

    def test_empty_input(self):
        assert parse_diff_stat([]) == {}

    def test_blank_lines_skipped(self):
        lines = ["", "  ", "5\t3\tfile.py"]
        result = parse_diff_stat(lines)
        assert result == {"file.py": 8}

    def test_malformed_lines_skipped(self):
        lines = ["not-enough-fields", "10\t5\tgood.py"]
        result = parse_diff_stat(lines)
        assert result == {"good.py": 15}

    def test_zero_changes(self):
        lines = ["0\t0\tempty_edit.py"]
        result = parse_diff_stat(lines)
        assert result == {"empty_edit.py": 0}

    def test_rename_format(self):
        lines = ["5\t3\told.py => new.py"]
        result = parse_diff_stat(lines)
        # Should parse something; rename handling is simplified
        assert len(result) >= 1

    def test_large_numbers(self):
        lines = ["1000\t2000\tbig_file.py"]
        result = parse_diff_stat(lines)
        assert result == {"big_file.py": 3000}


# ── breadth_score ────────────────────────────────────────────────────────


class TestBreadthScore:
    def test_empty_tree(self):
        assert breadth_score(10, 0) == 0.0

    def test_no_files_touched(self):
        assert breadth_score(0, 1000) == 0.0

    def test_at_expected_coverage(self):
        # 50 files out of 1000 = 5%, which equals expected breadth
        score = breadth_score(50, 1000, expected=0.05)
        assert abs(score - 1.0) < 0.01

    def test_below_expected(self):
        score = breadth_score(10, 1000, expected=0.05)
        assert 0.0 < score < 1.0

    def test_above_expected_capped(self):
        score = breadth_score(500, 1000, expected=0.05)
        assert score == 1.0

    def test_zero_expected(self):
        assert breadth_score(10, 1000, expected=0.0) == 0.0

    def test_single_file_in_large_tree(self):
        score = breadth_score(1, 2788)
        assert score > 0.0
        assert score < 0.1


# ── concentration_index ──────────────────────────────────────────────────


class TestConcentrationIndex:
    def test_single_file(self):
        assert concentration_index({"a.py": 100}) == 1.0

    def test_uniform_spread(self):
        changes = {f"file_{i}.py": 10 for i in range(10)}
        idx = concentration_index(changes)
        assert abs(idx - 0.1) < 0.01  # 1/N = 0.1 for N=10

    def test_skewed_distribution(self):
        changes = {"dominant.py": 90, "small.py": 5, "tiny.py": 5}
        idx = concentration_index(changes)
        assert idx > 0.7  # heavily concentrated

    def test_empty_changes(self):
        assert concentration_index({}) == 0.0

    def test_two_equal_files(self):
        idx = concentration_index({"a.py": 50, "b.py": 50})
        assert abs(idx - 0.5) < 0.01

    def test_all_zero_values(self):
        idx = concentration_index({"a.py": 0, "b.py": 0})
        assert idx == 0.0


# ── churn_score ──────────────────────────────────────────────────────────


class TestChurnScore:
    def test_zero_tracked_lines(self):
        assert churn_score(100, 0) == 0.0

    def test_small_churn(self):
        score = churn_score(1000, 732000)
        assert 0.0 < score < 0.1

    def test_at_max_churn(self):
        # 10% of 732000 = 73200
        score = churn_score(73200, 732000, max_churn=0.10)
        assert abs(score - 1.0) < 0.01

    def test_over_max_churn_capped(self):
        score = churn_score(200000, 732000, max_churn=0.10)
        assert score == 1.0

    def test_zero_max_churn(self):
        assert churn_score(100, 1000, max_churn=0.0) == 0.0

    def test_no_changes(self):
        assert churn_score(0, 10000) == 0.0


# ── dispersion_score ─────────────────────────────────────────────────────


class TestDispersionScore:
    def test_all_dirs_touched(self):
        assert dispersion_score(5, 5) == 1.0

    def test_no_dirs_touched(self):
        assert dispersion_score(0, 5) == 0.0

    def test_half_dirs(self):
        score = dispersion_score(3, 6)
        assert abs(score - 0.5) < 0.01

    def test_zero_total_dirs(self):
        assert dispersion_score(0, 0) == 0.0

    def test_more_than_total_capped(self):
        assert dispersion_score(10, 5) == 1.0

    def test_single_dir(self):
        assert dispersion_score(1, 1) == 1.0


# ── analyze_commit ──────────────────────────────────────────────────────


class TestAnalyzeCommit:
    def test_single_file_commit(self):
        result = analyze_commit({"main.py": 500})
        assert result.verdict == "narrow"
        assert result.concentration == 1.0
        assert result.files_touched == 1

    def test_spread_commit(self):
        changes = {
            "iamai/writer.py": 10,
            "iamai/garden.py": 10,
            "tools/run.py": 10,
            "docs/README.md": 10,
            "notes/ideas.md": 10,
            "tests/test_writer.py": 10,
            "data/strokes.jsonl": 10,
            "snippets/counter.py": 10,
            "iamai/batch.py": 10,
            "iamai/pool.py": 10,
        }
        result = analyze_commit(changes)
        assert result.files_touched == 10
        assert result.concentration < 0.2  # uniform → low HHI

    def test_large_sweep_commit(self):
        changes = {f"iamai/mod_{i}.py": 5000 for i in range(200)}
        result = analyze_commit(changes, total_tracked=250, total_tracked_lines=100000)
        assert result.breadth >= 0.8
        assert result.verdict in ("sweep", "sprawling")

    def test_focused_commit(self):
        changes = {
            "iamai/writer.py": 20,
            "tests/test_writer.py": 30,
        }
        result = analyze_commit(changes)
        assert result.files_touched == 2

    def test_default_weights_used(self):
        result = analyze_commit({"a.py": 10})
        assert result.w_breadth == DEFAULT_W_BREADTH
        assert result.w_concentration == DEFAULT_W_CONCENTRATION

    def test_custom_weights(self):
        result = analyze_commit(
            {"a.py": 10},
            w_breadth=0.5,
            w_concentration=0.2,
            w_churn=0.2,
            w_dispersion=0.1,
        )
        assert result.w_breadth == 0.5
        assert result.w_concentration == 0.2

    def test_empty_changes(self):
        result = analyze_commit({})
        assert result.files_touched == 0
        assert result.total_changed == 0
        assert result.tension >= 0.0


# ── TensionResult ────────────────────────────────────────────────────────


class TestTensionResult:
    def test_tension_range(self):
        r = _make_result()
        assert 0.0 <= r.tension <= 1.0

    def test_verdict_balanced(self):
        r = _make_result(breadth=0.6, concentration=0.3, churn=0.4, dispersion=0.5)
        assert r.verdict in ("balanced", "sprawling", "focused")

    def test_verdict_narrow(self):
        r = _make_result(concentration=0.9, files_touched=1)
        assert r.verdict == "narrow"

    def test_verdict_sweep(self):
        r = _make_result(breadth=0.9, churn=0.7)
        assert r.verdict == "sweep"

    def test_exit_code_balanced(self):
        r = _make_result(breadth=0.6, concentration=0.3, churn=0.4, dispersion=0.5)
        if r.verdict in ("balanced", "focused"):
            assert r.exit_code == 0

    def test_exit_code_narrow(self):
        r = _make_result(concentration=0.9, files_touched=1)
        assert r.exit_code == 2

    def test_exit_code_sweep(self):
        r = _make_result(breadth=0.9, churn=0.7)
        assert r.exit_code == 3

    def test_summary_keys(self):
        r = _make_result()
        s = r.summary()
        expected_keys = {
            "tension", "verdict", "breadth", "concentration",
            "churn", "dispersion", "files_touched", "total_changed",
            "dirs_touched",
        }
        assert set(s.keys()) == expected_keys

    def test_summary_values_rounded(self):
        r = _make_result(breadth=0.123456789)
        assert r.summary()["breadth"] == 0.1235

    def test_tension_calculation(self):
        r = TensionResult(
            breadth=1.0, concentration=0.0, churn=1.0, dispersion=1.0,
            files_touched=100, total_changed=10000, dirs_touched=5,
        )
        expected = (
            DEFAULT_W_BREADTH * 1.0
            + DEFAULT_W_CONCENTRATION * 1.0
            + DEFAULT_W_CHURN * 1.0
            + DEFAULT_W_DISPERSION * 1.0
        )
        assert abs(r.tension - expected) < 0.001


# ── analyze_trend ────────────────────────────────────────────────────────


class TestAnalyzeTrend:
    def test_empty_list(self):
        trend = analyze_trend([])
        assert trend["count"] == 0
        assert trend["direction"] == "stable"

    def test_single_result(self):
        trend = analyze_trend([_make_result(breadth=0.5)])
        assert trend["count"] == 1
        assert trend["direction"] == "stable"

    def test_stable_trend(self):
        results = [_make_result(breadth=0.5) for _ in range(10)]
        trend = analyze_trend(results)
        assert trend["direction"] == "stable"
        assert trend["stdev_tension"] == 0.0

    def test_widening_trend(self):
        # First half low tension, second half high tension
        low = [_make_result(breadth=0.1, concentration=0.9, churn=0.1, dispersion=0.1)
               for _ in range(5)]
        high = [_make_result(breadth=0.8, concentration=0.1, churn=0.5, dispersion=0.8)
                for _ in range(5)]
        trend = analyze_trend(low + high)
        assert trend["direction"] == "widening"

    def test_narrowing_trend(self):
        high = [_make_result(breadth=0.8, concentration=0.1, churn=0.5, dispersion=0.8)
                for _ in range(5)]
        low = [_make_result(breadth=0.1, concentration=0.9, churn=0.1, dispersion=0.1)
               for _ in range(5)]
        trend = analyze_trend(high + low)
        assert trend["direction"] == "narrowing"

    def test_consistency_high(self):
        results = [_make_result(breadth=0.5) for _ in range(10)]
        trend = analyze_trend(results)
        assert trend["consistency"] == 1.0

    def test_consistency_low(self):
        results = [
            _make_result(breadth=0.1, concentration=0.9, churn=0.1, dispersion=0.1),
            _make_result(breadth=0.9, concentration=0.1, churn=0.9, dispersion=0.9),
        ] * 5
        trend = analyze_trend(results)
        # Alternating extremes should produce notably lower consistency
        # than a stable series (1.0).  The exact threshold depends on the
        # CV calculation, but it should be clearly below 0.8.
        assert trend["consistency"] < 0.8

    def test_count_matches(self):
        results = [_make_result() for _ in range(7)]
        assert analyze_trend(results)["count"] == 7


# ── tension_report ───────────────────────────────────────────────────────


class TestTensionReport:
    def test_contains_header(self):
        r = _make_result()
        report = tension_report(r)
        assert "Commit Surface Tension Report" in report

    def test_contains_verdict(self):
        r = _make_result()
        report = tension_report(r)
        assert r.verdict in report

    def test_contains_metrics(self):
        r = _make_result()
        report = tension_report(r)
        assert "Breadth" in report
        assert "Concentration" in report
        assert "Churn" in report
        assert "Dispersion" in report

    def test_contains_top_dirs(self):
        r = _make_result(top_dirs=["docs", "iamai"])
        report = tension_report(r)
        assert "docs" in report
        assert "iamai" in report

    def test_empty_top_dirs(self):
        r = _make_result(top_dirs=[])
        report = tension_report(r)
        assert "(none)" in report


# ── trend_report ─────────────────────────────────────────────────────────


class TestTrendReport:
    def test_contains_header(self):
        trend = analyze_trend([_make_result()])
        report = trend_report(trend)
        assert "Surface Tension Trend Report" in report

    def test_contains_direction(self):
        trend = analyze_trend([_make_result()])
        report = trend_report(trend)
        assert "Direction" in report

    def test_contains_count(self):
        trend = analyze_trend([_make_result()] * 5)
        report = trend_report(trend)
        assert "5" in report


# ── edge cases ───────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_massive_single_file_edit(self):
        """A commit that rewrites one enormous file."""
        result = analyze_commit(
            {"iamai/writer.py": 100000},
            total_tracked_lines=732000,
        )
        assert result.concentration == 1.0
        assert result.churn > 0.1

    def test_many_tiny_edits(self):
        """A commit that adds 1 line to 500 files."""
        changes = {f"file_{i}.py": 1 for i in range(500)}
        result = analyze_commit(changes, total_tracked=2788)
        assert result.breadth > 0.5
        assert result.concentration < 0.01

    def test_all_zero_changes(self):
        """Edge case where all files have 0 changes."""
        result = analyze_commit({"a.py": 0, "b.py": 0})
        assert result.total_changed == 0
        assert result.concentration == 0.0

    def test_tension_monotonicity_with_breadth(self):
        """Higher breadth should yield higher tension, all else equal."""
        low = analyze_commit({"a.py": 10}, total_tracked=10000)
        high = analyze_commit(
            {f"file_{i}.py": 10 for i in range(500)},
            total_tracked=10000,
        )
        assert high.tension >= low.tension

    def test_weight_normalization_not_required(self):
        """Weights don't need to sum to 1.0 — they're applied independently."""
        r = TensionResult(
            breadth=1.0, concentration=0.0, churn=1.0, dispersion=1.0,
            files_touched=100, total_changed=10000, dirs_touched=5,
            w_breadth=0.5, w_concentration=0.5, w_churn=0.5, w_dispersion=0.5,
        )
        assert r.tension == 2.0  # 0.5*4 = 2.0 (exceeds 1.0 but that's by design)

    def test_parse_diff_stat_mixed_binary_and_text(self):
        lines = [
            "10\t5\tcode.py",
            "-\t-\timage.png",
            "3\t1\tdocs.md",
        ]
        result = parse_diff_stat(lines)
        assert result["code.py"] == 15
        assert result["image.png"] == 0
        assert result["docs.md"] == 4

    def test_two_file_commit_not_narrow(self):
        """Two files with equal changes shouldn't be classified as narrow
        because concentration_index = 0.5, not > 0.8."""
        r = analyze_commit({"a.py": 50, "b.py": 50})
        assert r.verdict != "narrow"

    def test_trend_with_two_commits(self):
        """Minimum viable trend analysis."""
        r1 = _make_result(breadth=0.3)
        r2 = _make_result(breadth=0.7)
        trend = analyze_trend([r1, r2])
        assert trend["count"] == 2
        assert trend["mean_tension"] > 0
