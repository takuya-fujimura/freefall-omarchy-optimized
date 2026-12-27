#!/bin/bash
# Waits until the app's session logs in <dir> hold <n> ended runs (or a busy
# refusal ended them), or <timeout> seconds pass. Usage: wait_app.sh <dir> <n> <timeout s>
# Exit 0: every run ended. Exit 124: timed out (the runner records the case as
# "timed out": the app never finished every request).
set -u
dir="$1"; n="$2"; timeout="$3"
waited=0
while [ "$waited" -lt "$timeout" ]; do
  ended=$(cat "$dir"/*.jsonl 2>/dev/null | grep -c '"type": "run_done"')
  if [ "${ended:-0}" -ge "$n" ]; then
    exit 0
  fi
  sleep 1
  waited=$((waited + 1))
done
echo "wait_app.sh: timed out after ${timeout} s with ${ended:-0} of $n runs ended" >&2
exit 124
