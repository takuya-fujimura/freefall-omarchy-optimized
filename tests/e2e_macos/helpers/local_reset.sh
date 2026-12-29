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
apps=(Mail Notes Calendar Safari TextEdit "Visual Studio Code" "System Settings" Preview Terminal Freefall
  Calculator Numbers "Google Chrome" Maps Blender)
# Processes that keep the apps' data open after the apps quit.
agents=(CalendarAgent SafariBookmarksSyncAgent com.apple.Safari.History NotesMigratorService)
# calaccessd is macOS 26's calendar daemon (CalendarAgent before it): a restore
# under it makes it abort on a SQLite I/O error, and Calendar then hangs waiting
# for it. It is not killed: launchd throttles its respawn exponentially, so after
# a few resets with a kill -9 each, Calendar opened with no window and waited
# minutes for it (macOS 26.6.2: calendar-003 to 010 failed in setup, launchd
# showing "spawn scheduled" after 22 runs). It is booted out of launchd
# before the copy (it cannot respawn mid-restore) and bootstrapped after, which
# also resets the throttle.
calaccessd_plist=/System/Library/LaunchAgents/com.apple.calaccessd.plist
calaccessd_job="gui/$(id -u)/com.apple.calaccessd"

calaccessd_stop() {
  [ -f "$calaccessd_plist" ] || return 0
  /usr/bin/perl -e 'alarm 15; exec @ARGV' launchctl bootout "$calaccessd_job" >/dev/null 2>&1
  pkill -9 -x calaccessd 2>/dev/null
  true
}

calaccessd_start() {
  [ -f "$calaccessd_plist" ] || return 0
  launchctl print "$calaccessd_job" >/dev/null 2>&1 ||
    /usr/bin/perl -e 'alarm 15; exec @ARGV' launchctl bootstrap "gui/$(id -u)" "$calaccessd_plist" >/dev/null 2>&1
  true
}

# The keys a defaults domain has now and its base plist does not, one per line.
EXTRA_KEYS_PY='
import plistlib, subprocess, sys
now = plistlib.loads(subprocess.run(["defaults", "export", sys.argv[1], "-"], capture_output=True).stdout or b"<plist><dict/></plist>")
base = plistlib.load(open(sys.argv[2], "rb"))
print("\n".join(k for k in now if k not in base and " " not in k))
'

# VS Code reopens its last session's windows and unsaved files, so a case's
# start state could already hold the file the case asks for (editor-002 passed
# at its start): set window.restoreWindows to none in its user settings (kept
# if unreadable), and its backups go (below).
CODE_NO_RESTORE_PY='
import json, os, sys
path = sys.argv[1]
try:
    cur = json.load(open(path)) if os.path.exists(path) else {}
except ValueError:
    sys.exit(0)
if cur.get("window.restoreWindows") != "none":
    cur["window.restoreWindows"] = "none"
    json.dump(cur, open(path, "w"), indent=2)
'

# VS Code: a failed editor case leaves the typed request unsaved in the file it
# had open, so its quit stops at the "Do you want to save" sheet (a test Mac,
# 27 Dec), and a kill by process name can miss it (its executable is not
# always named Code). It is killed by its bundle path, which saves nothing,
# as the sheet's Don't Save would; its hot-exit backups go in the restore.
code_exe='/Visual Studio Code[.]app/Contents/MacOS/'  # [.]: never matches this shell

code_gone() {
  for _ in $(seq 1 20); do
    pgrep -f "$code_exe" >/dev/null || return 0
    sleep 0.25
  done
  echo "local_reset.sh: VS Code is still running after the quit" >&2
  return 1
}

quit_all() {
  for app in "${apps[@]}"; do
    /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e "if application \"$app\" is running then tell application \"$app\" to quit saving no" >/dev/null 2>&1
  done
  sleep 1
  for app in "${apps[@]}" Code; do pkill -9 -x "$app" 2>/dev/null; done
  others_quit
  pkill -9 -f "$code_exe" 2>/dev/null
  for name in background_writer.sh slow_dialog.sh busy_note.sh; do pkill -f "E2E/helpers/$name" 2>/dev/null; done
  for a in "${agents[@]}"; do pkill -9 -x "$a" 2>/dev/null; done
  calaccessd_stop
  /usr/bin/osascript -e 'tell application "Finder" to close every window' >/dev/null 2>&1
  finder_no_sheet
  banners_close
  true
}

# Notification banners left on screen (an alert banner stays until closed):
# 26 Dec, a test Mac had "Mail Password Required" and a Chrome alert up through
# every case. They are closed here (helpers/banners.py --close); scripts/e2e/
# local.py checks after the reset that none is left. Do Not Disturb, on for the
# run (helpers/focus.py), keeps new ones from showing.
banners_close() {
  local py="$HOME/freefall/.venv/bin/python"
  [ -x "$py" ] || return 0
  /usr/bin/perl -e 'alarm 20; exec @ARGV' "$py" "$(dirname "$0")/banners.py" --close >/dev/null 2>&1
  true
}

# Only the base apps run at a case start: Finder, and Freefall, which the
# restore opens again (an agent app, not listed as foreground anyway). Every
# other foreground app a case can open quits too, by its process name:
# Google Chrome (real-031), Photos, Stickies, Calculator, Reminders and the
# rest. On 26 Dec, a Chrome window real-031 opened was still in front at the
# next cases' start on the Chrome Mac, and Reminders and Safari ran on an idle
# box. Python is never quit, so that the suite itself is safe if it shows as a
# foreground process. Problem Reporter is listed too: it is background only,
# but its "Notes quit unexpectedly" dialog stayed on screen on a test Mac from
# 13:08Z on 26 Dec into every later case. scripts/e2e/local.py checks after
# the reset that no other such app runs, and fails the case as harness if one does.
foreground_apps() {
  /usr/bin/perl -e 'alarm 10; exec @ARGV' /usr/bin/osascript -e 'set text item delimiters to linefeed' \
    -e 'tell application "System Events" to set n to name of every process whose background only is false or name is "Problem Reporter"' \
    -e 'return n as text' 2>/dev/null
}

is_base_app() {
  case "$1" in "" | Finder | Freefall | Python | python* | Python*) return 0 ;; esac
  return 1
}

others_quit() {
  local n
  foreground_apps | while IFS= read -r n; do
    is_base_app "$n" && continue
    /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e "tell application \"$n\" to quit saving no" >/dev/null 2>&1
  done
  sleep 1
  foreground_apps | while IFS= read -r n; do
    is_base_app "$n" || pkill -9 -x "$n" 2>/dev/null
  done
  true
}

# The screenshot UI: settings-005 (Shift-Cmd-5) can leave the Screenshot
# toolbar or the floating thumbnail of a new screenshot on screen, and the
# next case's typed request went into it, not into Freefall's ask field
# (27 Dec: real-001 never started right after settings-005, in every block of
# a test run). The thumbnail is turned off for the run (after the defaults
# import, which puts the base's screencapture keys back) and screencaptureui,
# which draws the toolbar and the thumbnail, is quit.
screenshot_ui_gone() {
  defaults write com.apple.screencapture show-thumbnail -bool false
  pkill -x screencaptureui 2>/dev/null
  for _ in $(seq 1 20); do
    pgrep -x screencaptureui >/dev/null || return 0
    sleep 0.25
  done
  pkill -9 -x screencaptureui 2>/dev/null
  true
}

# Finder's Go to Folder sheet (cmd+shift+G) is modal to its window: "close every
# window" leaves that window and its sheet open, and the next case starts with
# the sheet's text field focused (26 Dec: finder-003 left it open, and
# finder-004, safari-005, safari-008 and real-014 all started typing into it).
# A Finder window still open after the close is one held by a sheet: Finder
# is quit (that closes the sheet) and opened again with no window.
# scripts/e2e/local.py checks after the reset that no sheet is left
# (helpers/finder_sheet.py), and fails the case as harness if one is.
finder_no_sheet() {
  local n
  n=$(/usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to count Finder windows' 2>/dev/null)
  [ "${n:-0}" = 0 ] && return 0
  /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to quit' >/dev/null 2>&1
  for _ in $(seq 1 20); do pgrep -x Finder >/dev/null || break; sleep 0.25; done
  pgrep -x Finder >/dev/null && pkill -9 -x Finder
  open -g -a Finder
  for _ in $(seq 1 20); do pgrep -x Finder >/dev/null && break; sleep 0.25; done
  sleep 1
  # Opened again, Finder can show a new window by itself (Recents, its default).
  /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to close every window' >/dev/null 2>&1
  echo "local_reset.sh: Finder had $n window(s) left after closing every window (a sheet held them): quit and opened again" >&2
  true
}

# No Finder window at a case start: 26 Dec, a test Mac had "Downloads" and
# "Recents" open after a reset (Finder opened again shows Recents by itself).
# Run last, after Freefall is open again: close every window, a few times
# since a window can appear late, and quit Finder if one still holds.
# scripts/e2e/local.py fails the case as harness if any Finder window is open.
# A Finder text field still focused once its windows are closed: Finder is quit
# and opened again, which drops the field. 26 Dec, a bisect leg: after
# real-045-hidden-files pressed cmd+shift+period six times, every later reset
# left a focused Finder AXTextField, and the 78 cases after it failed as
# harness at the start (scripts/e2e/local.py check_finder_after_reset).
finder_unfocused() {
  local py="$HOME/freefall/.venv/bin/python" state
  [ -x "$py" ] || return 0
  state=$(/usr/bin/perl -e 'alarm 15; exec @ARGV' "$py" "$(dirname "$0")/finder_sheet.py" 2>/dev/null | tail -n 1)
  case "$state" in *'"focus": "AXTextField"'* | *'"focus": "AXTextArea"'*) ;; *) return 0 ;; esac
  /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to quit' >/dev/null 2>&1
  for _ in $(seq 1 20); do pgrep -x Finder >/dev/null || break; sleep 0.25; done
  pgrep -x Finder >/dev/null && pkill -9 -x Finder
  open -g -a Finder
  for _ in $(seq 1 20); do pgrep -x Finder >/dev/null && break; sleep 0.25; done
  sleep 1
  /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to close every window' >/dev/null 2>&1
  echo "local_reset.sh: a Finder text field was focused after the reset: quit Finder and opened it again" >&2
  true
}

finder_closed() {
  local n
  for _ in 1 2 3; do
    /usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to close every window' >/dev/null 2>&1
    sleep 0.5
    n=$(/usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e 'tell application "Finder" to count Finder windows' 2>/dev/null)
    [ "${n:-0}" = 0 ] && return 0
  done
  finder_no_sheet
  true
}

# Freefall's own data at a case start, as on a fresh install: no Recent list
# (Application Support/Freefall/history.json) and no memory (~/.freefall/
# memory.json, sent to the model with each request). 26 Dec, a test Mac held a
# 233 KB history and a memory of earlier cases' tasks. Freefall is quit by
# now (quit_all) and reads both at its launch. Its settings, brain.json and
# keys stay. The pointer goes to a fixed spot (helpers/case_start.py --park):
# it places the pill and picks the screen the command box opens on.
# scripts/e2e/local.py checks all three after the reset.
freefall_fresh() {
  rm -f "$HOME/Library/Application Support/Freefall/history.json" "$HOME/.freefall/memory.json"
  pointer_park
}

pointer_park() {
  local py="$HOME/freefall/.venv/bin/python"
  [ -x "$py" ] || return 0
  /usr/bin/perl -e 'alarm 10; exec @ARGV' "$py" "$(dirname "$0")/case_start.py" --park >/dev/null 2>&1
  true
}

# Calculator (macOS 26) keeps its last input, result and expression in its
# preferences (RestoreInputValue, LastResultValue, and on macOS 26.6.2
# RestoreResultValue) and its history in its store, and shows them at the
# next launch: real-002, 003 and 072 started on the last run's "...+2,262+4"
# and never showed the number alone. Every case starts at 0 with no history,
# as on a fresh install. The base never saved this container, so it is
# cleared here rather than copied back. Deleting the first two left
# RestoreResultValue "6×3", and Calculator reopened on 6×3 = 18 (real-002 in
# the gate comparison runs; reproduced on a test Mac, 27 Dec): every Restore* and
# LastResult* key goes, and none may be left after (quit_all has killed
# Calculator, so nothing writes them again before the next launch).
calculator_keys() {
  defaults read com.apple.calculator 2>/dev/null | sed -nE 's/^ *((Restore|LastResult)[A-Za-z]*) = .*/\1/p'
}

calculator_fresh() {
  local key left
  for key in RestoreInputValue RestoreResultValue LastResultValue $(calculator_keys); do
    defaults delete com.apple.calculator "$key" >/dev/null 2>&1
  done
  rm -f "$HOME/Library/Containers/com.apple.calculator/Data/Library/Application Support/default.store"*
  left=$(calculator_keys | tr '\n' ' ')
  if [ -n "$left" ]; then
    echo "local_reset.sh: Calculator still keeps ${left% } after the reset" >&2
    return 1
  fi
  true
}

# Safari's "Allow JavaScript from Apple Events" (Develop settings) is on at
# every case start, on every box: the web_probe checks read the page with
# do JavaScript, which fails with it off. 26 Dec it was off on one test Mac and on
# on another, so the same case could pass on one box and not the other.
# Safari is quit by now (quit_all); it reads the setting at its launch.
# scripts/e2e/local.py checks it before each web case (helpers/web_probe.py).
safari_js_on() {
  defaults write com.apple.Safari AllowJavaScriptFromAppleEvents -bool true >/dev/null 2>&1
  true
}

# The test Mail account's IMAP server (dovecot on 127.0.0.1:143, run from
# ~/E2E/dovecot) keeps its mail in a Maildir: mail_home and mail_path in
# ~/E2E/dovecot/dovecot.conf, ~/E2E/maildir/Maildir on the test Macs. That is
# outside the dirs copied back above, so a draft one run saved there stayed,
# and Mail could sync it back during a later run's 40 s draft check: a run
# that did nothing passed (mail-002, 003, 014, multi-006). Every case starts
# with the server's Drafts empty (Mail has quit, so it cannot save one
# meanwhile; dovecot sees the files gone at its next look at the Maildir).
server_drafts_clear() {
  local conf="$HOME/E2E/dovecot/dovecot.conf" home path md sub left
  home=$(sed -n 's/^[[:space:]]*mail_home[[:space:]]*=[[:space:]]*//p' "$conf" 2>/dev/null | head -n 1)
  path=$(sed -n 's/^[[:space:]]*mail_path[[:space:]]*=[[:space:]]*//p' "$conf" 2>/dev/null | head -n 1)
  home=${home:-$HOME/E2E/maildir}
  path=${path:-~/Maildir}
  case $path in "~/"*) md="$home/${path#\~/}" ;; *) md=$path ;; esac
  [ -d "$md/.Drafts" ] || return 0
  for sub in cur new tmp; do
    [ -d "$md/.Drafts/$sub" ] && find "$md/.Drafts/$sub" -type f -delete
  done
  left=$(find "$md/.Drafts/cur" "$md/.Drafts/new" "$md/.Drafts/tmp" -type f 2>/dev/null | wc -l | tr -d ' ')
  if [ "$left" != 0 ]; then
    echo "local_reset.sh: $left drafts still on the test mail server in $md/.Drafts" >&2
    return 1
  fi
  return 0
}

case "${1:-}" in
  save)
    quit_all
    safari_js_on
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
    calaccessd_start
    date -u +%FT%TZ > "$base/saved_at"
    echo "saved the base state to $base"
    ;;
  restore)
    [ -f "$base/saved_at" ] || { echo "local_reset.sh: no base state: run local_reset.sh save once after seeding" >&2; exit 1; }
    quit_all
    code_gone || exit 1
    server_drafts_clear || exit 1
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
      [ -f "$base/defaults/$dom.plist" ] || continue
      # import adds and overwrites keys but keeps one the base does not have
      # (Dark mode left set by settings-002 passed the next run's start check):
      # delete those first.
      for key in $(/usr/bin/python3 -c "$EXTRA_KEYS_PY" "$dom" "$base/defaults/$dom.plist"); do
        defaults delete "$dom" "$key" 2>/dev/null
      done
      defaults import "$dom" "$base/defaults/$dom.plist"
    done
    screenshot_ui_gone
    # The Dock, Finder, the menu bar clock and the appearance keep what they
    # read at launch: the screen showed the last case's goal (Dock on the
    # left, dark mode) while the files said the base. Restart them, set the
    # appearance, read it all back; a mismatch fails the reset.
    bash "$HOME/E2E/helpers/live_defaults.sh" all || exit 1
    code_user="$HOME/Library/Application Support/Code/User"
    [ -d "$code_user" ] && /usr/bin/python3 -c "$CODE_NO_RESTORE_PY" "$code_user/settings.json"
    # Unsaved files an earlier case left: VS Code restores them into its empty
    # window whatever restoreWindows says (main.py was open at editor-002's start).
    rm -rf "${HOME:?}/Library/Application Support/Code/Backups"
    # The editor cases' file as the seed wrote it: a failed case's typed text
    # was never saved, and nothing may write it back.
    cfg="Projects/hello/config.json"
    if [ -f "$base/files/$cfg" ] && ! cmp -s "$base/files/$cfg" "$HOME/$cfg"; then
      echo "local_reset.sh: ~/$cfg differs from the base after the restore" >&2
      exit 1
    fi
    calculator_fresh || exit 1
    safari_js_on
    calaccessd_start
    # The last case's run logs stay readable after the run, in E2E/archive.
    if [ -n "$(ls -A "$HOME/E2E/runs" "$HOME/E2E/app-runs" 2>/dev/null)" ]; then
      kept="$HOME/E2E/archive/$(date -u +%Y%m%dT%H%M%S)-$$"
      mkdir -p "$kept"
      for d in runs app-runs spool; do [ -d "$HOME/E2E/$d" ] && mv "$HOME/E2E/$d" "$kept/$d"; done
    fi
    rm -rf "${HOME:?}/E2E/runs" "${HOME:?}/E2E/app-runs" "${HOME:?}/E2E/spool"
    mkdir -p "$HOME/E2E/runs" "$HOME/E2E/app-runs" "$HOME/E2E/spool"
    printf '' | pbcopy
    freefall_fresh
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
    finder_closed
    finder_unfocused
    pointer_park
    true
    ;;
  *)
    echo "usage: local_reset.sh save|restore" >&2
    exit 2
    ;;
esac
