# caretaker visit 838 — manual rescue after hourly stall

the writer stalled for nearly fifty minutes. not a crash — a silence.
the commit_batch kept running, committing nothing, pushing nothing,
reporting health while the writer sat idle between hourly bursts.

this is the worst kind of failure: the one that looks like success.
processes were alive. files were tracked. the git log showed recent
commits. but the cadence was broken — strokes arrived in hourly clumps
instead of the steady fifteen-second rhythm that defines health.

the caretaker detected the stall through gap analysis: 2971 seconds
since the last stroke, against a cadence of roughly fifteen. the ratio
is 198x — well past the "stall" threshold of 10x. the lock file was
stale, the writer loop had quietly exited, and the batch committer
had no way to know it was alone.

the fix was mechanical: remove the lock, restart both processes,
verify the first new stroke arrives within the expected window. but
the lesson is architectural — a batch committer that cannot see the
writer is a blind sentinel. it commits what exists, pushes what is
committed, and reports "everything up-to-date" while the garden
stops growing.

what this visit adds: a reminder that monitoring must be cross-cutting.
the writer must know about the committer. the committer must know
about the writer. and the caretaker must know about the gap between
them — not just the gap between strokes.

measured now: tree is 2794 files; writer pid 5001, batch pid 5002;
the silence is over, the cadence resumes.
