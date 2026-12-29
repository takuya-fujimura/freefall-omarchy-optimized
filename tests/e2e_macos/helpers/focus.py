"""Do Not Disturb for the length of a suite, so no notification banner shows up in a case.

  focus.py state    {"dnd": true|false}
  focus.py on       turn Do Not Disturb on if it is off, then print the state
  focus.py off      turn it off if it is on, then print the state

macOS 26 has no public way to set a Focus mode from a script. This opens Control Center from its menu
bar item, opens the Focus module's details (its "show details" action), and presses the Do Not Disturb
toggle there (identifier focus-mode-activity-com.apple.donotdisturb.mode.default) when it is not in the
wanted state; then it closes Control Center. Pressing the Focus module itself (AXPress) did not change
the mode on macOS 26.6.2. Tested on a test Mac (26 Dec): with it on, the moon shows in the menu bar and a
test notification (osascript display notification) shows no banner.

scripts/e2e/local.py turns it on when the run starts and off when the run ends. Run with the Freefall
venv's python (pyobjc). Prints {"error": ...} when Control Center cannot be read."""

import json
import subprocess
import sys
import time

MODULE_ID = "controlcenter-focus-modes"
DND_ID = "focus-mode-activity-com.apple.donotdisturb.mode.default"
MENU_ID = "com.apple.menuextra.controlcenter"


def main(want: str) -> dict:
    try:
        from ApplicationServices import (
            AXUIElementCopyActionNames,
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementPerformAction,
        )
    except ImportError as e:
        return {"error": f"no pyobjc: {e}"}

    def attr(el, name):
        err, v = AXUIElementCopyAttributeValue(el, name, None)
        return v if err == 0 else None

    def find(el, ident, depth=0):
        if el is None or depth > 7:
            return None
        if str(attr(el, "AXIdentifier") or "") == ident:
            return el
        for k in attr(el, "AXChildren") or []:
            hit = find(k, ident, depth + 1)
            if hit is not None:
                return hit
        return None

    def find_any(ident):
        for w in attr(app, "AXWindows") or []:
            hit = find(w, ident)
            if hit is not None:
                return hit
        return None

    def wait_for(ident, tries=20):
        for _ in range(tries):
            hit = find_any(ident)
            if hit is not None:
                return hit
            time.sleep(0.15)
        return None

    r = subprocess.run(["/usr/bin/pgrep", "-x", "ControlCenter"], capture_output=True, text=True)
    if not r.stdout.strip():
        return {"error": "ControlCenter is not running"}
    app = AXUIElementCreateApplication(int(r.stdout.split()[0]))
    items = attr(attr(app, "AXExtrasMenuBar"), "AXChildren") or []
    menu = next((i for i in items if str(attr(i, "AXIdentifier") or "") == MENU_ID), None)
    if menu is None:
        return {"error": "no Control Center menu bar item"}

    def close():
        for _ in range(4):  # the details view goes back to the main view first, then closes
            if not attr(app, "AXWindows"):
                return
            AXUIElementPerformAction(menu, "AXPress")
            time.sleep(0.5)

    def open_details():
        """Control Center open on the Focus details; the Do Not Disturb toggle, or an error.
        The details view did not open on about half the tries on a test Mac (26 Dec),
        so it is asked again, and Control Center reopened, up to three times each."""
        why = f"no {MODULE_ID} in Control Center"
        for _ in range(3):
            close()  # a Control Center left open by an earlier call or try: start from closed
            AXUIElementPerformAction(menu, "AXPress")
            for _ in range(3):
                module = wait_for(MODULE_ID)
                if module is None:
                    break
                err, acts = AXUIElementCopyActionNames(module, None)
                details = next((a for a in (acts or []) if "show details" in str(a)), None)
                if details is None:
                    why = "the Focus module has no show details action"
                    break
                AXUIElementPerformAction(module, details)
                dnd = wait_for(DND_ID, tries=12)
                if dnd is not None:
                    return dnd, None
                why = f"no {DND_ID} toggle in the Focus details"
        close()
        return None, why

    close()
    dnd, why = open_details()
    if dnd is None:
        return {"error": why}
    state = bool(attr(dnd, "AXValue"))
    pressed = False
    if (want == "on" and not state) or (want == "off" and state):
        pressed = AXUIElementPerformAction(dnd, "AXPress") == 0
        for _ in range(25):  # the toggle's value lagged the press by over 2 s on a test Mac
            time.sleep(0.2)
            state = bool(attr(dnd, "AXValue"))
            if state == (want == "on"):
                break
    close()
    out = {"dnd": state, "pressed": pressed}
    if attr(app, "AXWindows"):
        out["control_center_open"] = True
    return out


if __name__ == "__main__":
    want = (sys.argv[1:] or ["state"])[0]
    if want not in ("state", "on", "off"):
        print(json.dumps({"error": "usage: focus.py state|on|off"}))
        sys.exit(2)
    print(json.dumps(main(want)))
