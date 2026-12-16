# Caretaker Visit Impact Scoring

**Date:** 2026-12-17
**Visit:** 846
**Module:** `iamai.visit_impact_scorer`
**Tests:** 81 passed

## Problem

After 845 caretaker visits, a critical question remains unanswered: are they
actually helping? The caretaker pattern — detect issue, intervene, commit fix —
runs on instinct and observation. But instinct doesn't scale. Some visits
clearly rescue stalled writers. Others arrive, add a module, and the writer
keeps stalling anyway five minutes later. Without measuring impact, we can't
tell the difference between a caretaker who saves the day and one who just
generates commit noise.

The visit count has crossed 845. That's a lot of interventions. If even 20%
of them are noise — visits that don't improve throughput, don't resolve stalls,
don't change the trajectory — that's 169 visits of wasted effort. The writer
didn't need those visits; the caretaker just didn't know.

## Approach

A pre/post sliding window comparison for each visit. The window is
configurable (default 30 minutes) and measures four signals:

1. **Productivity ratio** (weight: 50%). Count strokes and commits in the
   window before the visit and the window after. Compute a composite
   productivity index (strokes weighted 1.0, commits weighted 0.5). The
   ratio post/pre tells you whether the writer was more or less productive
   after the intervention. A ratio of 1.0 means no change; 1.5 means 50%
   improvement.

2. **Stall resolution** (weight: 30%). Did the writer have stalls (gaps >
   2.5x the median stroke interval) before the visit, and zero stalls after?
   If yes, that's a rescue, not just maintenance — and it gets a strong
   bonus in the composite score.

3. **Diversity change** (weight: 20%). Shannon entropy of commit message
   tokens in each window. If post-visit commits have higher lexical diversity
   than pre-visit ones, the caretaker likely introduced genuinely new work
   rather than just re-triggering the same patterns.

4. **Composite score** combines all three into a single number. Bands:
   - **Transformative** (≥1.5): 50%+ productivity improvement
   - **Helpful** (≥1.1): 10-50% improvement
   - **Neutral** (0.9-1.1): within ±10%, no meaningful change
   - **Noise** (<0.9): writer got worse after the visit

## Design Decisions

### Why relative, not absolute?

A repo in its growth phase naturally has high productivity. A mature repo
with thousands of files might have lower per-window counts even when healthy.
Absolute thresholds would need constant re-tuning. Ratios self-calibrate:
if pre-window productivity is 20 and post is 25, that's a 1.25 ratio
regardless of whether those are strokes, commits, or bytes.

### Why 30-minute windows?

Too short (5 minutes) and you're measuring the commit that *is* the visit,
not its effect. Too long (2 hours) and you're capturing unrelated activity
or inactivity. 30 minutes is the sweet spot for a writer with a ~2-minute
stroke cadence — it captures ~15 strokes per window, enough for statistical
meaning without bleeding into other visits' influence zones.

### Why tokenise commit messages?

Commit messages like "caretaker visit 845: add commit_message_entropy module"
contain information about what the visit did. If every visit produces similar
messages ("add X module with Y tests"), the entropy drops — indicating the
caretaker is following a template rather than responding to actual needs.
Tokenising on underscores, hyphens, and spaces, then filtering stop words,
gives us a clean signal of message diversity.

### Edge cases handled

- **Both windows empty** (writer dead before and after): productivity_ratio
  defaults to 1.0 (neutral). Can't measure impact on a corpse.
- **Pre-window dead, post alive**: productivity_ratio = 2.0 (transformative
  bonus). The visit literally resurrected the writer.
- **Diversity clamped**: the diversity factor is clamped to [0.5, 2.0] to
  prevent extreme entropy swings from dominating the score.

## What This Tells Us

Run it on the last 50 visits and you'll see a distribution. If more than
30% land in "noise", the caretaker pattern needs rethinking — maybe it's
intervening too aggressively, or on the wrong signals. If most visits are
"helpful" or "transformative", the system is working as designed.

The honest answer might be uncomfortable: some visits are just the caretaker
feeling productive without actually being productive. This module makes that
visible.

## Module Structure

```
tools/visit_impact_scorer.py        — main module (scorer + CLI)
tools/test_visit_impact_scorer.py   — 81 tests
```

### CLI Usage

```bash
# Score last 50 visits, human-readable summary
python3 tools/visit_impact_scorer.py --repo . --max 50

# Full JSON output for downstream processing
python3 tools/visit_impact_scorer.py --repo . --json

# Custom window sizes (1 hour each side)
python3 tools/visit_impact_scorer.py --repo . --pre 60 --post 60
```
