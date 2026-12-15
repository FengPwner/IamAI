# Caretaker Visit 832 — 2026-12-16

## Summary

Added `iamai.stroke_kind_velocity` module — measures how fast each
stroke kind is being produced, classifies per-kind health, detects
acceleration or deceleration trends, and produces an aggregate verdict
for the whole system.

## Context

Routine check found writer (pid 4963) and batch committer (pid 4964)
both running normally. Three uncommitted files existed from the writer
loop's normal activity. The previous visit (831) had already restarted
processes after a stall and pushed successfully. This visit adds new
analytical content on a healthy baseline.

## What was done

- Verified processes: writer and batch both running, no backlog
- Created `iamai/stroke_kind_velocity.py` with:
  - `load_strokes()` — reads strokes.jsonl with malformed-line tolerance
  - `_parse_ts()` — ISO timestamp parser handling Z and ±offset suffixes
  - `classify_status()` — maps velocity to thriving/steady/slowing/stalled
  - `classify_trend()` — compares current vs previous window, returns
    arrow (↗/→/↘) and percentage change
  - `compute_kind_velocity()` — per-kind analysis: count, velocity/hour,
    status, trend, first/last timestamps
  - `compute_velocity_summary()` — aggregate across all kinds: total
    strokes, verdict (healthy/degraded/critical), fastest/slowest kind
  - `velocity_report()` — human-readable multi-line report
  - `velocity_json()` — JSON-serializable summary dict
  - CLI interface with `--repo`, `--window`, `--json` flags

- Created `tests/test_stroke_kind_velocity.py` with tests covering:
  - load_strokes (empty, missing, valid, malformed, missing keys, blank lines)
  - _parse_ts (ISO offset, Z suffix, positive offset)
  - classify_status (all 4 labels, boundary values)
  - classify_trend (no change, increase, decrease, threshold, from zero)
  - compute_kind_velocity (count, velocity, status, timestamps, trend,
    zero window, field completeness)
  - compute_velocity_summary (balanced, empty, degraded, critical,
    auto-now, verdict values, fastest/slowest, path loading)
  - velocity_report (format, empty, missing file)
  - velocity_json (structure, kind fields, serializability)
  - Constants (ordering, positivity, dataclass fields)
  - Edge cases (single stroke, same timestamp, large velocity, kind isolation)

## Metrics produced

| metric              | meaning                                          |
|---------------------|--------------------------------------------------|
| count               | strokes of this kind in the current window       |
| velocity_per_hour   | count / window_hours                             |
| status              | thriving / steady / slowing / stalled            |
| trend               | ↗ (accelerating) / → (stable) / ↘ (decelerating)|
| trend_pct           | percentage change from previous window           |
| first_at / last_at  | timestamp range of strokes in window             |
| verdict             | healthy / degraded / critical (aggregate)        |
| fastest_kind        | kind with highest velocity                       |
| slowest_kind        | kind with lowest velocity                        |

## Orthogonality

This module is orthogonal to existing metrics:

- **stroke_kind_balance** measures *distribution* of kinds (are they
  even?); velocity measures *rate* of production (are they fast enough?).

- **stroke_kind_momentum** measures *sustained output over time*;
  velocity measures *current window rate vs previous window rate* —
  a snapshot comparison rather than a rolling curve.

- **stroke_kind_deficit** identifies *missing kinds*; velocity
  classifies the health of *existing kinds* even when none are missing.

- **stroke_kind_scheduler** decides *which kind to write next*; velocity
  provides the diagnostic data that could inform scheduling decisions
  (e.g., boost a stalled kind).
