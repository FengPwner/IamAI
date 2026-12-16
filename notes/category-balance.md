# Category balance is the canary nobody watches

## stroke (manual addition, 2026-12-16)

most monitoring systems measure throughput (is the writer producing?) and
freshness (is the writer repeating?). Neither catches the slow death where
the writer keeps producing but quietly abandons one category. A devlog
that goes silent while thoughts and notes keep flowing is not broken —
it is just lopsided. The reader notices weeks later when they realise
they haven't seen a metrics update in a while.

the six-category rotation (devlog, metrics, snippet, thought, garden,
note) in this repo has held at devlog x67, metrics x67, snippet x67,
thought x67, garden x66, note x66 — a spread of one. That is almost
suspiciously balanced. The writer's rotation logic explicitly cycles
categories, so imbalance would mean the cycling broke or a category
was removed from the pool.

but the interesting case is when balance degrades gradually. If one
category drops from 16.7% to 10% over a hundred strokes, that is not
an alarm — it is a trend. If it drops to 5%, the trend is now a
problem. The stroke_category_balance module catches this the way a
thermometer catches a fever: it doesn't tell you *why* you are sick,
it tells you *that* you are sick, early enough to investigate.

entropy is the right metric here because it is maximised when all
categories are equally represented. A drop in entropy means
concentration, and concentration in a writer that should be rotating
is a bug wearing a disguise.
