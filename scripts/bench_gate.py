"""Change-gate benchmark: does the local capture loop see a change, and how fast.

    python3 scripts/bench_gate.py                 # this checkout's ChangeGate
    python3 scripts/bench_gate.py --ref v0.3.1    # the same, then a release's gate, side by side
    python3 scripts/bench_gate.py --runs 5        # fewer capture runs per pair (default 20)

The frames are drawn with Pillow here (1280 x 800, a mail-like window): no
screen, no window, no model. Three numbers per gate:

  verdicts    labeled frame pairs (a typed character with and without the
              caret moving, a label update, a checkbox, a toast, a new page:
              changed; the same frame and a caret blink: not changed) against
              the label, and the changed area each change reports; a spinner
              step may go either way and is not scored
  check ms    one ChangeGate.check in steady state: an idle screen (the same
              frame again), a small change every frame, a broad change every frame
  changed     through the real Capturer (4 fps, 2 s heartbeat) on a stand-in
              backend: screen change -> the ring holds a frame with the new
              pixels, and -> it holds one marked changed (what the loop waits
              for after an action), capped at 2.5 s

The capture loop with this gate is the CLI's and local sessions' (Windows,
Linux, the macOS command line); the Mac app's client has its own gate.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASES = {"v0.3.1": "c1aa77411d52274ff4480726682ba4e5be69cb35"}  # as in latency_bench.py
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
W, H = 1280, 800
CAP_S = 2.5


def frames():
    """(name, before, after, want): want is True for a change the loop must
    see, False for none, None when either answer is fine."""
    from PIL import Image, ImageDraw

    def ui(query="Jev", label="3 items", extra=None):
        im = Image.new("RGB", (W, H), (246, 246, 246))
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, W, 52), fill=(232, 232, 236))
        d.text((20, 18), "File  Edit  View  Window  Help", fill=(20, 20, 20))
        d.rectangle((0, 52, 240, H), fill=(238, 238, 242))
        for i, name in enumerate(["Inbox", "Drafts", "Sent", "Archive", "Trash"]):
            d.text((24, 80 + 28 * i), name, fill=(30, 30, 30))
        d.rectangle((280, 80, 900, 112), fill=(255, 255, 255), outline=(180, 180, 180))
        d.text((290, 90), query, fill=(0, 0, 0))
        d.text((280, 130), label, fill=(80, 80, 80))
        for i in range(12):
            y = 160 + 44 * i
            d.rectangle((280, y, 1240, y + 40), fill=(255, 255, 255) if i % 2 else (250, 250, 252))
            d.text((292, y + 14), f"Message {i + 1}: quarterly report draft and notes", fill=(40, 40, 40))
        if extra:
            extra(d)
        return im

    def caret(x=308):
        return lambda d: d.rectangle((x, 88, x + 1, 104), fill=(0, 0, 0))

    def spinner(angle):
        return lambda d: d.arc((1200, 16, 1220, 36), angle, angle + 270, fill=(90, 90, 90), width=3)

    def toast(d):
        d.rectangle((940, 700, 1260, 770), fill=(40, 40, 46))
        d.text((960, 728), "Message archived", fill=(255, 255, 255))

    def check(d):
        d.rectangle((250, 214, 264, 228), outline=(60, 60, 60))
        d.line((252, 221, 257, 226, 263, 216), fill=(20, 120, 255), width=2)

    return [
        ("same frame", ui(), ui(), False),
        ("typed one character", ui("Jev"), ui("Jevx"), True),
        ("typed, caret moved", ui("Jev", extra=caret(308)), ui("Jevx", extra=caret(314)), True),
        ("label update", ui(label="3 items"), ui(label="4 items"), True),
        ("checkbox ticked", ui(), ui(extra=check), True),
        ("toast", ui(), ui(extra=toast), True),
        ("new page", ui(), Image.new("RGB", (W, H), (30, 30, 34)), True),
        # A text caret blinking in a focused field: the app did nothing.
        ("caret blink", ui(), ui(extra=caret()), False),
        ("spinner step", ui(extra=spinner(0)), ui(extra=spinner(45)), None),
    ]


def pct(xs: list, q: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def stat(xs: list) -> dict:
    return {"p50": pct(xs, 0.5), "p95": pct(xs, 0.95), "n": len(xs)}


def verdicts(pairs) -> dict:
    from freefall.capture.gate import ChangeGate

    out = {}
    for name, a, b, want in pairs:
        g = ChangeGate()
        g.check(a, 0.0)
        _, changed, score = g.check(b, 0.5)
        out[name] = {"changed": changed, "score": round(score, 3), "want": want, "rect": getattr(g, "rect", None)}
    scored = [v for v in out.values() if v["want"] is not None]
    return {"pairs": out, "wrong": sum(1 for v in scored if v["changed"] != v["want"]), "scored": len(scored)}


def check_ms(pairs) -> dict:
    from freefall.capture.gate import ChangeGate

    by = {p[0]: p for p in pairs}
    a, small, page = by["typed one character"][1], by["typed one character"][2], by["new page"][2]
    out = {}
    for name, seq in (("idle", [a] * 201), ("small change", [a, small] * 101), ("broad change", [a, page] * 101)):
        g = ChangeGate()
        g.check(seq[0], 0.0)
        xs = []
        for i, img in enumerate(seq[1:]):
            t = time.perf_counter()
            g.check(img, 0.01 * (i + 1))
            xs.append((time.perf_counter() - t) * 1000)
        out[name] = stat(xs)
    return out


class _Backend:
    name = "bench"

    def __init__(self, img):
        self.img = img

    def grab(self, display, max_edge):
        return self.img


def _one(before, after, rng) -> tuple[float | None, float | None]:
    from freefall.capture.capturer import Capturer
    from freefall.capture.gate import ChangeGate
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock

    clock, ring, be = SessionClock(), FrameRing(16), _Backend(before)
    cap = Capturer(be, None, clock, ring, fps=4.0, gate=ChangeGate(1.5, 2.0)).start()
    try:
        time.sleep(0.6 + rng.uniform(0, 0.25))  # a random point in the 250 ms grab period
        switch = clock.now()
        be.img = after
        pixels = changed = None
        end = time.monotonic() + CAP_S
        while time.monotonic() < end and changed is None:
            for f in ring.latest(16):
                if f.t > switch:
                    pixels = (f.t - switch) * 1000 if pixels is None else pixels
                    if f.changed:
                        changed = (f.t - switch) * 1000
                        break
            time.sleep(0.003)
        return pixels, changed
    finally:
        cap.stop()


def changed_ms(pairs, runs: int) -> dict:
    rng = random.Random(1)
    out, every = {}, []
    for name, before, after, want in pairs:
        if not want or name == "new page":
            continue
        res = [_one(before, after, rng) for _ in range(runs)]
        ch = [c for _, c in res if c is not None]
        every += [c if c is not None else CAP_S * 1000 for _, c in res]
        out[name] = {
            "new_pixels_ms": stat([p for p, _ in res if p is not None]),
            "changed_frame_ms": stat(ch),
            "changed_within_cap": f"{len(ch)}/{runs}",
        }
    out["all"] = {"changed_frame_ms_miss_as_cap": stat(every)}
    return out


def measure(runs: int) -> dict:
    pairs = frames()
    return {"verdicts": verdicts(pairs), "check_ms": check_ms(pairs), "changed": changed_ms(pairs, runs)}


def fmt(v) -> str:
    return "-" if v is None else f"{v:.2f}" if v < 10 else f"{v:.0f}"


def report(name: str, r: dict) -> None:
    v = r["verdicts"]
    print(f"\n{name}: wrong verdicts {v['wrong']}/{v['scored']}")
    for pair, x in v["pairs"].items():
        mark = "" if x["want"] is None or x["changed"] == x["want"] else "  WRONG"
        rect = "" if x.get("rect") is None else f" rect={x['rect']}"
        print(f"  {pair:20s} changed={x['changed']!s:5s} score={x['score']:.3f}{rect}{mark}")
    print("  check ms: " + "; ".join(f"{k} {fmt(s['p50'])} / {fmt(s['p95'])}" for k, s in r["check_ms"].items()))
    print("  | change | new pixels p50 | p95 | changed frame p50 | p95 | changed within 2.5 s |")
    print("  |---|---:|---:|---:|---:|---:|")
    for pair, x in r["changed"].items():
        if pair != "all":
            p, c = x["new_pixels_ms"], x["changed_frame_ms"]
            print(
                f"  | {pair} | {fmt(p['p50'])} | {fmt(p['p95'])} | {fmt(c['p50'])} | {fmt(c['p95'])} | "
                f"{x['changed_within_cap']} |"
            )
    a = r["changed"]["all"]["changed_frame_ms_miss_as_cap"]
    print(f"  changed frame, all changes (a miss counts as {CAP_S * 1000:.0f}): {fmt(a['p50'])} / {fmt(a['p95'])} ms")


def run_ref(ref: str, runs: int) -> dict:
    """This script against a release's src, in a detached worktree it adds and removes."""
    commit = RELEASES.get(ref) or ref
    wt = ROOT / ".scratch" / f"gate-ref-{ref}"
    if wt.exists():
        raise SystemExit(f"{wt} already exists; remove it yourself and run again")
    subprocess.run(
        ["git", "-C", str(ROOT), "worktree", "add", "--detach", str(wt), commit], check=True, capture_output=True
    )
    try:
        env = {**os.environ, "PYTHONPATH": str(wt / "src")}
        py = str(VENV_PY) if VENV_PY.exists() else sys.executable
        out = subprocess.run(
            [py, __file__, "--runs", str(runs), "--json"], env=env, check=True, capture_output=True, text=True
        ).stdout
        return json.loads(out)
    finally:
        subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt)], check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=20, help="capture runs per change")
    ap.add_argument("--ref", help="also measure this release's (or commit's) gate")
    ap.add_argument("--json", action="store_true", help="print the numbers as JSON only")
    args = ap.parse_args()
    if "PYTHONPATH" not in os.environ:
        sys.path.insert(0, str(ROOT / "src"))
    if args.json:
        print(json.dumps(measure(args.runs)))
        return 0
    print("Synthetic frames drawn with Pillow, no screen and no model; Freefall's change gate only.")
    report("this checkout", measure(args.runs))
    if args.ref:
        report(args.ref, run_ref(args.ref, args.runs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
