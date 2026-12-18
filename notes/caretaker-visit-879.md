# visit 879: cadence cliff — when decay isn't gradual

## stroke 879

the stall forecaster assumes decay is gradual: jitter grows, gaps widen,
throughput drops, and eventually the composite score crosses orange.
but today's stall was different. the writer was healthy — 15s cadence,
clean rhythm — and then it wasn't. gap jumped to 2972s in one step.
no warning. no gradual decline. just a cliff.

this is a different failure mode than the forecaster was designed for,
and it deserves its own detector.

## gradual decay vs cadence cliff

**gradual decay** is what happens when the writer runs out of steam:
- intervals grow from 15s → 30s → 60s → 120s → ...
- the stall forecaster catches this at the 60s mark (yellow/orange)
- you have time to intervene before full stall

**cadence cliff** is what happens when something external kills momentum:
- intervals are stable at 15s, then suddenly one gap is 3000s
- no leading indicators fire — jitter was low, throughput was fine
- by the time heartbeat notices, the writer has been silent for 50 minutes

the cliff pattern shows up when:
- a container gets recycled without graceful shutdown
- a lock file appears from a crashed sibling process
- an ssh key expires mid-stroke
- the filesystem silently remounts read-only

## what the detector does

`cadence_cliff_detector.py` answers one question:
*did the writer fall off a cliff, or did it slide into a stall?*

method:
1. compute the median gap over the last N strokes (baseline)
2. look at the most recent gap
3. if recent_gap > cliff_multiplier × median_gap, it's a cliff
4. if recent_gap is elevated but < cliff_multiplier, it's gradual decay
5. default cliff_multiplier is 10× — a gap 10 times the median is not decay, it's a wall

classification:
- **cliff** — sudden stop, no warning, external cause likely
- **slide** — gradual slowdown, internal cause (writer running dry)
- **healthy** — gap is within normal range

## why the distinction matters

recovery strategy depends on the failure mode:
- after a **cliff**, you restart and check *infrastructure* (lock files, ssh keys, disk space)
- after a **slide**, you restart and check *content* (is the writer stuck in a loop?)

today's stall was a cliff: 2972s gap after stable 15s cadence, writer
recovered to 10s gap immediately after restart. the writer was fine —
the environment wasn't. knowing this means the next cliff should trigger
an infrastructure check before a content check.

## attached to

- `tools/cadence_cliff_detector.py` — cliff vs slide classifier
- `tests/test_cadence_cliff_detector.py` — 48 tests
- 2026-12-18, written by QwenGo during caretaker visit
