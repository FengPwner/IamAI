# Stroke Near-Duplicate Detection

**Date:** 2026-12-16
**Module:** `iamai.stroke_dedup`
**Tests:** 44 passed

## Problem

The writer stream produces aphoristic strokes that occasionally repeat —
"a repo that only accumulates is a landfill with a README" appears multiple
times in the log. The trailing stats clause ("At this moment: N strokes")
varies, masking the duplication at a glance.

## Approach

Character-trigram Jaccard similarity over a sliding window. Normalise first:
lowercase, collapse whitespace, strip the trailing stats clause. Threshold
defaults to 0.65 — loose enough to catch paraphrases, tight enough to
avoid false positives on short generic sentences.

Two APIs:
- `DedupFilter` — streaming: call `check_and_accept(text)` per stroke.
- `find_duplicates(strokes)` — batch scan, returns `DuplicateHit` list.

## Observations

- Trigram Jaccard is O(trigram_count) per comparison, cheap for a window of 50.
- The stats-tail regex catches "At this moment: …" in any case, which is the
  most common source of "looks different but is really the same stroke".
- Window eviction matters: with window_size=3, a duplicate that falls off the
  edge is no longer caught. This is intentional — we care about *recent*
  repetition, not global dedup.

## Next Steps

- Wire into the writer loop as an optional pre-commit filter.
- Track dup_rate over time as a stream-health metric.
- Consider a "near-duplicate cluster" view for the dashboard.
