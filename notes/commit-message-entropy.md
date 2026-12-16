# Commit Message Entropy as Stall Early-Warning

**Date:** 2026-12-17
**Module:** `iamai.commit_message_entropy`
**Tests:** 52 passed

## Problem

The current stall detector fires on *timing* — when the gap between strokes
exceeds 2x the normal cadence, you get a STALL alert. But by that point,
you've already lost 20-30 minutes of productive output. The writer didn't
just *stop*; it was degrading for a while before the timing gap crossed
the threshold.

What if we could detect the degradation phase — the period where the writer
is still producing commits, but the *content* of those commits is becoming
repetitive, formulaic, and low-diversity?

## Approach

Shannon entropy over tokenised commit messages in a sliding window. The
stream is split into two halves: baseline (older) and current (newer).
When current entropy drops significantly below baseline, the writer is
entering a narrowing loop — even if it hasn't stalled yet.

Key design decisions:

1. **Tokenise before measuring.** Commit messages like
   "add process_resilience module with 41 tests" are split on underscores
   and stop-words removed. This means "process_resilience" becomes two
   tokens ("process", "resilience"), which matches how humans perceive
   message diversity.

2. **Relative decline, not absolute threshold.** A healthy repo might
   naturally have 6 bits of entropy; a mature one might sit at 4 bits.
   What matters isn't the absolute number — it's whether the *recent*
   window is significantly worse than the *preceding* one. This makes
   the metric self-calibrating across different repo phases.

3. **Severity bands.** Mild (15-30% decline), moderate (30-50%), severe
   (50%+). In practice, mild is "keep an eye on it"; moderate is
   "consider intervention"; severe is "the writer is definitely stuck
   in a template loop, restart now."

## Observations from the Current Incident

Looking at the commits leading up to today's stall (gap 3068s):

```
catch-up: commit pending changes before process restart
caretaker visit 844: add process_resilience module...
catch-up: commit pending changes before process restart
caretaker visit 843: add restart_smoothness module...
catch-up: hourly monitor auto-commit
```

The pattern is clear — every other commit is a catch-up. The caretaker
visits add genuine content (new modules with tests), but the catch-up
commits are pure bookkeeping. As the writer degrades, the ratio tips
further toward catch-up, and message entropy collapses.

If we'd been monitoring entropy decline during this window, we'd have
seen the signal before the timing stall fired. The entropy would have
started dropping well before the gap exceeded 2x cadence.

## Complementary to Existing Metrics

| Metric | Measures | Catches |
|--------|----------|---------|
| `commit_rhythm_entropy` | Timing gap distribution | Bursty vs periodic patterns |
| `commit_signal_to_noise` | Content vs boilerplate per commit | Individual commit quality |
| `cadence_drift` | Trend in inter-commit intervals | Gradual slowdown |
| **`commit_message_entropy`** | **Lexical diversity trend** | **Content narrowing before stall** |

These four form a layered early-warning system: message entropy degrades
first (content is narrowing), then cadence drift appears (timing slows),
then the stall detector fires (writer is silent). Each layer buys you
time to intervene before the next layer triggers.

## What's Missing

- **Historical calibration.** We don't yet know what "normal" entropy
  decline looks like across 844 visits. Need to backtest against known
  stalls to set better thresholds.
- **Integration with the caretaker.** The decline report should feed
  directly into the caretaker's decision: if entropy is declining,
  proactively restart before the stall detector fires.
- **Per-writer tracking.** Different writers (qwen, doubao, kimi) may
  have different baseline entropy profiles. A global threshold will
  miss writer-specific degradation.

## The Bigger Picture

A repository is a conversation. When the conversation starts repeating
itself — same phrases, same structures, same topics — something is wrong.
Not broken, necessarily, but narrowing. The entropy metric is just
formalising what you'd notice reading the commit log by eye: "these
messages are all starting to look the same."

The interesting question is whether this signal generalises. If a human
developer's commit messages start showing entropy decline, are they
also approaching a stall — burnout, creative block, or just a tedious
refactoring sprint? Probably yes. The metric isn't about AI writers
specifically; it's about any system that produces textual output over
time.
