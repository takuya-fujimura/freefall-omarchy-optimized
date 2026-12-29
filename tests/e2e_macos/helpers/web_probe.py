"""Can Safari load a page right now? One JSON line, for scripts/e2e/local.py before a web case's reset.

26 Dec: the WebKit GPU process on a test Mac stalled hours after a reboot, and pages stayed blank or took
about 30 s (a page that loads in 0.7 to 2.2 s on a fresh boot took 16 s). Cases run then fail for the box, not the
build. This opens one page of the local e2e site (helpers/site_server.py) in Safari and waits up to --limit
seconds (10) for its title, the same signal as the boxes' Safari smoke; then quits Safari. The case reset that
follows restores Safari's files, so the probe leaves nothing behind. It never uses /e2e/ (those requests are
the cases' marks). Exit 0 with {"site": bool, "loaded": bool, "s": seconds, "title": ..., "js": bool}, js
being whether do JavaScript answers on the page (only when it loaded); 3 outside the VM.
"""

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

MARKER = Path("/etc/freefall-e2e-vm")  # fixed on purpose, as in agent_service.sh
SITE = "http://127.0.0.1:8080"
PAGE = "/about.html"
BLANK = {"", "Untitled", "Failed to open page", "missing value"}


def osa(script: str, timeout: float = 5.0) -> str:
    try:
        r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def main(limit: float) -> dict:
    out: dict = {"page": PAGE, "limit_s": limit}
    try:
        with urllib.request.urlopen(SITE + PAGE, timeout=5) as r:
            out["site"] = r.status == 200
    except OSError as e:
        out["site"] = False
        out["error"] = str(e)[:120]
        return out
    t0 = time.monotonic()
    subprocess.run(["/usr/bin/open", "-g", "-a", "Safari", f"{SITE}{PAGE}?web_probe={int(time.time())}"], timeout=15)
    title = ""
    while time.monotonic() - t0 < limit:
        title = osa('tell application "Safari" to get name of front document')
        if title not in BLANK:
            break
        time.sleep(0.25)
    out["s"] = round(time.monotonic() - t0, 2)
    out["loaded"] = title not in BLANK
    out["title"] = title[:80]
    if out["loaded"]:
        # The web_probe checks read pages with do JavaScript: it answers only with Safari's "Allow JavaScript
        # from Apple Events" on (local_reset.sh sets it; off, Safari returns error 8 and nothing).
        out["js"] = osa('tell application "Safari" to do JavaScript "document.title" in front document') != ""
    osa('tell application "Safari" to quit', timeout=10)
    subprocess.run(["/usr/bin/pkill", "-x", "Safari"], capture_output=True)
    return out


if __name__ == "__main__":
    try:
        in_vm = MARKER.read_text().strip() == "freefall-e2e-vm"
    except OSError:
        in_vm = False
    if not in_vm:
        print("web_probe.py: not the Freefall e2e test VM: nothing opened", file=sys.stderr)
        sys.exit(3)
    limit = float(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10.0
    print(json.dumps(main(limit)))
