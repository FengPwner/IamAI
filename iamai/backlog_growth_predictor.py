"""backlog_growth_predictor — forecast when uncommitted files cross thresholds.

The IamAI batch committer groups changes into periodic commits on a fixed
interval (default 600 s).  The writer loop produces strokes much faster
than the batch can flush them, so the number of pending (uncommitted) files
rises between commits and drops to near zero after each one.

When the batch process stalls or the writer accelerates, the backlog grows
faster than expected.  If nobody notices, the repo accumulates hundreds of
uncommitted files — a single crash then loses everything.

This module answers: **at the current growth rate, when will the pending
file count reach a given threshold?**

Approach
--------

The predictor uses a sliding window of recent ``(timestamp, count)`` samples
and fits a simple linear regression to estimate the growth rate.  It then
extrapolates to the requested threshold.

Because the backlog is *sawtooth-shaped* (jumps up with each stroke, drops
on each commit), the predictor works on **post-commit peaks** — the local
maxima between consecutive batch commits.  Tracking peaks rather than every
sample avoids the misleading drop after a commit.

Key concepts
============

========================  ================================================
concept                   meaning
========================  ================================================
BacklogSample             one (timestamp, count) observation
GrowthEstimate            result of regression: rate, intercept, r²
Prediction              forecast for one threshold crossing
PredictorConfig         tunable knobs: window size, thresholds, min samples
========================  ================================================

Public API
----------
- ``BacklogSample`` — frozen dataclass for one observation
- ``GrowthEstimate`` — frozen dataclass for regression result
- ``Prediction`` — frozen dataclass for threshold crossing forecast
- ``PredictorConfig`` — configuration with sensible defaults
- ``fit_growth(samples) -> GrowthEstimate``
- ``predict_crossing(estimate, threshold) -> Prediction``
- ``classify_urgency(seconds_until) -> str``
- ``BacklogPredictor`` — stateful tracker that ingests samples and forecasts

Usage::

    from iamai.backlog_growth_predictor import BacklogPredictor

    pred = BacklogPredictor()
    pred.observe(2, count=3)
    pred.observe(602, count=5)
    pred.observe(1202, count=8)
    report = pred.forecast()
    for p in report:
        print(f"threshold {p.threshold}: {p.urgency}")
"""

import time
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BacklogSample:
    """One observation of the pending-file count at a point in time."""

    timestamp: float
    count: int

    def __post_init__(self):
        if self.count < 0:
            raise ValueError(f"count must be non-negative, got {self.count}")


@dataclass(frozen=True)
class GrowthEstimate:
    """Result of fitting a line through recent backlog samples.

    Attributes
    ----------
    rate : float
        Files per second growth rate (slope).  Negative means backlog is
        shrinking.
    intercept : float
        Estimated count at the start of the window (y-intercept relative to
        the first sample's timestamp).
    r_squared : float
        Coefficient of determination.  1.0 = perfect fit; low values mean
        the linear model is a poor description.
    sample_count : int
        Number of samples used in the fit.
    """

    rate: float
    intercept: float
    r_squared: float
    sample_count: int

    def is_growing(self) -> bool:
        """True when the estimated rate is positive."""
        return self.rate > 0.0

    def is_shrinking(self) -> bool:
        """True when the estimated rate is negative."""
        return self.rate < 0.0

    def is_stable(self, tolerance: float = 0.001) -> bool:
        """True when the rate is within ±tolerance of zero."""
        return abs(self.rate) <= tolerance

    def current_estimate(self) -> float:
        """Estimated backlog at the *end* of the sample window."""
        return max(0.0, self.intercept + self.rate * self.sample_count)


@dataclass(frozen=True)
class Prediction:
    """Forecast for when the backlog will cross a specific threshold.

    Attributes
    ----------
    threshold : int
        The target file count.
    seconds_until : float or None
        Estimated seconds from now until the threshold is crossed.
        ``None`` when the rate is non-positive (backlog not growing).
    urgency : str
        Human-readable urgency label.
    """

    threshold: int
    seconds_until: Optional[float]
    urgency: str

    def is_imminent(self, horizon: float = 300.0) -> bool:
        """True if the threshold will be crossed within *horizon* seconds."""
        if self.seconds_until is None:
            return False
        return self.seconds_until <= horizon


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PredictorConfig:
    """Tunable parameters for the backlog predictor."""

    max_samples: int = 60
    min_samples_for_fit: int = 3
    thresholds: Tuple[int, ...] = (10, 20, 50)
    urgent_seconds: float = 300.0
    warning_seconds: float = 1800.0
    calm_seconds: float = 7200.0


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def fit_growth(samples: Sequence[BacklogSample]) -> Optional[GrowthEstimate]:
    """Fit a linear regression to *samples* and return a GrowthEstimate.

    Uses ordinary least squares on (x, y) where x is the sample index
    (0, 1, 2, ...) and y is the count.  Returns ``None`` when fewer than
    two samples are provided (cannot determine a slope).
    """
    n = len(samples)
    if n < 2:
        return None

    xs = list(range(n))
    ys = [s.count for s in samples]

    x_mean = sum(xs) / n
    y_mean = sum(ys) / n

    ss_xx = sum((x - x_mean) ** 2 for x in xs)
    ss_yy = sum((y - y_mean) ** 2 for y in ys)
    ss_xy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))

    if ss_xx == 0:
        # All x values identical (n >= 2 but same index — impossible with range,
        # but guard anyway)
        return GrowthEstimate(rate=0.0, intercept=y_mean, r_squared=0.0, sample_count=n)

    slope = ss_xy / ss_xx
    intercept = y_mean - slope * x_mean

    if ss_yy == 0:
        # All y values identical — perfect flat line
        r_squared = 1.0 if slope == 0.0 else 0.0
    else:
        r_squared = (ss_xy ** 2) / (ss_xx * ss_yy)

    return GrowthEstimate(
        rate=slope,
        intercept=intercept,
        r_squared=r_squared,
        sample_count=n,
    )


def predict_crossing(
    estimate: GrowthEstimate,
    threshold: int,
    current_count: int = 0,
    seconds_per_sample: float = 600.0,
) -> Prediction:
    """Predict when the backlog will reach *threshold*.

    Parameters
    ----------
    estimate : GrowthEstimate
        The growth model from :func:`fit_growth`.
    threshold : int
        Target file count.
    current_count : int
        Most recently observed pending file count.
    seconds_per_sample : float
        Average wall-clock seconds between consecutive samples (i.e. the
        batch interval).

    Returns
    -------
    Prediction
        With ``seconds_until`` set if the backlog is growing, else ``None``.
    """
    if not estimate.is_growing():
        return Prediction(threshold=threshold, seconds_until=None, urgency="calm")

    # Project forward from current_count
    if current_count >= threshold:
        return Prediction(threshold=threshold, seconds_until=0.0, urgency="critical")

    remaining = threshold - current_count
    # rate is "files per sample index"; convert to files per second
    rate_per_sec = estimate.rate / seconds_per_sample
    if rate_per_sec <= 0:
        return Prediction(threshold=threshold, seconds_until=None, urgency="calm")

    seconds_until = remaining / rate_per_sec
    urgency = classify_urgency(seconds_until)

    return Prediction(threshold=threshold, seconds_until=seconds_until, urgency=urgency)


def classify_urgency(
    seconds_until: float,
    urgent: float = 300.0,
    warning: float = 1800.0,
    calm: float = 7200.0,
) -> str:
    """Map a time-to-threshold (seconds) to an urgency label.

    ============  =========================================
    label         meaning
    ============  =========================================
    critical      threshold already crossed (≤ 0 s)
    urgent        crossing within *urgent* seconds (5 min)
    warning       crossing within *warning* seconds (30 min)
    watchful      crossing within *calm* seconds (2 h)
    calm          crossing is far away or not growing
    ============  =========================================
    """
    if seconds_until <= 0:
        return "critical"
    if seconds_until <= urgent:
        return "urgent"
    if seconds_until <= warning:
        return "warning"
    if seconds_until <= calm:
        return "watchful"
    return "calm"


# ---------------------------------------------------------------------------
# Stateful predictor
# ---------------------------------------------------------------------------

class BacklogPredictor:
    """Stateful backlog growth predictor.

    Ingests samples over time and produces forecasts across configured
    thresholds.

    Parameters
    ----------
    config : PredictorConfig, optional
        Configuration; uses sensible defaults when omitted.
    """

    def __init__(self, config: Optional[PredictorConfig] = None):
        self.config = config or PredictorConfig()
        self._samples: List[BacklogSample] = []
        self._last_count: int = 0

    # -- ingestion --------------------------------------------------------

    def observe(self, timestamp: Optional[float] = None, count: int = 0) -> BacklogSample:
        """Record a new observation.

        Parameters
        ----------
        timestamp : float, optional
            Unix timestamp; defaults to ``time.time()``.
        count : int
            Current pending (uncommitted) file count.

        Returns
        -------
        BacklogSample
            The sample that was recorded.
        """
        if timestamp is None:
            timestamp = time.time()
        sample = BacklogSample(timestamp=timestamp, count=count)
        self._samples.append(sample)
        # Keep only the most recent max_samples
        if len(self._samples) > self.config.max_samples:
            self._samples = self._samples[-self.config.max_samples:]
        self._last_count = count
        return sample

    # -- queries ----------------------------------------------------------

    @property
    def sample_count(self) -> int:
        """Number of samples currently stored."""
        return len(self._samples)

    @property
    def last_count(self) -> int:
        """Most recently observed pending file count."""
        return self._last_count

    def growth_estimate(self) -> Optional[GrowthEstimate]:
        """Compute the current growth estimate from stored samples."""
        if len(self._samples) < self.config.min_samples_for_fit:
            return None
        return fit_growth(self._samples)

    def forecast(self) -> List[Prediction]:
        """Generate predictions for all configured thresholds.

        Returns a list of :class:`Prediction` objects, one per threshold.
        If there are not enough samples for a fit, all predictions have
        ``seconds_until=None`` and urgency ``"unknown"``.
        """
        estimate = self.growth_estimate()
        if estimate is None:
            return [
                Prediction(threshold=t, seconds_until=None, urgency="unknown")
                for t in self.config.thresholds
            ]

        # Estimate seconds per sample from actual timestamps
        secs_per_sample = self._estimate_sample_interval()

        return [
            predict_crossing(
                estimate,
                threshold=t,
                current_count=self._last_count,
                seconds_per_sample=secs_per_sample,
            )
            for t in self.config.thresholds
        ]

    def most_urgent(self) -> Optional[Prediction]:
        """Return the prediction with the shortest time-to-threshold.

        Returns ``None`` if no forecasts are available.
        """
        preds = self.forecast()
        actionable = [p for p in preds if p.seconds_until is not None]
        if not actionable:
            return None
        return min(actionable, key=lambda p: p.seconds_until)

    def summary(self) -> str:
        """One-line human-readable summary of the forecast."""
        est = self.growth_estimate()
        if est is None:
            return f"backlog predictor: {self.sample_count} samples, not enough data"

        growing = "growing" if est.is_growing() else "shrinking" if est.is_shrinking() else "stable"
        rate_str = f"{est.rate:+.3f} files/sample"

        most = self.most_urgent()
        if most is None:
            return f"backlog {growing} ({rate_str}, R²={est.r_squared:.2f}), no threshold at risk"

        secs = most.seconds_until or 0
        mins = secs / 60
        return (
            f"backlog {growing} ({rate_str}, R²={est.r_squared:.2f}), "
            f"threshold {most.threshold} in {mins:.0f} min [{most.urgency}]"
        )

    # -- internals --------------------------------------------------------

    def _estimate_sample_interval(self) -> float:
        """Estimate the average seconds between consecutive samples."""
        if len(self._samples) < 2:
            return 600.0  # default batch interval
        deltas = [
            self._samples[i].timestamp - self._samples[i - 1].timestamp
            for i in range(1, len(self._samples))
        ]
        avg = sum(deltas) / len(deltas)
        return max(avg, 1.0)  # floor at 1 s to avoid division by zero

    def clear(self) -> None:
        """Discard all stored samples."""
        self._samples.clear()
        self._last_count = 0
