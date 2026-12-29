"""The app-mode request waits for the start app to settle before the chord
(tests/e2e_macos/helpers/agent_service.sh, front_settled).

The start step brings the case's app forward, and the request's chord came
about a second later, while a cold VS Code was still launching: the chord's
popover was gone when Freefall read the focus, and the request text went into
the editor (editor-004, editor-006). Now the chord waits until the front
window is drawn and the focus is inside it, 3 s at most, then goes anyway.

The service types as the user, so it never runs here: its settle function
runs with osascript replaced by a fake on PATH, and its order is read from
the source.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SERVICE = Path(__file__).resolve().parents[1] / "tests" / "e2e_macos" / "helpers" / "agent_service.sh"
TEXT = SERVICE.read_text()
SETTLE = TEXT[TEXT.index("SETTLE_S=") : TEXT.index("type_into_app() {")]

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None or shutil.which("perl") is None,
    reason="macOS and Linux only (bash, perl)",
)


def test_the_chord_waits_for_the_front_app_in_both_typing_paths():
    typing = TEXT[TEXT.index("type_into_app() {") :]
    typing = typing[: typing.index("\n}\n")]
    # After the VM check, before the first key (the chord is the first osascript
    # in both the Unicode and the keystroke path).
    assert typing.index("in_vm ||") < typing.index("front_settled") < typing.index("osascript")
    assert typing.count("front_settled") == 1 and typing.index("front_settled") < typing.index("if LC_ALL=C")
    # Settled means: the front app has a window with a size, and the focused
    # element's window is that window; capped by perl's alarm.
    for part in (
        "first application process whose frontmost is true",
        "count of windows of p",
        "size of w",
        '"AXFocusedUIElement"',
        '"AXWindow"',
    ):
        assert part in SETTLE, part
    assert "SETTLE_S=3" in SETTLE and "alarm shift" in SETTLE


def _run(tmp_path: Path, fake: str, settle_s: int = 1) -> tuple[subprocess.CompletedProcess, float]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    osa = bin_dir / "osascript"
    osa.write_text("#!/bin/bash\n" + fake)
    osa.chmod(0o755)
    t0 = time.monotonic()
    r = subprocess.run(
        ["bash", "-c", SETTLE + f"SETTLE_S={settle_s}\nfront_settled\n"],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return r, time.monotonic() - t0


@needs_bash
def test_a_settled_app_goes_at_once(tmp_path):
    r, took = _run(tmp_path, "sleep 0.2\necho settled\n", settle_s=10)
    assert r.returncode == 0 and r.stdout.strip() == "front app settled"
    assert took < 5  # far from the 10 s cap: it did not wait for it


@needs_bash
def test_an_app_that_never_settles_is_cut_off_at_the_cap(tmp_path):
    # A launch that never ends: the loop is stopped at SETTLE_S, then the chord goes.
    r, took = _run(tmp_path, "exec sleep 30\n", settle_s=1)
    assert r.returncode == 0
    assert r.stdout.strip() == "front app not settled after 1 s: chord sent anyway"
    assert 0.9 < took < 6  # cut off near 1 s (loose above: a loaded machine starts slowly)
    # System Events failing outright is no wait at all, and says so.
    r, took = _run(tmp_path, "echo 'execution error' >&2\nexit 1\n")
    assert r.stdout.strip().startswith("front app not settled") and took < 5


def test_a_drawn_window_with_no_readable_focus_counts_after_one_second():
    # A cold VS Code: its window is drawn by about 0.6 s, its focus reads
    # missing value for 7 s or more. The same window drawn for 1 s, timed on a
    # millisecond clock from when it was first seen, counts (a count of reads
    # took 2.2 s on a test Mac); a new window starts the clock again.
    assert "SETTLE_DRAWN_MS=1000" in SETTLE and "delay 0.1" in SETTLE
    assert "if f is missing value then" in SETTLE
    assert "if (my now_ms()) - firstSeen >= needed then return" in SETTLE
    assert (
        'if here is not seen then\n      set seen to here\n      if here is not "" then set firstSeen to my now_ms()'
        in SETTLE
    )
    assert "Time::HiRes" in SETTLE
    # Nothing is set on the app (AXManualAccessibility would change what Freefall sees).
    assert "AXManualAccessibility" not in SETTLE.split("SETTLE_SCRIPT=", 1)[1]
    assert "set value of attribute" not in SETTLE


def _script() -> str:
    body = SETTLE.split("SETTLE_SCRIPT='", 1)[1]
    return body[: body.index("end now_ms'") + len("end now_ms")]


@pytest.mark.skipif(shutil.which("osacompile") is None, reason="macOS only (osacompile)")
def test_the_settle_script_compiles(tmp_path):
    # Compiled, never run: a reserved word (an earlier draft named a variable
    # `since`) fails here instead of on a test Mac.
    src = tmp_path / "settle.applescript"
    src.write_text(_script() + "\n")
    r = subprocess.run(["osacompile", "-o", str(tmp_path / "settle.scpt"), str(src)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@needs_bash
def test_the_drawn_answer_sends_the_chord_and_says_so(tmp_path):
    # The fake records the milliseconds it was given (osascript -e SCRIPT 1000).
    r, took = _run(tmp_path, f'echo "$3" > {tmp_path}/needed\necho drawn\n', settle_s=10)
    assert r.returncode == 0
    assert r.stdout.strip() == "front app window drawn for 1 s, its focus not readable: chord sent"
    assert (tmp_path / "needed").read_text().strip() == "1000" and took < 5
