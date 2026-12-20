"""process_health_monitor — check writer and batch process vitality.

The IamAI repo depends on two long-running processes: a writer loop that
produces strokes on a fixed cadence, and a batch committer that groups
changes into periodic commits.  When either process silently dies or
stalls, the codebase goes cold without any obvious alarm.

This module answers: **are both processes alive, healthy, and doing their
jobs?**

Health dimensions
-----------------

========================  ================================================
metric                    meaning
========================  ================================================
writer_running            True if the writer process is alive
batch_running             True if the batch committer process is alive
writer_uptime_s           seconds since the writer PID started
batch_uptime_s            seconds since the batch PID started
writer_memory_mb          RSS of the writer process in megabytes
batch_memory_mb           RSS of the batch process in megabytes
restart_detected          True if either PID changed since last check
health_score              0.0–1.0 composite vitality measure
health_class              healthy | degraded | critical | dead
========================  ================================================

Health classes
--------------

=============  ==========================================================
class          meaning
=============  ==========================================================
healthy        score ≥ 0.80 — both processes running, reasonable uptime
degraded       0.50 ≤ score < 0.80 — one process down or short-lived
critical       0.20 ≤ score < 0.50 — both down or frequent restarts
dead           score < 0.20 — nothing running
=============  ==========================================================

Public API
----------
- ``ProcessInfo`` — data class for one process's status
- ``HealthReport`` — data class combining both process statuses
- ``check_process(name) -> ProcessInfo``
- ``compute_health(writer, batch) -> HealthReport``
- ``classify_health(score) -> str``
- ``health_summary(report) -> str``
- ``detect_restart(prev_pids, current_pids) -> bool``

Usage::

    from iamai.process_health_monitor import check_process, compute_health

    writer = check_process("writer")
    batch = check_process("batch")
    report = compute_health(writer, batch)
    print(report.health_class)  # "healthy"
"""

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class ProcessInfo:
    """Status of a single long-running process."""

    name: str
    running: bool
    pid: Optional[int] = None
    uptime_seconds: Optional[float] = None
    memory_mb: Optional[float] = None
    command: Optional[str] = None

    def is_healthy(self, min_uptime: float = 60.0) -> bool:
        """Process is healthy if running and has been up for min_uptime seconds."""
        if not self.running:
            return False
        if self.uptime_seconds is not None and self.uptime_seconds < min_uptime:
            return False
        return True

    def status_label(self) -> str:
        if not self.running:
            return "down"
        if self.uptime_seconds is not None and self.uptime_seconds < 60:
            return "starting"
        return "up"


def _read_proc_start_time(pid: int) -> Optional[float]:
    """Read process start time from /proc/[pid]/stat (Linux only)."""
    try:
        stat_path = Path(f"/proc/{pid}/stat")
        if not stat_path.exists():
            return None
        content = stat_path.read_text()
        # Field 22 (1-indexed) is starttime in clock ticks
        # Parse carefully: comm field can contain spaces and parens
        close_paren = content.rfind(")")
        if close_paren == -1:
            return None
        fields = content[close_paren + 2:].split()
        if len(fields) < 20:
            return None
        starttime_ticks = float(fields[19])  # field 22, 0-indexed from after comm
        # Convert to seconds using clock ticks per second
        try:
            clk_tck = os.sysconf("SC_CLK_TCK")
        except (ValueError, OSError):
            clk_tck = 100.0
        # Read system boot time
        boot_time = _read_boot_time()
        if boot_time is None:
            return None
        return boot_time + (starttime_ticks / clk_tck)
    except (OSError, ValueError, IndexError):
        return None


def _read_boot_time() -> Optional[float]:
    """Read system boot time from /proc/stat."""
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def _read_proc_memory(pid: int) -> Optional[float]:
    """Read RSS in MB from /proc/[pid]/status."""
    try:
        status_path = Path(f"/proc/{pid}/status")
        if not status_path.exists():
            return None
        for line in status_path.read_text().splitlines():
            if line.startswith("VmRSS:"):
                # Value is in kB
                kb = float(line.split()[1])
                return kb / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return None


def _read_proc_cmdline(pid: int) -> Optional[str]:
    """Read process command line from /proc/[pid]/cmdline."""
    try:
        cmdline_path = Path(f"/proc/{pid}/cmdline")
        if not cmdline_path.exists():
            return None
        raw = cmdline_path.read_bytes()
        return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    except OSError:
        return None


def _find_process(patterns: list) -> Optional[int]:
    """Find a process whose cmdline matches any of the given patterns."""
    proc_dir = Path("/proc")
    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        cmd = _read_proc_cmdline(pid)
        if cmd and any(p in cmd for p in patterns):
            return pid
    return None


WRITER_PATTERNS = ["writer_loop.py", "writer_loop"]
BATCH_PATTERNS = ["commit_batch.py", "commit_batch"]


def check_process(name: str) -> ProcessInfo:
    """Check the status of a named process (writer or batch).

    Parameters
    ----------
    name : str
        One of "writer" or "batch".

    Returns
    -------
    ProcessInfo
        Status of the requested process.
    """
    patterns = WRITER_PATTERNS if name == "writer" else BATCH_PATTERNS
    pid = _find_process(patterns)
    if pid is None:
        return ProcessInfo(name=name, running=False)

    now = time.time()
    start = _read_proc_start_time(pid)
    uptime = (now - start) if start is not None else None
    memory = _read_proc_memory(pid)
    cmd = _read_proc_cmdline(pid)

    return ProcessInfo(
        name=name,
        running=True,
        pid=pid,
        uptime_seconds=uptime,
        memory_mb=memory,
        command=cmd,
    )


def detect_restart(
    prev_pids: Dict[str, Optional[int]],
    current_pids: Dict[str, Optional[int]],
) -> bool:
    """Return True if any process PID changed between two observations.

    A PID change indicates the process was restarted.
    """
    for name in prev_pids:
        prev = prev_pids.get(name)
        curr = current_pids.get(name)
        if prev is not None and curr is not None and prev != curr:
            return True
        # Process died and came back with a new PID
        if prev is not None and curr is None:
            return True
        if prev is None and curr is not None:
            return True
    return False


@dataclass(frozen=True)
class HealthReport:
    """Combined health assessment of writer and batch processes."""

    writer: ProcessInfo
    batch: ProcessInfo
    health_score: float
    health_class: str
    restart_detected: bool = False

    def both_running(self) -> bool:
        return self.writer.running and self.batch.running


def compute_health(
    writer: ProcessInfo,
    batch: ProcessInfo,
    prev_pids: Optional[Dict[str, Optional[int]]] = None,
) -> HealthReport:
    """Compute a health report from two process statuses.

    Parameters
    ----------
    writer : ProcessInfo
        Status of the writer process.
    batch : ProcessInfo
        Status of the batch committer process.
    prev_pids : dict, optional
        Previous PIDs for restart detection.

    Returns
    -------
    HealthReport
        Combined health assessment.
    """
    score = _calculate_score(writer, batch)
    restart = False
    if prev_pids is not None:
        current = {
            "writer": writer.pid,
            "batch": batch.pid,
        }
        restart = detect_restart(prev_pids, current)
    if restart:
        score = max(0.0, score - 0.15)

    return HealthReport(
        writer=writer,
        batch=batch,
        health_score=round(score, 3),
        health_class=classify_health(score),
        restart_detected=restart,
    )


def _calculate_score(writer: ProcessInfo, batch: ProcessInfo) -> float:
    """Calculate a 0.0–1.0 health score."""
    score = 0.0

    # Base: each running process contributes 0.35
    if writer.running:
        score += 0.35
    if batch.running:
        score += 0.35

    # Uptime bonus: up to 0.15 per process for stable uptime (> 300s)
    for proc in (writer, batch):
        if proc.running and proc.uptime_seconds is not None:
            if proc.uptime_seconds >= 3600:
                score += 0.15
            elif proc.uptime_seconds >= 300:
                score += 0.10
            elif proc.uptime_seconds >= 60:
                score += 0.05

    # Memory sanity: penalize if either uses > 500MB (likely leak)
    for proc in (writer, batch):
        if proc.memory_mb is not None and proc.memory_mb > 500:
            score -= 0.05

    return max(0.0, min(1.0, score))


def classify_health(score: float) -> str:
    """Map a health score to a class label.

    Parameters
    ----------
    score : float
        Health score in [0.0, 1.0].

    Returns
    -------
    str
        One of: healthy, degraded, critical, dead.
    """
    if score >= 0.80:
        return "healthy"
    if score >= 0.50:
        return "degraded"
    if score >= 0.20:
        return "critical"
    return "dead"


def health_summary(report: HealthReport) -> str:
    """Produce a human-readable one-line summary of a health report.

    Parameters
    ----------
    report : HealthReport
        The health report to summarize.

    Returns
    -------
    str
        One-line summary string.
    """
    parts = []
    for proc in (report.writer, report.batch):
        status = proc.status_label()
        pid_str = f"pid {proc.pid}" if proc.pid is not None else "no pid"
        uptime_str = ""
        if proc.uptime_seconds is not None:
            mins = int(proc.uptime_seconds // 60)
            uptime_str = f" up {mins}m"
        mem_str = ""
        if proc.memory_mb is not None:
            mem_str = f" {proc.memory_mb:.0f}MB"
        parts.append(f"{proc.name}: {status} ({pid_str}{uptime_str}{mem_str})")

    restart_note = " [RESTART DETECTED]" if report.restart_detected else ""
    return (
        f"health={report.health_class} ({report.health_score:.2f}) | "
        f"{' | '.join(parts)}{restart_note}"
    )
