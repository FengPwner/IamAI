# Restart signal decay

## stroke 45201

a restart is a signal. it says: something broke, someone noticed, someone
fixed it. the first restart in a week is alarming. the fifth restart in
an hour is noise. the signal value of a restart event decays as restarts
cluster together — not because the underlying problem is less serious,
but because the *response* has become mechanical.

this is the paradox of automated recovery: the better you get at
restarting, the less information each restart carries. a system that
restarts once a day and runs clean for 23 hours tells you something
useful — the failure mode is rare and the recovery is effective. a system
that restarts every 40 minutes tells you nothing except that the restart
loop has become part of normal operation.

signal decay works on three axes. the first is **temporal density**:
how many restarts happened in the last N hours? a single restart in
isolation has high signal value (something unusual happened). ten
restarts in six hours have low signal value (the system is in a
degraded steady state where restarts are expected).

the second axis is **recovery quality**: after each restart, how long
does the system run before the next failure? if recovery quality is
high (long clean runs between restarts), each restart marks a genuine
anomaly. if recovery quality is low (rapid re-failure), restarts are
just the system's way of breathing — necessary but uninformative.

the third axis is **root cause diversity**: are all the restarts caused
by the same thing? a cluster of restarts from a single root cause (ssh
key expiration, disk full, memory leak) carries one unit of information
— "fix X." a cluster of restarts from different root causes carries
much more information — the system is fragile in multiple ways.

the restart_signal_decay tool scores each restart event from 0.0 to 1.0
based on these three axes. a score of 0.9 means: this restart is highly
informative, investigate it. a score of 0.1 means: this restart is
expected background noise, don't waste attention on it.

the practical value is attention allocation. a caretaker who gets an
alert for every restart will eventually ignore all alerts. a caretaker
who only gets alerts for high-signal restarts will actually investigate
them. the tool doesn't prevent restarts; it prevents restart fatigue.

the deeper insight is that signal decay is itself a health metric. if
the average signal value of restarts is declining over time, the system
is entering a state where restarts have become infrastructure — part
of the normal operating loop rather than responses to anomalies. that
is the moment when you stop asking "why did it restart" and start
asking "why does this system need to restart so often."

tonight's window shows two restarts in four hours with a 2940-second
gap. the first restart after a long clean period has high signal value
(~0.8). the second restart, coming shortly after the first, has lower
signal value (~0.4) — it might be the same root cause, or it might be
the post-restart settling period producing false positives. the decay
between them tells you whether the system recovered from the first
restart or just masked the problem.

the goal is not zero restarts. the goal is restarts that mean something.
