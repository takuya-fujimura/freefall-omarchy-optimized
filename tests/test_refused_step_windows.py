"""Windows app, Background mode: one step the app cannot do is feedback, not the end of the task.

The client answers with the texts of clients/windows/src/uia.rs plan_act, win/ax.rs act and background.rs messages.
For each of them nothing was sent to the app. The model should hear why and get another turn, as it does for a greyed-out
button. Real WebSocket frames, a made-up model, no app, no input.
"""

import asyncio
import json

import pytest

from freefall.server.dispatch import MAX_RECOVERIES, recoverable
from brain_host import as_brain_host
from test_background_recovery import planner, refuse
from test_elements import client, payload
from test_server import ack, frame, send

SLIDER = dict(n=1, role="slider", title="Volume", x=4, y=10, w=80, h=16)
TOTAL = dict(n=1, role="field", title="Total", x=4, y=10, w=80, h=16)
NO_PRESS = "bad_command: element has no press action"
READ_ONLY = "bad_command: the field is read-only"
UNREADABLE = "bad_command: could not read the current field value"
NO_POINT = "bad_command: no point for the click"

STEPS = [
    pytest.param(["press #1"], NO_PRESS, "press action", id="press a slider"),
    pytest.param(['type #1 "8"'], READ_ONLY, "cannot be written", id="type into a read-only field"),
    pytest.param(['type #1 "8"'], UNREADABLE, "cannot be written", id="a field that cannot be read"),
    pytest.param(["move 20 20", "hold mouse left"], NO_POINT, "cannot be held", id="hold the mouse button"),
]


def task(monkeypatch, turns, error, times=1, moves=False):
    """The app takes every line, but it refuses the last line of the first turn, `times` times.
    With `moves`, a changed frame follows each line the app takes (done needs a change, public #1297).
    Returns how the task ended and what the model read on each turn."""
    as_brain_host(monkeypatch, "windows")
    seen, left, seq = [], [times], [17]
    planner(monkeypatch, turns, seen)

    async def run():
        async with client("background", platform="windows", decider="fake") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "ax.elements", **payload(TOTAL if error in (READ_ONLY, UNREADABLE) else SLIDER))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="please set the volume to eight")
            while True:
                e = json.loads(await ws.recv())
                if e["type"] == "computer.commands":
                    line = e["data"]["cmds"][0]
                    if line["line"] == turns[0][-1] and left[0]:
                        left[0] -= 1
                        await refuse(ws, line, error)
                    else:
                        await ack(ws, line)
                        if moves:
                            seq[0] += 1
                            await ws.send(frame(seq=seq[0], color="black" if seq[0] % 2 else "white"))
                elif e["type"] == "task.updated" and e["data"]["state"] in ("done", "stopped"):
                    return e["data"]["state"], [context for _, context in seen]

    return asyncio.run(asyncio.wait_for(run(), 20))


@pytest.mark.parametrize("lines, error, word", STEPS)
def test_the_model_hears_why_and_goes_on(monkeypatch, lines, error, word):
    end, read = task(monkeypatch, [lines, ['done "the volume is eight"']], error)
    assert end == "done"
    assert lines[-1] + " did not run" in read[1] and word in read[1]


@pytest.mark.parametrize("lines, error, word", STEPS)
def test_control_refused_every_time_it_still_ends(monkeypatch, lines, error, word):
    end, read = task(monkeypatch, [lines], error, times=99)
    assert end == "stopped" and len(read) <= MAX_RECOVERIES + 1


@pytest.mark.parametrize(
    "error",
    [
        "uia: act: 0x80131509",  # it may have been done: never tried again blindly
        "bad_command: secure text fields are never read or typed by element",
        "bad_command: something new",
    ],
)
def test_control_everything_else_still_ends_the_task(monkeypatch, error):
    end, read = task(monkeypatch, [["press #1"], ['done "x"']], error)
    assert end == "stopped" and len(read) == 1


def test_control_drive_mode_is_unchanged():
    for error in (NO_PRESS, READ_ONLY, UNREADABLE, NO_POINT):
        assert recoverable(error, "drive") is None  # the real pointer and keyboard


def test_control_nothing_refused(monkeypatch):
    end, read = task(monkeypatch, [["press #1"], ['done "the volume is eight"']], NO_PRESS, times=0, moves=True)
    assert end == "done" and len(read) == 2 and "did not run" not in read[1]
