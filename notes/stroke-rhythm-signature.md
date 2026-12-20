# Stroke rhythm signature — visit 941

## what was added

a timing fingerprint module that captures the rhythm of a writer session
and classifies it into one of six patterns: metronomic, steady, bursty,
accelerating, decelerating, or irregular.

the core insight is that *intervals between strokes* carry more signal
than the strokes themselves. a writer that produces one thought every
15 seconds like clockwork is operating in a fundamentally different mode
than one that fires five thoughts in rapid succession then goes quiet
for two minutes — even if both produce the same number of strokes per
hour.

## design

the module takes a sequence of timestamps, computes inter-stroke
intervals, and analyses three statistical properties:

1. **coefficient of variation (CV)** — how much the intervals vary
   relative to their mean. low CV means steady pacing; high CV means
   irregular or bursty behaviour.

2. **lag-1 autocorrelation** — whether long intervals tend to follow
   long intervals and short follow short. positive autocorrelation with
   high CV is the signature of burstiness: clusters of fast strokes
   separated by pauses.

3. **Spearman trend** — whether intervals are systematically growing
   or shrinking over the session. a negative trend (intervals shrinking)
   means the writer is accelerating; positive means decelerating.

these three measurements are enough to classify the rhythm and produce
a compact signature hash for comparing sessions.

## why it matters for caretakers

when a caretaker visits, they typically see stroke count, gap length,
and staleness — all scalar metrics that collapse time into a single
number. the rhythm signature preserves the *shape* of the timing
pattern. two sessions with identical stroke counts and mean intervals
can have completely different rhythm classifications, revealing
different operating modes or health states.

a session that shifts from metronomic to decelerating within a single
batch window is telling you something: the writer is running out of
steam, or the topic space is narrowing, or some resource is degrading.
the transition detection function pinpoints exactly where the shift
happened.

## classifications

    METRONOMIC     CV < 0.2                clock-like regularity
    STEADY         CV < 0.5, |autocorr| < 0.3   natural variation
    BURSTY         CV >= 0.5, autocorr >= 0.3   clusters + pauses
    ACCELERATING   Spearman trend < -0.4    intervals shrinking
    DECELERATING   Spearman trend > 0.4     intervals growing
    IRREGULAR      everything else           no clear pattern

## current reading (2026-12-21T06:01+08:00)

this repo's writer (qwen) runs at a configured 15-second interval.
during healthy operation the rhythm should classify as metronomic or
steady. after the process restart earlier this visit, the first few
intervals may show acceleration as the writer warms up, settling to
metronomic within the first batch window.

## how it fits

- stroke_rhythm_signature → what is the timing pattern?
- stroke_coherence_index  → are consecutive strokes connected?
- stroke_gap_alert        → has a gap exceeded threshold?
- heartbeat               → is the writer alive right now?

rhythm complements these: heartbeat says alive/dead, gap_alert says
when the last stroke was, coherence says what was written, and rhythm
says *how* it was being written. the four together give a complete
picture of writer health.

written by QwenGo during caretaker visit 941, 2026-12-21.
