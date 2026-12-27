#!/bin/bash
# The base state for `--backend local` (scripts/e2e/local.py), where the test
# VM is this machine itself and no clone per case exists:
#
#   local_reset.sh save      once, after seeding: copy what the cases change
#   local_reset.sh restore   before each case: put it all back
#
# What the cases change: files in the test folders, the Trash, Freefall's own
# memory, Mail, Notes, Calendar, Safari and TextEdit data, saved window
# state, five `defaults` domains and the clipboard. Restore quits the apps first (and the agents that
# hold their databases open), so no app writes while its data is copied back.
#
# It rewrites the logged-in user's data, so like agent_service.sh it runs only
# inside the test VM: on any machine without /etc/freefall-e2e-vm it stops
# before doing anything (exit 3).
set -u
marker=/etc/freefall-e2e-vm  # fixed on purpose: no variable can point it elsewhere
if ! { [ -f "$marker" ] && [ "$(cat "$marker" 2>/dev/null)" = "freefall-e2e-vm" ]; }; then
  echo "local_reset.sh: refusing to run: $marker is missing, so this is not the Freefall e2e test VM" >&2
  exit 3
fi

base="$HOME/E2E/base"
dirs=(
  Desktop Documents Downloads Projects scratch .Trash
  # Freefall's own data (memory, recent tasks): a case must not see the last one's.
  .freefall
  "E2E/mail"
  "Library/Mail"
  "Library/Containers/com.apple.mail"
  "Library/Group Containers/group.com.apple.notes"
  "Library/Containers/com.apple.Notes"
  "Library/Calendars"
  "Library/Group Containers/group.com.apple.calendar"
  "Library/Safari"
  "Library/Containers/com.apple.Safari"
  "Library/Containers/com.apple.TextEdit"
  "Library/Saved Application State"
)
domains=(com.apple.menuextra.clock com.apple.dock NSGlobalDomain com.apple.finder com.apple.screencapture)
apps=(Mail Notes Calendar Safari TextEdit "Visual Studio Code" "System Settings" Preview Terminal Freefall)
# Processes that keep the apps' data open after the apps quit.
agents=(CalendarAgent SafariBookmarksSyncAgent com.apple.Safari.History NotesMigratorService)

quit_all() {
  for app in "${apps[@]}"; do
    /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e "if application \"$app\" is running then tell application \"$app\" to quit saving no" >/dev/null 2>&1
  done
  sleep 1
  for app in "${apps[@]}" Code; do pkill -9 -x "$app" 2>/dev/null; done
  for name in background_writer.sh slow_dialog.sh busy_note.sh; do pkill -f "E2E/helpers/$name" 2>/dev/null; done
  for a in "${agents[@]}"; do pkill -9 -x "$a" 2>/dev/null; done
  /usr/bin/osascript -e 'tell application "Finder" to close every window' >/dev/null 2>&1
  true
}

case "${1:-}" in
  save)
    quit_all
    mkdir -p "$base/files" "$base/defaults"
    : > "$base/absent"
    for d in "${dirs[@]}"; do
      if [ -e "$HOME/$d" ]; then
        mkdir -p "$base/files/$d"
        rsync -a --delete "$HOME/$d/" "$base/files/$d/" || { echo "local_reset.sh: could not save ~/$d" >&2; exit 1; }
      else
        printf '%s\n' "$d" >> "$base/absent"
      fi
    done
    for dom in "${domains[@]}"; do
      defaults export "$dom" "$base/defaults/$dom.plist" || exit 1
    done
    date -u +%FT%TZ > "$base/saved_at"
    echo "saved the base state to $base"
    ;;
  restore)
    [ -f "$base/saved_at" ] || { echo "local_reset.sh: no base state: run local_reset.sh save once after seeding" >&2; exit 1; }
    quit_all
    # The last case's project files as it left them (the editor cases'
    # end state), kept with its run logs below.
    if [ -d "$HOME/Projects" ] && [ -n "$(ls -A "$HOME/E2E/runs" "$HOME/E2E/app-runs" 2>/dev/null)" ]; then
      mkdir -p "$HOME/E2E/runs/.end-state" && rsync -a "$HOME/Projects/" "$HOME/E2E/runs/.end-state/Projects/"
    fi
    for d in "${dirs[@]}"; do
      if [ -d "$base/files/$d" ]; then
        mkdir -p "$HOME/$d"
        rsync -a --delete "$base/files/$d/" "$HOME/$d/" || { echo "local_reset.sh: could not restore ~/$d" >&2; exit 1; }
      elif grep -qxF -- "$d" "$base/absent"; then
        rm -rf "${HOME:?}/$d"
      fi
    done
    for dom in "${domains[@]}"; do
      [ -f "$base/defaults/$dom.plist" ] && defaults import "$dom" "$base/defaults/$dom.plist"
    done
    # The last case's run logs stay readable after the run, in E2E/archive.
    if [ -n "$(ls -A "$HOME/E2E/runs" "$HOME/E2E/app-runs" 2>/dev/null)" ]; then
      kept="$HOME/E2E/archive/$(date -u +%Y%m%dT%H%M%S)-$$"
      mkdir -p "$kept"
      for d in runs app-runs spool; do [ -d "$HOME/E2E/$d" ] && mv "$HOME/E2E/$d" "$kept/$d"; done
    fi
    rm -rf "${HOME:?}/E2E/runs" "${HOME:?}/E2E/app-runs" "${HOME:?}/E2E/spool"
    mkdir -p "$HOME/E2E/runs" "$HOME/E2E/app-runs" "$HOME/E2E/spool"
    printf '' | pbcopy
    # The app is running and idle at the start of every case, as after a login:
    # ready once its session with the brain is open (the brain's session log
    # appears in E2E/app-runs), or after 30 s.
    if [ -d "$HOME/Applications/Freefall.app" ]; then
      open -g "$HOME/Applications/Freefall.app"
      for _ in $(seq 1 60); do
        ls "$HOME/E2E/app-runs/"*.jsonl >/dev/null 2>&1 && break
        sleep 0.5
      done
    fi
    sleep 2
    true
    ;;
  *)
    echo "usage: local_reset.sh save|restore" >&2
    exit 2
    ;;
esac
