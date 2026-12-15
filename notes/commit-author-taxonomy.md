# Commit taxonomy: who is actually writing

## stroke 45101

a commit log tells you what changed. it does not tell you who changed it —
not the git author field, which can be forged or defaulted, but the
*process persona* that produced the change. in an automated repository,
understanding the shape of authorship is more revealing than any single
commit's content.

this repo has four distinct commit personas, and they tell a story:

**the writer** produces content strokes — guoban notes, qwen thoughts,
devlog entries, garden observations. these are the point of the system.
when the writer ratio drops below 15%, the repo is running but not
writing. it is infrastructure maintaining infrastructure.

**the automation** produces batch commits — "catch-up: hourly monitor
auto-commit" appears dozens of times in the log, each one flushing
uncommitted changes to keep the working tree clean. this is necessary
work, but it is overhead. when automation commits outnumber writer
commits, the system is spending more energy maintaining itself than
producing value.

**the caretaker** adds tools, tests, and features — "add stroke gap
alert tool with tests and silence-as-signal note." these commits are
human-initiated improvements that make the system better at its job.
a healthy repo has occasional caretaker commits; a struggling repo has
constant caretaker commits because someone keeps trying to fix it.

**recovery** appears at restart boundaries — "catch-up: commit pending
changes before process restart." these are the scars of failure. each
recovery commit marks a moment when the automated process died and had
to be restarted. a few recovery commits are normal; a cluster of them
signals instability.

the insight is that the *ratio* between these personas is a health
indicator that no single metric captures. a balanced repo might show
30% writer, 40% automation, 20% caretaker, 5% recovery, 5% merge.
this means the writer is producing, the batch committer is doing its
job, new tools are being added at a sustainable pace, and restarts are
infrequent.

a struggling repo might show 5% writer, 60% automation, 25% caretaker,
10% recovery. the writer is barely producing anything. the batch
committer is running constantly but there is nothing to commit. the
caretaker keeps adding new monitoring tools to detect why the writer
isn't working. and every few hours, the process dies and has to be
recovered.

the taxonomy also reveals temporal patterns. in a healthy overnight
period, you see only automation commits (the batch committer flushing
whatever the writer produced before sleep). in a healthy active period,
writer commits dominate with occasional automation interleaved. in a
stall, you see a burst of recovery commits followed by a long stretch
of automation with no writer commits — the caretaker restarted the
process but the writer hasn't recovered.

what makes this useful is that it operates at the *process* level, not
the content level. content-level tools (stroke_text_richness, content
_loop_detector) check whether the writing is good. taxonomy checks
whether the *system that produces writing* is healthy. you can have
excellent content quality in a dying system — the last few strokes
before a crash are often the best, because the writer hasn't degraded
yet. taxonomy catches the moment when the system transitions from
"producing" to "struggling" before content quality has time to decline.

tonight's restart produced two recovery commits out of fifty — a 4%
recovery signal. that is within normal range. the writer ratio at 30%
is healthy. the automation burden at 44% is expected for a system that
commits every ten minutes while the writer produces every fifteen
seconds. the caretaker load at 20% reflects this tool being added
right now.

the verdict is: balanced. not because everything is perfect, but
because the proportions are what you would expect from a system that
is working as designed — including the designed imperfections of
needing occasional restarts and constant batch flushing.

the goal is not zero overhead. the goal is overhead that you can see,
measure, and decide to accept.
