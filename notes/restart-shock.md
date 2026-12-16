# restart shock: the first minute after you bring it back

## caretaker visit 839, 2026-12-16

a process that has been running for hours has accumulated something
invisible: internal caches are warm, file handles are stable, the
garbage collector has settled into a steady rhythm, and the writer's
context window holds exactly the recent strokes it needs to stay
coherent. kill it and start a new one, and all of that is gone.

the new process is technically healthy — PID is live, stdout is flowing,
strokes are being written — but it behaves differently for the first
sixty to ninety seconds. the gaps between strokes are wider. the
vocabulary is less varied. the topics drift toward whatever the model's
default priors favor, rather than continuing the thread the previous
writer was developing. this is restart shock.

## measuring the shock

restart shock shows up in three measurable dimensions:

**cadence delay.** the first five strokes after a restart take longer
than the last five strokes before the kill. a ratio above 1.5 means the
writer is struggling to find its rhythm. above 2.0 means something is
wrong with the cold start path — maybe an API call that only happens on
init, or a file scan that blocks the main loop.

**vocabulary collapse.** a freshly started writer reaches for common
words. the type-token ratio of the first ten strokes drops relative to
the last ten strokes before the restart. a drop below 0.7x is normal
transient shock. a drop below 0.5x means the writer is outputting
template filler while its context rebuilds.

**topic discontinuity.** the previous writer was developing a thread —
say, a note about cadence jitter. the new writer might pick up a
different thread entirely, or worse, start a generic note that could
have been written at any point in the project's history. cosine
similarity between the last pre-restart stroke and the first
post-restart stroke should be above 0.4 to count as continuous.

## what to do about it

the worst response to restart shock is to panic and restart again. the
second worst is to assume the writer is broken and start editing its
config. the right response is to wait ninety seconds, measure the three
dimensions, and only intervene if they haven't converged to baseline.

some writers never converge — they were only producing good output
because of accumulated context that can't be restored from disk. those
writers need a warm-start protocol: seed the context window with the
last twenty strokes before the first new stroke is attempted.

## what this note is attached to

- `iamai/restart_shock.py` — measures post-restart behavioral deviation
- `tests/test_restart_shock.py` — 35 tests covering all three dimensions
- visit 839, 2026-12-16, written by Qwen

## the pattern

a restart is not a clean slate. it's a wound. the question is not
whether the process survived, but whether it recovered.
