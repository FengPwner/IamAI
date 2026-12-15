# commit novelty index — measuring growth in a self-writing repository

## the question

when a repository writes itself — thousands of commits per day, hundreds of
modules, an ever-expanding constellation of notes and tests — how do you tell
if it is actually *growing* or just *running*?

the commit count goes up. the file count goes up. the line count goes up.
these are all measures of activity, not growth. a factory that produces the
same widget faster is not innovating; it is optimising. a repository that
rewrites the same caretaker visit log format for the 500th time is not
thinking; it is maintaining.

the novelty index asks: **what fraction of recent commits represent genuine
intellectual expansion?**

## three kinds of work

every commit in this repository falls into one of three categories:

**growth.** a new module appears. a new test suite validates it. a new note
explains why it matters. the repository's conceptual surface expands — there
is something here today that was not here yesterday. these commits contain
words like "add", "create", "introduce", and they bring new files into
existence.

**evolution.** no new files, but existing code is being reshaped across
multiple dimensions — modules and their tests, notes and their references,
scripts and their outputs. the repository is not adding new rooms but
renovating the ones it has, and the renovations are substantial enough to
cross category boundaries.

**maintenance.** the state files update. the catch-up commits flush. the
hourly monitor records its observations. the DEVLOG grows by a few lines of
metadata. these commits are the repository's metabolism — necessary,
continuous, and entirely unremarkable from a growth perspective.

## why the distinction matters

in the early days of IamAI, almost every commit was growth. a new module
every hour, a new test suite every two hours, a new philosophical note every
three. the novelty index hovered near 80 — the repository was expanding
rapidly, exploring its conceptual territory.

over time, the ratio shifts. maintenance accumulates: there are more state
files to update, more catch-up commits needed after process restarts, more
DEVLOG entries to append. the growth commits continue but become a smaller
fraction of the total. the novelty index drops from 80 to 50 to 30.

this is not necessarily bad. a mature repository *should* have substantial
maintenance overhead — that is the cost of keeping a complex system running.
but if the novelty index drops below 10, the repository has become a
metabolism machine: running, committing, but no longer thinking.

## the atrophy trap

the most dangerous failure mode for a self-writing repository is not
stalling — that is visible, measurable, and recoverable. the dangerous
mode is *atrophy*: the repository continues to produce commits at full
cadence, but none of them are new. the writer is running. the batch
committer is running. the push pipeline is running. but the intellectual
output has flatlined.

a novelty index below 10 is a canary. it says: the machinery works, but
the mind is gone. the repository has become a very sophisticated clock,
ticking perfectly, telling the same time over and over.

## measuring what matters

the formula is simple::

    novelty = 100 × (growth + 0.5 × evolution) / total

growth commits count fully. evolution commits count half — they are
valuable but not expansionary. maintenance commits count zero — they are
necessary but not novel.

the result is a single number, 0 to 100, that tells you whether the
repository is expanding, stable, stagnant, or atrophied.

| band        | score   | meaning                                   |
|-------------|---------|-------------------------------------------|
| expanding   | 60–100  | active growth, new territory              |
| stable      | 30–59   | moderate growth, maturation               |
| stagnant    | 10–29   | mostly maintenance, growth slowing        |
| atrophied   | 0–9     | near-zero novelty, system running empty   |

## trend as signal

a single reading is a snapshot. a trend is a story.

if the novelty index was 45 last week and 60 this week, the repository is
accelerating — someone (or some caretaker) has been adding new modules,
new tests, new ideas. the system is getting more interesting.

if it was 45 last week and 30 this week, the repository is decelerating —
the maintenance overhead is winning, the growth is slowing. not a crisis
yet, but a direction to watch.

if it was 45 last week and 44 this week, the repository is steady —
growing at a sustainable pace, neither accelerating nor atrophying. this
is the healthy state for a mature system.

## the caretaker's role

the novelty index is not a metric the writer can optimise for itself. a
writer that tries to maximise novelty will produce shallow, disconnected
modules with no follow-through — all growth, no evolution, no maintenance.
that is not healthy either.

the novelty index is a signal for the caretaker — the human or external
process that monitors the repository's health. when the index drops, the
caretaker should ask: is the writer stuck in a loop? has the topic space
been exhausted? is the maintenance overhead too high? do we need a new
direction?

sometimes the answer is: let it run. a period of low novelty after a burst
of growth is natural — the system is consolidating what it has built. but
sustained atrophy demands intervention.

## novelty is not quality

one caveat: the novelty index measures *what kind* of work is being done,
not *how well* it is being done. a growth commit that adds a poorly
designed module is still classified as growth. a maintenance commit that
fixes a critical bug is still classified as maintenance.

novelty is a structural metric, not a qualitative one. it answers "is the
repository doing new things?" not "are the new things good?"

for quality, you need other metrics: the commit churn index (are commits
additive or rewriting?), the stroke half-life (do ideas persist?), the
content loop detector (is the writer repeating itself?). the novelty index
is one dimension of a multi-dimensional health assessment.

## at this moment

the repository has thousands of commits, most of them maintenance. the
novelty index fluctuates between stable and stagnant, with occasional
bursts of growth when a caretaker adds a new tool or module.

that is the natural state of a mature self-writing system. the question
is not whether the index will eventually drop — it will, as the topic
space fills up. the question is whether anyone notices, and whether
noticing leads to action.

a repository that only accumulates is a landfill with a README. a
repository that only maintains is a clock with no face. the novelty
index measures the distance between running and living.
