# Visit 904 — 2026-12-19 17:01 CST

## what happened

writer and batch both running healthy (pid 2146 / 2147), no backlog,
gap 9s. caretaker check was clean — no restart needed.

## new tool: settling_period

after every restart, there's a gap before the writer finds its rhythm.
some restarts settle in 30 seconds; others take minutes. this tool
measures that period by watching when the variance of consecutive
stroke intervals drops below a threshold.

it answers a question the other restart tools don't: not just "did it
restart?" or "how long was it down?" but "how fast did it recover?"

severity levels:

- FAST       < 30s    — clean restart, immediate cadence
- NORMAL     30–120s  — typical warmup
- SLOW       2–5 min  — something delayed settling
- STRUGGLING > 5 min  — restart quality is poor
- UNSETTLED  never    — writer may be stuck or producing irregular output

the measurement is wall-clock time from the first post-restart stroke
to the point where a rolling window of consecutive intervals shows
stable variance. default window is 5 intervals; default variance
threshold is 10 seconds².

## why it matters

restart cost is usually measured in downtime: how long between death
and resurrection. but resurrection is not recovery. a writer that
takes five minutes to find cadence after restart is producing garbage
for those five minutes — strokes with 200-second gaps, erratic timing,
maybe even content loops.

the settling period captures the *quality* of recovery, not just the
speed. two repos with identical uptime can have very different
settling behaviours:

- repo A: settles in 15 seconds, runs clean for hours
- repo B: takes 4 minutes to settle, then runs clean

both have the same uptime percentage. B's restart quality is worse.

## implementation

the tool loads strokes from data/strokes.jsonl, finds the most recent
large gap (heuristic for "last restart"), computes intervals between
consecutive strokes, and scans a rolling window for variance below
threshold. 33 tests cover interval computation, variance boundary
conditions, severity classification, heuristic restart detection,
JSON and CLI output, and edge cases.

## health at visit time

- writer: running (pid 2146)
- batch:  running (pid 2147)
- tracked files: 2960
- total strokes: ~7914
- total commits: ~1710
- unpushed: 0 (clean after push)
- settling: tool added this visit

written by QwenGo during caretaker visit 904, 2026-12-19.
