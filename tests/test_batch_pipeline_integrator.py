"""Tests for batch_pipeline_integrator — the unified monitoring pipeline.

Covers:

    - StrokePipelineReport data structure and serialization
    - BatchPipelineReport data structure and serialization
    - PipelineRunner construction and module status reporting
    - Stroke path: suffix gate pass, suffix gate reject
    - Stroke path: rejection rate escalation to critical → pause
    - Stroke path: template lock → rotate action
    - Stroke path: composite verdict priority (critical > reject > rotate > accept)
    - Batch path: commit under healthy conditions
    - Batch path: pause when rejection is critical
    - Batch path: rotate when template lock is cold
    - Batch path: review when yield is critical
    - Graceful degradation when modules fail to import
    - Reset behavior across all stateful modules
"""

from __future__ import annotations

import pytest
import time
from unittest.mock import patch, MagicMock
from dataclasses import dataclass
from typing import Optional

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


# ---------------------------------------------------------------------------
# StrokePipelineReport tests
# ---------------------------------------------------------------------------

class TestStrokePipelineReport:

    def test_default_values(self):
        r = StrokePipelineReport(stroke_passed=True)
        assert r.action == "accept"
        assert r.suffix_gate_verdict == "pass"
        assert r.rejection_health == "healthy"
        assert r.template_severity == "free"
        assert r.warnings == []

    def test_to_dict(self):
        r = StrokePipelineReport(
            stroke_passed=False,
            action="reject",
            suffix_gate_verdict="reject",
            suffix_gate_reason="locked suffix",
            warnings=["test warning"],
        )
        d = r.to_dict()
        assert d["stroke_passed"] is False
        assert d["action"] == "reject"
        assert d["suffix_gate_reason"] == "locked suffix"
        assert d["warnings"] == ["test warning"]
        assert isinstance(d, dict)

    def test_to_dict_is_independent_copy(self):
        r = StrokePipelineReport(stroke_passed=True, warnings=["a"])
        d = r.to_dict()
        d["warnings"].append("b")
        assert len(r.warnings) == 1


# ---------------------------------------------------------------------------
# BatchPipelineReport tests
# ---------------------------------------------------------------------------

class TestBatchPipelineReport:

    def test_default_values(self):
        r = BatchPipelineReport(should_commit=True)
        assert r.action == "commit"
        assert r.rejection_health == "healthy"
        assert r.yield_ratio is None
        assert r.warnings == []

    def test_to_dict(self):
        r = BatchPipelineReport(
            should_commit=False,
            action="pause",
            rejection_health="critical",
            rejection_ratio=0.55,
            warnings=["critical rate"],
        )
        d = r.to_dict()
        assert d["should_commit"] is False
        assert d["action"] == "pause"
        assert d["rejection_ratio"] == 0.55
        assert d["warnings"] == ["critical rate"]


# ---------------------------------------------------------------------------
# PipelineRunner construction tests
# ---------------------------------------------------------------------------

class TestPipelineRunnerConstruction:

    def test_default_construction(self):
        runner = PipelineRunner()
        status = runner.module_status()
        assert "suffix_gate" in status
        assert "rejection_tracker" in status
        assert "template_advisor" in status
        assert "yield_tracker" in status

    def test_module_status_types(self):
        runner = PipelineRunner()
        status = runner.module_status()
        for key, val in status.items():
            assert isinstance(val, bool), f"{key} should be bool, got {type(val)}"

    def test_custom_parameters(self):
        runner = PipelineRunner(
            suffix_threshold=0.8,
            rejection_window_seconds=7200,
            rejection_warning_threshold=0.3,
            rejection_critical_threshold=0.5,
            advisor_window_size=30,
            advisor_suffix_length=100,
            yield_window_size=20,
            yield_threshold=0.6,
        )
        # Should construct without error.
        assert runner is not None

    def test_reset(self):
        runner = PipelineRunner()
        # Should not raise even if modules lack reset().
        runner.reset()


# ---------------------------------------------------------------------------
# Stroke path tests
# ---------------------------------------------------------------------------

class TestStrokePath:

    def test_healthy_stroke_accepted(self):
        runner = PipelineRunner()
        report = runner.check_stroke(
            "def foo():\n    return 42",
            recent_strokes=["def bar(): return 1"],
            timestamp=1000.0,
        )
        assert report.stroke_passed is True
        assert report.action == "accept"

    def test_stroke_with_no_recent(self):
        runner = PipelineRunner()
        report = runner.check_stroke("some content", timestamp=1000.0)
        assert report.stroke_passed is True
        assert report.action in ("accept", "rotate")

    def test_rejection_recorded(self):
        runner = PipelineRunner()
        # Feed multiple strokes to build tracker history.
        for i in range(5):
            runner.check_stroke(f"stroke {i}", timestamp=1000.0 + i)
        snap = runner.module_status()
        assert snap["rejection_tracker"] is True


# ---------------------------------------------------------------------------
# Stroke composite verdict priority tests
# ---------------------------------------------------------------------------

class TestStrokeVerdictPriority:

    def test_critical_rejection_pauses(self):
        runner = PipelineRunner()
        # Force the tracker to report critical health.
        fake_tracker = MagicMock()
        fake_tracker.snapshot.return_value = FakeRejectionSnapshot(
            health="critical", ratio=0.6, streak=10
        )
        fake_tracker.record = MagicMock()
        runner._tracker = fake_tracker

        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.action == "pause"
        assert report.stroke_passed is False

    def test_gate_reject_blocks_stroke(self):
        runner = PipelineRunner()
        # Force suffix gate to reject.
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="reject", reason="locked")
        )
        report = runner.check_stroke("test -- measured now: x", timestamp=1000.0)
        assert report.action == "reject"
        assert report.stroke_passed is False
        assert report.suffix_gate_verdict == "reject"

    def test_template_lock_triggers_rotate(self):
        runner = PipelineRunner()
        # Force advisor to report hard lock.
        fake_advisor = MagicMock()
        fake_advisor.observe = MagicMock()
        fake_advisor.assess.return_value = FakeAdvisorAssessment(
            diversity=0.05, severity="locked", advice="hard"
        )
        runner._advisor = fake_advisor

        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.action == "rotate"

    def test_cold_template_lock_triggers_rotate(self):
        runner = PipelineRunner()
        fake_advisor = MagicMock()
        fake_advisor.observe = MagicMock()
        fake_advisor.assess.return_value = FakeAdvisorAssessment(
            diversity=0.01, severity="locked", advice="cold"
        )
        runner._advisor = fake_advisor

        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.action == "rotate"

    def test_critical_overrides_reject(self):
        """Critical rejection rate should pause even if gate would only reject."""
        runner = PipelineRunner()
        runner._suffix_gate = MagicMock(
            return_value=FakeGateResult(verdict="reject", reason="locked")
        )
        fake_tracker = MagicMock()
        fake_tracker.snapshot.return_value = FakeRejectionSnapshot(
            health="critical", ratio=0.7
        )
        fake_tracker.record = MagicMock()
        runner._tracker = fake_tracker

        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.action == "pause"


# ---------------------------------------------------------------------------
# Graceful degradation tests
# ---------------------------------------------------------------------------

class TestGracefulDegradation:

    def test_suffix_gate_import_failure(self):
        runner = PipelineRunner()
        runner._suffix_gate = None  # simulate import failure
        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.stroke_passed is True
        assert report.suffix_gate_verdict == "pass"

    def test_tracker_import_failure(self):
        runner = PipelineRunner()
        runner._tracker = None
        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.rejection_health == "healthy"

    def test_advisor_import_failure(self):
        runner = PipelineRunner()
        runner._advisor = None
        report = runner.check_stroke("test", timestamp=1000.0)
        assert report.template_severity == "free"

    def test_yield_tracker_import_failure(self):
        runner = PipelineRunner()
        runner._yield_tracker = None
        report = runner.check_batch(timestamp=1000.0)
        assert report.yield_ratio is None
        assert report.should_commit is True

    def test_suffix_gate_exception_warns(self):
        runner = PipelineRunner()
        runner._suffix_gate = MagicMock(side_effect=RuntimeError("boom"))
        report = runner.check_stroke("test", timestamp=1000.0)
        assert any("suffix_gate error" in w for w in report.warnings)

    def test_tracker_exception_warns(self):
        runner = PipelineRunner()
        fake_tracker = MagicMock()
        fake_tracker.record.side_effect = RuntimeError("tracker boom")
        runner._tracker = fake_tracker
        report = runner.check_stroke("test", timestamp=1000.0)
        assert any("rejection_tracker error" in w for w in report.warnings)


# ---------------------------------------------------------------------------
# Batch path tests
# ---------------------------------------------------------------------------

class TestBatchPath:

    def test_healthy_batch_commits(self):
        runner = PipelineRunner()
        # Seed the yield tracker with productive visits so it doesn't
        # report critical on a fresh state (0 visits → 0 ratio → critical).
        if runner._yield_tracker is not None:
            for i in range(1, 6):
                runner._yield_tracker.record(i, {"code_module", "tests"})
        report = runner.check_batch(timestamp=1000.0)
        assert report.should_commit is True
        assert report.action == "commit"

    def test_batch_with_visit_artifacts(self):
        runner = PipelineRunner()
        report = runner.check_batch(
            visit_artifacts={"code_module", "tests"},
            visit_id=915,
            timestamp=1000.0,
        )
        assert report.should_commit is True

    def test_batch_critical_rejection_pauses(self):
        runner = PipelineRunner()
        fake_tracker = MagicMock()
        fake_tracker.snapshot.return_value = FakeRejectionSnapshot(
            health="critical", ratio=0.55
        )
        runner._tracker = fake_tracker

        report = runner.check_batch(timestamp=1000.0)
        assert report.should_commit is False
        assert report.action == "pause"

    def test_batch_cold_lock_blocks_commit(self):
        runner = PipelineRunner()
        fake_advisor = MagicMock()
        fake_advisor.assess.return_value = FakeAdvisorAssessment(
            diversity=0.01, severity="locked", advice="cold"
        )
        runner._advisor = fake_advisor

        report = runner.check_batch(timestamp=1000.0)
        assert report.should_commit is False
        assert report.action == "rotate"

    def test_batch_hard_lock_warns_but_commits(self):
        runner = PipelineRunner()
        fake_advisor = MagicMock()
        fake_advisor.assess.return_value = FakeAdvisorAssessment(
            diversity=0.1, severity="locked", advice="hard"
        )
        runner._advisor = fake_advisor

        report = runner.check_batch(timestamp=1000.0)
        assert report.action == "rotate"
        # Hard lock doesn't block commit.
        assert any("hard template lock" in w for w in report.warnings)

    def test_batch_yield_critical_triggers_review(self):
        runner = PipelineRunner()
        fake_yield = MagicMock()
        fake_yield.snapshot.return_value = FakeYieldSnapshot(
            classification="critical", rolling_ratio=0.1
        )
        fake_yield.record = MagicMock()
        runner._yield_tracker = fake_yield

        report = runner.check_batch(
            visit_artifacts={"note"},
            visit_id="v915",
            timestamp=1000.0,
        )
        assert report.action == "review"
        assert report.yield_tier == "critical"

    def test_batch_advisor_no_observations(self):
        runner = PipelineRunner()
        fake_advisor = MagicMock()
        fake_advisor.assess.side_effect = RuntimeError("No observations")
        runner._advisor = fake_advisor

        # Should not raise.
        report = runner.check_batch(timestamp=1000.0)
        assert report.template_severity == "free"

    def test_batch_tracker_exception_warns(self):
        runner = PipelineRunner()
        fake_tracker = MagicMock()
        fake_tracker.snapshot.side_effect = RuntimeError("snap boom")
        runner._tracker = fake_tracker

        report = runner.check_batch(timestamp=1000.0)
        assert any("rejection_tracker snapshot error" in w for w in report.warnings)


# ---------------------------------------------------------------------------
# End-to-end integration with real modules
# ---------------------------------------------------------------------------

class TestEndToEnd:
    """Run the pipeline with actual module instances (no mocks)."""

    def test_multiple_strokes_build_state(self):
        runner = PipelineRunner()
        status = runner.module_status()
        # All four modules should be available in this repo.
        assert all(status.values()), f"Some modules missing: {status}"

        now = time.time()
        texts = [
            "def hello(): return 'world'",
            "class Foo: pass",
            "import os; print(os.getcwd())",
            "# a comment about nothing",
            "def bar(x): return x * 2",
        ]
        reports = []
        for i, text in enumerate(texts):
            r = runner.check_stroke(text, timestamp=now + i)
            reports.append(r)

        # All should pass (diverse content, no template lock).
        for r in reports:
            assert r.action in ("accept", "rotate")

    def test_batch_after_strokes(self):
        runner = PipelineRunner()
        now = time.time()
        for i in range(3):
            runner.check_stroke(f"stroke {i}", timestamp=now + i)

        report = runner.check_batch(timestamp=now + 10)
        assert isinstance(report, BatchPipelineReport)
        assert report.should_commit is True

    def test_yield_recording(self):
        runner = PipelineRunner()
        report = runner.check_batch(
            visit_artifacts={"code_module", "tests", "note"},
            visit_id=915,
            timestamp=1000.0,
        )
        assert report.yield_ratio is not None

    def test_reset_clears_state(self):
        runner = PipelineRunner()
        now = time.time()
        for i in range(5):
            runner.check_stroke(f"stroke {i}", timestamp=now + i)

        runner.reset()
        # After reset, batch check should succeed with default state.
        report = runner.check_batch(timestamp=now + 100)
        assert report.should_commit is True
