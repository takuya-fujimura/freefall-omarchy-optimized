#!/bin/bash
# The agent service in the VM's GUI session (a LaunchAgent of the test user,
# README "The agent in the VM"). Takes requests from ~/E2E/spool:
#
#   live, dry-run  Freefall's CLI on the VM's own screen, one at a time. A
#                  confirmation is never answered (stdin is closed), so the
#                  gate's answer is no.
#   app            typed into the Freefall app's input the way a user does
#                  (its open shortcut, shift+cmd+space, then the text and
#                  Return), at once, even while an earlier task still runs:
#                  the app decides whether to queue it or refuse it as busy.
#
# It types and clicks as the logged-in user, so it runs only inside the test
# VM: the image setup writes /etc/freefall-e2e-vm (README, step 6), and on
# any machine without that file it stops before doing anything (exit 3).
set -u
marker=/etc/freefall-e2e-vm  # fixed on purpose: no variable can point it elsewhere

in_vm() {
  [ -f "$marker" ] && [ "$(cat "$marker" 2>/dev/null)" = "freefall-e2e-vm" ]
}

if ! in_vm; then
  echo "agent_service.sh: refusing to run: $marker is missing, so this is not the Freefall e2e test VM" >&2
  exit 3
fi

spool="$HOME/E2E/spool"
py="$HOME/freefall/.venv/bin/python"
mkdir -p "$spool"

# The app in front has settled: its front window is drawn (it has a size) and
# the focused element is inside that window. The start step brings the case's
# app forward, but a cold app (VS Code) was still launching a second later:
# the chord's popover was gone by the time Freefall looked at the focus, and
# the request went into the editor (editor-004, editor-006). A cold VS Code
# has no readable focus for 7 s or more (AXFocusedUIElement is missing value
# while its window is drawn by about 0.6 s; a test Mac, 27 Dec), so a window
# drawn with no readable focus counts once the same window has been drawn
# for SETTLE_DRAWN_MS, timed from when it was first seen (a count of reads
# took 2.2 s for 1 s: each read is a System Events round trip). One System
# Events loop, cut off by perl's alarm after SETTLE_S; then the chord goes
# anyway, and the line below says which. Nothing is set on the app (an
# attribute such as AXManualAccessibility would change what Freefall sees).
SETTLE_S=3
SETTLE_DRAWN_MS=1000
SETTLE_SCRIPT='on run argv
  set needed to (item 1 of argv) as number
  set seen to ""
  set firstSeen to 0
  repeat
    set here to ""
    try
      tell application "System Events"
        set p to first application process whose frontmost is true
        if (count of windows of p) > 0 then
          set w to window 1 of p
          set s to size of w
          if (item 1 of s) > 0 and (item 2 of s) > 0 then set here to (name of w as text) & "@" & ((position of w) as text)
        end if
      end tell
    end try
    if here is not seen then
      set seen to here
      if here is not "" then set firstSeen to my now_ms()
    end if
    if here is not "" then
      set f to missing value
      try
        tell application "System Events" to set f to value of attribute "AXFocusedUIElement" of p
      end try
      if f is missing value then
        if (my now_ms()) - firstSeen >= needed then return "drawn"
      else
        try
          tell application "System Events"
            set fw to value of attribute "AXWindow" of f
            if (name of fw) = (name of w) and (position of fw) = (position of w) and (size of fw) = s then return "settled"
          end tell
        end try
      end if
    end if
    delay 0.1
  end repeat
end run
on now_ms()
  return (do shell script "/usr/bin/perl -MTime::HiRes=time -e \"printf(q(%.0f), time * 1000)\"") as number
end now_ms'

front_settled() {
  local got
  got=$(perl -e 'alarm shift; exec @ARGV' "$SETTLE_S" osascript -e "$SETTLE_SCRIPT" "$SETTLE_DRAWN_MS" 2>/dev/null)
  case $got in
    settled) echo "front app settled" ;;
    drawn) echo "front app window drawn for 1 s, its focus not readable: chord sent" ;;
    *) echo "front app not settled after ${SETTLE_S} s: chord sent anyway" ;;
  esac
}

type_into_app() {
  in_vm || { echo "not the e2e VM: nothing typed" >&2; return 3; }
  front_settled
  /usr/bin/osascript -e 'tell application "System Events" to key code 49 using {shift down, command down}' || return
  sleep 0.5
  # The "Ask Freefall" field must hold keyboard focus before the task is
  # typed. v0.3.1's menu-bar popover opens with focus on one of its buttons
  # (26 Dec, the gate's v0.3.1 run): the space in the task pressed it, its
  # Settings window opened and the rest went there, so no task ever started.
  # helpers/focus_ask.py focuses the field over AX only when it is not
  # focused already; v0.4.0's command box has it focused, so nothing changes.
  # Its JSON goes to $2 (the request's .focus file in the case's runs folder):
  # the case record keeps whether the field had focus or the step moved it.
  "$py" "$(dirname "$0")/focus_ask.py" --focus > "${2:-/dev/null}" 2> /dev/null
  # keystroke types only what the keyboard layout has keys for ("Réglages"
  # arrives as "Raglages"): text with a non-ASCII character goes in as
  # Unicode key events (type_text.py); ASCII keeps keystroke.
  if LC_ALL=C printf '%s' "$1" | LC_ALL=C grep -q '[^ -~]'; then
    "$py" "$(dirname "$0")/type_text.py" "$1" || return
  else
    /usr/bin/osascript \
      -e 'on run argv' \
      -e 'tell application "System Events" to keystroke (item 1 of argv)' \
      -e 'end run' "$1" || return
  fi
  # The request must be in the field before Return: 27 Dec, a screenshot
  # thumbnail settings-005 left took the typed text, the field stayed empty,
  # and real-001 never started in every block after it. focus_ask.py reads
  # the field back (its line goes to the .focus file too); with the text not
  # there, Return is not pressed and the case is a harness failure
  # (runner.py, ask_focus "landed"). A field it cannot read holds nothing back.
  if [ -n "${2:-}" ]; then
    "$py" "$(dirname "$0")/focus_ask.py" --expect "$1" >> "$2" 2> /dev/null
    if tail -n 1 "$2" | grep -q '"landed": false'; then
      echo "the typed request is not in the ask field: Return not pressed" >&2
      return 4
    fi
  fi
  /usr/bin/osascript -e 'tell application "System Events" to key code 36'
}

while true; do
  for req in "$spool"/*.req; do
    [ -e "$req" ] || continue
    id="$(basename "$req" .req)"
    runs="$(sed -n 1p "$req")"; timeout="$(sed -n 2p "$req")"
    provider="$(sed -n 3p "$req")"; mode="$(sed -n 4p "$req")"
    text="$(sed -n '5,$p' "$req")"
    rm -f "$req"
    if [ "$mode" = app ]; then
      type_into_app "$text" "$runs/$id.focus" > "$spool/$id.out" 2>&1
      echo "rc=$?" > "$spool/$id.done"
      continue
    fi
    set -- run --provider "$provider" --text "$text" --runs-dir "$runs" --max-turns 15
    if [ "$mode" = live ]; then set -- "$@" --live --yes-live; fi
    # macOS has no timeout(1); perl's alarm ends the run at the case timeout.
    /usr/bin/perl -e 'alarm shift; exec @ARGV' "$timeout" "$py" -m freefall.cli "$@" < /dev/null > "$spool/$id.out" 2>&1
    echo "rc=$?" > "$spool/$id.done"
  done
  sleep 0.2
done
