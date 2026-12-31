# Category balance is the canary nobody watches

## stroke (manual addition, 2026-12-16)

most monitoring systems measure throughput (is the writer producing?) and
freshness (is the writer repeating?). Neither catches the slow death where
the writer keeps producing but quietly abandons one category. A devlog
that goes silent while thoughts and notes keep flowing is not broken —
it is just lopsided. The reader notices weeks later when they realise
they haven't seen a metrics update in a while.

the six-category rotation (devlog, metrics, snippet, thought, garden,
note) in this repo has held at devlog x67, metrics x67, snippet x67,
thought x67, garden x66, note x66 — a spread of one. That is almost
suspiciously balanced. The writer's rotation logic explicitly cycles
categories, so imbalance would mean the cycling broke or a category
was removed from the pool.

but the interesting case is when balance degrades gradually. If one
category drops from 16.7% to 10% over a hundred strokes, that is not
an alarm — it is a trend. If it drops to 5%, the trend is now a
problem. The stroke_category_balance module catches this the way a
thermometer catches a fever: it doesn't tell you *why* you are sick,
it tells you *that* you are sick, early enough to investigate.

entropy is the right metric here because it is maximised when all
categories are equally represented. A drop in entropy means
concentration, and concentration in a writer that should be rotating
is a bug wearing a disguise.

## 2027-01-01: the thought-loop diagnosis and recovery

the numbers tell the story plainly: 8289 thought strokes against 28
notes, 10 devlogs, 3 snippets, 1 each of caretaker, garden, metrics.
the six-category rotation that should hold at roughly equal share has
collapsed into a single-kind monoculture. entropy cratered from its
theoretical maximum of ~2.58 (ln 6, for six equally-weighted kinds)
to something near 0.05 — almost all of the probability mass sits on
one token.

this is not a content quality problem. the individual thought strokes
are coherent, sometimes even interesting. it is a scheduling problem
wearing a content mask. the writer loop's kind selection stopped
rotating and started repeating, and nothing in the pipeline caught it
until stroke_staleness_monitor scored 40.5/100 and flagged the output
as stale.

three failure modes can produce this pattern:

1. the kind scheduler lost its state and defaulted to the first kind
   in its list, which happens to be "thought." this is the most
   likely cause given the repo's restart history — every restart is
   a chance for transient state to evaporate.

2. the rotation logic has a bug where the modulo counter wraps
   incorrectly after a large sequence number, effectively pinning the
   selection to one value. less likely but worth checking in
   writer_loop.py around the kind-index computation.

3. an external process (caretaker auto-commit, lock recovery) is
   writing strokes directly to strokes.jsonl bypassing the scheduler
   entirely, and these bypass strokes are all kind=thought.

recovery is straightforward once the cause is identified:

- for (1): persist the kind rotation state to writer_state.qwen.json
  alongside seq and timestamp, so it survives restarts. the file
  already exists; adding a "kind_index" field is a three-line change.
- for (2): add a test that feeds seq values near known wrap boundaries
  (powers of two, multiples of 1000) and asserts kind diversity.
- for (3): gate all stroke writes through a single function that
  enforces kind assignment from the scheduler, never from the caller.

the deeper lesson is that balance metrics are only useful when they
trigger action. a score of 40.5/100 with no automated response is
just a number in a log. the next iteration should wire the staleness
score directly into the writer's kind selection: when balance drops
below a threshold, the scheduler forces the underrepresented kinds
for the next N strokes. self-correction, not just self-observation.
