#!/bin/bash
# Sends one request of a case to the agent inside the VM, at its time, and
# (for the CLI) waits for it. Called over ssh by scripts/e2e/tart.py, once per
# request, all in the background together.
#
# Usage: run_agent.sh <runs dir> <index> <timeout s> <provider> <live|dry-run|app> <after s> <text>
#
# ssh sessions have no access to the screen, so the request goes through a
# spool folder to agent_service.sh in the GUI session (README, "The agent in
# the VM"). The send time goes to <runs dir>/request-<index>.wall (seconds
# since the epoch), so the runner can put several run logs on one clock.
set -eu
runs="$1"; index="$2"; timeout="$3"; provider="$4"; mode="$5"; after="$6"; text="$7"
spool="$HOME/E2E/spool"
mkdir -p "$spool" "$runs"
sleep "$after"
/usr/bin/perl -MTime::HiRes=time -e 'printf "%.3f\n", time' > "$runs/request-$index.wall"
id="req-$index-$$"
tmp="$spool/.$id"
{
  printf '%s\n' "$runs" "$timeout" "$provider" "$mode"
  printf '%s' "$text"
} > "$tmp"
mv "$tmp" "$spool/$id.req"
waited=0
while [ ! -e "$spool/$id.done" ]; do
  sleep 0.2
  waited=$((waited + 1))
  if [ "$waited" -gt $(((timeout + 30) * 5)) ]; then
    echo "agent service did not finish $id" >&2
    exit 1
  fi
done
cat "$spool/$id.done"
