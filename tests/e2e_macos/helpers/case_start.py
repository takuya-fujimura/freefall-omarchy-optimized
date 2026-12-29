"""Freefall's state at a case start, as one JSON line: the tasks its Recent list and its memory still hold,
and where the pointer is against the fixed spot every case starts from. scripts/e2e/local.py reads it after
every reset (local_reset.sh clears both files and parks the pointer): a task left from the case before, or
the pointer somewhere else, makes the case harness. The Recent list and the memory are what the next case
would see (memory goes to the model with each request), and the pointer places the pill and the screen the
command box opens on.

--park moves the pointer to the fixed spot first (the centre of the main display). Without it, it only reads.
Run with the Freefall venv's python (pyobjc). Prints {"error": ...} when the pointer cannot be read."""

import json
import sys
from pathlib import Path

HOME = Path.home()
HISTORY = HOME / "Library" / "Application Support" / "Freefall" / "history.json"  # the Recent list
MEMORY = HOME / ".freefall" / "memory.json"  # remembered tasks and preferences


def entries(path: Path, key: str | None = None) -> int | None:
    """How many entries the file holds: 0 when it is missing or empty, None when it cannot be read."""
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text() or "null")
    except (OSError, ValueError):
        return None
    if data is None:
        return 0
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        return sum(len(v) for v in data.values() if isinstance(v, (list, dict)))
    return None


def main(park: bool) -> dict:
    out: dict = {"history_tasks": entries(HISTORY), "memory_entries": entries(MEMORY)}
    try:
        import Quartz
    except ImportError as e:
        out["error"] = f"no pyobjc: {e}"
        return out
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    spot = (round(b.origin.x + b.size.width / 2), round(b.origin.y + b.size.height / 2))
    if park:
        Quartz.CGWarpMouseCursorPosition(spot)
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)
        # A moved event too, so apps that track hover see the pointer at the spot.
        ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, spot, Quartz.kCGMouseButtonLeft)
        if ev is not None:
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
    loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    out["park"] = list(spot)
    out["pointer"] = [round(loc.x, 1), round(loc.y, 1)]
    return out


if __name__ == "__main__":
    print(json.dumps(main("--park" in sys.argv[1:])))
