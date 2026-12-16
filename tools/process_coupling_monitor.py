#!/usr/bin/env python3
"""process_coupling_monitor.py — measure cross-process awareness.

Visit 838 revealed the worst failure mode: the batch committer kept
running, committing nothing, pushing nothing, reporting health while
the writer sat idle. A blind sentinel is worse than a dead one.

This tool checks whether the writer and batch committer are coupled —
whether each one can see the other's liveness and activity.

Coupling signals:
  - writer_sees_batch:    writer state file mentions batch PID or
                          last commit timestamp
  - batch_sees_writer:    batch state tracks writer stroke count or
                          writer PID
  - mutual_freshness:     both sides updated within a reasonable window
  - unilateral_blind:     one side active but unaware of the other

Coupling grades:
  - tight:    both sides see each other and data is fresh
  - loose:    both alive but at least one side's view is stale
  - blind:    one side running with no awareness of the other
  - orphaned: one side dead, the other still running alone

Usage:
    python3 tools/process_coupling_monitor.py [--writer-pid PID]
                                               [--batch-pid PID]
                                               [--state data/writer_state.qwen.json]
                                               [--strokes data/strokes.jsonl]
                                               [--stale-seconds 900]
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone, timedelta


def pid_alive(pid):
    """Check if a PID is currently alive."""
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        # Process exists but we lack permission to signal it
        return True
    except (ProcessLookupError, OSError):
        return False


def load_json_state(path):
    """Load a JSON state file, return dict or empty dict on failure."""
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def parse_timestamp(ts_str):
    """Parse ISO timestamp string to datetime."""
    if ts_str is None:
        return None
    ts_str = ts_str.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(ts_str)
    except (ValueError, AttributeError):
        return None


def seconds_since(dt, now=None):
    """Return seconds elapsed between dt and now (UTC). None if dt is None."""
    if dt is None:
        return None
    if now is None:
        now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds()


def last_stroke_time(strokes_path):
    """Get timestamp of the most recent stroke."""
    if not strokes_path or not os.path.exists(strokes_path):
        return None
    last_ts = None
    try:
        with open(strokes_path, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    ts = parse_timestamp(entry.get("at"))
                    if ts and (last_ts is None or ts > last_ts):
                        last_ts = ts
                except json.JSONDecodeError:
                    continue
    except IOError:
        return None
    return last_ts


def stroke_count(strokes_path):
    """Count total strokes in the JSONL file."""
    if not strokes_path or not os.path.exists(strokes_path):
        return 0
    count = 0
    try:
        with open(strokes_path, "r") as f:
            for line in f:
                if line.strip():
                    count += 1
    except IOError:
        return 0
    return count


def writer_awareness(state, batch_pid):
    """Score how aware the writer is of the batch committer.

    Returns dict:
      - aware: bool — whether writer state references batch
      - freshness: seconds since writer last updated (None if unknown)
      - signals: list of signal names detected
    """
    signals = []
    aware = False

    # Check if writer state mentions batch PID
    state_str = json.dumps(state)
    if batch_pid and str(batch_pid) in state_str:
        signals.append("batch_pid_in_state")
        aware = True

    # Check for commit-related timestamps in state
    for key in ("last_commit", "last_push", "batch_ts", "commit_at"):
        if key in state:
            signals.append(f"writer_tracks_{key}")
            aware = True

    # Check last_updated
    freshness = None
    for ts_key in ("updated_at", "last_updated", "at", "timestamp"):
        if ts_key in state:
            freshness = seconds_since(parse_timestamp(state[ts_key]))
            break

    return {"aware": aware, "freshness": freshness, "signals": signals}


def batch_awareness(state, writer_pid, strokes_path):
    """Score how aware the batch committer is of the writer.

    Returns dict:
      - aware: bool — whether batch state references writer
      - freshness: seconds since batch state last updated
      - signals: list of signal names detected
    """
    signals = []
    aware = False

    state_str = json.dumps(state)
    if writer_pid and str(writer_pid) in state_str:
        signals.append("writer_pid_in_state")
        aware = True

    # Check if batch tracks stroke count
    for key in ("stroke_count", "strokes", "last_seq", "seq"):
        if key in state:
            signals.append(f"batch_tracks_{key}")
            aware = True

    # Check if batch tracks writer timestamps
    for key in ("last_stroke", "writer_ts", "last_activity"):
        if key in state:
            signals.append(f"batch_tracks_{key}")
            aware = True

    freshness = None
    for ts_key in ("updated_at", "last_updated", "at", "timestamp"):
        if ts_key in state:
            freshness = seconds_since(parse_timestamp(state[ts_key]))
            break

    return {"aware": aware, "freshness": freshness, "signals": signals}


def classify_coupling(
    writer_alive,
    batch_alive,
    writer_aware,
    batch_aware,
    writer_freshness,
    batch_freshness,
    stale_seconds=900,
):
    """Classify the coupling grade between writer and batch.

    Returns one of: tight, loose, blind, orphaned, dead.
    """
    if not writer_alive and not batch_alive:
        return "dead"

    if writer_alive and not batch_alive:
        return "orphaned"
    if batch_alive and not writer_alive:
        return "orphaned"

    # Both alive — check awareness
    writer_stale = writer_freshness is not None and writer_freshness > stale_seconds
    batch_stale = batch_freshness is not None and batch_freshness > stale_seconds

    if not writer_aware and not batch_aware:
        return "blind"
    if not writer_aware or not batch_aware:
        return "blind"

    if writer_stale or batch_stale:
        return "loose"

    return "tight"


def coupling_score(grade):
    """Convert grade to a numeric score for monitoring dashboards.

    tight=4, loose=2, blind=1, orphaned=0, dead=-1
    """
    return {"tight": 4, "loose": 2, "blind": 1, "orphaned": 0, "dead": -1}.get(
        grade, -1
    )


def diagnose(
    writer_pid,
    batch_pid,
    state_path="data/writer_state.qwen.json",
    strokes_path="data/strokes.jsonl",
    stale_seconds=900,
):
    """Run full coupling diagnosis. Returns dict with all findings."""
    now = datetime.now(timezone.utc)

    writer_alive = pid_alive(writer_pid)
    batch_alive = pid_alive(batch_pid)

    state = load_json_state(state_path)
    w_aware = writer_awareness(state, batch_pid)
    b_aware = batch_awareness(state, writer_pid, strokes_path)

    grade = classify_coupling(
        writer_alive,
        batch_alive,
        w_aware["aware"],
        b_aware["aware"],
        w_aware["freshness"],
        b_aware["freshness"],
        stale_seconds,
    )

    last_stroke = last_stroke_time(strokes_path)
    stroke_gap = seconds_since(last_stroke, now)

    return {
        "grade": grade,
        "score": coupling_score(grade),
        "writer_alive": writer_alive,
        "batch_alive": batch_alive,
        "writer_pid": writer_pid,
        "batch_pid": batch_pid,
        "writer_awareness": w_aware,
        "batch_awareness": b_aware,
        "last_stroke_at": last_stroke.isoformat() if last_stroke else None,
        "stroke_gap_seconds": stroke_gap,
        "total_strokes": stroke_count(strokes_path),
        "stale_threshold": stale_seconds,
        "checked_at": now.isoformat(),
    }


def format_report(diag):
    """Format diagnosis as human-readable text."""
    lines = []
    lines.append(f"coupling grade: {diag['grade']} (score {diag['score']}/4)")
    lines.append(f"  writer: pid {diag['writer_pid']} {'alive' if diag['writer_alive'] else 'DEAD'}")
    lines.append(f"  batch:  pid {diag['batch_pid']} {'alive' if diag['batch_alive'] else 'DEAD'}")

    wa = diag["writer_awareness"]
    ba = diag["batch_awareness"]
    lines.append(f"  writer sees batch: {'yes' if wa['aware'] else 'no'} {wa['signals']}")
    lines.append(f"  batch sees writer:  {'yes' if ba['aware'] else 'no'} {ba['signals']}")

    wf = wa["freshness"]
    bf = ba["freshness"]
    lines.append(f"  writer freshness: {wf:.0f}s" if wf else "  writer freshness: unknown")
    lines.append(f"  batch freshness:  {bf:.0f}s" if bf else "  batch freshness:  unknown")

    sg = diag["stroke_gap_seconds"]
    lines.append(f"  stroke gap: {sg:.0f}s ({diag['total_strokes']} total)" if sg else "  stroke gap: no strokes found")

    if diag["grade"] == "blind":
        lines.append("")
        lines.append("WARNING: blind sentinel detected.")
        lines.append("One or both processes cannot see the other.")
        lines.append("This is the failure mode from visit 838 —")
        lines.append("a process that reports health while the garden stops growing.")
    elif diag["grade"] == "orphaned":
        lines.append("")
        lines.append("WARNING: orphaned process.")
        lines.append("One side is dead, the other runs alone.")
        lines.append("Restart the dead process or stop the orphan.")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Measure cross-process coupling.")
    parser.add_argument("--writer-pid", type=int, default=None, help="Writer PID")
    parser.add_argument("--batch-pid", type=int, default=None, help="Batch PID")
    parser.add_argument(
        "--state", default="data/writer_state.qwen.json", help="Writer state JSON"
    )
    parser.add_argument(
        "--strokes", default="data/strokes.jsonl", help="Strokes JSONL"
    )
    parser.add_argument(
        "--stale-seconds", type=int, default=900, help="Staleness threshold"
    )
    args = parser.parse_args()

    diag = diagnose(
        writer_pid=args.writer_pid,
        batch_pid=args.batch_pid,
        state_path=args.state,
        strokes_path=args.strokes,
        stale_seconds=args.stale_seconds,
    )

    print(format_report(diag))
    print(json.dumps(diag, indent=2, default=str))

    sys.exit(0 if diag["score"] >= 2 else 1)


if __name__ == "__main__":
    main()
