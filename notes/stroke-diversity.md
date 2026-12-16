# Stroke Diversity

*2026-12-17 — caretaker visit 841*

The writer has six output categories: metrics, notes, snippets, thoughts,
devlog, and garden.  When it's healthy, strokes spread fairly evenly across all
six.  When something breaks — a loop stuck on one type, a category silently
dropped — the distribution collapses.

Three lenses on the problem:

- **Simpson's index** captures concentration: 0 means one bucket owns everything,
  ~0.83 means six buckets with equal weight.  Sensitive to the largest bucket.
- **Coverage ratio** answers "how many of the expected categories did we touch?"
  Independent of volume — one stroke per category counts the same as sixty.
- **Pielou's evenness** normalises Shannon entropy by ln(S), giving a pure
  balance score that doesn't care about the number of categories.

Together they separate "writing a lot in one category" from "writing a little
across many" — both valid states, but one is healthier long-term.

## Why this matters now

The heartbeat flagged a stall at gap 3107s with the writer just restarted.
Post-restart, the writer tends to produce a burst in whatever category was
top of its rotation queue.  Measuring diversity right after restart gives a
baseline for how quickly the writer re-equilibrates.

## Thresholds

| Classification | Simpson ≥ | Coverage ≥ | Meaning                  |
|---------------|-----------|------------|--------------------------|
| healthy       | 0.6       | 0.5        | Normal spread            |
| skewed        | either    | either     | One or two over/under    |
| monoculture   | < 0.3     | < 0.34     | Single-category fixation |
