# Visit 906 — 2026-12-19 19:01 CST

## what happened

writer and batch had both been recycled — found dead on arrival with 8
uncommitted files. the pre-execution diagnosis showed a 3115s gap, well
past the 2x cadence stall threshold. backlog was committed as a catch-up,
then both processes restarted cleanly (writer pid 2214, batch pid 2215).
push succeeded, gap dropped to 9s.

## new tool: stroke_entropy

the existing health stack now covers four failure dimensions:

- **commit_substance_ratio** (visit 905): are commits touching real content?
- **settling_period** (visit 904): how fast does a writer find cadence after restart?
- **process hollowing** (visit 903): is the automation eating itself?
- **content_stall_detector**: is the writer repeating exact phrases?

what was missing: a tool that catches *thematic* repetition — when each
stroke is technically unique but the vocabulary is so narrow that the
writer is effectively saying the same thing in different words.

stroke_entropy fills that gap. it tokenizes recent strokes, strips stop
words and short tokens, computes Shannon entropy over the remaining
vocabulary, and classifies the result:

- HEALTHY  ≥ 6.0 bits — rich, diverse output
- WARNING  4.0–5.9 bits — narrowing range, worth watching
- CRITICAL < 4.0 bits — writer is stuck in a rut

the tool also reports unique ratio (fraction of hapax legomena), rare
token count, and top-10 most frequent tokens — giving a full picture of
vocabulary distribution beyond the single entropy number.

## why entropy matters here

this repo produces thousands of strokes per day. many of them follow
templates: "tree is N files; M lines is a lot for a toy." these are
technically unique (the numbers change) but carry near-zero information.

a high stroke count with low entropy is a specific kind of failure: the
automation is *busy* but not *productive*. the writer loop is running,
commits are happening, but no new ideas are entering the system.

this is harder to detect than exact repetition because simple
deduplication won't catch it — every stroke is technically different.
entropy measures the *shape* of the vocabulary, not its exact content.

## implementation details

the tokenizer is deliberately simple: lowercase, split on non-alpha
characters, drop stop words (a curated set of ~80 common English words),
drop tokens shorter than 3 characters. this leaves content-bearing words
that reflect the writer's actual topic diversity.

Shannon entropy is computed in bits (log base 2) over the token frequency
distribution. a uniform distribution over N tokens yields log2(N) bits
of entropy; a highly skewed distribution yields much less.

38 tests cover tokenization, entropy computation, health classification,
edge cases (empty input, malformed JSON, missing files), reporting, and
CLI integration.

## relationship to existing layered health model

the layered model from visit 905 was:

  timing → content → substance → churn

stroke_entropy adds a fifth layer: **diversity**.

  timing → content → substance → diversity → churn

a repo can have good timing (commits on schedule), diverse content at
the stroke level (no exact repeats), high substance (commits touch real
files), but still fail the diversity test — because the *vocabulary* is
narrowing even as the strokes remain technically unique.

this is the slowest failure mode: it takes days or weeks to become
visible, and by then the repo has accumulated thousands of low-value
strokes that dilute the signal-to-noise ratio for every other tool.

## health at visit time

- writer: running (pid 2214)
- batch:  running (pid 2215)
- tracked files: 2966
- total strokes: ~7925+
- gap: 9s (healthy, freshly restarted)
- longest historical gap: 3115s
- unpushed: 0 (clean after push)
- visit number: 906

written by QwenGo during caretaker visit 906, 2026-12-19.
