#!/bin/bash
# Make the screen show what a `defaults` write says. Some settings are read
# once by a process that keeps running: the Dock (com.apple.dock), Finder
# (com.apple.finder, AppleShowAllExtensions), the menu bar clock in Control
# Center (com.apple.menuextra.clock, AppleICUForce24HourTime) and the
# appearance (AppleInterfaceStyle). A write alone leaves the screen on the old
# value: in a two-agent comparison run a case that ran after one that reached the
# goal started with the goal already on screen (Settings showed the Dock on
# auto-hide, on the left) while the defaults file said the start state, and
# those runs ended as false dones.
#
#   live_defaults.sh apply DOMAIN KEY   after a write or delete of DOMAIN KEY
#                                       (the set_default step, scripts/e2e/vocab.py)
#   live_defaults.sh all                after the reset's imports (local_reset.sh restore)
#
# It restarts the process that holds the setting (the appearance is set
# through System Events, from the defaults value), then reads the live state
# back: the Dock's auto-hide, side and magnification and dark mode through
# System Events, and for the others a new process id (the restarted process
# read the file at launch). Any mismatch exits 1 with a line on stderr, so
# the step or the reset fails as a harness error instead of starting a case
# on the wrong screen.
#
# It restarts the logged-in user's Dock and Finder, so like local_reset.sh it
# runs only inside the test VM: without /etc/freefall-e2e-vm it stops before
# doing anything (exit 3).
set -u

# ------------------------------------------------------------------ functions
LIVE_WAIT_TICKS=40  # 0.25 s each: 10 s for a restarted process to come back

live_err() {
  echo "live_defaults.sh: $*" >&2
}

# The process that keeps DOMAIN KEY, or nothing when a launch reads it (the
# reset quits the apps, so their next launch reads the file).
live_holder() {
  local domain=$1 key=$2
  case $domain in
    -g | NSGlobalDomain)
      case $key in
        AppleInterfaceStyle) echo appearance ;;
        AppleShowAllExtensions) echo Finder ;;
        AppleICUForce24HourTime) echo ControlCenter ;;
      esac
      ;;
    com.apple.dock) echo Dock ;;
    com.apple.finder) echo Finder ;;
    com.apple.menuextra.clock) echo ControlCenter ;;
  esac
}

live_pid() {
  local pids
  pids=$(pgrep -x "$1" 2>/dev/null)
  echo "${pids%%$'\n'*}"
}

# What `defaults read` prints, or the empty string when the key is not set.
live_read() {
  defaults read "$1" "$2" 2>/dev/null
}

# Kill PROC and wait until a new one runs (launchd starts the Dock, Finder and
# Control Center again by themselves; Finder is opened if it has not come back
# halfway through).
live_restart() {
  local proc=$1 old new i
  old=$(live_pid "$proc")
  killall "$proc" >/dev/null 2>&1
  for ((i = 0; i < LIVE_WAIT_TICKS; i++)); do
    new=$(live_pid "$proc")
    if [ -n "$new" ] && [ "$new" != "$old" ]; then
      return 0
    fi
    if [ "$proc" = Finder ] && [ "$i" -eq $((LIVE_WAIT_TICKS / 2)) ]; then
      open -g -a Finder >/dev/null 2>&1
    fi
    sleep 0.25
  done
  live_err "$proc did not come back after a restart (pid before: ${old:-none}, now: ${new:-none})"
  return 1
}

live_se() {
  osascript -e "tell application \"System Events\" to $1" 2>/dev/null
}

# AppleScript's word for a defaults bool (1, true, YES), false when unset.
live_bool() {
  case $1 in
    1 | [Tt][Rr][Uu][Ee] | [Yy][Ee][Ss]) echo true ;;
    *) echo false ;;
  esac
}

# Compare a live read with what the defaults file says, for a few seconds
# (System Events answers from the restarted process once it is up).
live_expect() {
  local what=$1 want=$2 script=$3 got i
  for ((i = 0; i < LIVE_WAIT_TICKS; i++)); do
    got=$(live_se "$script")
    [ "$got" = "$want" ] && return 0
    sleep 0.25
  done
  live_err "$what is ${got:-unreadable} on screen, the defaults say $want"
  return 1
}

live_check_dock() {
  local side
  live_expect "the Dock's auto-hide" "$(live_bool "$(live_read com.apple.dock autohide)")" \
    "get autohide of dock preferences" || return 1
  side=$(live_read com.apple.dock orientation)
  live_expect "the Dock's side" "${side:-bottom}" "get screen edge of dock preferences" || return 1
  live_expect "the Dock's magnification" "$(live_bool "$(live_read com.apple.dock magnification)")" \
    "get magnification of dock preferences" || return 1
}

live_appearance() {
  local dark=false
  [ "$(live_read NSGlobalDomain AppleInterfaceStyle)" = Dark ] && dark=true
  live_se "tell appearance preferences to set dark mode to $dark" >/dev/null
  live_expect "dark mode" "$dark" "get dark mode of appearance preferences"
}

live_fix() {
  case $1 in
    appearance) live_appearance ;;
    Dock) live_restart Dock && live_check_dock ;;
    # Not running (no menu bar clock to redraw): its next launch reads the file.
    ControlCenter) [ -z "$(live_pid ControlCenter)" ] || live_restart ControlCenter ;;
    *) live_restart "$1" ;;
  esac
}

live_apply() {
  local holder
  holder=$(live_holder "$1" "$2")
  [ -z "$holder" ] && return 0
  live_fix "$holder"
}

live_all() {
  local holder
  for holder in appearance Dock Finder ControlCenter; do
    live_fix "$holder" || return 1
  done
}

# The settings the screen can be asked for, as "DOMAIN KEY" (-g is
# NSGlobalDomain), and how: the Dock and the appearance through System
# Events, the file extensions through Finder's own preferences.
live_reader() {
  case "${1/#-g/NSGlobalDomain} $2" in
    "com.apple.dock autohide") echo "se:get autohide of dock preferences" ;;
    "com.apple.dock orientation") echo "se:get screen edge of dock preferences" ;;
    "com.apple.dock magnification") echo "se:get magnification of dock preferences" ;;
    "NSGlobalDomain AppleInterfaceStyle") echo "se:get dark mode of appearance preferences" ;;
    "NSGlobalDomain AppleShowAllExtensions") echo "finder:get all name extensions showing of Finder preferences" ;;
  esac
}

# What the screen shows for a defaults VALUE of KEY (empty: the key not set).
live_word() {
  case $1 in
    orientation) echo "${2:-bottom}" ;;
    AppleInterfaceStyle) if [ "$2" = Dark ]; then echo true; else echo false; fi ;;
    *) live_bool "$2" ;;
  esac
}

# A check, beside the defaults one (default_is, scripts/e2e/vocab.py): 0 when
# the screen shows VALUE for DOMAIN KEY, 1 when it shows something else or
# stays unreadable (read 3 times, 0.5 s apart). The defaults file alone can
# say the goal while the screen does not, and the other way round: after a
# reset that restored the files only, settings-002, settings-003, real-039,
# real-040 and real-243 started with the goal on screen and the file not set.
# A key with no reader here: 0, the defaults check decides alone.
live_is() {
  local reader want got i
  reader=$(live_reader "$1" "$2")
  [ -z "$reader" ] && return 0
  want=$(live_word "$2" "$3")
  for i in 1 2 3; do
    case $reader in
      se:*) got=$(live_se "${reader#se:}") ;;
      finder:*) got=$(osascript -e "tell application \"Finder\" to ${reader#finder:}" 2>/dev/null) ;;
    esac
    [ "$got" = "$want" ] && return 0
    [ -n "$got" ] && break
    sleep 0.5
  done
  live_err "$1 $2 is ${got:-unreadable} on screen, the check wants $want"
  return 1
}

# ---------------------------------------------------------------------- guard
marker=/etc/freefall-e2e-vm  # fixed on purpose: no variable can point it elsewhere
if ! { [ -f "$marker" ] && [ "$(cat "$marker" 2>/dev/null)" = "freefall-e2e-vm" ]; }; then
  echo "live_defaults.sh: refusing to run: $marker is missing, so this is not the Freefall e2e test VM" >&2
  exit 3
fi

case "${1:-}" in
  apply)
    [ $# -eq 3 ] || { echo "usage: live_defaults.sh apply DOMAIN KEY" >&2; exit 2; }
    live_apply "$2" "$3"
    ;;
  all)
    live_all
    ;;
  is)
    [ $# -eq 4 ] || { echo "usage: live_defaults.sh is DOMAIN KEY VALUE" >&2; exit 2; }
    live_is "$2" "$3" "$4"
    ;;
  *)
    echo "usage: live_defaults.sh apply DOMAIN KEY | all | is DOMAIN KEY VALUE" >&2
    exit 2
    ;;
esac
