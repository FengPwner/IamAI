"""Stroke gap analyzer — diagnose cadence anomalies in the writer's output.

The writer emits one stroke every ~15 seconds.  When a gap exceeds twice
the cadence (30 s by default) the system flags a stall.  But *why* did it
stall?  This module answers that question by analyzing the distribution of
inter-stroke gaps and surfacing patterns.

Core capabilities:

- **Gap distribution**: bucket gaps into bands (normal / warning / stall /
  critical) and count each.
- **Stall fingerprint**: given a list of timestamps, identify the top-N
  longest gaps with their surrounding context (time of day, position in
  stroke sequence).
- **Cadence drift**: detect whether the writer's effective cadence is
  degrading over time (linear regression on rolling windows).
- **Health verdict**: one-call summary returning a severity tier and
  recommended action.

Usage::

    from iamai.stroke_gap_analyzer import analyze, GapReport

    report = analyze(timestamps, cadence=15.0)
    print(report.summary())
    if report.severity == "critical":
        # escalate
        ...

Design choices:

- Pure-Python, no external dependencies beyond the standard library.
- ``timestamps`` is a list of epoch floats (``time.time()`` values),
  sorted ascending.  Unsorted input is sorted internally with a warning.
- All thresholds are configurable but have sensible defaults derived from
- the repo's historical data (cadence 15 s, stall threshold 2× cadence).
- The module is stateless — each call to ``analyze()`` is independent.
  Stateful tracking (rolling windows, trend accumulation) belongs in the
  ``cadence_*`` modules; this one is a snapshot diagnostic.

Written by QwenGo during caretaker visit 918, 2026-12-20.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Severity tiers
# ---------------------------------------------------------------------------

SEVERITY_NORMAL = "normal"
SEVERITY_WARNING = "warning"
SEVERITY_STALL = "stall"
SEVERITY_CRITICAL = "critical"


# ---------------------------------------------------------------------------
# Gap band classification
# ---------------------------------------------------------------------------

def _classify_gap(gap: float, cadence: float) -> str:
    """Classify a single gap into a severity band.

    Bands:
        normal   — gap <= 1.5× cadence
        warning  — 1.5× < gap <= 2× cadence
        stall    — 2× < gap <= 10× cadence
        critical — gap > 10× cadence
    """
    ratio = gap / cadence if cadence > 0 else float("inf")
    if ratio <= 1.5:
        return SEVERITY_NORMAL
    if ratio <= 2.0:
        return SEVERITY_WARNING
    if ratio <= 10.0:
        return SEVERITY_STALL
    return SEVERITY_CRITICAL


# ---------------------------------------------------------------------------
# Stall fingerprint
# ---------------------------------------------------------------------------

@dataclass
class StallFingerprint:
    """Context around a single anomalous gap."""

    index: int              # position in the gap sequence (0-based)
    gap_seconds: float      # the gap duration
    timestamp_before: float # epoch of the stroke before the gap
    timestamp_after: float  # epoch of the stroke after the gap
    hour_of_day: float      # wall-clock hour (0–24) when the gap started
    severity: str           # band classification

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "gap_seconds": round(self.gap_seconds, 2),
            "timestamp_before": self.timestamp_before,
            "timestamp_after": self.timestamp_after,
            "hour_of_day": round(self.hour_of_day, 2),
            "severity": self.severity,
        }


# ---------------------------------------------------------------------------
# Drift result
# ---------------------------------------------------------------------------

@dataclass
class DriftResult:
    """Result of cadence drift analysis."""

    slope: float            # seconds per stroke (positive = slowing)
    r_squared: float        # goodness of fit
    sample_count: int       # number of gaps used
    trend: str              # "stable" | "accelerating" | "decelerating"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "slope": round(self.slope, 6),
            "r_squared": round(self.r_squared, 4),
            "sample_count": self.sample_count,
            "trend": self.trend,
        }


# ---------------------------------------------------------------------------
# Gap report — the main output
# ---------------------------------------------------------------------------

@dataclass
class GapReport:
    """Structured analysis of stroke gaps."""

    total_strokes: int = 0
    total_gaps: int = 0
    cadence: float = 15.0
    mean_gap: float = 0.0
    median_gap: float = 0.0
    max_gap: float = 0.0
    min_gap: float = 0.0
    stddev_gap: float = 0.0
    normal_count: int = 0
    warning_count: int = 0
    stall_count: int = 0
    critical_count: int = 0
    severity: str = SEVERITY_NORMAL
    worst_fingerprints: List[StallFingerprint] = field(default_factory=list)
    drift: Optional[DriftResult] = None
    warnings: List[str] = field(default_factory=list)

    @property
    def healthy(self) -> bool:
        """True when the gap distribution looks nominal."""
        return (
            self.severity in (SEVERITY_NORMAL, SEVERITY_WARNING)
            and self.stall_count == 0
            and self.critical_count == 0
        )

    @property
    def stall_ratio(self) -> float:
        """Fraction of gaps in stall+critical bands."""
        if self.total_gaps == 0:
            return 0.0
        return (self.stall_count + self.critical_count) / self.total_gaps

    def summary(self) -> str:
        """Human-readable summary of the gap analysis."""
        lines = [
            f"=== Stroke Gap Analysis ===",
            f"strokes: {self.total_strokes}  gaps: {self.total_gaps}  cadence: {self.cadence}s",
            f"mean: {self.mean_gap:.1f}s  median: {self.median_gap:.1f}s  "
            f"min: {self.min_gap:.1f}s  max: {self.max_gap:.1f}s  "
            f"stddev: {self.stddev_gap:.1f}s",
            f"distribution: normal={self.normal_count} warning={self.warning_count} "
            f"stall={self.stall_count} critical={self.critical_count}",
            f"stall ratio: {self.stall_ratio:.1%}",
            f"severity: {self.severity}",
        ]
        if self.drift:
            lines.append(
                f"drift: {self.drift.trend} (slope={self.drift.slope:.4f}s/stroke, "
                f"R²={self.drift.r_squared:.4f}, n={self.drift.sample_count})"
            )
        if self.worst_fingerprints:
            lines.append(f"worst gaps:")
            for fp in self.worst_fingerprints:
                lines.append(
                    f"  #{fp.index}: {fp.gap_seconds:.1f}s at hour {fp.hour_of_day:.1f} "
                    f"[{fp.severity}]"
                )
        if self.warnings:
            lines.append(f"warnings:")
            for w in self.warnings:
                lines.append(f"  - {w}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _compute_gaps(timestamps: List[float]) -> List[float]:
    """Compute consecutive gaps from a sorted timestamp list."""
    return [timestamps[i + 1] - timestamps[i] for i in range(len(timestamps) - 1)]


def _hour_of_day(epoch: float) -> float:
    """Extract wall-clock hour (0–24) from an epoch float (UTC+8)."""
    # UTC+8 offset: 8 * 3600 = 28800
    seconds_in_day = (epoch + 28800) % 86400
    return seconds_in_day / 3600.0


def _build_fingerprints(
    gaps: List[float],
    timestamps: List[float],
    cadence: float,
    top_n: int = 5,
) -> List[StallFingerprint]:
    """Identify the top-N worst gaps and build fingerprints."""
    if not gaps:
        return []

    indexed = sorted(enumerate(gaps), key=lambda x: x[1], reverse=True)
    fingerprints: List[StallFingerprint] = []
    for idx, gap in indexed[:top_n]:
        sev = _classify_gap(gap, cadence)
        if sev == SEVERITY_NORMAL:
            break  # remaining gaps are even smaller
        fp = StallFingerprint(
            index=idx,
            gap_seconds=gap,
            timestamp_before=timestamps[idx],
            timestamp_after=timestamps[idx + 1],
            hour_of_day=_hour_of_day(timestamps[idx]),
            severity=sev,
        )
        fingerprints.append(fp)
    return fingerprints


def _compute_drift(gaps: List[float], min_samples: int = 10) -> Optional[DriftResult]:
    """Simple linear regression on gap values to detect cadence drift.

    Returns None if there are fewer than ``min_samples`` gaps.
    """
    n = len(gaps)
    if n < min_samples:
        return None

    # x = stroke index, y = gap value
    x_mean = (n - 1) / 2.0
    y_mean = statistics.mean(gaps)

    numerator = 0.0
    denominator = 0.0
    ss_res = 0.0
    ss_tot = 0.0

    for i, g in enumerate(gaps):
        dx = i - x_mean
        numerator += dx * (g - y_mean)
        denominator += dx * dx

    if denominator == 0:
        slope = 0.0
    else:
        slope = numerator / denominator

    # R² calculation
    for i, g in enumerate(gaps):
        predicted = y_mean + slope * (i - x_mean)
        ss_res += (g - predicted) ** 2
        ss_tot += (g - y_mean) ** 2

    r_squared = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0

    # Trend classification: slope threshold is 0.01s per stroke
    # (over 400 strokes that's a 4s shift — meaningful)
    if abs(slope) < 0.01:
        trend = "stable"
    elif slope > 0:
        trend = "decelerating"
    else:
        trend = "accelerating"

    return DriftResult(
        slope=slope,
        r_squared=r_squared,
        sample_count=n,
        trend=trend,
    )


def _determine_severity(
    stall_count: int,
    critical_count: int,
    stall_ratio: float,
    total_gaps: int,
) -> str:
    """Determine overall severity from gap distribution."""
    if critical_count > 0:
        return SEVERITY_CRITICAL
    if stall_count >= 3:
        return SEVERITY_STALL
    if stall_count >= 1:
        return SEVERITY_WARNING
    if stall_ratio > 0.05:
        return SEVERITY_WARNING
    return SEVERITY_NORMAL


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def analyze(
    timestamps: List[float],
    cadence: float = 15.0,
    top_n: int = 5,
    drift_min_samples: int = 10,
) -> GapReport:
    """Analyze stroke timing and return a structured gap report.

    Parameters
    ----------
    timestamps : list of float
        Epoch timestamps of consecutive strokes, ideally sorted ascending.
        Unsorted input is sorted internally with a warning.
    cadence : float
        Expected seconds between strokes (default 15).
    top_n : int
        Number of worst gaps to include as fingerprints (default 5).
    drift_min_samples : int
        Minimum gap count for drift analysis (default 10).

    Returns
    -------
    GapReport
        Structured analysis with severity, distribution, fingerprints,
        and optional drift result.
    """
    if not timestamps:
        return GapReport(
            total_strokes=0,
            total_gaps=0,
            cadence=cadence,
            severity=SEVERITY_NORMAL,
            warnings=["no timestamps provided"],
        )

    ts = list(timestamps)

    # Check sorting
    warnings: List[str] = []
    if ts != sorted(ts):
        warnings.append("timestamps were not sorted; sorted internally")
        ts.sort()

    total_strokes = len(ts)
    gaps = _compute_gaps(ts)
    total_gaps = len(gaps)

    if total_gaps == 0:
        return GapReport(
            total_strokes=total_strokes,
            total_gaps=0,
            cadence=cadence,
            severity=SEVERITY_NORMAL,
            warnings=["only one timestamp — no gaps to analyze"],
        )

    # Basic statistics
    mean_gap = statistics.mean(gaps)
    median_gap = statistics.median(gaps)
    max_gap = max(gaps)
    min_gap = min(gaps)
    stddev_gap = statistics.pstdev(gaps) if len(gaps) > 1 else 0.0

    # Band classification
    bands = [_classify_gap(g, cadence) for g in gaps]
    normal_count = bands.count(SEVERITY_NORMAL)
    warning_count = bands.count(SEVERITY_WARNING)
    stall_count = bands.count(SEVERITY_STALL)
    critical_count = bands.count(SEVERITY_CRITICAL)

    stall_ratio_val = (stall_count + critical_count) / total_gaps

    # Fingerprints
    fingerprints = _build_fingerprints(gaps, ts, cadence, top_n=top_n)

    # Drift
    drift = _compute_drift(gaps, min_samples=drift_min_samples)

    # Overall severity
    severity = _determine_severity(stall_count, critical_count, stall_ratio_val, total_gaps)

    return GapReport(
        total_strokes=total_strokes,
        total_gaps=total_gaps,
        cadence=cadence,
        mean_gap=mean_gap,
        median_gap=median_gap,
        max_gap=max_gap,
        min_gap=min_gap,
        stddev_gap=stddev_gap,
        normal_count=normal_count,
        warning_count=warning_count,
        stall_count=stall_count,
        critical_count=critical_count,
        severity=severity,
        worst_fingerprints=fingerprints,
        drift=drift,
        warnings=warnings,
    )
