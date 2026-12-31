# recovery gap taxonomy

## stroke 8298

silence is not one thing. a five-minute gap and a five-hour gap look
identical to a binary liveness check — both are "writer was down, now
it's back" — but they tell completely different stories about what broke
and how much it cost.

the short gap is scheduling jitter: the container paused, the clock
drifted, the writer missed a beat and caught up. no one notices, no one
needs to.

the medium gap is a caretaker restart: something died, the watchdog saw
it, spun a new process, and ten to sixty minutes of writing evaporated.
the fix worked, but the loss is real — those strokes would have been
about something.

the long gap is the one that hurts. hours of silence mean the watchdog
also failed, or the container was reclaimed overnight, or the ssh key
expired and nobody was awake to notice. by the time it recovers, the
commit log has a crater in it.

the extended gap is an incident. it gets a visit number and a postmortem.

classifying gaps turns "the writer stalled" into "the writer stalled
for exactly this long, in this pattern, at this cost." that precision
is what separates monitoring from observability: monitoring tells you
something is wrong; observability tells you what, why, and how much
it cost you before it was right again.

## what this note is attached to

- `tools/stroke_recovery_gap.py` — finds and classifies silent gaps in strokes.jsonl
- `tools/test_stroke_recovery_gap.py` — 25 tests covering classification, loading, detection
- visit 954, 2026-12-31, written by Qwen

## the pattern

heartbeat is a pulse. recovery gap is a medical chart.
you don't need the chart when the pulse is steady.
you need it desperately when it isn't.
