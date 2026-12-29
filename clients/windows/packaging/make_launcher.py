"""Write bin\\freefall.exe and bin\\freefall-brain.exe for the MSI: pip's own launchers.

build-msi.ps1 runs this with the build venv's Python, after it installs the
pip pinned in build-pip-lock.txt, so each launcher is the one pip writes for
every console script: distlib's t64.exe with a small zip after it. freefall
runs `freefall.cli:main`; freefall-brain runs the script freefall-brain.py
next to this file (`freefall.cli serve`). No program of our own ships;
scripts/ci/check_msi.py checks the t64.exe part against its SHA-256.

The shebang names the bundled Python relative to the launcher
(`<launcher_dir>\\..\\brain\\python\\python.exe`), so it works wherever the MSI
installs, and holds no build-machine path. The launcher hands its own command
line on to that Python as it was typed: cmd.exe does not parse it a second
time, so `freefall run "a&calc"` passes `a&calc` as one argument and runs
nothing else (public #2555; a .cmd with %* ran the tail).

  python -I make_launcher.py <bin dir> [--python REL] [--entry "name = module:function"] [--script FILE]
"""

from __future__ import annotations

import argparse
import os
import sys

DEFAULT_PYTHON = "..\\brain\\python\\python.exe"
DEFAULT_ENTRY = "freefall = freefall.cli:main"
DEFAULT_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "freefall-brain.py")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="write pip's console-script launchers for freefall and freefall-brain")
    p.add_argument("bin_dir", help="folder to write the launchers into")
    p.add_argument("--python", default=DEFAULT_PYTHON, help="python.exe relative to the launcher's folder")
    p.add_argument("--entry", action="append", help="console-script spec: name = module:function (repeatable)")
    p.add_argument("--script", action="append", help="a #!python script to wrap, named after its file (repeatable)")
    args = p.parse_args(argv)
    if os.name != "nt":
        print("make_launcher: Windows only (pip writes .exe launchers on Windows)", file=sys.stderr)
        return 2
    if os.path.isabs(args.python) or '"' in args.python:
        print("make_launcher: --python must be a plain path relative to the launcher", file=sys.stderr)
        return 2
    if args.entry is None and args.script is None:
        args.entry, args.script = [DEFAULT_ENTRY], [DEFAULT_SCRIPT]
    from pip._vendor.distlib.scripts import ScriptMaker

    # source_dir "": --script paths are used as given (distlib joins them to it).
    maker = ScriptMaker("", args.bin_dir, add_launchers=True)
    maker.executable = '"<launcher_dir>\\' + args.python + '" -I -B'
    maker.variants = {""}
    names = [e.split("=", 1)[0].strip() for e in args.entry or []]
    names += [os.path.splitext(os.path.basename(s))[0] for s in args.script or []]
    made = []
    for spec in (args.entry or []) + (args.script or []):
        made += maker.make(spec)
    want = [os.path.join(args.bin_dir, n + ".exe") for n in names]
    if sorted(os.path.normcase(m) for m in made) != sorted(os.path.normcase(w) for w in want):
        print(f"make_launcher: expected {want}, pip wrote {made}", file=sys.stderr)
        return 1
    for w in want:
        print(f"launcher: {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
