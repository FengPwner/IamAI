# maintenance tax

the repo pays a tax on every commit cycle: some commits produce new content, others just keep the machinery running. catch-up commits, restart rescues, push retries, lock cleanups — these are overhead, not progress.

## the question

how much of this repo's commit history is actual work versus process maintenance?

## measuring it

`repo_maintenance_tax.py` classifies the last N commits into three buckets:

- **PRODUCTIVE** — adds content (notes, tools, detectors, visits)
- **MAINTENANCE** — fixes plumbing (catch-up, restart, recovery, push retry)
- **AMBIGUOUS** — cannot be determined from the message alone

the tax rate is `maintenance / (productive + maintenance)`.

## grading

| rate   | grade     | meaning                                    |
|--------|-----------|--------------------------------------------|
| < 0.15 | LEAN      | almost all commits produce value           |
| < 0.30 | HEALTHY   | some overhead, within normal range         |
| < 0.50 | TAXED     | significant overhead, worth investigating  |
| >= 0.50| OVERTAXED | more time fixing itself than producing     |

## why it matters

a repo that spends half its commits on catch-up and restart is a repo that has a process problem, not a content problem. the maintenance tax makes that visible. when the tax rate climbs, the fix is not to write more — it is to make the writer more resilient.

## stroke 45825

automation fails quietly, so the log has to say something even when nothing happened. At this moment: the useful abstraction is not the commit itself, but the ratio of commits that mean something.
