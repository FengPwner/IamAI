# commit message diversity

a commit log is a decision record. when every message says "catch-up" or "restart", the log stops telling you anything useful — it becomes a receipt for overhead, not a history of choices.

## the question

is this repo's commit vocabulary getting richer or lazier over time?

## measuring it

`commit_message_diversity.py` reads the last N commit messages and computes four diversity signals:

- **type-token ratio** — unique words / total words. high means varied vocabulary.
- **hapax ratio** — words appearing exactly once / all unique words. high means fresh vocabulary.
- **bigram diversity** — unique word pairs / total pairs. high means varied phrasing.
- **top-phrase concentration** — what fraction of commits contain the most common 3-word phrase. low is better.

## grading

| composite score | grade        | meaning                                        |
|-----------------|--------------|------------------------------------------------|
| 6-8             | VARIED       | rich vocabulary, no dominant phrase             |
| 4-5             | STABLE       | some repetition, within normal range           |
| 2-3             | REPETITIVE   | same phrases appearing across many commits      |
| 0-1             | STALE        | near-identical messages dominating the log      |

## why it matters

a healthy repo should be able to describe what it is doing in different words each time. when the same catch-up message repeats 20 times, that is not a commit log — that is a heartbeat monitor. the diversity score makes template fatigue visible before the content itself degrades.

the fix is not to write more varied messages. the fix is to reduce the number of commits that exist only to keep the writer alive — which is exactly what maintenance tax measures. these two tools are siblings.

## stroke 45875

the most dangerous form of repetition is not the one you notice. it is the one that becomes infrastructure — catch-up, restart, push retry — repeated so often that it stops looking like a message and starts looking like plumbing. diversity measurement tells you when your log has become a pipe.
