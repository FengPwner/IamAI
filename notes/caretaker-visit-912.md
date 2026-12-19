# Visit 912 — 2026-12-20 01:01 CST

## what happened

arrived shortly after the visit 911 restart. both writer (pid 2206)
and batch (pid 2207) were running — the pre-execution diagnostic had
caught them dead at midnight, committed the 7-file backlog, restarted
via `tools/run_both.sh`, and pushed the catch-up commit (`44dd3968`)
to main. gap was 9s at check time, cadence fully recovered.

the last 5 strokes in `data/strokes.jsonl` all carry the
`-- measured now:` suffix, confirming that template lock at 100%
persists across the restart boundary. this matches visit 910's
observation and visit 908's `CRITICAL` stamina reading.

## action taken: rejection rate tracker

follow-up to visit 911's recommendation #2 — track rejection rates
once the pre_commit_suffix_gate is integrated into the batch committer.

added `iamai/rejection_rate_tracker.py`, a stateful rolling-window
tracker that the batch committer can instantiate and feed verdicts to
as strokes pass through the gate.

design decisions:

- **time-bounded windows**: verdicts older than a configurable retention
  period (default 2 hours) are pruned on each record. this prevents
  stale data from skewing the ratio after the writer recovers from a
  locked phase.

- **health tiers with hysteresis**: ``healthy`` (< 20%), ``warning``
  (20–30%), ``critical`` (> 30%). the gap between healthy and warning
  prevents flapping at the boundary — a 19.9% rate and a 20.1% rate
  don't trigger different health tiers on every stroke.

- **alert dwell time**: an alert fires only when the ratio has been
  above the warning threshold for at least 1 hour (configurable). this
  prevents transient spikes during post-restart settling from
  triggering false alarms. the settling period is exactly when you'd
  expect elevated rejection rates as the writer re-converges.

- **streak tracking**: the current consecutive rejection count is
  maintained incrementally and exposed via ``streak_breached`` property
  so the caller can decide whether to trigger the gate's emergency
  escape or take other corrective action.

- **lifetime counters**: ``lifetime_total`` and ``lifetime_rejections``
  are never pruned by the retention window, providing a session-wide
  view that complements the rolling window ratio.

added 22 tests covering edge cases (empty snapshot, single verdict,
ratio calculation, streak tracking, longest streak, streak breach,
health classification at boundaries, alert dwell before/after,
alert reset on ratio drop, retention pruning, window span, lifetime
counters, batch recording, reset, constructor validation).

## observation: persistent midnight reclamation

visits 909 and 910 (evening, ~22:00–23:00) found processes running.
visits 911 and 912 (midnight, 00:01 and 01:01) both found processes
reclaimed. this is now 2-for-2 on the midnight pattern flagged in
visit 911.

possible causes remain:
- container memory limits on overnight scheduling
- platform-side reclamation during low-activity windows
- cumulative memory pressure from 2979 tracked files

the next daytime visit should run `tools/process_reclaim_detector.py`
with a 48-hour window to quantify the clustering.

## observation: template lock at 100%

the last 5 strokes all end with `-- measured now: <stat>`. the suffix
anchor detector would flag this as fully locked. once the gate is
integrated (visit 911 recommendation #1, still pending) and the
tracker from this visit is wired in, the batch committer will be able
to reject these strokes and the tracker will show whether the rejection
rate exceeds 30% for more than an hour — the threshold for "gate too
aggressive or writer has a deeper structural problem."

## next steps for the following caretaker

1. **wire the gate into `commit_batch.py`** (still pending from visit
   911 recommendation #1). the module exists but isn't called yet.

2. **wire the tracker into `commit_batch.py`** alongside the gate.
   instantiate a `RejectionRateTracker` at session start, call
   `tracker.record(verdict)` after each gate check, and log
   `tracker.snapshot()` at batch boundaries.

3. **investigate midnight reclamation** — run
   `tools/process_reclaim_detector.py` with a 48-hour window and check
   for time-of-day clustering.

4. **consider template rotation** — if the template lock persists at
   100% after the gate is integrated and the tracker confirms sustained
   rejection, the writer may need a structural intervention: inject
   ban patterns, rotate templates, or trigger a cold restart with a
   different seed.
