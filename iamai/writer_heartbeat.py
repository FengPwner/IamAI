"""writer_heartbeat — detect silent writer stalls from stroke timestamps.

A running process is not the same as a working process.  The writer loop
may be alive but stuck: blocked on I/O, wedged on a lock, or spinning in an
infinite loop without ever appending a stroke.  OS-level process checks
(``ps``, ``kill -0``) cannot distinguish "running" from "running but stuck".

This module reads ``data/strokes.jsonl`` and answers: **has the writer
produced a stroke within the last N seconds?**

Approach
--------

Rather than parsing the entire file, the reader seeks to the last ``K``
bytes and scans backwards for the final ``{"at": ...}`` line.  This keeps
latency constant regardless of file size — important for a repo with 8000+
strokes and growing.

Key concepts
============

===================  ================================================
concept              meaning
===================  ================================================
HeartbeatSample      frozen dataclass: last stroke timestamp + check time
HeartbeatVerdict     frozen dataclass: alive / stalled / unknown + gap
HeartbeatConfig      tunable knobs: stall threshold, tail bytes, tz
===================  ================================================

Public API
----------
- ``HeartbeatSample`` — one observation
- ``HeartbeatVerdict`` — the diagnosis (alive/stalled/unknown)
- ``HeartbeatConfig`` — configuration
- ``read_last_stroke(path) -> Optional[float]`` — extract last ``at``
- ``check_heartbeat(path, config?) -> HeartbeatVerdict`` — full check
- ``format_verdict(v) -> str`` — human-readable one-liner

Usage::

    from iamai.writer_heartbeat import check_heartbeat

    v = check_heartbeat("data/strokes.jsonl")
    if v.is_stalled():
        alert("writer stalled", v.gap_seconds)
"""

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HeartbeatSample:
    """Last observed stroke timestamp and when we checked."""

    last_stroke_at: float
    checked_at: float

    def __post_init__(self):
        if self.last_stroke_at < 0:
            raise ValueError("last_stroke_at must be non-negative")
        if self.checked_at < self.last_stroke_at - 1:
            raise ValueError("checked_at should not be before last_stroke_at")

    @property
    def gap_seconds(self) -> float:
        return max(0.0, self.checked_at - self.last_stroke_at)


@dataclass(frozen=True)
class HeartbeatVerdict:
    """Diagnosis result from a heartbeat check."""

    status: str  # "alive", "stalled", "unknown"
    gap_seconds: float
    threshold: float
    detail: str = ""

    def is_alive(self) -> bool:
        return self.status == "alive"

    def is_stalled(self) -> bool:
        return self.status == "stalled"

    def is_unknown(self) -> bool:
        return self.status == "unknown"


@dataclass(frozen=True)
class HeartbeatConfig:
    """Configuration for heartbeat checks."""

    stall_seconds: float = 120.0  # 2× the 15-s writer cadence → ~8× is very conservative
    tail_bytes: int = 4096  # enough for several JSONL lines
    min_gap_for_stall: float = 30.0  # anything under 30s is fine

    def __post_init__(self):
        if self.stall_seconds <= 0:
            raise ValueError("stall_seconds must be positive")
        if self.tail_bytes <= 0:
            raise ValueError("tail_bytes must be positive")


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def _parse_iso_to_epoch(iso_str: str) -> float:
    """Parse an ISO-8601 timestamp to Unix epoch seconds."""
    # Handle various formats the writer might emit
    s = iso_str.strip()
    # Python 3.7+ fromisoformat handles most cases but not 'Z' suffix
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    # Ensure timezone-aware
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def read_last_stroke(path: str, tail_bytes: int = 4096) -> Optional[float]:
    """Read the last stroke's ``at`` timestamp from a JSONL file.

    Seeks to the end minus ``tail_bytes`` and scans forward, keeping
    only the most recent valid timestamp.  Returns ``None`` if the file
    is empty or unreadable.
    """
    p = Path(path)
    if not p.exists():
        return None

    file_size = p.stat().st_size
    if file_size == 0:
        return None

    seek_pos = max(0, file_size - tail_bytes)
    last_at: Optional[float] = None

    try:
        with open(p, "r", encoding="utf-8") as f:
            if seek_pos > 0:
                f.seek(seek_pos)
                # skip the partial first line
                f.readline()
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    at_str = obj.get("at")
                    if at_str:
                        last_at = _parse_iso_to_epoch(at_str)
                except (json.JSONDecodeError, ValueError, KeyError):
                    continue
    except (OSError, IOError):
        return None

    return last_at


def check_heartbeat(
    path: str,
    config: Optional[HeartbeatConfig] = None,
    now: Optional[float] = None,
) -> HeartbeatVerdict:
    """Perform a heartbeat check on a strokes JSONL file.

    Returns a ``HeartbeatVerdict`` with status, gap, and detail.
    """
    cfg = config or HeartbeatConfig()
    check_time = now if now is not None else time.time()

    last_at = read_last_stroke(path, tail_bytes=cfg.tail_bytes)
    if last_at is None:
        return HeartbeatVerdict(
            status="unknown",
            gap_seconds=0.0,
            threshold=cfg.stall_seconds,
            detail=f"could not read last stroke from {path}",
        )

    sample = HeartbeatSample(last_stroke_at=last_at, checked_at=check_time)
    gap = sample.gap_seconds

    if gap < cfg.min_gap_for_stall:
        status = "alive"
        detail = f"last stroke {gap:.0f}s ago (healthy)"
    elif gap >= cfg.stall_seconds:
        status = "stalled"
        detail = f"last stroke {gap:.0f}s ago (threshold {cfg.stall_seconds:.0f}s)"
    else:
        status = "alive"
        detail = f"last stroke {gap:.0f}s ago (within threshold)"

    return HeartbeatVerdict(
        status=status,
        gap_seconds=gap,
        threshold=cfg.stall_seconds,
        detail=detail,
    )


def format_verdict(verdict: HeartbeatVerdict) -> str:
    """Format a verdict as a human-readable one-liner."""
    icon = {"alive": "✓", "stalled": "✗", "unknown": "?"}
    i = icon.get(verdict.status, "?")
    return f"[{i}] writer {verdict.status}: {verdict.detail}"
