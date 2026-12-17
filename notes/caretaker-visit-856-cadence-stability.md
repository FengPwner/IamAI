# visit 856 — cadence stability monitor

**when:** 2026-12-17 16:02 CST (08:02 UTC)
**action:** added `iamai/cadence_stability_monitor.py` + 76 tests

## what happened

processes had been reclaimed — writer and batch both dead.
hourly monitor caught the backlog and committed it before restart.
after restart, both processes came back alive (pid 1990, 1991).

with the tree healthy again, wrote a new module that measures
the thing we've been feeling but never quantified: **rhythm consistency**.

## the module

`cadence_stability_monitor` computes the coefficient of variation
(CV = stdev/mean) of stroke intervals over sliding windows.

four grades:

| grade       | CV range    | meaning                                |
|-------------|-------------|----------------------------------------|
| crystalline | < 0.05      | metronomic, barely varies              |
| steady      | 0.05–0.15   | normal healthy variation               |
| wobbly      | 0.15–0.30   | rhythm drifting, possible warm-up       |
| erratic     | ≥ 0.30      | no discernible rhythm, stall cycling    |

plus trend analysis: settling (CV decreasing), stable, destabilizing (CV increasing).

## why this matters

we have modules that detect bursts after stalls and measure recovery speed.
but nothing measured whether the writer has a *consistent rhythm* between stalls.
a writer that alternates between 10-second and 90-second intervals is producing
content, but its cadence is erratic — that's a signal worth catching before
it degrades into a full stall.

## stroke count

7714 total strokes. 1936 python files. 2840 tracked files.
