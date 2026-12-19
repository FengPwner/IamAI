"""Stress and integration tests for PipelineRunner — visit 915 rec #2.

Verifies that the unified monitoring pipeline converges correctly under
sustained load (100+ strokes) and that graceful degradation does not
mask real failures.

Covers:

    - 120-stroke sustained load with mixed accept/reject outcomes
    - Pipeline state convergence under healthy stroke stream
    - Pipeline state convergence under high-rejection stream
    - Graceful degradation: one module missing, others still work
    - Graceful degradation: two modules missing, pipeline still runs
    - Batch check after 120 strokes: verdict reflects accumulated state
    - Template lock detection over sustained identical suffixes
    - Rejection rate escalation and de-escalation over time
    - Reset behavior clears all stateful module accumulators
    - Mixed batch + stroke interleaving under load
    - Yield tracker integration with visit artifacts over time
    - Action priority holds under rapid state transitions
"""

from __future__ import annotations

import pytest
import time
from unittest.mock import patch, MagicMock
from dataclasses import dataclass
from typing import Optional, Set

from iamai.batch_pipeline_integrator import (
    BatchPipelineReport,
    PipelineRunner,
    StrokePipelineReport,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@dataclass
class FakeGateResult:
    verdict: str
    reason: str = ""
    suggestion: str = ""


@dataclass
class FakeRejectionSnapshot:
    health: str = "healthy"
    ratio: float = 0.0
    streak: int = 0
    alert: bool = False
    total_rejections: int = 0
    total_verdicts: int = 0
    longest_streak: int = 0


@dataclass
class FakeAdvisorAssessment:
    diversity: float = 1.0
    severity: str = "free"
    advice: str = "none"
    lock_duration: float = 0.0


@dataclass
class FakeYieldSnapshot:
    classification: str = "healthy"
    rolling_ratio: float = 1.0
    streak: int = 0
    total_visits: int = 0
    total_productive: int = 0
    total_observational: int = 0
    total_empty: int = 0
    alert: bool = False


def _make_unique_stroke(idx: int) -> str:
    """Generate a unique stroke text for stress testing."""
    return (
        f"stroke-{idx:04d}: the system processes input and produces "
        f"output; entropy increases; time moves forward; commit {idx} "
        f"lands in the tree; lines grow; thoughts accumulate"
    )


def _make_locked_stroke(suffix: str = "is a lot for a toy") -> str:
    """Generate a stroke with a locked suffix for template tests."""
    return (
        f"tree is 2991 files; 792571 lines {suffix}"
    )


# ---------------------------------------------------------------------------
# Module patching helpers
# ---------------------------------------------------------------------------

def _patch_all_modules(
    gate_verdict="pass",
    gate_reason="",
    rejection_health="healthy",
    rejection_ratio=0.0,
    rejection_streak=0,
    template_diversity=1.0,
    template_severity="free",
    template_advice="none",
):
    """Return a dict of patch targets and return values for all modules."""
    gate_result = FakeGateResult(verdict=gate_verdict, reason=gate_reason)
    tracker_snap = FakeRejectionSnapshot(
        health=rejection_health, ratio=rejection_ratio, streak=rejection_streak
    )
    advisor_assess = FakeAdvisorAssessment(
        diversity=template_diversity,
        severity=template_severity,
        advice=template_advice,
    )
    return gate_result, tracker_snap, advisor_assess


def _build_runner_with_mocks(
    gate_result=None,
    tracker_snap=None,
    advisor_assess=None,
    yield_snap=None,
) -> PipelineRunner:
    """Build a PipelineRunner with all modules replaced by mocks."""
    runner = PipelineRunner()

    if gate_result is not None:
        gate_fn = MagicMock(return_value=gate_result)
        runner._suffix_gate = gate_fn

    if tracker_snap is not None:
        tracker = MagicMock()
        tracker.record = MagicMock()
        tracker.snapshot = MagicMock(return_value=tracker_snap)
        tracker.reset = MagicMock()
        runner._tracker = tracker

    if advisor_assess is not None:
        advisor = MagicMock()
        advisor.observe = MagicMock()
        advisor.assess = MagicMock(return_value=advisor_assess)
        advisor.reset = MagicMock()
        runner._advisor = advisor

    if yield_snap is not None:
        yield_tracker = MagicMock()
        yield_tracker.record = MagicMock()
        yield_tracker.snapshot = MagicMock(return_value=yield_snap)
        yield_tracker.reset = MagicMock()
        runner._yield_tracker = yield_tracker

    return runner


# ---------------------------------------------------------------------------
# 120-stroke sustained load test
# ---------------------------------------------------------------------------

class TestSustainedLoad:
    """Run 120+ strokes through the pipeline and verify convergence."""

    def test_120_strokes_all_accepted(self):
        """Under healthy conditions, all 120 strokes should be accepted."""
        gate_result, tracker_snap, advisor_assess = _patch_all_modules()
        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        accepted = 0
        rejected = 0
        paused = 0

        for i in range(120):
            stroke = _make_unique_stroke(i)
            report = runner.check_stroke(
                stroke, recent_strokes=[], timestamp=1000.0 + i * 15
            )
            if report.action == "accept":
                accepted += 1
            elif report.action == "reject":
                rejected += 1
            elif report.action == "pause":
                paused += 1

        assert accepted == 120
        assert rejected == 0
        assert paused == 0

    def test_120_strokes_all_rejected(self):
        """When suffix gate rejects everything, all 120 should be rejected."""
        gate_result, tracker_snap, advisor_assess = _patch_all_modules(
            gate_verdict="reject", gate_reason="locked suffix"
        )
        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        accepted = 0
        rejected = 0

        for i in range(120):
            stroke = _make_locked_stroke()
            report = runner.check_stroke(
                stroke, recent_strokes=[], timestamp=1000.0 + i * 15
            )
            if report.action == "accept":
                accepted += 1
            elif report.action == "reject":
                rejected += 1

        assert rejected == 120
        assert accepted == 0

    def test_120_strokes_mixed_stream(self):
        """A mixed accept/reject stream should produce correct counts."""
        gate_result_pass = FakeGateResult(verdict="pass")
        gate_result_reject = FakeGateResult(verdict="reject", reason="locked")
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.3)
        advisor_assess = FakeAdvisorAssessment(diversity=0.8)

        runner = PipelineRunner()
        # Set up tracker and advisor as mocks, vary gate per call
        tracker = MagicMock()
        tracker.record = MagicMock()
        tracker.snapshot = MagicMock(return_value=tracker_snap)
        runner._tracker = tracker

        advisor = MagicMock()
        advisor.observe = MagicMock()
        advisor.assess = MagicMock(return_value=advisor_assess)
        runner._advisor = advisor

        # Alternate: 2 accept, 1 reject pattern over 120 strokes
        accepted = 0
        rejected = 0

        for i in range(120):
            if i % 3 == 2:
                runner._suffix_gate = MagicMock(
                    return_value=gate_result_reject
                )
            else:
                runner._suffix_gate = MagicMock(return_value=gate_result_pass)

            stroke = _make_unique_stroke(i)
            report = runner.check_stroke(
                stroke, recent_strokes=[], timestamp=1000.0 + i * 15
            )
            if report.action == "accept":
                accepted += 1
            elif report.action == "reject":
                rejected += 1

        # 120 strokes: 40 rejected (every 3rd), 80 accepted
        assert rejected == 40
        assert accepted == 80


# ---------------------------------------------------------------------------
# State convergence tests
# ---------------------------------------------------------------------------

class TestStateConvergence:
    """Verify that pipeline state converges under sustained input."""

    def test_healthy_stream_converges_to_accept(self):
        """After 50+ healthy strokes, action should stabilize on accept."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(
            health="healthy", ratio=0.0, streak=0
        )
        advisor_assess = FakeAdvisorAssessment(diversity=0.95)

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        # Run 60 strokes and check the last 10 are all accept
        reports = []
        for i in range(60):
            r = runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        last_ten = reports[-10:]
        assert all(r.action == "accept" for r in last_ten)

    def test_critical_stream_converges_to_pause(self):
        """When rejection rate is critical, pipeline converges to pause."""
        gate_result = FakeGateResult(verdict="reject", reason="locked")
        tracker_snap = FakeRejectionSnapshot(
            health="critical", ratio=0.85, streak=15
        )
        advisor_assess = FakeAdvisorAssessment(
            diversity=0.1, severity="cold", advice="cold"
        )

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        reports = []
        for i in range(30):
            r = runner.check_stroke(
                _make_locked_stroke(),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        # All should be pause (critical overrides reject and rotate)
        assert all(r.action == "pause" for r in reports)
        assert all(r.stroke_passed is False for r in reports)

    def test_template_lock_stream_converges_to_rotate(self):
        """Template lock without critical rejection should converge to rotate."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.0)
        advisor_assess = FakeAdvisorAssessment(
            diversity=0.15, severity="hard", advice="hard"
        )

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        reports = []
        for i in range(30):
            r = runner.check_stroke(
                _make_locked_stroke(),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        assert all(r.action == "rotate" for r in reports)
        assert all(r.stroke_passed is True for r in reports)


# ---------------------------------------------------------------------------
# Graceful degradation tests
# ---------------------------------------------------------------------------

class TestGracefulDegradation:
    """Verify pipeline runs correctly when modules are missing."""

    def test_suffix_gate_missing_still_accepts(self):
        """If suffix_gate module is None, strokes still pass through."""
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.0)
        advisor_assess = FakeAdvisorAssessment(diversity=0.9)

        runner = _build_runner_with_mocks(
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )
        runner._suffix_gate = None  # explicitly remove

        reports = []
        for i in range(50):
            r = runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        assert all(r.action == "accept" for r in reports)
        assert all(r.suffix_gate_verdict == "pass" for r in reports)

    def test_tracker_missing_still_accepts(self):
        """If rejection tracker is None, pipeline still produces verdicts."""
        gate_result = FakeGateResult(verdict="pass")
        advisor_assess = FakeAdvisorAssessment(diversity=0.9)

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            advisor_assess=advisor_assess,
        )
        runner._tracker = None  # explicitly remove

        reports = []
        for i in range(50):
            r = runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        assert all(r.action == "accept" for r in reports)
        assert all(r.rejection_health == "healthy" for r in reports)

    def test_advisor_missing_still_accepts(self):
        """If template advisor is None, pipeline still produces verdicts."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.0)

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
        )
        runner._advisor = None  # explicitly remove

        reports = []
        for i in range(50):
            r = runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        assert all(r.action == "accept" for r in reports)
        assert all(r.template_severity == "free" for r in reports)

    def test_all_stateful_modules_missing_still_runs(self):
        """With only suffix_gate loaded, pipeline still produces reports."""
        gate_result = FakeGateResult(verdict="pass")

        runner = _build_runner_with_mocks(gate_result=gate_result)
        runner._tracker = None
        runner._advisor = None
        runner._yield_tracker = None

        reports = []
        for i in range(50):
            r = runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )
            reports.append(r)

        assert len(reports) == 50
        assert all(r.action == "accept" for r in reports)
        assert all(r.stroke_passed is True for r in reports)

    def test_module_raising_is_caught_not_propagated(self):
        """If a module raises an exception, the pipeline catches and continues."""
        runner = PipelineRunner()

        # Make tracker.snapshot() raise
        bad_tracker = MagicMock()
        bad_tracker.record = MagicMock()
        bad_tracker.snapshot = MagicMock(side_effect=RuntimeError("boom"))
        runner._tracker = bad_tracker

        # Make suffix_gate pass
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="pass")
        )

        # Advisor works fine
        runner._advisor = MagicMock()
        runner._advisor.observe = MagicMock()
        runner._advisor.assess = MagicMock(
            return_value=FakeAdvisorAssessment(diversity=0.9)
        )

        report = runner.check_stroke(
            _make_unique_stroke(0), timestamp=1000.0
        )

        # Pipeline didn't crash — report was produced
        assert isinstance(report, StrokePipelineReport)
        # The error was captured as a warning
        assert any("rejection_tracker error" in w for w in report.warnings)


# ---------------------------------------------------------------------------
# Batch check under sustained load
# ---------------------------------------------------------------------------

class TestBatchUnderLoad:
    """Verify batch verdict reflects accumulated state after many strokes."""

    def test_batch_after_120_healthy_strokes(self):
        """After 120 healthy strokes, batch should recommend commit."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.02)
        advisor_assess = FakeAdvisorAssessment(diversity=0.88)
        yield_snap = FakeYieldSnapshot(classification="healthy", rolling_ratio=0.9)

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
            yield_snap=yield_snap,
        )

        # Run 120 strokes first
        for i in range(120):
            runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )

        # Now check batch
        batch = runner.check_batch(
            visit_artifacts={"notes/visit.md", "tests/test_new.py"},
            visit_id=916,
            timestamp=1000.0 + 120 * 15,
        )

        assert batch.should_commit is True
        assert batch.action == "commit"
        assert batch.rejection_health == "healthy"

    def test_batch_after_120_rejected_strokes(self):
        """After 120 rejected strokes, batch should recommend pause."""
        gate_result = FakeGateResult(verdict="reject", reason="locked")
        tracker_snap = FakeRejectionSnapshot(
            health="critical", ratio=0.95, streak=120
        )
        advisor_assess = FakeAdvisorAssessment(
            diversity=0.05, severity="cold", advice="cold"
        )

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        # Run 120 rejected strokes
        for i in range(120):
            runner.check_stroke(
                _make_locked_stroke(),
                timestamp=1000.0 + i * 15,
            )

        # Batch check
        batch = runner.check_batch(timestamp=1000.0 + 120 * 15)

        assert batch.should_commit is False
        assert batch.action == "pause"
        assert batch.rejection_health == "critical"

    def test_batch_with_cold_template_lock(self):
        """Cold template lock without critical rejection → rotate."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(health="warning", ratio=0.25)
        advisor_assess = FakeAdvisorAssessment(
            diversity=0.08, severity="cold", advice="cold"
        )

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
        )

        # Run 50 strokes (some locked)
        for i in range(50):
            runner.check_stroke(
                _make_locked_stroke(),
                timestamp=1000.0 + i * 15,
            )

        batch = runner.check_batch(timestamp=1000.0 + 50 * 15)

        assert batch.should_commit is False
        assert batch.action == "rotate"

    def test_batch_with_critical_yield(self):
        """Critical yield without critical rejection → review, still commit."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.0)
        advisor_assess = FakeAdvisorAssessment(diversity=0.9)
        yield_snap = FakeYieldSnapshot(
            classification="critical", rolling_ratio=0.1
        )

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
            yield_snap=yield_snap,
        )

        batch = runner.check_batch(
            visit_artifacts=set(),
            visit_id=916,
            timestamp=2000.0,
        )

        assert batch.action == "review"
        # Yield critical doesn't block commits — it's advisory
        assert batch.should_commit is True


# ---------------------------------------------------------------------------
# Rejection rate escalation and de-escalation
# ---------------------------------------------------------------------------

class TestRejectionDynamics:
    """Test how the pipeline responds to changing rejection patterns."""

    def test_escalation_from_healthy_to_critical(self):
        """Pipeline should escalate as rejection ratio climbs."""
        runner = PipelineRunner()
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="pass")
        )
        runner._advisor = MagicMock()
        runner._advisor.observe = MagicMock()
        runner._advisor.assess = MagicMock(
            return_value=FakeAdvisorAssessment(diversity=0.8)
        )

        # Phase 1: healthy (10 strokes)
        tracker_phase1 = MagicMock()
        tracker_phase1.record = MagicMock()
        tracker_phase1.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(health="healthy", ratio=0.05)
        )
        runner._tracker = tracker_phase1

        reports_p1 = []
        for i in range(10):
            r = runner.check_stroke(
                _make_unique_stroke(i), timestamp=1000.0 + i * 15
            )
            reports_p1.append(r)

        assert all(r.action == "accept" for r in reports_p1)

        # Phase 2: warning (next 10 strokes)
        tracker_phase2 = MagicMock()
        tracker_phase2.record = MagicMock()
        tracker_phase2.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(health="warning", ratio=0.3)
        )
        runner._tracker = tracker_phase2

        reports_p2 = []
        for i in range(10, 20):
            r = runner.check_stroke(
                _make_unique_stroke(i), timestamp=1000.0 + i * 15
            )
            reports_p2.append(r)

        # Warning doesn't block — still accept
        assert all(r.action == "accept" for r in reports_p2)
        assert all(r.rejection_health == "warning" for r in reports_p2)

        # Phase 3: critical (next 10 strokes)
        tracker_phase3 = MagicMock()
        tracker_phase3.record = MagicMock()
        tracker_phase3.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(
                health="critical", ratio=0.7, streak=8
            )
        )
        runner._tracker = tracker_phase3

        reports_p3 = []
        for i in range(20, 30):
            r = runner.check_stroke(
                _make_unique_stroke(i), timestamp=1000.0 + i * 15
            )
            reports_p3.append(r)

        assert all(r.action == "pause" for r in reports_p3)
        assert all(r.stroke_passed is False for r in reports_p3)

    def test_deescalation_from_critical_to_healthy(self):
        """Pipeline should de-escalate when rejection rate drops."""
        runner = PipelineRunner()
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="pass")
        )
        runner._advisor = MagicMock()
        runner._advisor.observe = MagicMock()
        runner._advisor.assess = MagicMock(
            return_value=FakeAdvisorAssessment(diversity=0.85)
        )

        # Phase 1: critical
        tracker_p1 = MagicMock()
        tracker_p1.record = MagicMock()
        tracker_p1.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(
                health="critical", ratio=0.6, streak=10
            )
        )
        runner._tracker = tracker_p1

        reports_p1 = []
        for i in range(10):
            r = runner.check_stroke(
                _make_unique_stroke(i), timestamp=1000.0 + i * 15
            )
            reports_p1.append(r)
        assert all(r.action == "pause" for r in reports_p1)

        # Phase 2: healthy again
        tracker_p2 = MagicMock()
        tracker_p2.record = MagicMock()
        tracker_p2.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(
                health="healthy", ratio=0.05, streak=0
            )
        )
        runner._tracker = tracker_p2

        reports_p2 = []
        for i in range(10, 20):
            r = runner.check_stroke(
                _make_unique_stroke(i), timestamp=1000.0 + i * 15
            )
            reports_p2.append(r)
        assert all(r.action == "accept" for r in reports_p2)


# ---------------------------------------------------------------------------
# Reset behavior
# ---------------------------------------------------------------------------

class TestResetBehavior:
    """Verify that reset clears all stateful accumulators."""

    def test_reset_clears_all_modules(self):
        """After reset, all stateful modules should be in initial state."""
        runner = PipelineRunner()

        tracker = MagicMock()
        tracker.record = MagicMock()
        tracker.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(
                health="warning", ratio=0.35, streak=5
            )
        )
        tracker.reset = MagicMock()
        runner._tracker = tracker

        advisor = MagicMock()
        advisor.observe = MagicMock()
        advisor.assess = MagicMock(
            return_value=FakeAdvisorAssessment(
                diversity=0.3, severity="hard", advice="hard"
            )
        )
        advisor.reset = MagicMock()
        runner._advisor = advisor

        yield_tracker = MagicMock()
        yield_tracker.record = MagicMock()
        yield_tracker.snapshot = MagicMock(
            return_value=FakeYieldSnapshot(classification="critical")
        )
        yield_tracker.reset = MagicMock()
        runner._yield_tracker = yield_tracker

        # Run some strokes to accumulate state
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="pass")
        )
        for i in range(20):
            runner.check_stroke(
                _make_unique_stroke(i), timestamp=1000.0 + i * 15
            )

        # Reset
        runner.reset()

        # Verify reset was called on each module
        tracker.reset.assert_called_once()
        advisor.reset.assert_called_once()
        yield_tracker.reset.assert_called_once()

    def test_reset_with_none_modules_is_safe(self):
        """Calling reset when modules are None should not raise."""
        runner = PipelineRunner()
        runner._tracker = None
        runner._advisor = None
        runner._yield_tracker = None

        # Should not raise
        runner.reset()


# ---------------------------------------------------------------------------
# Interleaved batch + stroke tests
# ---------------------------------------------------------------------------

class TestInterleavedBatchAndStroke:
    """Test mixed batch and stroke calls under realistic patterns."""

    def test_stroke_batch_interleave_10_min_cycle(self):
        """Simulate a 10-minute batch cycle with 15s stroke cadence."""
        gate_result = FakeGateResult(verdict="pass")
        tracker_snap = FakeRejectionSnapshot(health="healthy", ratio=0.0)
        advisor_assess = FakeAdvisorAssessment(diversity=0.92)
        yield_snap = FakeYieldSnapshot(
            classification="healthy", rolling_ratio=0.85
        )

        runner = _build_runner_with_mocks(
            gate_result=gate_result,
            tracker_snap=tracker_snap,
            advisor_assess=advisor_assess,
            yield_snap=yield_snap,
        )

        # 10 minutes = 600s, at 15s cadence = 40 strokes per batch
        batch_count = 3
        strokes_per_batch = 40
        total_strokes = 0

        for b in range(batch_count):
            batch_start = 1000.0 + b * 600

            # 40 strokes in this batch window
            for s in range(strokes_per_batch):
                ts = batch_start + s * 15
                r = runner.check_stroke(
                    _make_unique_stroke(total_strokes),
                    timestamp=ts,
                )
                assert r.action == "accept"
                total_strokes += 1

            # Batch check at end of window
            batch = runner.check_batch(
                visit_artifacts={f"docs/DEVLOG.md"},
                visit_id=916 + b,
                timestamp=batch_start + 600,
            )
            assert batch.should_commit is True
            assert batch.action == "commit"

        assert total_strokes == 120


# ---------------------------------------------------------------------------
# Action priority under rapid transitions
# ---------------------------------------------------------------------------

class TestActionPriority:
    """Verify action priority holds even under rapid state changes."""

    def test_critical_overrides_everything(self):
        """Critical rejection always wins, even with mixed signals."""
        runner = PipelineRunner()

        # Gate says pass, advisor says rotate, but tracker says critical
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="pass")
        )
        tracker = MagicMock()
        tracker.record = MagicMock()
        tracker.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(
                health="critical", ratio=0.8, streak=20
            )
        )
        runner._tracker = tracker

        advisor = MagicMock()
        advisor.observe = MagicMock()
        advisor.assess = MagicMock(
            return_value=FakeAdvisorAssessment(
                diversity=0.3, severity="hard", advice="hard"
            )
        )
        runner._advisor = advisor

        # Run 20 strokes
        for i in range(20):
            r = runner.check_stroke(
                _make_unique_stroke(i),
                timestamp=1000.0 + i * 15,
            )
            # Critical always wins
            assert r.action == "pause"
            assert r.stroke_passed is False

    def test_reject_overrides_rotate(self):
        """Gate reject wins over template rotation advice."""
        runner = PipelineRunner()

        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="reject", reason="locked")
        )
        tracker = MagicMock()
        tracker.record = MagicMock()
        tracker.snapshot = MagicMock(
            return_value=FakeRejectionSnapshot(health="warning", ratio=0.2)
        )
        runner._tracker = tracker

        advisor = MagicMock()
        advisor.observe = MagicMock()
        advisor.assess = MagicMock(
            return_value=FakeAdvisorAssessment(
                diversity=0.15, severity="hard", advice="hard"
            )
        )
        runner._advisor = advisor

        for i in range(10):
            r = runner.check_stroke(
                _make_locked_stroke(),
                timestamp=1000.0 + i * 15,
            )
            # Reject wins over rotate (only critical wins over reject)
            assert r.action in ("reject", "pause")
            assert r.stroke_passed is False


# ---------------------------------------------------------------------------
# Yield tracker integration over time
# ---------------------------------------------------------------------------

class TestYieldIntegration:
    """Test yield tracker behavior over multiple visits."""

    def test_yield_records_multiple_visits(self):
        """Yield tracker should record artifacts across multiple visits."""
        yield_snap = FakeYieldSnapshot(
            classification="healthy", rolling_ratio=0.8
        )

        runner = _build_runner_with_mocks(yield_snap=yield_snap)
        # Replace gate, tracker, advisor with minimal mocks
        runner._suffix_gate = None
        runner._tracker = None
        runner._advisor = None

        # Record 5 visits with decreasing productivity
        visits = [
            (900, {"a.py", "b.py", "c.md"}),
            (901, {"d.py", "tests/test_d.py"}),
            (902, {"e.md"}),
            (903, set()),  # empty visit
            (904, {"f.py", "g.py", "h.py", "tests/test_f.py"}),
        ]

        for vid, artifacts in visits:
            batch = runner.check_batch(
                visit_artifacts=artifacts,
                visit_id=vid,
                timestamp=1000.0 + vid,
            )

        # Verify record was called for each visit
        assert runner._yield_tracker.record.call_count == 5

    def test_yield_snapshot_reflected_in_batch(self):
        """Batch report should include yield tier from tracker."""
        yield_snap = FakeYieldSnapshot(
            classification="critical", rolling_ratio=0.15
        )

        runner = _build_runner_with_mocks(yield_snap=yield_snap)
        runner._suffix_gate = None
        runner._tracker = None
        runner._advisor = None

        batch = runner.check_batch(
            visit_artifacts={"x.py"},
            visit_id=916,
            timestamp=2000.0,
        )

        assert batch.yield_tier == "critical"
        assert batch.yield_ratio == 0.15


# ---------------------------------------------------------------------------
# Module status reporting
# ---------------------------------------------------------------------------

class TestModuleStatus:
    """Verify module_status reports correctly under various configs."""

    def test_all_modules_loaded(self):
        runner = _build_runner_with_mocks(
            gate_result=FakeGateResult(verdict="pass"),
            tracker_snap=FakeRejectionSnapshot(),
            advisor_assess=FakeAdvisorAssessment(),
            yield_snap=FakeYieldSnapshot(),
        )
        status = runner.module_status()
        assert status["suffix_gate"] is True
        assert status["rejection_tracker"] is True
        assert status["template_advisor"] is True
        assert status["yield_tracker"] is True

    def test_no_modules_loaded(self):
        runner = PipelineRunner()
        runner._suffix_gate = None
        runner._tracker = None
        runner._advisor = None
        runner._yield_tracker = None
        status = runner.module_status()
        assert all(v is False for v in status.values())

    def test_partial_modules_loaded(self):
        runner = _build_runner_with_mocks(
            gate_result=FakeGateResult(verdict="pass"),
            tracker_snap=FakeRejectionSnapshot(),
        )
        runner._advisor = None
        runner._yield_tracker = None
        status = runner.module_status()
        assert status["suffix_gate"] is True
        assert status["rejection_tracker"] is True
        assert status["template_advisor"] is False
        assert status["yield_tracker"] is False
