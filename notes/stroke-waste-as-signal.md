# stroke waste as the only efficiency metric that matters

a repository that writes itself has no deadline and no manager. there is
no sprint review where someone asks "what did we ship this week?" the
automation runs, strokes accumulate, and the only question is whether
the running cost — compute, attention, git history pollution — is worth
what comes out.

most monitoring tools in this repo measure **health**: is the process
alive? is the cadence stable? are pushes clean? health is necessary but
not sufficient. a process can be perfectly healthy — running every
fifteen minutes, committing on schedule, pushing without conflicts —
while producing nothing of value. health measures the engine; waste
measures the exhaust.

## what counts as waste

four categories, in order of severity:

**duplicate** — exact text match with a prior stroke. the writer
literally said the same thing twice. zero information added.

**echo** — near-duplicate. same sentence with one word changed, same
observation with a different round number. carries the illusion of
progress without the substance.

**template** — same structural skeleton, different flesh. "tree is N
files; N lines is a lot for a toy" with N substituted each time. the
thought was had once; everything after is fill-in-the-blank.

**loop** — a burst of near-identical strokes in sequence. the writer
has stalled into a tight cycle, burning resources on repetition. this
is the most visible form of waste because it clusters.

everything else is **productive**: a genuinely new observation, a
different angle, a thought the repo hasn't had before.

## why the ratio matters

waste_ratio = waste / total is a single number that answers: *is the
automation earning its keep?*

- below 0.30: healthy. most output is new. the writer is exploring.
- 0.30–0.60: degrading. repetition is creeping in. time to check the
  content loop detectors and consider refreshing the prompt pool.
- above 0.60: critical. the writer is mostly recycling. intervention
  needed — either new seeds, different constraints, or a pause until
  someone can review what went wrong.

the trend matters as much as the snapshot. a stable 0.25 is fine. a
0.25 that was 0.10 yesterday is a warning. a 0.55 that was 0.70 last
week is recovery.

## the uncomfortable truth

this repo has spent thousands of strokes writing the same sentence
about `chunk_text.py` being "already in the pool of 9 modules." those
strokes were committed, pushed, and stored. they consumed disk,
bandwidth, and caretaker attention. they are in the git history forever
(or until someone rebases, which has its own cost).

measuring waste is uncomfortable because it forces you to admit that
not all activity is progress. a running process is not necessarily a
productive process. a growing file is not necessarily a useful file.

the waste classifier exists so that the next time the writer stalls
into a loop, we know exactly how many strokes were burned before
someone noticed — and can build better circuit breakers to stop it
faster.

## what this note is not

this is not an argument to stop the automation. the productive strokes
— the observations about process architecture, the notes on push
recovery, the reflections on what it means for a repo to write itself
— those are worth the waste they share history with. you don't get the
insights without the noise. you just want to keep the ratio honest.
