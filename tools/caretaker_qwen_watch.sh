#!/usr/bin/env bash
# caretaker_qwen_watch.sh — 10-minute health check loop
# Only writes to alert file when something is wrong.
set -euo pipefail

REPO="/root/userdata/workspace/IamAI"
ALERT_FILE="$REPO/data/caretaker_alert.txt"
WRITER_PID_PATTERN="writer_loop.py --writer qwen"
BATCH_PID_PATTERN="commit_batch.py --watch --writer qwen"

check_health() {
    local writer_alive=false
    local batch_alive=false
    local pending=0
    local issues=()

    # Check writer process
    if pgrep -f "$WRITER_PID_PATTERN" > /dev/null 2>&1; then
        writer_alive=true
    fi

    # Check batch process
    if pgrep -f "$BATCH_PID_PATTERN" > /dev/null 2>&1; then
        batch_alive=true
    fi

    # Check uncommitted files
    cd "$REPO"
    pending=$(git status --porcelain 2>/dev/null | wc -l)

    # Build issues list
    if [ "$writer_alive" = false ]; then
        issues+=("WRITER_DEAD")
    fi
    if [ "$batch_alive" = false ]; then
        issues+=("BATCH_DEAD")
    fi
    if [ "$pending" -gt 20 ]; then
        issues+=("BACKLOG_HIGH: $pending files")
    fi

    if [ ${#issues[@]} -gt 0 ]; then
        local msg="$(date -Iseconds) ALERT: ${issues[*]}"
        echo "$msg" > "$ALERT_FILE"
        echo "$msg"
    else
        # Clear alert file if everything is fine
        echo "$(date -Iseconds) OK: writer=$writer_alive batch=$batch_alive pending=$pending" > "$ALERT_FILE"
    fi
}

echo "[$(date -Iseconds)] caretaker watch started, checking every 600s"
while true; do
    check_health
    sleep 600
done
