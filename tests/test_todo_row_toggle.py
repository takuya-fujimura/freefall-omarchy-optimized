"""real-402: a press on a reminder's row ("Incomplete, New Reminder, ...")
was AXPress, and Reminders marked the reminder complete; the task only meant
to pick the row. The Mac client now selects such a row, and presses it only
when the line carries `toggle`, which the brain sets on element presses of a
task that asks to complete or uncomplete a to-do.

Offline: fake provider and decider, synthetic frames, loopback WebSocket.
"""

import asyncio

import pytest

from freefall.brain import loop
from freefall.brain.loop import _flagged, toggle_task
from freefall.commands import Command
from freefall.safety.gate import Verdict

from test_secure_field_retry import _client
from test_server import send, until

ASKS = [
    "mark the milk reminder as done",
    "Mark call mum complete",
    "check off buy milk",
    "tick off the first two reminders",
    "complete the call mum reminder",
    "uncomplete the renew passport reminder",
    "mark it not done",
    "cross milk off my list",
]
NEVER = [
    "remind me to call mum tomorrow at 9 am",
    "remind me to complete my tax return",
    "remind me to mark the essay done",
    "complete the form",
    "check the weather",
    "show completed reminders",
    "make a reminder to finish the task list",
]


@pytest.mark.parametrize("task", ASKS)
def test_a_task_that_asks_to_change_a_done_state_toggles(task):
    assert toggle_task(task)


@pytest.mark.parametrize("task", NEVER)
def test_a_new_reminder_or_other_task_never_toggles(task):
    assert not toggle_task(task)


def test_only_element_presses_carry_the_flag():
    press = Command("el_press", {"el": 13, "table": "t1"}, "press #13", 0)
    key = Command("press", {"keys": ["return"]}, "press return", 0)
    click = Command("click", {"x": 1, "y": 2}, "click 1 2", 0)
    task = "mark the milk reminder as done"
    assert _flagged(press, Verdict("allow"), task=task).args.get("toggle") is True
    assert "toggle" not in _flagged(key, Verdict("allow"), task=task).args
    assert "toggle" not in _flagged(click, Verdict("allow"), task=task).args
    plain = _flagged(press, Verdict("allow"), task="remind me to call mum tomorrow at 9 am")
    assert "toggle" not in plain.args


_runner: asyncio.Runner | None = None


@pytest.fixture(autouse=True)
def _one_loop_per_test():
    global _runner
    with asyncio.Runner() as _runner:
        yield
    _runner = None


def _sent_press(monkeypatch, toggles: bool) -> dict:
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')
    if toggles:
        monkeypatch.setattr(loop, "toggle_task", lambda task: True)

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            await send(
                ws,
                "ax.elements",
                table="t1",
                frame_seq=17,
                frame=[128, 96],
                elements=[
                    dict(n=1, role="AXCell", title="Incomplete, call mum, Reminders, Today", x=4, y=10, w=80, h=16)
                ],
            )
            await asyncio.sleep(0.05)
            work = asyncio.create_task(s.call("act", lines=["press #1"]))
            c1 = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=c1["cmd_id"], at=1, ok=True)])
            await asyncio.wait_for(work, 5)
            return c1

    return _runner.run(go())


def test_the_wire_item_carries_toggle_only_when_the_task_asks(monkeypatch):
    assert "toggle" not in _sent_press(monkeypatch, toggles=False)


def test_a_toggle_task_press_goes_out_with_the_flag(monkeypatch):
    assert _sent_press(monkeypatch, toggles=True).get("toggle") is True
