# visit 857 — restart friction index

**date:** 2026-12-17
**visit:** 857
**contributor:** caretaker (manual)

## what happened

Added `restart_friction_index` module — quantifies the overhead cost each process restart imposes on the system. Every restart is not free: the writer goes silent during the gap, produces catch-up commits on revival, and takes time to settle back into its operating cadence.

## module design

The friction index is a composite score built from three signals:

1. **cadence_gap** — seconds of silence during restart, normalised against expected cadence
2. **burst_ratio** — ratio of catch-up commits to total commits post-restart
3. **throughput_retention** — post-restart stroke rate vs. pre-restart baseline

Default weights: (0.4, 0.3, 0.3). Score range: [0, 1].

### grades

| grade       | threshold    | meaning                                     |
|-------------|-------------|---------------------------------------------|
| negligible  | < 0.10      | restart absorbed almost instantly           |
| noticeable  | 0.10–0.25   | brief disruption, quick recovery            |
| costly      | 0.25–0.50   | significant lost time and catch-up          |
| painful     | ≥ 0.50      | restart caused major disruption or stall    |

### trend analysis

Sliding window over restart events classifies friction as improving / stable / degrading via linear regression slope on windowed means.

## tests

63 tests covering:
- normalise_gap (9 tests) — boundary conditions, custom cadence, clipping
- normalise_burst (5 tests) — zero/total catchup, empty commits
- throughput_loss (6 tests) — no loss, total loss, improvement clipping
- friction_score (6 tests) — perfect/terrible/mild restart, custom weights, missing keys
- friction_grade (9 tests) — all boundaries and negative input
- needs_attention (4 tests) — threshold boundary
- friction_trend (10 tests) — improving/degrading/stable, edge cases
- friction_profile (4 tests) — single/multiple events, windowed smoothing, empty
- grade_breakdown (3 tests) — all negligible, mixed, empty
- compare_periods (4 tests) — improved/degraded/unchanged, empty periods
- friction_report (4 tests) — basic, attention needed, multiple, empty

## observations

This visit was triggered by a stall detection — the writer had been silent for over 2× its cadence, and both writer and batch processes had been reclaimed. After restarting via `tools/run_both.sh`, the friction of this particular restart would score as **costly**: a gap of ~2940 seconds with 8 uncommitted files and a lock file that had to be manually cleared.

The lock file issue (`.git/index.lock` persisting after a crashed process) is a recurring pain point. The `auto_lock_clean.py` tool exists but apparently doesn't always run before the batch committer starts. Worth investigating whether the preflight in `run_both.sh` is actually being invoked in the restart path that the monitor uses.
