"""The notification banners on screen now, as one JSON line: {"banners": [{"text": ...}, ...]}.

A banner left on screen covers the top right of every later case's frames, and an alert banner stays until
someone closes it (26 Dec, a test Mac: "Google Chrome Notifications" and "Mail Password Required" were on
screen through every case). local_reset.sh runs this with --close after it quits the apps, and
scripts/e2e/local.py runs it without --close after every reset: a banner still on screen makes the case
harness.

Banners are AXGroup elements in the NotificationCenter process's window (subroles
AXNotificationCenterBanner or AXNotificationCenterAlert); their text is the AXStaticText values inside.
--close presses each banner's "Close" action (an AXCustomAction on macOS 26, or a Close button).

Read-only without --close. Run with the Freefall venv's python (pyobjc).
Prints {"error": ...} when the tree cannot be read."""

import json
import subprocess
import sys

BANNER_SUBROLES = ("AXNotificationCenterBanner", "AXNotificationCenterAlert", "AXNotificationCenterBannerStack")


def main(close: bool) -> dict:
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

    def actions(el):
        err, v = AXUIElementCopyActionNames(el, None)
        return list(v or []) if err == 0 else []

    def texts(el, depth=0):
        out = []
        if depth > 8:
            return out
        if attr(el, "AXRole") == "AXStaticText":
            v = attr(el, "AXValue")
            if v:
                out.append(str(v))
        for k in attr(el, "AXChildren") or []:
            out.extend(texts(k, depth + 1))
        return out

    def banners_in(el, depth=0):
        found = []
        if depth > 8:
            return found
        if attr(el, "AXRole") == "AXGroup" and str(attr(el, "AXSubrole") or "") in BANNER_SUBROLES[:2]:
            return [el]
        for k in attr(el, "AXChildren") or []:
            found.extend(banners_in(k, depth + 1))
        return found

    def close_one(b) -> bool:
        for name in actions(b):  # macOS 26: "Name:Close\nTarget:...\nSelector:..." custom actions
            if "Close" in str(name) or "Clear" in str(name):
                return AXUIElementPerformAction(b, name) == 0
        for k in attr(b, "AXChildren") or []:
            if attr(k, "AXRole") == "AXButton" and str(attr(k, "AXDescription") or attr(k, "AXTitle") or "") in (
                "Close",
                "Clear",
            ):
                return AXUIElementPerformAction(k, "AXPress") == 0
        return False

    r = subprocess.run(["/usr/bin/pgrep", "-x", "NotificationCenter"], capture_output=True, text=True)
    if not r.stdout.strip():
        return {"banners": []}
    app = AXUIElementCreateApplication(int(r.stdout.split()[0]))
    found = []
    for w in attr(app, "AXWindows") or []:
        found.extend(banners_in(w))
    out = []
    for b in found:
        item = {"text": " / ".join(texts(b))[:200], "subrole": str(attr(b, "AXSubrole") or "")}
        if close:
            item["closed"] = close_one(b)
        out.append(item)
    return {"banners": out}


if __name__ == "__main__":
    print(json.dumps(main("--close" in sys.argv[1:])))
