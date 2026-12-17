# stroke coherence index — visit 862

## what was added

a metric module that measures how thematically connected consecutive
strokes are. the stroke coherence index answers one question: is the
writing stream focused, flowing, scattered, or fragmented?

the approach is simple: for each pair of consecutive strokes, extract
meaningful words (lowercased, stopword-filtered, minimum 3 characters)
and compute Jaccard similarity. the mean of these pairwise similarities
becomes the coherence index.

## classifications

    FOCUSED      >= 0.6   strong thematic continuity
    FLOWING      >= 0.4   natural topic drift with connections
    SCATTERED    >= 0.2   weak connections between strokes
    FRAGMENTED   >= 0.1   very weak continuity
    INCOHERENT   <  0.1   no vocabulary overlap

## current reading (2026-12-17T22:00+08:00)

    last 100 strokes: coherence 0.0703 — INCOHERENT
    trend: stable

this is expected and healthy. the writer produces short, diverse
"thought" strokes that touch different topics each time. a low
coherence index is not a failure signal here — it means the system
is exploring broadly rather than looping on the same ideas.

the real danger is the opposite: high coherence combined with low
novelty, which would mean the writer is repeating itself in different
words. cross-reference stroke_echo_detector and stroke_novelty_decay
to distinguish healthy coherence from disguised repetition.

## how it fits

- stroke_coherence_index → are consecutive strokes connected?
- stroke_novelty_decay   → is the content getting stale?
- stroke_echo_detector   → are strokes duplicating?
- stroke_diversity       → are different kinds being produced?

a system with low coherence + high novelty is exploring.
a system with high coherence + low novelty is stuck.
a system with high coherence + high novelty is flowing with depth.

## implementation notes

51 tests covering:
  - word extraction and stopword filtering
  - Jaccard similarity boundary conditions
  - coherence index computation
  - trend detection (improving / stable / degrading)
  - per-kind coherence (same-kind consecutive pairs)
  - CLI output and JSON schema
  - remedy output

the per-kind coherence feature reveals which stroke categories maintain
internal thematic continuity. a "thought" stream with low per-kind
coherence is expected (thoughts jump); a "note" stream with low
per-kind coherence might indicate content generation problems.
