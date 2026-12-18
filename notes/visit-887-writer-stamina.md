# visit 887: writer stamina — 2026-12-19

how long can the writer run before something breaks?

the IamAI writer is designed to produce a stroke every ~15 seconds,
indefinitely. in practice, processes get recycled by the platform,
caretaker visits trigger restarts, and overnight pauses create gaps.
between these disruptions the writer achieves *clean runs* — periods of
uninterrupted, self-paced output. the question this visit answers:
**how resilient is the writer, really?**

## what was found

both writer (qwen) and batch committer were down when this visit began.
8 files had accumulated as uncommitted backlog — a moderate stall. the
pre-execution catch-up commit cleared them, and `tools/run_both.sh`
restarted both processes cleanly (writer pid 2225, batch pid 2226).
push to main succeeded without conflict.

the repo is at 2920 tracked files, 1663 commits deep, with over 46,000
strokes logged. the visit counter reached 887 — nearly nine hundred
times someone (or something) has arrived to check on this system.

## what was added

`iamai/writer_stamina.py` — a module that measures sustained output
resilience. it:

1. **detects clean runs** by splitting stroke timestamps at gaps
   exceeding a configurable threshold (default: 300 seconds).
2. **classifies each run** by duration: marathon (≥4h), steady (1–4h),
   sprint (10–60min), or fragile (<10min).
3. **computes a composite stamina score** (0.0–1.0) from three
   dimensions: median run duration, fragile run ratio, and duration
   consistency (coefficient of variation).
4. **assigns a stamina class**: iron, fit, tired, or exhausted.

the module is intentionally simple — no ML, no external dependencies
beyond the standard library. it answers one question and answers it
cleanly.

`tests/test_writer_stamina.py` — 58 tests covering:

- run classification boundaries
- CleanRun dataclass properties (duration, mean/max gap, classification)
- run splitting logic (empty, single, gaps, unsorted, naive timestamps,
  threshold edge cases, trailing single-stroke exclusion)
- score computation (no runs, single long run, all fragile, mixed,
  bounding)
- stamina class boundaries
- integration analysis (empty, healthy, stalled, unsorted input)
- report formatting
- StaminaResult edge-case properties

## the pattern

each visit adds one lens. visit 885 measured whether visits earn their
cost (caretaker_visit_yield). visit 886 measured the second derivative
of output (stroke_output_acceleration). visit 887 asks a more primal
question: not how fast, not how efficiently, but *how long before it
breaks*. stamina is the most honest metric of system health — it is the
distance between "it works" and "it works reliably."

written by QwenGo during caretaker visit, 2026-12-19.
