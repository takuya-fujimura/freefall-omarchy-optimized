"""Finder's state after local_reset.sh, as one JSON line: its windows (title, and the sheets each one holds)
and its focused element's role. scripts/e2e/local.py reads it after every reset: a sheet still open (Go to
Folder, cmd+shift+G) or a focused text field in Finder makes the next case harness, since the case would
start typing into it (26 Dec: finder-003 left Go to Folder open, and finder-004, safari-005, safari-008 and
real-014 all started with its field focused).

It reads the accessibility tree only and changes nothing. Run with the Freefall venv's python (pyobjc).
Prints {"finder": null} when Finder is not running, {"error": ...} when the tree cannot be read."""

import json
import subprocess


def main() -> dict:
    try:
        from ApplicationServices import AXUIElementCopyAttributeValue, AXUIElementCreateApplication
    except ImportError as e:
        return {"error": f"no pyobjc: {e}"}

    def attr(el, name):
        err, v = AXUIElementCopyAttributeValue(el, name, None)
        return v if err == 0 else None

    r = subprocess.run(["/usr/bin/pgrep", "-x", "Finder"], capture_output=True, text=True)
    if not r.stdout.strip():
        return {"finder": None}
    app = AXUIElementCreateApplication(int(r.stdout.split()[0]))
    windows = []
    for w in attr(app, "AXWindows") or []:
        if attr(w, "AXRole") != "AXWindow":
            continue  # the desktop's scroll area
        kids = attr(w, "AXChildren") or []
        sheets = [
            str(attr(k, "AXTitle") or attr(k, "AXDescription") or "sheet")
            for k in kids
            if attr(k, "AXRole") == "AXSheet"
        ]
        windows.append({"title": str(attr(w, "AXTitle") or ""), "sheets": sheets})
    focused = attr(app, "AXFocusedUIElement")
    return {"finder": True, "windows": windows, "focus": str(attr(focused, "AXRole")) if focused is not None else None}


if __name__ == "__main__":
    print(json.dumps(main()))
