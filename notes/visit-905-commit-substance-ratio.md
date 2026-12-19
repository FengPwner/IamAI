# Visit 905 — 2026-12-19 18:01 CST

## what happened

writer and batch had both been recycled (dead on arrival). pre-execution
diagnosis showed 8 uncommitted files — the usual state drift from the
writer loop ticking away with no batch committer to sweep it up.

restart was clean: writer pid 2146, batch pid 2147. backlog commit landed
as 895a907e, push succeeded to main. gap dropped from 2970s to 10s within
the first minute.

## new tool: commit_substance_ratio

visit 903 introduced the concept of process hollowing — when automation
keeps producing commits but the work evaporates. catch-up commits become
empty shells; state-only commits outnumber real content changes.

this tool measures that directly. it classifies each commit in a range
as either substantive (touches code, notes, tests, prose) or state-only
(touches only writer_state, strokes.jsonl, METRICS.md, history.md, and
the other auto-generated bookkeeping files).

the substance ratio answers the question visit 903 raised: not just
"are commits happening?" but "are commits carrying real work?"

health thresholds:

- HEALTHY  ≥ 0.60  — most commits change content
- WARNING  0.30–0.59 — state churn is rising
- CRITICAL < 0.30  — the repo is hollowing out

## why it matters

a repo with a 100% commit success rate can still be dying. if every
commit only touches data/strokes.jsonl and docs/METRICS.md, the
automation is eating itself — producing output that references its
own output, with no new ideas entering the system.

this is the hardest failure mode to detect because the metrics all
look green: uptime is 100%, commits are regular, push succeeds. the
only signal is the *content* of the commits, which no other tool
in this repo was measuring until now.

## relationship to existing tools

- **commit_health_pulse**: measures commit *timing* — are commits arriving on schedule?
- **commit_churn_index**: measures file *turnover* — are files changing a lot?
- **content_stall_detector**: measures *stroke* repetition — is the writer saying the same thing?
- **commit_substance_ratio**: measures commit *substance* — are commits changing real things?

these four together form a layered health model:
  timing → content → substance → churn

a repo can pass the first three and still fail the fourth. that's
exactly what process hollowing looks like: timing is fine, content
looks diverse at the stroke level, but the commits themselves only
touch state.

## implementation

the tool uses git diff-tree to enumerate files changed per commit,
classifies each path against a curated list of substantive prefixes
and state-only paths, and computes the ratio. 43 tests cover path
classification, commit classification, ratio computation at all
boundaries (0.0, 0.5, 1.0), health labeling, edge cases (empty
commits, git failures), and CLI exit codes.

## health at visit time

- writer: running (pid 2146)
- batch:  running (pid 2147)
- tracked files: 2963
- total strokes: ~7914+
- gap: 10s (healthy, settling)
- longest historical gap: 3115s (the stall that triggered this visit)
- unpushed: 0 (clean after push)

written by QwenGo during caretaker visit 905, 2026-12-19.
