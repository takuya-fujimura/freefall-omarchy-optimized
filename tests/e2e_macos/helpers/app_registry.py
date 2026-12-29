"""Which Freefall apps can LaunchServices open, and is the installed one the run's build? One JSON line.

26 Dec, a test Mac: 56 leftover Freefall copies (update-test temp folders, a DMG volume, the build output) and
37 stale LaunchServices paths; System Settings listed a second Freefall, and anything opening the app by name
could have started the wrong build. scripts/e2e/local.py checks after every reset that exactly one registered
Freefall*.app exists on disk, that it is ~/Applications/Freefall.app, and that its binary's SHA-256 is the one
the run started with (the build under test). Registered paths that no longer exist cannot be opened and
are only counted (stale). Read only. Exit 0 with {"registered": [...], "stale": n, "installed": path,
"sha256": hex or null}; 3 outside the VM.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

MARKER = Path("/etc/freefall-e2e-vm")  # fixed on purpose, as in agent_service.sh
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
INSTALLED = Path.home() / "Applications" / "Freefall.app"
PATH_LINE = re.compile(r"^path:\s+(.*?Freefall[^/]*\.app)(?:\s+\(0x[0-9a-f]+\))?\s*$")


def binary_sha256(app: Path) -> str | None:
    exe = app / "Contents" / "MacOS" / "Freefall"
    try:
        return hashlib.sha256(exe.read_bytes()).hexdigest()
    except OSError:
        return None


def main() -> dict:
    try:
        dump = subprocess.run([LSREGISTER, "-dump"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"error": f"lsregister: {e}"[:120]}
    paths = sorted({m.group(1) for line in dump.splitlines() if (m := PATH_LINE.match(line))})
    live = [p for p in paths if Path(p).is_dir()]
    return {
        "registered": live,
        "stale": len(paths) - len(live),
        "installed": str(INSTALLED),
        "sha256": binary_sha256(INSTALLED),
    }


if __name__ == "__main__":
    try:
        in_vm = MARKER.read_text().strip() == "freefall-e2e-vm"
    except OSError:
        in_vm = False
    if not in_vm:
        print("app_registry.py: not the Freefall e2e test VM: nothing read", file=sys.stderr)
        sys.exit(3)
    if "--sha" in sys.argv:  # the hash of one app's binary, for the run's start
        print(binary_sha256(Path(sys.argv[sys.argv.index("--sha") + 1])) or "")
        sys.exit(0)
    print(json.dumps(main()))
