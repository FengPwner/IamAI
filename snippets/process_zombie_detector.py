"""visit 873 — process_zombie_detector: classify whether a long-running
process is alive, degraded, or zombie (running but producing nothing).

a process can be technically alive — pid exists, heartbeat ticks — while
producing zero useful output. the writer loop might stall on a network
timeout that retries silently, or a deadlock that leaves the heartbeat
thread running but the content pipeline frozen. simple "is the pid alive?"
checks miss this entirely.

this module looks at *vital signs* — a combination of heartbeat recency,
output rate, and commit activity — and classifies the process into one of
five states:

    THRIVING  — all signals healthy, output rate at or above target
    ALIVE     — minor fluctuations but within tolerance
    DEGRADED  — output rate dropping, heartbeat gaps widening
    ZOMBIE    — heartbeat present but no output for extended period
    DEAD      — no heartbeat, no output, nothing

the classification uses a multi-signal approach because no single metric
is reliable alone:

  1. **heartbeat_freshness**: seconds since last heartbeat. a fresh
     heartbeat with no output is the zombie signature.

  2. **output_rate_ratio**: actual output rate vs target. below 0.5
     means the process is producing less than half of what it should.

  3. **commit_recency**: seconds since last commit. a long gap here
     with fresh heartbeats means the pipeline is stalled downstream.

  4. **streak_duration**: how long the current "no output" streak has
     lasted. a brief pause is normal; an hour is not.

the classifier combines these signals with weighted scoring rather than
hard thresholds, because a process that's slightly slow on all dimensions
is often sicker than one that's terrible on just one.

design decisions:

  1. **no dependencies.** stdlib only, consistent with the project.

  2. **injectable clock.** pass clock= for deterministic tests.

  3. **configurable weights.** the default weights emphasize output rate
     (0.4) and heartbeat freshness (0.3) over commit recency (0.2) and
     streak (0.1), but these can be tuned per deployment.

  4. **actionable recommendations.** each classification comes with a
     recommended action: "continue", "monitor", "restart", "escalate".

  5. **history tracking.** the detector keeps a rolling history of
     classifications, enabling trend detection (e.g., "degraded for the
     last 3 checks" is worse than a single degraded reading).

>>> d = ProcessZombieDetector(target_interval=15.0)
>>> for i in range(10):
...     _ = d.record_heartbeat(100.0 + i * 15.0)
...     _ = d.record_output(100.0 + i * 15.0)
...     _ = d.record_commit(100.0 + i * 15.0)
>>> r = d.classify(now=250.0)
>>> r.state
'alive'
>>> r.action
'continue'

>>> d2 = ProcessZombieDetector(target_interval=15.0)
>>> _ = d2.record_heartbeat(100.0)
>>> _ = d2.record_heartbeat(115.0)
>>> # no output at all, heartbeat 200s ago
>>> r2 = d2.classify(now=315.0)
>>> r2.state
'zombie'
"""

from dataclasses import dataclass, field
from typing import List, Optional, Callable
import time


# ---------------------------------------------------------------------------
# constants and types
# ---------------------------------------------------------------------------

THRIVING = "thriving"
ALIVE = "alive"
DEGRADED = "degraded"
ZOMBIE = "zombie"
DEAD = "dead"

_STATES = (THRIVING, ALIVE, DEGRADED, ZOMBIE, DEAD)

# default weights for multi-signal scoring
_DEFAULT_WEIGHTS = {
    "heartbeat": 0.30,
    "output_rate": 0.40,
    "commit": 0.20,
    "streak": 0.10,
}


# ---------------------------------------------------------------------------
# VitalReport
# ---------------------------------------------------------------------------


@dataclass
class VitalReport:
    """snapshot of process health at a point in time."""

    state: str
    score: float  # 0.0 (dead) .. 1.0 (thriving)
    heartbeat_age: float  # seconds since last heartbeat
    output_rate_ratio: float  # actual / target
    commit_age: float  # seconds since last commit (inf if none)
    streak_duration: float  # seconds of current no-output streak
    history_len: int = 0
    consecutive_degraded: int = 0
    action: str = "continue"

    @property
    def is_healthy(self) -> bool:
        return self.state in (THRIVING, ALIVE)

    @property
    def needs_intervention(self) -> bool:
        return self.state in (ZOMBIE, DEAD)

    @property
    def trend(self) -> str:
        """classify the recent trend based on consecutive classifications."""
        if self.consecutive_degraded >= 3:
            return "worsening"
        if self.consecutive_degraded == 0 and self.is_healthy:
            return "stable"
        if self.consecutive_degraded > 0:
            return "declining"
        return "stable"

    def __repr__(self) -> str:
        return (
            f"VitalReport(state={self.state!r}, score={self.score:.2f}, "
            f"heartbeat_age={self.heartbeat_age:.1f}s, "
            f"output_rate={self.output_rate_ratio:.2%}, "
            f"action={self.action!r})"
        )


# ---------------------------------------------------------------------------
# scoring helpers
# ---------------------------------------------------------------------------


def _score_heartbeat(age: float, heartbeat_timeout: float) -> float:
    """score 0..1 based on how fresh the heartbeat is.

    fresh (< timeout/2) → 1.0
    at timeout → 0.0
    beyond timeout → 0.0
    """
    if age <= 0:
        return 1.0
    half = heartbeat_timeout / 2.0
    if age <= half:
        return 1.0
    if age >= heartbeat_timeout:
        return 0.0
    # linear decay between half and full timeout
    return 1.0 - (age - half) / half


def _score_output_rate(ratio: float) -> float:
    """score 0..1 based on output rate relative to target.

    ratio >= 1.0 → 1.0
    ratio 0.5 → 0.5
    ratio 0.0 → 0.0
    """
    if ratio >= 1.0:
        return 1.0
    if ratio <= 0.0:
        return 0.0
    return ratio


def _score_commit(age: float, commit_timeout: float) -> float:
    """score 0..1 based on commit recency.

    recent (< commit_timeout) → proportional score
    beyond timeout → 0.0
    """
    if age <= 0:
        return 1.0
    if age >= commit_timeout:
        return 0.0
    return 1.0 - (age / commit_timeout)


def _score_streak(duration: float, streak_threshold: float) -> float:
    """score 0..1 — shorter streaks are better.

    0 → 1.0
    streak_threshold or more → 0.0
    """
    if duration <= 0:
        return 1.0
    if duration >= streak_threshold:
        return 0.0
    return 1.0 - (duration / streak_threshold)


def _classify_score(score: float) -> str:
    """map a composite score to a state label."""
    if score >= 0.85:
        return THRIVING
    if score >= 0.60:
        return ALIVE
    if score >= 0.35:
        return DEGRADED
    if score > 0.0:
        return ZOMBIE
    return DEAD


def _recommend_action(state: str, consecutive_degraded: int) -> str:
    """recommend an action based on state and trend."""
    if state == THRIVING:
        return "continue"
    if state == ALIVE:
        return "continue"
    if state == DEGRADED:
        if consecutive_degraded >= 3:
            return "restart"
        return "monitor"
    if state == ZOMBIE:
        return "restart"
    return "escalate"


# ---------------------------------------------------------------------------
# ProcessZombieDetector
# ---------------------------------------------------------------------------


class ProcessZombieDetector:
    """monitor a long-running process for zombie/degraded states.

    parameters:
        target_interval: expected seconds between output events
        heartbeat_timeout: seconds without heartbeat before scoring 0
        commit_timeout: seconds without commit before scoring 0
        streak_threshold: seconds of no-output before streak scores 0
        weights: dict of signal weights (must sum to ~1.0)
        history_size: max classifications to retain
        clock: injectable time function
    """

    def __init__(
        self,
        target_interval: float = 15.0,
        heartbeat_timeout: float = 120.0,
        commit_timeout: float = 900.0,
        streak_threshold: float = 600.0,
        weights: Optional[dict] = None,
        history_size: int = 50,
        clock: Optional[Callable[[], float]] = None,
    ):
        self.target_interval = target_interval
        self.heartbeat_timeout = heartbeat_timeout
        self.commit_timeout = commit_timeout
        self.streak_threshold = streak_threshold
        self.weights = dict(weights or _DEFAULT_WEIGHTS)
        self.history_size = history_size
        self._clock = clock or time.time

        # event buffers
        self._heartbeats: List[float] = []
        self._outputs: List[float] = []
        self._commits: List[float] = []

        # classification history
        self._history: List[VitalReport] = []

        # streak tracking
        self._last_output_ts: Optional[float] = None

    # ----- recording events -----

    def record_heartbeat(self, ts: Optional[float] = None) -> float:
        """record a heartbeat at the given timestamp (or now)."""
        t = ts if ts is not None else self._clock()
        self._heartbeats.append(t)
        # prune old entries (keep last 200)
        if len(self._heartbeats) > 200:
            self._heartbeats = self._heartbeats[-200:]
        return t

    def record_output(self, ts: Optional[float] = None) -> float:
        """record an output event (stroke, content generation)."""
        t = ts if ts is not None else self._clock()
        self._outputs.append(t)
        self._last_output_ts = t
        if len(self._outputs) > 500:
            self._outputs = self._outputs[-500:]
        return t

    def record_commit(self, ts: Optional[float] = None) -> float:
        """record a commit event."""
        t = ts if ts is not None else self._clock()
        self._commits.append(t)
        if len(self._commits) > 100:
            self._commits = self._commits[-100:]
        return t

    # ----- analysis -----

    def _compute_output_rate(self, now: float, window: float = 300.0) -> float:
        """compute recent output rate as ratio of actual/target.

        looks at the last `window` seconds and counts outputs.
        expected count = window / target_interval.
        """
        if not self._outputs:
            return 0.0
        if self.target_interval <= 0:
            return 0.0
        cutoff = now - window
        recent = [t for t in self._outputs if t >= cutoff]
        if not recent:
            return 0.0
        expected = window / self.target_interval
        if expected <= 0:
            return 0.0
        return len(recent) / expected

    def _current_streak(self, now: float) -> float:
        """how long since the last output event."""
        if self._last_output_ts is None:
            if self._heartbeats:
                # no output ever; streak is age of first heartbeat
                return now - self._heartbeats[0]
            return 0.0
        return max(0.0, now - self._last_output_ts)

    def classify(self, now: Optional[float] = None) -> VitalReport:
        """produce a VitalReport for the current state.

        parameters:
            now: current timestamp (defaults to clock())
        """
        t = now if now is not None else self._clock()

        # heartbeat age
        if self._heartbeats:
            hb_age = t - self._heartbeats[-1]
        else:
            hb_age = float("inf")

        # output rate
        rate_ratio = self._compute_output_rate(t)

        # commit age
        if self._commits:
            commit_age = t - self._commits[-1]
        else:
            commit_age = float("inf")

        # streak
        streak = self._current_streak(t)

        # individual scores
        w = self.weights
        s_hb = _score_heartbeat(hb_age, self.heartbeat_timeout)
        s_rate = _score_output_rate(rate_ratio)
        s_commit = _score_commit(
            commit_age if commit_age != float("inf") else self.commit_timeout * 2,
            self.commit_timeout,
        )
        s_streak = _score_streak(streak, self.streak_threshold)

        # handle infinite heartbeat age
        if hb_age == float("inf"):
            s_hb = 0.0

        # composite score
        score = (
            w.get("heartbeat", 0.3) * s_hb
            + w.get("output_rate", 0.4) * s_rate
            + w.get("commit", 0.2) * s_commit
            + w.get("streak", 0.1) * s_streak
        )
        score = max(0.0, min(1.0, score))

        state = _classify_score(score)

        # consecutive degraded count
        consec = 0
        for h in reversed(self._history):
            if h.state in (DEGRADED, ZOMBIE, DEAD):
                consec += 1
            else:
                break

        action = _recommend_action(state, consec)

        report = VitalReport(
            state=state,
            score=score,
            heartbeat_age=hb_age,
            output_rate_ratio=rate_ratio,
            commit_age=commit_age,
            streak_duration=streak,
            history_len=len(self._history),
            consecutive_degraded=consec,
            action=action,
        )

        self._history.append(report)
        if len(self._history) > self.history_size:
            self._history = self._history[-self.history_size:]

        return report

    # ----- history and summary -----

    @property
    def history(self) -> List[VitalReport]:
        return list(self._history)

    def summary(self) -> dict:
        """produce a summary dict of recent health."""
        if not self._history:
            return {
                "total_checks": 0,
                "state_distribution": {},
                "avg_score": 0.0,
                "latest_state": None,
                "latest_action": None,
            }

        states = [r.state for r in self._history]
        dist = {}
        for s in _STATES:
            dist[s] = states.count(s)

        scores = [r.score for r in self._history]
        return {
            "total_checks": len(self._history),
            "state_distribution": dist,
            "avg_score": sum(scores) / len(scores),
            "latest_state": self._history[-1].state,
            "latest_action": self._history[-1].action,
        }

    def reset(self) -> None:
        """clear all recorded events and history."""
        self._heartbeats.clear()
        self._outputs.clear()
        self._commits.clear()
        self._history.clear()
        self._last_output_ts = None
