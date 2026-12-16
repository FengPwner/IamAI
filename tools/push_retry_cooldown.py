#!/usr/bin/env python3
"""push_retry_cooldown.py — exponential backoff for git push retries.

When a push fails (network glitch, remote lock, divergence), retrying
immediately wastes resources and can compound the problem. This module
tracks failure timestamps per-remote and computes the next safe retry
time using exponential backoff with jitter.

Design:
    - State persisted in data/push_cooldown.json (auto-created).
    - Each failure records (remote, timestamp, error_kind).
    - Backoff formula: base * 2^(consecutive_failures - 1), capped at max_wait.
    - Jitter: ±25% of computed wait to avoid thundering-herd on shared CI.
    - A successful push resets the consecutive counter to 0.

Exit codes:
    0 — cooldown elapsed, safe to retry
    1 — still in cooldown (prints remaining seconds)
    2 — no failures recorded (always safe)

Usage:
    python3 tools/push_retry_cooldown.py                       # check default 'origin'
    python3 tools/push_retry_cooldown.py --remote upstream
    python3 tools/push_retry_cooldown.py --record-failure --error-kind network
    python3 tools/push_retry_cooldown.py --record-success       # reset counter
    python3 tools/push_retry_cooldown.py --json                 # structured output
    python3 tools/push_retry_cooldown.py --base 30 --max 600    # custom backoff params
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STATE_PATH = REPO / "data" / "push_cooldown.json"

DEFAULT_BASE = 30       # seconds
DEFAULT_MAX = 600       # 10 minutes cap
DEFAULT_JITTER = 0.25   # ±25%
VALID_ERROR_KINDS = {"network", "divergence", "lock", "auth", "timeout", "unknown"}


def load_state(path: Path) -> dict:
    """Load cooldown state from disk, returning empty dict on missing/corrupt."""
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(path: Path, state: dict) -> None:
    """Atomically write cooldown state."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _default_entry() -> dict:
    return {
        "consecutive_failures": 0,
        "last_failure": None,
        "last_success": None,
        "last_error_kind": None,
        "total_failures": 0,
        "total_successes": 0,
    }


def get_remote_entry(state: dict, remote: str) -> dict:
    """Get or create the entry for a given remote.

    If the entry exists but is missing expected keys, fill in defaults.
    """
    if remote not in state:
        state[remote] = _default_entry()
    else:
        defaults = _default_entry()
        for k, v in defaults.items():
            state[remote].setdefault(k, v)
    return state[remote]


def compute_backoff(
    consecutive: int,
    base: float = DEFAULT_BASE,
    max_wait: float = DEFAULT_MAX,
    jitter: float = DEFAULT_JITTER,
    rng: random.Random | None = None,
) -> float:
    """Compute backoff wait in seconds.

    Returns 0 when consecutive == 0 (no failures).
    Formula: min(base * 2^(consecutive-1), max_wait) with ±jitter.
    """
    if consecutive <= 0:
        return 0.0

    raw = min(base * (2 ** (consecutive - 1)), max_wait)
    r = rng or random.Random()
    jitter_range = raw * jitter
    return max(0.0, raw + r.uniform(-jitter_range, jitter_range))


def record_failure(
    state: dict,
    remote: str,
    error_kind: str = "unknown",
    now: float | None = None,
) -> dict:
    """Record a push failure and return the updated remote entry."""
    if error_kind not in VALID_ERROR_KINDS:
        error_kind = "unknown"

    entry = get_remote_entry(state, remote)
    entry["consecutive_failures"] += 1
    entry["total_failures"] += 1
    entry["last_failure"] = now or time.time()
    entry["last_error_kind"] = error_kind
    return entry


def record_success(
    state: dict,
    remote: str,
    now: float | None = None,
) -> dict:
    """Record a successful push, resetting the consecutive counter."""
    entry = get_remote_entry(state, remote)
    entry["consecutive_failures"] = 0
    entry["total_successes"] += 1
    entry["last_success"] = now or time.time()
    return entry


def check_cooldown(
    state: dict,
    remote: str,
    base: float = DEFAULT_BASE,
    max_wait: float = DEFAULT_MAX,
    jitter: float = DEFAULT_JITTER,
    now: float | None = None,
) -> dict:
    """Check whether it's safe to retry a push.

    Returns dict with:
        safe: bool
        remaining: float (seconds until safe, 0 if safe now)
        backoff: float (computed backoff window)
        consecutive: int
        last_failure: float | None
        last_error_kind: str | None
    """
    entry = get_remote_entry(state, remote)
    consecutive = entry["consecutive_failures"]

    if consecutive == 0:
        return {
            "safe": True,
            "remaining": 0.0,
            "backoff": 0.0,
            "consecutive": 0,
            "last_failure": entry.get("last_failure"),
            "last_error_kind": entry.get("last_error_kind"),
        }

    backoff = compute_backoff(consecutive, base, max_wait, jitter)
    last_fail = entry.get("last_failure") or 0
    elapsed = (now or time.time()) - last_fail
    remaining = max(0.0, backoff - elapsed)

    return {
        "safe": remaining <= 0,
        "remaining": round(remaining, 1),
        "backoff": round(backoff, 1),
        "consecutive": consecutive,
        "last_failure": entry.get("last_failure"),
        "last_error_kind": entry.get("last_error_kind"),
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Exponential backoff cooldown for git push retries."
    )
    p.add_argument("--remote", default="origin", help="Remote name (default: origin)")
    p.add_argument("--repo", type=Path, default=None, help="Repo root path")
    p.add_argument("--json", action="store_true", dest="json_output", help="JSON output")
    p.add_argument("--base", type=float, default=DEFAULT_BASE, help="Base backoff seconds")
    p.add_argument("--max", type=float, default=DEFAULT_MAX, dest="max_wait", help="Max backoff seconds")

    actions = p.add_mutually_exclusive_group()
    actions.add_argument("--record-failure", action="store_true", help="Record a push failure")
    actions.add_argument("--record-success", action="store_true", help="Record a push success")
    actions.add_argument("--check", action="store_true", default=True, help="Check cooldown (default)")

    p.add_argument("--error-kind", default="unknown", choices=sorted(VALID_ERROR_KINDS),
                   help="Error kind for --record-failure")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo = args.repo or REPO
    state_path = repo / "data" / "push_cooldown.json"
    state = load_state(state_path)

    if args.record_failure:
        entry = record_failure(state, args.remote, args.error_kind)
        save_state(state_path, state)
        result = check_cooldown(state, args.remote, args.base, args.max_wait)
        if args.json_output:
            print(json.dumps(result, indent=2))
        else:
            print(f"Recorded failure for '{args.remote}' ({args.error_kind}). "
                  f"Backoff: {result['backoff']}s, safe in: {result['remaining']}s")
        return 1

    if args.record_success:
        entry = record_success(state, args.remote)
        save_state(state_path, state)
        if args.json_output:
            print(json.dumps({"reset": True, "remote": args.remote, "total_successes": entry["total_successes"]}))
        else:
            print(f"Recorded success for '{args.remote}'. Consecutive counter reset to 0.")
        return 0

    # Default: check cooldown
    result = check_cooldown(state, args.remote, args.base, args.max_wait)

    if args.json_output:
        print(json.dumps(result, indent=2))
    elif result["consecutive"] == 0:
        print(f"No failures recorded for '{args.remote}'. Safe to push.")
    elif result["safe"]:
        print(f"Cooldown elapsed for '{args.remote}'. Safe to retry. "
              f"(was {result['consecutive']} consecutive failure(s), last: {result['last_error_kind']})")
    else:
        print(f"Still in cooldown for '{args.remote}'. "
              f"Wait {result['remaining']}s (backoff: {result['backoff']}s, "
              f"{result['consecutive']} consecutive failure(s)).")

    if result["consecutive"] == 0:
        return 2
    return 0 if result["safe"] else 1


if __name__ == "__main__":
    sys.exit(main())
