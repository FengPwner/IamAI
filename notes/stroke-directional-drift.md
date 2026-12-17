# Stroke Directional Drift

**Date:** 2026-12-17
**Module:** `iamai.stroke_directional_drift`
**Tests:** 42 passed

## Problem

Existing modules measure *timing* (cadence), *repetition* (dedup, loop
detectors), and *quality* (vitality, wellness). But none answer the
directional question: is the writing stream *intensifying* or *fading*?

A writer can produce strokes on schedule yet still be winding down —
shorter outputs, simpler vocabulary, shallower revisions. By the time
cadence degrades or a stall appears, the decay has been running for
minutes. Directional drift is a leading indicator.

## Approach

Three attribute streams are tracked per stroke:

1. **Length** — character/line count, proxy for output depth.
2. **Vocabulary richness** — type-token ratio or unique word count.
3. **Revision depth** — how much editing happened before the stroke
   was accepted (revision passes, not just final text).

For each stream:
- Compute consecutive deltas.
- Classify the recent window (default 10 deltas) as up/down/flat
  by comparing the mean delta against its range.
- Report strength as |mean| / range, clamped to [0, 1].

The composite drift score averages the signed strengths across all three
streams (with optional weights) and maps to a verdict:

| Score range     | Verdict     |
|-----------------|-------------|
| [0.5, 1.0]      | surging     |
| [0.15, 0.5)     | building    |
| (-0.15, 0.15)   | steady      |
| (-0.5, -0.15]   | fading      |
| [-1.0, -0.5]    | exhausted   |

## Observations

- Min-max normalisation inside `drift_score()` ensures streams on
  different scales (length=100s of chars, vocab=0.0–1.0 ratio, revision=
  integer passes) contribute equally without manual rescaling.
- The `classify_trend()` function uses the range of the *window's* deltas,
  not the global range. This makes it responsive to recent volatility —
  a stream that was chaotic and is now settling correctly shows lower
  strength even if the mean delta hasn't changed.
- The flat threshold (5% of range) prevents noise from being classified
  as a directional signal. A perfectly steady stream with tiny random
  variations will report "flat" rather than alternating "up"/"down".

## Design Decisions

- **Frozen dataclass** for `DriftReport` — reports are snapshots, not
  mutable state. If you need a new report, compute it again.
- **No external dependencies** — only `statistics` and `dataclasses`
  from stdlib. Keeps the module importable anywhere.
- **Weights are optional** — equal weighting is the right default for
  most cases. Weighted mode exists for caretakers who know one stream
  is more informative than others in their specific context.

## Next Steps

- Wire into the writer loop as a periodic health check alongside cadence
  and dedup — trigger an "intensifying" or "winding down" event.
- Track drift score over time as a stream in METRICS for dashboard
  visualisation.
- Combine with `stall_predictor` — a fading drift + lengthening gaps
  is a stronger stall signal than either alone.
