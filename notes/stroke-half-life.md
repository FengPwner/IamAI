# stroke half-life: how long does an idea survive in a repo that writes itself

a stroke is a unit of thought — an observation, a reflection, a small
act of writing committed to history. every stroke introduces concepts:
words that carry meaning, phrases that frame a problem, structural
patterns that shape how the next stroke gets written.

some of those concepts propagate. a stroke about "restart cost is
invisible" might echo three strokes later as "invisible overhead
compounds," and five strokes later as "the cost trap: when overhead
ratios normalize." the original idea is still there, wearing different
clothes, doing different work.

other concepts die on arrival. a stroke about "garden grows flowers"
never references itself again. the words appear once and are forgotten.

the half-life of a stroke is the distance — measured in subsequent
strokes — at which half of its conceptual signal has decayed. it
answers a question that matters for any self-writing system: **are the
ideas accumulating, or just passing through?**


## why half-life matters more than volume

a repository can produce a thousand strokes without a single idea
surviving past the third. volume without retention is churn — the
appearance of progress without the substance. the stroke counter goes
up, the commit history grows, but the repository has no memory. each
stroke is a fresh start, a reinvention, a first draft that was never
revised.

half-life measures the opposite: conceptual persistence. a long
half-life means the repository is building on its own ideas, extending
them, arguing with them, refining them. this is what institutional
memory looks like in an automated system. the strokes don't just exist
in sequence — they exist in conversation with each other.

a short half-life is not necessarily bad. early in a repository's life,
short half-lives are expected: the system is exploring, trying out
topics, discovering what's worth writing about. the problem is when a
mature repository — one with hundreds of strokes — still has short
half-lives. that means the system has been exploring for a long time
without finding anything worth building on.


## the decay curve

concept survival is not binary. a stroke's ideas don't simply vanish at
some fixed distance; they fade gradually. the first stroke after the
original might retain 80% of its vocabulary. the fifth might retain
30%. the tenth might retain 5%. this fading pattern — the decay curve —
is more informative than the half-life number alone.

a steep initial drop followed by a long tail means the core concepts
survive but the peripheral ones don't. a gentle, linear decline means
the ideas are being steadily diluted by new topics. a curve that bumps
back up at distance 7 or 12 means something triggered a return to the
original topic — a caretaker visit, a restart event, a periodic review.

the shape of the curve tells you not just how long ideas last, but
*why* they last or don't.


## what half-life reveals about the writer

the writer is not a single mind with a single thread of thought. it is
a process that generates text from prompts, context, and the current
state of the repository. its half-life is a fingerprint of how well it
reads its own output.

a writer with persistent half-lives (≥ 8 strokes) is one that
consistently references and builds on prior work. it "reads" the
repository before writing, picking up threads and extending them. this
is the most valuable kind of automated writing — it produces coherent
bodies of thought rather than disconnected observations.

a writer with ephemeral half-lives (< 3 strokes) is one that treats
every stroke as independent. it may produce brilliant individual
observations, but they don't connect. the repository reads like a
collection of fortune cookies — each one self-contained, none building
on the last.

most writers fall in between: resonant (5–8) or transient (3–5). the
resonant writer maintains a thread for a while before moving on. the
transient writer picks up and drops topics quickly, creating a sense of
restlessness — lots of motion, little accumulation.


## the uncomfortable measurement

half-life is uncomfortable because it's honest. it doesn't measure how
much was written; it measures how much of what was written *mattered
enough to be remembered*. a repository with a low half-life is a
repository that keeps forgetting itself. and forgetting, in a
self-writing system, is a form of waste more expensive than duplicate
strokes — because at least duplicates can be detected and filtered.
forgotten ideas are invisible. they leave no trace except the absence
where a connection should have been.

the stroke_half_life tool exists to make this invisible dynamic
measurable. not so that we can optimize half-life as a number — a
writer that artificially inflates half-life by repeating the same
phrases is worse than one that genuinely explores. but so that we can
see, clearly, whether the ideas in this repository are building
something or just passing through.

a repository that remembers is a repository that grows.
a repository that forgets is a repository that starts over, forever.
