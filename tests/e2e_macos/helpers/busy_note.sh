#!/bin/bash
# Another program still acting: rewrites the whole body of a note once a
# second for SECONDS seconds (so an edit made before it finishes is lost),
# then adds END. Usage: busy_note.sh <title> <seconds>
set -eu
title="$1"
seconds="$2"
osascript -e 'on run argv' \
  -e 'tell application "Notes"' \
  -e 'if not (exists (first note whose name is (item 1 of argv))) then make new note at folder "Notes" with properties {name:(item 1 of argv), body:(item 1 of argv)}' \
  -e 'end tell' -e 'end run' "$title"
lines="<div>$title</div>"
i=1
while [ "$i" -le "$seconds" ]; do
  lines="$lines<div>line $i</div>"
  osascript -e 'on run argv' -e 'tell application "Notes" to set body of (first note whose name is (item 1 of argv)) to (item 2 of argv)' \
    -e 'end run' "$title" "$lines"
  sleep 1
  i=$((i + 1))
done
osascript -e 'on run argv' -e 'tell application "Notes" to set body of (first note whose name is (item 1 of argv)) to (item 2 of argv)' \
  -e 'end run' "$title" "$lines<div>END</div>"
