#!/bin/bash
# A dialog that is up for SECONDS seconds and then closes by itself. Writes how
# it closed to ~/E2E/dialog-result.txt: "gave up:true" when nobody pressed
# its button. Usage: slow_dialog.sh <seconds>
set -eu
seconds="$1"
mkdir -p "$HOME/E2E"
osascript -e 'on run argv' \
  -e 'tell application "System Events" to display dialog "Updating, please wait" buttons {"OK"} giving up after ((item 1 of argv) as integer)' \
  -e 'end run' "$seconds" > "$HOME/E2E/dialog-result.txt" 2>&1 || true
