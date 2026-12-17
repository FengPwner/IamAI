# caretaker visit 869

**date:** 2026-12-18  
**action:** added commit_message_diversity tool + 41 tests + note  
**context:** writer and batch processes were reclaimed; restarted via run_both.sh; catch-up committed; new content written and pushed manually

## what was added

`tools/commit_message_diversity.py` — measures lexical diversity of the last N commit messages using four signals:

- type-token ratio (unique words / total words)
- hapax ratio (words appearing exactly once / all unique words)
- bigram diversity (unique word pairs / total pairs)
- top-phrase concentration (fraction of commits containing the most common 3-gram)

composite grade: VARIED / STABLE / REPETITIVE / STALE

## what was found

against the real last-30 commits:

- type-token ratio: 43%
- hapax ratio: 66%
- bigram diversity: 71%
- top phrase: "catch commit pending" (in 37% of commits)
- grade: STABLE

the repo is stable but not varied — catch-up commits dilute the vocabulary. this is exactly what maintenance tax already measures; the diversity tool makes the same problem visible from the commit-message side.

## process status on arrival

- writer: NOT running (reclaimed)
- batch: NOT running (reclaimed)
- pending files: 8 (committed as catch-up)
- restart: clean, no lock

## process status after visit

- writer: running (pid 2065)
- batch: running (pid 2066)
- pushed: commit 221f4116..new
