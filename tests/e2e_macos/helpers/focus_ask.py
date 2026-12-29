"""Freefall's "Ask Freefall to do something" field, right after Shift-Cmd-Space opened it: with --focus, give it
keyboard focus over AX when it does not have it, so the task agent_service.sh types next lands there.

26 Dec, the gate's v0.3.1 run: its menu-bar popover opened with focus on one of its buttons, the space in the
task pressed it, Settings opened and took the rest, and no task started (0 of 3, never_started). v0.4.0's
command box opens with the field focused, so this leaves it alone. One JSON line: whether the field was found,
focused before, and focused after. Prints {"freefall": false} when Freefall is not running. Freefall venv python.

With --expect TEXT (after the task was typed, before Return): also whether the field holds TEXT ("landed").
27 Dec: a screenshot thumbnail settings-005 left on screen took the typed request, the field stayed empty, and
real-001 never started in every block after it; Return is pressed only when the text is there.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

MARKER = Path("/etc/freefall-e2e-vm")  # fixed on purpose, as in agent_service.sh
PLACEHOLDER = "Ask Freefall to do something"  # both versions' TextField title (PopoverView, CommandBoxFocus)
FIELD_ROLES = ("AXTextField", "AXTextArea", "AXComboBox")


def main(focus: bool, expect: str | None = None) -> dict:
    try:
        from ApplicationServices import (
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementSetAttributeValue,
        )
    except ImportError as e:
        return {"error": f"no pyobjc: {e}"}

    def attr(el, name):
        err, v = AXUIElementCopyAttributeValue(el, name, None)
        return v if err == 0 else None

    def walk(el, depth=0):
        if depth > 18:
            return
        yield el
        for k in attr(el, "AXChildren") or []:
            yield from walk(k, depth + 1)

    pid = subprocess.run(["/usr/bin/pgrep", "-x", "Freefall"], capture_output=True, text=True).stdout.split()
    if not pid:
        return {"freefall": False}
    app = AXUIElementCreateApplication(int(pid[0]))
    # The popover is not in AXWindows on macOS 26: walk the app's children too.
    tops = list(attr(app, "AXWindows") or []) + list(attr(app, "AXChildren") or [])
    field = next(
        (
            el
            for t in tops
            for el in walk(t)
            if attr(el, "AXRole") in FIELD_ROLES
            and PLACEHOLDER
            in " ".join(str(attr(el, n) or "") for n in ("AXPlaceholderValue", "AXTitle", "AXDescription"))
        ),
        None,
    )
    out = {"freefall": True, "field": field is not None}
    if field is None:
        return out
    before = bool(attr(field, "AXFocused"))
    out["focused_before"] = before
    if focus and not before:
        out["set_err"] = AXUIElementSetAttributeValue(field, "AXFocused", True)
    out["focused_after"] = bool(attr(field, "AXFocused"))
    if expect is not None:
        out.update(landed(lambda: attr(field, "AXValue"), expect))
    return out


def squash(text) -> str:
    return " ".join(str(text).split())


def landed(read, expect: str, tries: int = 10, wait_s: float = 0.2) -> dict:
    """The typed request is in the field (keystrokes arrive a little after
    osascript returns: read again for up to 2 s). {"landed": None} when the
    field's value cannot be read: nothing is held back then."""
    want = squash(expect)
    value = None
    for i in range(tries):
        value = read()
        if value is not None and want and want in squash(value):
            return {"landed": True, "value_chars": len(str(value))}
        if i < tries - 1:
            time.sleep(wait_s)
    if value is None:
        return {"landed": None}
    return {"landed": False, "value_chars": len(str(value))}


def args(argv: list[str]) -> tuple[bool, str | None]:
    expect = argv[argv.index("--expect") + 1] if "--expect" in argv[:-1] else None
    return "--focus" in argv, expect


if __name__ == "__main__":
    try:
        in_vm = MARKER.read_text().strip() == "freefall-e2e-vm"
    except OSError:
        in_vm = False
    if not in_vm:
        print("focus_ask.py: not the Freefall e2e test VM: nothing focused", file=sys.stderr)
        sys.exit(3)
    print(json.dumps(main(*args(sys.argv[1:]))))
