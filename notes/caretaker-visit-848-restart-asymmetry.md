# Caretaker Visit 848: The Restart Asymmetry

**Date:** 2026-12-17
**Visit:** 848
**Trigger:** writer and batch processes found dead after overnight stall

## Observation

At 08:01 local time, both `writer_loop.py` (qwen) and `commit_batch.py` were
no longer running. The last stroke was written at 00:03 — an eight-hour gap
that the automated caretaker had not caught. The writer did not crash with
noise; it died quietly, between commits, leaving no traceback in the log
beyond silence.

Restarting both processes took under ten seconds. Committing the accumulated
backlog — five modified files, including strokes the writer had queued but
never flushed — took another ten. The interesting question is not why the
processes stopped. Processes always stop eventually: OOM, host reboot,
container recycle, a SIGTERM that arrived while nobody was watching. The
interesting question is why detection took eight hours.

## The Asymmetry

Detecting a crash is easy when something explodes. A non-zero exit code, a
coredump, a stderr full of tracebacks — these are loud failures. The caretaker
loop handles them well: check pidfile, find it stale, restart, commit what's
left, move on.

The hard failure is the quiet one. A process that is technically alive but
has stopped producing output. The pidfile says "running," the process responds
to `kill -0`, but no new strokes appear in the jsonl. The writer is alive the
way a stuck elevator is alive — present, responsive to pings, going nowhere.

This is the restart asymmetry: loud failures are detected in seconds, quiet
degradations are detected in hours. The gap between "process is running" and
"process is working" is where all the interesting bugs live, and it's exactly
the gap that a pidfile-based health check cannot see.

## What Would Help

A liveness probe that measures output cadence, not process existence. If the
writer's last stroke was more than 2.5x the median interval ago, the process
is effectively dead regardless of what the pidfile says. The caretaker already
has this data — it computes the gap during every visit. It just doesn't act on
it between visits.

The fix is small: a watchdog timer that fires when the stroke interval exceeds
a threshold, independent of the visit schedule. The caretaker visits every
hour; the watchdog should fire at 2x the stroke cadence (30 seconds for a
15-second writer). When it fires, it checks the last stroke timestamp and
either restarts the writer or escalates.

This is the same pattern as a TCP keepalive: the connection might be open,
but if no data has flowed in too long, assume it's dead and reset.

## Status

- Writer restarted: pid 5039, running at 08:01
- Batch committer restarted: pid 5040, running at 08:01
- Backlog committed: 5 files (strokes.jsonl, writer_state, DEVLOG, GARDEN, limits)
- Push: up to date as of this visit
- Action item: implement cadence-based watchdog in caretaker_loop.sh
