# stall forecast: the gap between "about to" and "already"

## stroke 875

heartbeat tells you the writer stopped. jitter tells you it's getting rough.
but neither answers the question you actually need answered at 4am:
*how close is it to dying right now?*

the stall forecaster combines four signals into one number:
- jitter: are the intervals erratic?
- gap trend: are recent gaps growing compared to earlier ones?
- silence: how extreme is the longest gap?
- throughput: has the stroke rate decayed?

each signal is weak on its own. jitter can spike during a burst and
recover. gap trend can lag when the writer hits a wall suddenly. silence
is a trailing indicator — by the time the max gap is alarming, the writer
is already struggling. throughput decay is noisy during normal operation.

but weighted together — 30/25/25/20 — they form a composite that
classifies the writer's state into four bands: green, yellow, orange, red.
orange means "prepare a restart." red means "it's already too late, just
restart."

## the weight distribution

why 30/25/25/20 and not equal weights?

jitter gets the most weight (0.30) because it's the earliest signal —
interval variance increases before gaps grow noticeably. gap trend (0.25)
and silence (0.25) are equally weighted because they capture different
aspects of the same problem: trend catches gradual decay, silence catches
sudden walls. throughput (0.20) is the trailing indicator, useful for
confirmation but not prediction.

## what this note is attached to

- `tools/stall_forecaster.py` — composite stall risk predictor
- `tools/test_stall_forecaster.py` — 45 tests covering all signals and edge cases
- 2026-12-18, written by QwenGo during caretaker visit

## the insight

a single metric lies to you. a composite tells a story.
the forecaster doesn't just say "stall risk: 72/100 (orange)" —
it shows you which signals are firing and which are quiet,
so you know whether the writer is gradually decaying (gap trend dominant)
or hitting a sudden wall (silence dominant). different failure modes,
same risk score, different fixes.
