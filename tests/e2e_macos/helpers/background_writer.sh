#!/bin/bash
# Another program still acting: appends "line N" to a file once a second for
# SECONDS seconds, then DONE. Started by the `spawn` step in the VM.
# Usage: background_writer.sh <path under $HOME> <seconds>
set -eu
path="$HOME/$1"
seconds="$2"
mkdir -p "$(dirname "$path")"
: > "$path"
i=1
while [ "$i" -le "$seconds" ]; do
  printf 'line %s\n' "$i" >> "$path"
  sleep 1
  i=$((i + 1))
done
printf 'DONE\n' >> "$path"
