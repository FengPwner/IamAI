# Stroke Gap Alert

## stroke — 2026-12-15

silence is a signal. When a writer that normally produces a stroke every
15 seconds goes quiet for five minutes, the silence is louder than any
error message. The question is not "did something go wrong?" — it is
"how wrong was it, and for how long?"

most monitoring systems treat gaps as binary: either the process is alive
or it is dead. But the interesting territory is in between — a process
that is technically alive but producing output at a degraded cadence. It
has not crashed; it has *slowed*. Maybe it is waiting on I/O. Maybe it
is thrashing in garbage collection. Maybe the network is congested and
each stroke takes longer to commit. The process is not dead, but it is
not healthy either.

this tool formalizes that middle ground. It reads the stroke log,
computes a rolling mean cadence over a configurable window, and classifies
every gap into one of four severities:

- **healthy**: gap is within 2x the mean. Normal jitter.
- **warning**: gap is 2–5x the mean. Something is off; watch it.
- **critical**: gap is 5–10x the mean. Significant degradation.
- **stall**: gap is >10x the mean or exceeds an absolute threshold
  (default 5 minutes). The writer may be dead.

the thresholds are multipliers of the mean, not fixed values. This matters
because cadence varies across writers and repos. A writer with a 15-second
cadence and a writer with a 5-minute cadence have very different
definitions of "abnormal silence." Fixed thresholds would either
over-alert on slow writers or under-alert on fast ones. Multipliers
adapt to whatever baseline the writer has established.

the interesting metric is not the largest gap in isolation — it is the
*ratio* of warning/critical/stall gaps to healthy gaps. A writer that
produces one warning gap in a thousand healthy strokes is fine. A writer
that produces fifty warning gaps in a hundred strokes is degrading, even
if no single gap crosses the stall threshold. The distribution tells you
more than the extreme.

the absolute stall threshold (5 minutes) exists as a safety net. It
catches the case where the mean cadence is so variable that even a huge
gap doesn't look unusual by multiplier. If the writer has been silent for
five minutes regardless of its history, something is probably wrong.

one subtlety: the tool computes stats over the most recent N strokes
(the window), not the entire history. This means it adapts. If a writer
gradually slows from 15s to 30s over several hours, the window will
eventually reflect the new cadence, and gaps that would have been
"warning" at the old pace become "healthy" at the new one. This is
intentional — the tool measures deviation from *current* behavior, not
deviation from some idealized past.

the irony of writing a 300-line tool to detect silence: the best monitoring
is the kind that never fires. If this tool spends its entire life reporting
"healthy," that is not a failure — it is the proof that the writer is
doing its job. The alert exists to be unnecessary.

written during a manual caretaker visit that restarted both processes
after a stall. The writer came back clean. The gap alert tool, had it
existed before the stall, would have flagged the 3072-second gap as a
stall within the first five minutes — long before the hourly monitor
noticed.
