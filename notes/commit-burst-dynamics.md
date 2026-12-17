# Commit burst dynamics

## stroke 420

silence gets attention. bursts get ignored. that is a mistake.

when the writer comes back from a stall — process reclaimed, disk full,
network hiccup — it does not always resume at its normal cadence. sometimes
it fires a rapid sequence of strokes: draining a backlog, compensating for
lost time, or simply warming up before settling. this is a burst, and it
tells you something about the recovery that the stall duration alone cannot.

a healthy writer does not burst. it writes at a steady 15-second cadence,
plus or minus a few seconds of jitter. when a burst appears, it means
something interrupted the flow and the system is compensating. one burst
after a long stall is normal — the system noticed the gap and caught up.
repeated bursts mean the system is cycling: stall, burst, stall, burst.
that pattern is more fragile than steady writing, even if the total
output is the same.

the burst index measures what fraction of recent strokes fall inside a
detected burst window. below 10%, the writer is healthy — occasional
fluctuations, nothing structural. between 10% and 30%, it is cycling —
the stall/recover loop is starting to dominate. above 30%, it is looping —
more strokes happen in bursts than in steady state, which means the
system spends more time recovering than writing.

the intensity matters too. a mild burst (intervals at 50-75% of median)
is just the writer warming up. a moderate burst (25-50%) means it is
actively compensating. an intense burst (<25%) means rapid-fire catch-up —
the system is trying to make up for significant lost time in a very short
window. intense bursts after long stalls are expected; intense bursts
after short stalls suggest the cadence itself is unstable.

the trend is the most useful signal. if bursts are becoming more frequent
over time (increasing trend), the system is degrading — something is
causing more interruptions, and the recovery cycles are piling up. if
bursts are stable, the system has found an equilibrium (not great, but
not getting worse). if bursts are decreasing, whatever was causing
interruptions is resolving.

this module complements the stall detector and recovery velocity module.
the stall detector says "something stopped." recovery velocity says "how
fast did it come back." burst detection says "what did the recovery look
like, and is this pattern healthy." three measurements, one picture.

the relationship between burst index and system health is not obvious
until you see the cycling pattern. a writer that produces 400 strokes
with 5% in bursts looks the same as one with 30% in bursts — both hit
the same number. but the first one wrote steadily with one catch-up
event; the second one spent a third of its time compensating for
interruptions. the output is identical. the fragility is not.
