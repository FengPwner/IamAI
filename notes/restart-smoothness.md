# Restart Smoothness

**Date:** 2026-12-17
**Module:** `iamai.restart_smoothness`
**Tests:** 26 passed

## Problem

Every time the writer process is reclaimed and restarted, there's a warm-up
period where stroke cadence is irregular — the first interval might be 30
minutes (the process was slow to emit), the second might be 2 minutes
(catch-up burst), and only after a few strokes does it settle into its
target 10-minute rhythm.

We track *whether* the process restarted, and *how long* until the next
stroke, but we never measured *how cleanly* the transition happened.

## Approach

Three signals, composed into a single score:

1. **Settle time** — seconds from restart epoch until the rolling CV of
   inter-stroke intervals first drops below threshold and stays there for
   a hold window (default: 3 consecutive low-CV windows). This prevents
   false positives from one lucky gap in otherwise chaotic output.

2. **Overshoot ratio** — fraction of intervals exceeding 2x the target
   cadence. A clean restart has zero overshoot; a struggling one keeps
   producing long gaps well past the warm-up phase.

3. **Smoothness score** — weighted composite (0.4 settle + 0.3 overshoot +
   0.3 end-stability), normalised to [0, 1]. Score of 1 means the restart
   was invisible; 0 means the process never settled within the observation
   window.

## Observations

- The hold_count parameter matters more than cv_threshold. A tight CV
  threshold with hold_count=1 gives false positives; a loose threshold
  with hold_count=5 gives honest answers.
- "Never settled" is a legitimate and useful result. It means the warm-up
  phase lasted the entire observation window, which is the signal you want
  when comparing restart strategies.
- Overshoot detection at exactly the threshold boundary is intentionally
  non-strict (1200 is NOT > 1200). This avoids pathologies where a process
  that perfectly hits 2x the target gets flagged.

## Integration

Can be wired into the caretaker's post-restart health check: after every
restart, ingest the next 20 timestamps and report the smoothness score.
Trend it over time — if smoothness is degrading across restarts, something
in the warm-up path is getting worse.
