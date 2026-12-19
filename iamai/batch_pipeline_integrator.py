"""batch_pipeline_integrator — wire the four monitoring modules into one pipeline.

Visit 914 (2026-12-20) recommendation #1: integrate the full monitoring
pipeline into the batch committer. The four modules already exist as
independent components:

    1. pre_commit_suffix_gate   — reject locked suffixes (stateless)
    2. rejection_rate_tracker   — monitor gate rejection rates (stateful)
    3. template_rotation_advisor — detect template lock, advise rotation
    4. caretaker_visit_yield    — measure caretaker visit productivity

None of them are called from ``commit_batch.py`` today. This integrator
closes the loop: a single ``PipelineRunner`` that the batch committer can
invoke per-stroke and per-batch, threading state through each module in
the correct order and surfacing a unified verdict.

Design goals:

- **No module coupling**: each module remains independently testable and
  importable. The integrator composes them without modifying their APIs.
- **Fail-safe defaults**: if any module raises, the pipeline degrades
  gracefully — the stroke passes through rather than blocking the writer.
- **Observable**: every pipeline run produces a ``PipelineReport`` that
  captures the verdict from each stage, the final decision, and the
  action the caller should take.

Core API
--------

    runner = PipelineRunner()

    # Per-stroke: called before each stroke is accepted for commit.
    stroke_report = runner.check_stroke(stroke_text, recent_strokes)
        → StrokePipelineReport

    # Per-batch: called once per batch cycle, before git commit.
    batch_report = runner.check_batch(visit_artifacts=None)
        → BatchPipelineReport

Pipeline stages (stroke path):

    1. suffix_gate   → pass / reject
    2. tracker        → record verdict, compute rejection health
    3. advisor        → observe stroke, assess template diversity
    4. final verdict  → composite decision from all three signals

Pipeline stages (batch path):

    1. tracker snapshot → current rejection health
    2. advisor assess  → current template lock status
    3. yield tracker   → record visit artifacts if provided
    4. batch verdict    → should the batch commit, pause, or rotate?
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set
import time


# ---------------------------------------------------------------------------
# Stroke-level pipeline report
# ---------------------------------------------------------------------------

@dataclass
class StrokePipelineReport:
    """Outcome of running one stroke through the full pipeline."""

    stroke_passed: bool
    suffix_gate_verdict: str = "pass"
    suffix_gate_reason: str = ""
    rejection_health: str = "healthy"
    rejection_ratio: float = 0.0
    rejection_streak: int = 0
    template_diversity: float = 1.0
    template_severity: str = "free"
    template_advice: str = "none"
    action: str = "accept"
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stroke_passed": self.stroke_passed,
            "suffix_gate_verdict": self.suffix_gate_verdict,
            "suffix_gate_reason": self.suffix_gate_reason,
            "rejection_health": self.rejection_health,
            "rejection_ratio": self.rejection_ratio,
            "rejection_streak": self.rejection_streak,
            "template_diversity": self.template_diversity,
            "template_severity": self.template_severity,
            "template_advice": self.template_advice,
            "action": self.action,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Batch-level pipeline report
# ---------------------------------------------------------------------------

@dataclass
class BatchPipelineReport:
    """Outcome of running the batch-level pipeline check."""

    should_commit: bool
    rejection_health: str = "healthy"
    rejection_ratio: float = 0.0
    template_severity: str = "free"
    template_advice: str = "none"
    yield_ratio: Optional[float] = None
    yield_tier: Optional[str] = None
    action: str = "commit"
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "should_commit": self.should_commit,
            "rejection_health": self.rejection_health,
            "rejection_ratio": self.rejection_ratio,
            "template_severity": self.template_severity,
            "template_advice": self.template_advice,
            "yield_ratio": self.yield_ratio,
            "yield_tier": self.yield_tier,
            "action": self.action,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Pipeline runner
# ---------------------------------------------------------------------------

class PipelineRunner:
    """Composes the four monitoring modules into a unified pipeline.

    The runner holds one instance of each stateful module and threads
    stroke data through them in the correct order. Stateless modules
    (suffix_gate) are called via their module-level function.

    Parameters
    ----------
    suffix_threshold : float
        Passed to the suffix gate — max allowed suffix lock ratio before
        rejecting a stroke.
    rejection_window_seconds : float
        How far back the rejection tracker looks when computing health.
    rejection_warning_threshold : float
        Rejection ratio above which health becomes ``warning``.
    rejection_critical_threshold : float
        Rejection ratio above which health becomes ``critical``.
    advisor_window_size : int
        How many recent strokes the rotation advisor considers.
    advisor_suffix_length : int
        How many trailing characters to extract as the suffix.
    yield_window_size : int
        Number of visits in the rolling yield window.
    yield_threshold : float
        Minimum productive ratio before yield tier drops below ``healthy``.
    """

    def __init__(
        self,
        suffix_threshold: float = 0.6,
        rejection_window_seconds: float = 3600.0,
        rejection_warning_threshold: float = 0.2,
        rejection_critical_threshold: float = 0.4,
        advisor_window_size: int = 20,
        advisor_suffix_length: int = 80,
        yield_window_size: int = 10,
        yield_threshold: float = 0.5,
    ):
        self._suffix_threshold = suffix_threshold
        self._rejection_window_seconds = rejection_window_seconds
        self._rejection_warning_threshold = rejection_warning_threshold
        self._rejection_critical_threshold = rejection_critical_threshold
        self._advisor_window_size = advisor_window_size
        self._advisor_suffix_length = advisor_suffix_length
        self._yield_window_size = yield_window_size
        self._yield_threshold = yield_threshold

        # Lazy imports: each module is optional — if import fails, that
        # stage is skipped and the pipeline degrades gracefully.
        self._suffix_gate = None
        self._tracker = None
        self._advisor = None
        self._yield_tracker = None

        self._init_modules()

    def _init_modules(self) -> None:
        """Import and instantiate each module. Failures are isolated."""
        try:
            from iamai.pre_commit_suffix_gate import check_stroke as _gate_fn
            self._suffix_gate = _gate_fn
        except (ImportError, AttributeError):
            pass

        try:
            from iamai.rejection_rate_tracker import RejectionRateTracker
            self._tracker = RejectionRateTracker(
                window_seconds=self._rejection_window_seconds,
                warning_threshold=self._rejection_warning_threshold,
                critical_threshold=self._rejection_critical_threshold,
            )
        except (ImportError, TypeError):
            try:
                from iamai.rejection_rate_tracker import RejectionRateTracker
                self._tracker = RejectionRateTracker()
            except (ImportError, TypeError):
                pass

        try:
            from iamai.template_rotation_advisor import TemplateRotationAdvisor
            self._advisor = TemplateRotationAdvisor(
                window_size=self._advisor_window_size,
                suffix_length=self._advisor_suffix_length,
            )
        except (ImportError, TypeError):
            try:
                from iamai.template_rotation_advisor import TemplateRotationAdvisor
                self._advisor = TemplateRotationAdvisor()
            except (ImportError, TypeError):
                pass

        try:
            from iamai.caretaker_visit_yield import CaretakerVisitYield
            self._yield_tracker = CaretakerVisitYield(
                window_size=self._yield_window_size,
                yield_threshold=self._yield_threshold,
            )
        except (ImportError, TypeError):
            try:
                from iamai.caretaker_visit_yield import CaretakerVisitYield
                self._yield_tracker = CaretakerVisitYield()
            except (ImportError, TypeError):
                pass

    # ------------------------------------------------------------------
    # Stroke path
    # ------------------------------------------------------------------

    def check_stroke(
        self,
        stroke_text: str,
        recent_strokes: Optional[List[str]] = None,
        timestamp: Optional[float] = None,
    ) -> StrokePipelineReport:
        """Run one stroke through the full pipeline.

        Returns a ``StrokePipelineReport`` with the composite verdict.
        The caller should check ``report.action`` to decide what to do:

        - ``accept``  → commit the stroke normally
        - ``reject``  → refuse this stroke, tell the writer to retry
        - ``pause``   → rejection rate is critical, pause the writer
        - ``rotate``  → template lock detected, rotate before accepting
        """
        now = timestamp if timestamp is not None else time.time()
        report = StrokePipelineReport(stroke_passed=True)
        warnings: List[str] = []

        # Stage 1: suffix gate
        gate_verdict = "pass"
        gate_reason = ""
        if self._suffix_gate is not None:
            try:
                result = self._suffix_gate(
                    stroke_text,
                    recent_strokes or [],
                    threshold=self._suffix_threshold,
                )
                gate_verdict = getattr(result, "verdict", "pass")
                gate_reason = getattr(result, "reason", "")
            except Exception as exc:
                warnings.append(f"suffix_gate error: {exc}")

        report.suffix_gate_verdict = gate_verdict
        report.suffix_gate_reason = gate_reason

        # Stage 2: rejection rate tracker
        if self._tracker is not None:
            try:
                self._tracker.record(verdict=gate_verdict, timestamp=now)
                snap = self._tracker.snapshot()
                report.rejection_health = getattr(snap, "health", "healthy")
                report.rejection_ratio = getattr(snap, "ratio", 0.0)
                report.rejection_streak = getattr(snap, "streak", 0)
            except Exception as exc:
                warnings.append(f"rejection_tracker error: {exc}")

        # Stage 3: template rotation advisor
        if self._advisor is not None:
            try:
                self._advisor.observe(stroke_text, timestamp=now)
                assess = self._advisor.assess()
                report.template_diversity = getattr(assess, "diversity", 1.0)
                report.template_severity = getattr(assess, "severity", "free")
                report.template_advice = getattr(assess, "advice", "none")
            except RuntimeError:
                # Advisor raised on empty state before observe took effect.
                pass
            except Exception as exc:
                warnings.append(f"template_advisor error: {exc}")

        # Stage 4: composite verdict
        report = self._resolve_stroke_action(
            report, gate_verdict, warnings
        )
        report.warnings = warnings
        return report

    def _resolve_stroke_action(
        self,
        report: StrokePipelineReport,
        gate_verdict: str,
        warnings: List[str],
    ) -> StrokePipelineReport:
        """Derive the final action from all stage outputs."""
        # Critical rejection rate overrides everything: pause the writer.
        if report.rejection_health == "critical":
            report.stroke_passed = False
            report.action = "pause"
            warnings.append("rejection rate critical — pausing writer")
            return report

        # Suffix gate reject: refuse this stroke.
        if gate_verdict == "reject":
            report.stroke_passed = False
            report.action = "reject"
            return report

        # Template lock: accept but signal rotation.
        if report.template_advice in ("hard", "cold"):
            report.action = "rotate"
            warnings.append(
                f"template lock ({report.template_severity}), "
                f"advice: {report.template_advice}"
            )
            return report

        # Default: accept.
        report.action = "accept"
        return report

    # ------------------------------------------------------------------
    # Batch path
    # ------------------------------------------------------------------

    def check_batch(
        self,
        visit_artifacts: Optional[Set[str]] = None,
        visit_id: Optional[str] = None,
        timestamp: Optional[float] = None,
    ) -> BatchPipelineReport:
        """Run the batch-level pipeline check.

        Called once per batch cycle, before the git commit. Returns a
        ``BatchPipelineReport`` with the composite verdict.

        The caller should check ``report.action``:

        - ``commit``     → proceed with the commit
        - ``pause``      → rejection rate is too high, pause and investigate
        - ``rotate``     → template lock, inject rotation before committing
        - ``review``     → yield has dropped, flag for caretaker review
        """
        now = timestamp if timestamp is not None else time.time()
        report = BatchPipelineReport(should_commit=True)
        warnings: List[str] = []

        # Record visit artifacts if provided.
        if self._yield_tracker is not None and visit_artifacts is not None:
            try:
                # visit_id can be str or int; the tracker requires int.
                vid = visit_id if isinstance(visit_id, int) else int(now)
                self._yield_tracker.record(vid, visit_artifacts)
            except Exception as exc:
                warnings.append(f"yield_tracker.record error: {exc}")

        # Stage 1: rejection tracker snapshot.
        if self._tracker is not None:
            try:
                snap = self._tracker.snapshot()
                report.rejection_health = getattr(snap, "health", "healthy")
                report.rejection_ratio = getattr(snap, "ratio", 0.0)
            except Exception as exc:
                warnings.append(f"rejection_tracker snapshot error: {exc}")

        # Stage 2: template advisor assessment.
        if self._advisor is not None:
            try:
                assess = self._advisor.assess()
                report.template_severity = getattr(assess, "severity", "free")
                report.template_advice = getattr(assess, "advice", "none")
            except RuntimeError:
                # No observations yet — keep defaults.
                pass
            except Exception as exc:
                warnings.append(f"template_advisor assess error: {exc}")

        # Stage 3: yield snapshot.
        if self._yield_tracker is not None:
            try:
                yld = self._yield_tracker.snapshot()
                report.yield_ratio = getattr(yld, "rolling_ratio", None)
                report.yield_tier = getattr(
                    yld, "classification", getattr(yld, "tier", None)
                )
            except Exception as exc:
                warnings.append(f"yield_tracker snapshot error: {exc}")

        # Stage 4: composite batch verdict.
        report = self._resolve_batch_action(report, warnings)
        report.warnings = warnings
        return report

    def _resolve_batch_action(
        self,
        report: BatchPipelineReport,
        warnings: List[str],
    ) -> BatchPipelineReport:
        """Derive the final batch action from all stage outputs."""
        # Critical rejection rate: do not commit.
        if report.rejection_health == "critical":
            report.should_commit = False
            report.action = "pause"
            warnings.append("rejection rate critical — batch paused")
            return report

        # Template cold lock: rotate before committing.
        if report.template_advice == "cold":
            report.should_commit = False
            report.action = "rotate"
            warnings.append("cold template lock — rotation required before commit")
            return report

        # Yield below threshold: flag for review but still commit.
        if report.yield_tier == "critical":
            report.action = "review"
            warnings.append("caretaker yield critical — review recommended")
            # Still commit: the yield signal is advisory, not blocking.

        # Template hard lock: warn but commit.
        if report.template_advice == "hard":
            report.action = "rotate"
            warnings.append("hard template lock — rotation advised")

        # Default: commit.
        if report.action == "commit":
            report.should_commit = True

        return report

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    def module_status(self) -> Dict[str, bool]:
        """Report which modules loaded successfully."""
        return {
            "suffix_gate": self._suffix_gate is not None,
            "rejection_tracker": self._tracker is not None,
            "template_advisor": self._advisor is not None,
            "yield_tracker": self._yield_tracker is not None,
        }

    def reset(self) -> None:
        """Reset all stateful modules to their initial state."""
        if self._tracker is not None:
            try:
                self._tracker.reset()
            except AttributeError:
                pass
        if self._advisor is not None:
            try:
                self._advisor.reset()
            except AttributeError:
                pass
        if self._yield_tracker is not None:
            try:
                self._yield_tracker.reset()
            except AttributeError:
                pass
