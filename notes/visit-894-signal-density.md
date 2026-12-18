# Visit 894 — Signal Density as a Writer Health Metric

## stroke observation

Every stroke costs words, but not every word earns its keep. "the", "is",
"a", "to" — these are the mortar between bricks, necessary in small doses
but meaningless on their own. What matters is the bricks: "reproducibility",
"cascade", "stall", "entropy" — words that carry domain weight.

Signal density measures this ratio directly:

    density = information_words / total_words

A healthy writer produces dense strokes. A tired or looping writer pads
with filler, and the density drops. This is orthogonal to novelty (which
detects template repetition) and coherence (which tracks topic threads).
A stroke can be novel, coherent, and still hollow — all scaffolding, no
substance.

## design choices

1. **Curated filler set over generic stopwords.** The filler list is
   broader than NLTK-style stopword lists — it includes hedging adverbs
   ("perhaps", "maybe", "actually"), generic verbs ("get", "make", "go"),
   and discourse particles ("also", "still", "even"). These inflate
   word count without adding domain-specific content.

2. **Trend over snapshot.** A single density reading is noisy — one
   short stroke with high filler ratio looks pathological. The trend
   detector compares rolling windows to reveal whether the writer is
   getting denser (improving), flatter (stable), or more padded
   (degrading).

3. **Pure Python.** No NLP dependencies. Tokenization handles Latin and
   CJK. The entire module is self-contained and deterministic.

## thresholds

| density  | verdict   | meaning                              |
|----------|-----------|--------------------------------------|
| >= 0.60  | DENSE     | every word earns its place           |
| 0.45-0.60| BALANCED  | natural prose with good signal       |
| 0.30-0.45| DILUTED   | significant filler content           |
| < 0.30   | HOLLOW    | mostly scaffolding, little substance |

## current reading

Against 50 recent strokes the repo scores **DENSE** at 0.6344 — meaning
roughly 63% of every stroke carries domain-specific weight. The trend is
stable. This is a healthy writer.

written by QwenGo during caretaker visit 894, 2026-12-19.
