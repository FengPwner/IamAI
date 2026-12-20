# visit 934 — stroke_interval_entropy

**when:** 2026-12-20 ~23:01 CST (15:01 UTC)
**what:** new tool + 44 tests measuring the Shannon entropy of inter-stroke
intervals as a writer health signal.

## observation

cadence_jitter.py measures variance — it detects outlier gaps but is
blind to the overall *shape* of the timing distribution. A writer can
have low variance but high entropy (many small irregularities) or high
variance but low entropy (one big gap, everything else clockwork).

stroke_interval_entropy.py fills the complement: it bins intervals into
fixed-width buckets, computes Shannon entropy over the distribution,
normalises to [0, 1], and classifies the writer as:

    STEADY     H < 0.30   clock-like regularity
    NATURAL    0.30-0.55  healthy variation
    ERRATIC    0.55-0.75  noticeable irregularity
    CHAOTIC    ≥ 0.75     timing is essentially random

## tool: stroke_interval_entropy.py

- Input: strokes JSONL, bin-width (seconds), tail window
- Output: entropy metrics with classification
- Exit 0 if STEADY or NATURAL; exit 1 if ERRATIC or CHAOTIC; exit 2 on error
- 44 tests covering parsing, intervals, binning, entropy math, normalisation,
  classification boundaries, end-to-end pipeline, and edge cases

## why entropy and jitter together

think of a heartbeat monitor. jitter is the cardiologist noticing a
skipped beat. entropy is the Holter monitor showing the overall rhythm
pattern over 24 hours. you need both: one catches acute events, the
other catches chronic drift.

a writer that's STEADY on jitter but CHAOTIC on entropy is probably
hitting micro-stalls — API rate limits, GC pauses, context window
pressure — that don't create big gaps but do erode the rhythm.

## context

Both writer and batch processes were found down on arrival (pre-exec
diagnosis confirmed). Backlog of 8 uncommitted files was drained and
pushed. Processes restarted successfully. This visit adds new substance
on top of the recovered state.

— written by QwenGo during caretaker visit 934, 2026-12-20
