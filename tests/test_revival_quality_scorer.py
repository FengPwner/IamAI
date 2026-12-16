"""Tests for iamai.revival_quality_scorer.

Covers: _clamp, _classify, _normalise, _trigrams, _jaccard,
_count_near_duplicates, warmup_score, cadence_score,
sustainability_score, diversity_score, score_revival (composite),
RevivalQualityResult properties, revival_quality_report.
"""

import pytest
from datetime import datetime, timedelta

from iamai.revival_quality_scorer import (
    DEFAULT_DEDUP_THRESHOLD,
    DEFAULT_EXPECTED_CADENCE,
    DEFAULT_MAX_RATIO,
    DEFAULT_MAX_WARMUP,
    DEFAULT_OBSERVATION_WINDOW,
    DEFAULT_W_CADENCE,
    DEFAULT_W_DIVERSITY,
    DEFAULT_W_SUSTAIN,
    DEFAULT_W_WARMUP,
    RevivalQualityResult,
    _clamp,
    _classify,
    _count_near_duplicates,
    _jaccard,
    _normalise,
    _trigrams,
    cadence_score,
    diversity_score,
    revival_quality_report,
    score_revival,
    sustainability_score,
    warmup_score,
)


# ── _clamp() ──────────────────────────────────────────────────────────────


class TestClamp:
    def test_within_range(self):
        assert _clamp(0.5, 0.0, 1.0) == 0.5

    def test_below_min(self):
        assert _clamp(-1.0, 0.0, 1.0) == 0.0

    def test_above_max(self):
        assert _clamp(2.0, 0.0, 1.0) == 1.0

    def test_at_boundaries(self):
        assert _clamp(0.0, 0.0, 1.0) == 0.0
        assert _clamp(1.0, 0.0, 1.0) == 1.0

    def test_zero_range(self):
        assert _clamp(0.5, 0.5, 0.5) == 0.5


# ── _classify() ───────────────────────────────────────────────────────────


class TestClassify:
    def test_poor(self):
        assert _classify(0.0) == "poor"
        assert _classify(0.20) == "poor"
        assert _classify(0.39) == "poor"

    def test_fair(self):
        assert _classify(0.40) == "fair"
        assert _classify(0.50) == "fair"
        assert _classify(0.64) == "fair"

    def test_good(self):
        assert _classify(0.65) == "good"
        assert _classify(0.75) == "good"
        assert _classify(0.84) == "good"

    def test_excellent(self):
        assert _classify(0.85) == "excellent"
        assert _classify(0.95) == "excellent"
        assert _classify(1.0) == "excellent"


# ── _normalise() ──────────────────────────────────────────────────────────


class TestNormalise:
    def test_lowercase(self):
        assert _normalise("Hello WORLD") == "hello world"

    def test_collapse_whitespace(self):
        assert _normalise("  too   many   spaces  ") == "too many spaces"

    def test_strip_stats_tail(self):
        text = "a repo that accumulates At this moment: 7601 strokes"
        assert _normalise(text) == "a repo that accumulates"

    def test_empty(self):
        assert _normalise("") == ""

    def test_newlines_collapsed(self):
        assert _normalise("line\none\nline\ntwo") == "line one line two"


# ── _trigrams() ───────────────────────────────────────────────────────────


class TestTrigrams:
    def test_basic(self):
        result = _trigrams("hello")
        assert result == {"hel", "ell", "llo"}

    def test_short_text(self):
        result = _trigrams("ab")
        assert result == {"ab"}

    def test_empty(self):
        result = _trigrams("")
        assert result == set()

    def test_normalises_input(self):
        result = _trigrams("Hello World")
        # should be same as trigrams of "hello world"
        expected = {"hel", "ell", "llo", "lo ", "o w", " wo", "wor", "orl", "rld"}
        assert result == expected


# ── _jaccard() ────────────────────────────────────────────────────────────


class TestJaccard:
    def test_identical(self):
        s = {"a", "b", "c"}
        assert _jaccard(s, s) == 1.0

    def test_disjoint(self):
        assert _jaccard({"a", "b"}, {"c", "d"}) == 0.0

    def test_partial_overlap(self):
        a = {"a", "b", "c"}
        b = {"b", "c", "d"}
        # intersection = {b, c} = 2, union = {a, b, c, d} = 4
        assert _jaccard(a, b) == pytest.approx(0.5)

    def test_both_empty(self):
        assert _jaccard(set(), set()) == 1.0

    def test_one_empty(self):
        assert _jaccard({"a"}, set()) == 0.0
        assert _jaccard(set(), {"a"}) == 0.0


# ── _count_near_duplicates() ─────────────────────────────────────────────


class TestCountNearDuplicates:
    def test_no_duplicates(self):
        texts = [
            "the quick brown fox jumps over the lazy dog",
            "a completely different sentence about nothing",
            "yet another unique phrase entirely new",
        ]
        assert _count_near_duplicates(texts, 0.65) == 0

    def test_exact_duplicates(self):
        texts = [
            "a repo that accumulates is a landfill",
            "a repo that accumulates is a landfill",
            "a repo that accumulates is a landfill",
        ]
        assert _count_near_duplicates(texts, 0.65) == 2

    def test_near_duplicates(self):
        texts = [
            "a repo that only accumulates is a landfill with a readme",
            "a repo that only accumulates is a landfill with a good readme",
        ]
        # These share most trigrams
        dupes = _count_near_duplicates(texts, 0.65)
        assert dupes >= 1

    def test_single_text(self):
        assert _count_near_duplicates(["only one"], 0.65) == 0

    def test_empty(self):
        assert _count_near_duplicates([], 0.65) == 0


# ── warmup_score() ────────────────────────────────────────────────────────


class TestWarmupScore:
    def test_instant_warmup(self):
        t = datetime(2026, 12, 16, 6, 0, 0)
        assert warmup_score(t, t) == 1.0

    def test_no_stroke(self):
        t = datetime(2026, 12, 16, 6, 0, 0)
        assert warmup_score(t, None) == 0.0

    def test_partial_warmup(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        first = restart + timedelta(seconds=150)  # 150/300 = 0.5 used
        score = warmup_score(restart, first, max_warmup=300)
        assert score == pytest.approx(0.5)

    def test_exceeds_max_warmup(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        first = restart + timedelta(seconds=600)
        score = warmup_score(restart, first, max_warmup=300)
        assert score == 0.0

    def test_negative_elapsed_clamped(self):
        restart = datetime(2026, 12, 16, 6, 0, 10)
        first = datetime(2026, 12, 16, 6, 0, 0)  # before restart
        score = warmup_score(restart, first)
        assert score == 1.0  # elapsed clamped to 0


# ── cadence_score() ───────────────────────────────────────────────────────


class TestCadenceScore:
    def test_perfect_cadence(self):
        base = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [base + timedelta(seconds=15 * i) for i in range(10)]
        score, ratio = cadence_score(timestamps, expected_cadence=15)
        assert score == 1.0
        assert ratio == 1.0

    def test_double_cadence(self):
        base = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [base + timedelta(seconds=30 * i) for i in range(10)]
        score, ratio = cadence_score(timestamps, expected_cadence=15)
        # ratio = 2.0, score = 1 - (2-1)/(4-1) = 1 - 1/3 ≈ 0.667
        assert ratio == pytest.approx(2.0)
        assert score == pytest.approx(1.0 - 1.0 / 3.0, abs=0.01)

    def test_too_few_strokes(self):
        base = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [base, base + timedelta(seconds=15)]
        score, ratio = cadence_score(timestamps, expected_cadence=15)
        assert score == 0.0
        assert ratio == 0.0

    def test_faster_than_expected(self):
        base = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [base + timedelta(seconds=5 * i) for i in range(10)]
        score, ratio = cadence_score(timestamps, expected_cadence=15)
        # ratio clamped to 1.0 (faster is fine)
        assert ratio == 1.0
        assert score == 1.0

    def test_empty(self):
        score, ratio = cadence_score([], expected_cadence=15)
        assert score == 0.0

    def test_unsorted_input(self):
        base = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [
            base + timedelta(seconds=30),
            base,
            base + timedelta(seconds=15),
        ]
        score, ratio = cadence_score(timestamps, expected_cadence=15)
        assert ratio == pytest.approx(1.0)
        assert score == 1.0


# ── sustainability_score() ────────────────────────────────────────────────


class TestSustainabilityScore:
    def test_full_window(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [restart + timedelta(seconds=i * 60) for i in range(31)]
        # Last stroke at 30 min = exactly the observation window
        score = sustainability_score(restart, timestamps, observation_window=1800)
        assert score == 1.0

    def test_half_window(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [restart + timedelta(seconds=i * 15) for i in range(61)]
        # Last stroke at 15 min = half of 30 min window
        score = sustainability_score(restart, timestamps, observation_window=1800)
        assert score == pytest.approx(0.5)

    def test_no_strokes(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        assert sustainability_score(restart, [], observation_window=1800) == 0.0

    def test_exceeds_window(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [restart + timedelta(seconds=3600)]
        score = sustainability_score(restart, timestamps, observation_window=1800)
        assert score == 1.0  # clamped


# ── diversity_score() ─────────────────────────────────────────────────────


class TestDiversityScore:
    def test_all_unique(self):
        texts = [
            "the quick brown fox jumps over the lazy dog",
            "a completely different sentence about nothing",
            "yet another unique phrase entirely new today",
        ]
        score = diversity_score(texts, threshold=0.65)
        assert score == 1.0

    def test_all_duplicates(self):
        texts = [
            "a repo that only accumulates is a landfill",
            "a repo that only accumulates is a landfill",
            "a repo that only accumulates is a landfill",
        ]
        score = diversity_score(texts, threshold=0.65)
        assert score == pytest.approx(1.0 / 3.0)  # 1 dupe out of 3 → 2/3 dupes

    def test_empty(self):
        assert diversity_score([], threshold=0.65) == 0.0

    def test_single(self):
        assert diversity_score(["just one"], threshold=0.65) == 1.0


# ── score_revival() composite ─────────────────────────────────────────────


class TestScoreRevival:
    def _make_timestamps(self, base, cadence=15, count=60):
        return [base + timedelta(seconds=cadence * i) for i in range(count)]

    def test_perfect_revival(self):
        """All axes maxed out."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        # 120 strokes within 30 min window (cadence=15s → last at 1785s)
        timestamps = self._make_timestamps(restart, cadence=15, count=120)
        # Use structurally diverse sentences to keep trigram overlap low.
        subjects = [
            "kubernetes pods", "quantum entanglement", "sourdough bread",
            "coral reefs", "bacterial biofilms", "volcanic eruptions",
            "jazz improvisation", "migratory birds", "ancient aqueducts",
            "blacksmith forging", "democratic elections", "glacial retreat",
            "typographic kerning", "mycorrhizal fungi", "neural networks",
            "photosynthesis", "roman empire", "coffee roasting",
            "shakespeare hamlet", "amazon rainforest", "solar flares",
            "tidal patterns", "moss growth cycles", "lichen symbiosis",
            "ocean currents", "prairie grasses", "desert cacti roots",
            "alpine meadows", "mangrove root systems", "bamboo forests",
            "volcanic soil layers", "permafrost thaw zones",
        ]
        verbs = [
            "demonstrates", "challenges", "illuminates", "transforms",
            "reveals hidden", "complicates", "underscores", "redefines",
            "exemplifies", "mirrors closely", "disrupts", "sustains",
            "accelerates", "decelerates", "amplifies", "dampens",
            "catalyzes", "inhibits", "modulates", "propagates",
        ]
        objects = [
            "emergent complexity in distributed systems today",
            "our understanding of fundamental physics principles",
            "the patience required for slow fermentation processes",
            "fragile ecosystems under thermal stress conditions",
            "antibiotic resistance mechanisms found in hospitals",
            "stratospheric aerosol injection producing cooling effects",
            "melodic variation patterns over harmonic chord progressions",
            "celestial navigation using stellar magnetic field cues",
            "gravity driven water transport spanning vast distances",
            "iron carbon alloy phase transformations at high temperatures",
            "informed citizenry accessing independent news sources daily",
            "previously buried geological formations now fully exposed",
            "visual balance achieved between adjacent letterform pairs",
            "nutrient exchange networks connecting underground tree roots",
            "gradient descent optimization through loss landscape valleys",
            "photon energy conversion yielding glucose and oxygen molecules",
            "administrative overextension causing systemic imperial collapse",
            "maillard reactions developing complex flavor compound profiles",
            "revenge mortality and madness as central dramatic themes",
            "canopy biodiversity sheltering millions of undiscovered species",
        ]
        texts = []
        for i in range(120):
            s = subjects[i % len(subjects)]
            v = verbs[i % len(verbs)]
            o = objects[i % len(objects)]
            band = i // 30
            if band == 0:
                texts.append(f"{s} {v} {o} when observed carefully")
            elif band == 1:
                texts.append(f"when {s} {v} {o} the result differs from expectations")
            elif band == 2:
                texts.append(f"interestingly {o} arises because {s} {v} underlying assumptions")
            else:
                texts.append(f"the observation that {s} {v} {o} remains underappreciated today")
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            stroke_texts=texts,
            expected_cadence=15,
        )
        assert result.verdict == "excellent"
        assert result.score >= 0.85
        assert result.n_strokes == 120

    def test_no_strokes_at_all(self):
        """Complete failure — process restarted but produced nothing."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        result = score_revival(restart_time=restart, stroke_timestamps=[])
        assert result.verdict == "poor"
        assert result.score == 0.0
        assert result.n_strokes == 0

    def test_slow_cadence(self):
        """Warmup ok but cadence is 3x expected."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = self._make_timestamps(restart, cadence=45, count=20)
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            expected_cadence=15,
        )
        assert result.cadence_ratio == pytest.approx(3.0)
        assert result.axes["cadence"] < 0.5

    def test_duplicate_heavy(self):
        """Good cadence but all strokes are the same."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = self._make_timestamps(restart, cadence=15, count=20)
        texts = ["a repo that accumulates is a landfill"] * 20
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            stroke_texts=texts,
            expected_cadence=15,
        )
        assert result.diversity_fraction < 0.2
        assert result.score < 0.85

    def test_late_warmup(self):
        """First stroke arrives 4 minutes after restart."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        first = restart + timedelta(seconds=240)
        timestamps = self._make_timestamps(first, cadence=15, count=50)
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            expected_cadence=15,
            max_warmup=300,
        )
        assert result.warmup_seconds == 240.0
        assert result.axes["warmup"] == pytest.approx(0.2, abs=0.01)

    def test_custom_weights(self):
        """Override weights to focus only on warmup."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = self._make_timestamps(restart, cadence=15, count=20)
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            expected_cadence=15,
            weights={"warmup": 1.0, "cadence": 0.0, "sustain": 0.0, "diversity": 0.0},
        )
        # warmup is instant → score should be 1.0
        assert result.score == 1.0

    def test_observation_window_filtering(self):
        """Strokes outside the window are ignored."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        # 10 strokes within 5 minutes, then 100 strokes at 2 hours
        early = self._make_timestamps(restart, cadence=15, count=10)
        late = [restart + timedelta(hours=2, seconds=15 * i) for i in range(100)]
        all_ts = early + late
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=all_ts,
            expected_cadence=15,
            observation_window=1800,
        )
        assert result.n_strokes == 10  # only the early ones

    def test_no_texts_assumes_diverse(self):
        """When no texts provided, diversity = 1.0."""
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = self._make_timestamps(restart, cadence=15, count=20)
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            stroke_texts=None,
            expected_cadence=15,
        )
        assert result.diversity_fraction == 1.0


# ── RevivalQualityResult properties ───────────────────────────────────────


class TestResultProperties:
    def test_excellent_is_healthy(self):
        r = RevivalQualityResult(score=0.90, verdict="excellent")
        assert r.is_healthy is True
        assert r.needs_attention is False

    def test_good_is_healthy(self):
        r = RevivalQualityResult(score=0.72, verdict="good")
        assert r.is_healthy is True

    def test_fair_needs_attention(self):
        r = RevivalQualityResult(score=0.50, verdict="fair")
        assert r.is_healthy is False
        assert r.needs_attention is True

    def test_poor_needs_attention(self):
        r = RevivalQualityResult(score=0.20, verdict="poor")
        assert r.needs_attention is True


# ── revival_quality_report() ──────────────────────────────────────────────


class TestReport:
    def test_report_contains_verdict(self):
        r = RevivalQualityResult(
            score=0.72,
            verdict="good",
            axes={"warmup": 0.8, "cadence": 0.9, "sustain": 0.5, "diversity": 0.7},
            warmup_seconds=30.0,
            cadence_ratio=1.2,
            sustain_fraction=0.5,
            diversity_fraction=0.7,
            n_strokes=42,
            summary="revival good",
        )
        report = revival_quality_report(r)
        assert "GOOD" in report
        assert "0.72" in report
        assert "42" in report
        assert "30s" in report
        assert "1.20x" in report

    def test_poor_report_has_warning(self):
        r = RevivalQualityResult(
            score=0.20,
            verdict="poor",
            axes={},
            n_strokes=0,
        )
        report = revival_quality_report(r)
        assert "POOR" in report
        assert "⚠" in report

    def test_good_report_no_warning(self):
        r = RevivalQualityResult(
            score=0.72,
            verdict="good",
            axes={},
            n_strokes=20,
            cadence_ratio=1.1,
        )
        report = revival_quality_report(r)
        assert "⚠" not in report

    def test_zero_cadence_ratio_shows_na(self):
        r = RevivalQualityResult(
            score=0.10,
            verdict="poor",
            axes={},
            n_strokes=0,
            cadence_ratio=0.0,
        )
        report = revival_quality_report(r)
        assert "n/a" in report


# ── weights sum validation (implicit) ─────────────────────────────────────


class TestWeights:
    def test_default_weights_sum_to_one(self):
        total = DEFAULT_W_WARMUP + DEFAULT_W_CADENCE + DEFAULT_W_SUSTAIN + DEFAULT_W_DIVERSITY
        assert total == pytest.approx(1.0)

    def test_custom_weights_accepted(self):
        restart = datetime(2026, 12, 16, 6, 0, 0)
        timestamps = [restart + timedelta(seconds=15 * i) for i in range(10)]
        result = score_revival(
            restart_time=restart,
            stroke_timestamps=timestamps,
            weights={"warmup": 0.5, "cadence": 0.5, "sustain": 0.0, "diversity": 0.0},
        )
        assert result.score >= 0.0
        assert result.score <= 1.0
