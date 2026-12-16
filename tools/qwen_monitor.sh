#!/bin/bash
# Lightweight monitor: checks every 5 min, restarts if dead, logs anomalies.
REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG="/tmp/iamai-qwen-monitor.log"
ALERT="/tmp/iamai-qwen-alert.txt"

check_and_fix() {
  cd "$REPO" || exit 1
  
  writer_alive=false
  batch_alive=false
  
  if [ -f /tmp/iamai-writer-qwen.pid ] && kill -0 "$(cat /tmp/iamai-writer-qwen.pid)" 2>/dev/null; then
    writer_alive=true
  fi
  if [ -f /tmp/iamai-batch-qwen.pid ] && kill -0 "$(cat /tmp/iamai-batch-qwen.pid)" 2>/dev/null; then
    batch_alive=true
  fi
  
  pending=$(git status --porcelain | wc -l)
  
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] writer=$writer_alive batch=$batch_alive pending=$pending" >> "$LOG"
  
  if [ "$writer_alive" = false ] || [ "$batch_alive" = false ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] PROCESS DOWN — restarting" >> "$LOG"
    
    # Commit any backlog first
    if [ "$pending" -gt 0 ]; then
      git add -A
      git commit -m "monitor: catch-up commit before restart ($(date '+%H:%M'))" 2>/dev/null
      git push origin main 2>/dev/null
    fi
    
    bash tools/run_both.sh start >> "$LOG" 2>&1
    
    # Check if restart succeeded
    sleep 5
    if [ -f /tmp/iamai-writer-qwen.pid ] && kill -0 "$(cat /tmp/iamai-writer-qwen.pid)" 2>/dev/null; then
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] restart OK" >> "$LOG"
      echo "ALERT:$(date '+%H:%M') 进程停摆已自动重启，积压已补交" > "$ALERT"
    else
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] restart FAILED" >> "$LOG"
      echo "ALERT:$(date '+%H:%M') 进程重启失败，需要人工介入" > "$ALERT"
    fi
  fi
  
  # Alert if backlog > 20 files (batch committer should handle <=10 min worth)
  if [ "$pending" -gt 20 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] BACKLOG HIGH: $pending files" >> "$LOG"
    echo "ALERT:$(date '+%H:%M') 积压 $pending 个文件未提交" > "$ALERT"
  fi
}

echo "[$(date '+%Y-%m-%d %H:%M:%S')] monitor started" >> "$LOG"

while true; do
  check_and_fix
  sleep 300  # check every 5 minutes
done
