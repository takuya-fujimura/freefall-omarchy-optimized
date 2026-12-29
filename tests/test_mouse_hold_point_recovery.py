"""`hold mouse` with no known point is refused by the brain before the gate
judges it (a refused release could not go back to where the button went
down). The button never goes down. The task is planned again with the reason
instead of stopping, at most MAX_RECOVERIES times in a row; any gate deny still
stops as before.
"""

import asyncio
import json

import pytest

from freefall.brain.loop import HOLD_POINT_RECOVERIES
from freefall.safety.gate import SafetyGate, Verdict
from freefall.server.dispatch import MAX_RECOVERIES
from test_brain import _live

MOVE_FIRST = "move the pointer to the start point first (move X Y), then hold mouse"
TASK = "copy how tall Mount Everest is from this page into a new TextEdit document"


async def lines_until(ws, ack, last):
    """Ack every command the client gets until `last` goes out; the lines in
    order, and the task states seen on the way."""
    out, states = [], []
    async with asyncio.timeout(10):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] == "task.updated":
                states.append(event["data"].get("state"))
            if event["type"] != "computer.commands":
                continue
            for c in event["data"]["cmds"]:
                out.append(c["line"])
                await ack(ws, c)
                if c["line"] == last:
                    return out, states


RETRY = ["move 60 40", "hold mouse left", "move 90 40", "release mouse"]


@pytest.mark.usefixtures("unnamed_points_run")  # the release lands on no named element
@pytest.mark.parametrize(
    "before",
    [
        [["hold mouse left", "move 90 40"]],  # the move after the hold
        # Lines after the refused hold, on a screen that did not change: the
        # hold never ran, so the no-progress guard must not skip the retry.
        [["press cmd+2", "wait 100"], ["hold mouse left", "drag 60 40 90 40", "press cmd+x"]],
    ],
)
def test_the_planner_reads_why_the_hold_was_refused_and_holds_after_a_move(monkeypatch, before):
    from brain_host import as_brain_host
    from test_background_recovery import planner
    from test_server import ack, client, send

    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [*before, RETRY], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            await send(ws, "client.state", held=[], frontmost_app="Google Chrome")
            await send(ws, "input.text.append", text=TASK)
            out, states = await lines_until(ws, ack, "release mouse")
            assert "stopped" not in states, states
            return out

    out = asyncio.run(run())
    # No line of the refused turn went out; the hold went out after its move.
    assert out == [line for turn in before[:-1] for line in turn] + RETRY, out
    assert len(seen) == len(before) + 1
    assert MOVE_FIRST in seen[-1][1]


@pytest.mark.usefixtures("unnamed_points_run")  # the release lands on no named element
def test_a_move_cut_by_a_stale_target_gives_the_next_turns_hold_no_point(monkeypatch):
    from brain_host import as_brain_host
    from test_background_recovery import planner
    from test_server import ack, client, frame, send

    as_brain_host(monkeypatch, "macos")
    seen = []
    # Turn 1's move is cut (stale_target); turn 2 starts with a bare hold.
    planner(monkeypatch, [["move 60 40"], ["hold mouse left", "move 90 40", "release mouse"], RETRY], seen)

    async def run():
        out, states = [], []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 5
            await send(ws, "client.state", held=[], frontmost_app="Google Chrome")
            await send(ws, "input.text.append", text=TASK)
            async with asyncio.timeout(10):
                while out[-1:] != ["release mouse"]:
                    event = json.loads(await ws.recv())
                    if event["type"] == "task.updated":
                        states.append(event["data"].get("state"))
                    if event["type"] != "computer.commands":
                        continue
                    for c in event["data"]["cmds"]:
                        out.append(c["line"])
                        if len(out) == 1:
                            await ack(ws, c, ok=False)  # stale_target: the move did not run
                            await ws.send(frame(18))
                            await send(ws, "media.frame.meta", seq=18, display=7)
                        else:
                            await ack(ws, c)
        return out, states

    out, states = asyncio.run(run())
    # The bare hold of turn 2 never went out: it had no point.
    assert out == ["move 60 40", *RETRY], out
    assert "stopped" not in states, states
    assert len(seen) == 3
    assert MOVE_FIRST in seen[2][1]


def test_holds_refused_in_a_row_still_stop_the_task(monkeypatch):
    from brain_host import as_brain_host
    from test_background_recovery import planner
    from test_server import client, send, until

    as_brain_host(monkeypatch, "macos")
    seen = []
    # Another hold every turn (the same line again is the repeat guard's).
    planner(monkeypatch, [[f"hold mouse {b}"] for b in ("left", "right", "middle", "left", "right")], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 8
            await send(ws, "client.state", held=[], frontmost_app="Google Chrome")
            await send(ws, "input.text.append", text=TASK)
            return await until(ws, "task.updated", state="stopped")

    stopped = asyncio.run(run())
    assert len(seen) == MAX_RECOVERIES + 1, len(seen)
    assert any("hold mouse needs a move or click first" in n for n in stopped["notes"]), stopped["notes"]


def test_a_gate_deny_still_stops_on_its_first_turn(monkeypatch):
    from brain_host import as_brain_host
    from test_background_recovery import planner
    from test_server import client, send, until

    as_brain_host(monkeypatch, "macos")
    assess = SafetyGate.assess

    async def deny_the_click(self, cmd, *a, **kw):
        if cmd.verb == "click" and cmd.args.get("x") == 50:
            return Verdict("deny", "sends a message", None, 0.0, "floor profile")
        return await assess(self, cmd, *a, **kw)

    monkeypatch.setattr(SafetyGate, "assess", deny_the_click)
    seen = []
    planner(monkeypatch, [["click 50 40 left"], ["move 60 40", 'done "sent"']], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            await send(ws, "client.state", held=[], frontmost_app="Google Chrome")
            await send(ws, "input.text.append", text=TASK)
            return await until(ws, "task.updated", state="stopped")

    asyncio.run(run())
    assert len(seen) == 1


# ------------------------------------------------------- the brain on its own
def test_the_brain_plans_again_after_a_hold_with_no_point():
    brain, provider, backend, _ = _live(
        ["hold mouse left\nmove 90 40\n", "move 60 40\nhold mouse left\nmove 90 40\nrelease mouse\n"],
        max_turns=2,
    )
    result = asyncio.run(brain.run("select the height on the page"))
    assert len(provider.calls) == 2, result
    assert MOVE_FIRST in provider.calls[1]["messages"][-1].content
    kinds = [e.kind for e in backend.posted]
    assert kinds.count("mouse_down") == 1 and kinds.count("mouse_up") == 1
    # The button went down only after the move to the start point.
    assert "mouse_move" in kinds[: kinds.index("mouse_down")]


def test_a_move_skipped_after_the_refused_hold_gives_the_next_hold_no_point():
    # The move after the refused hold was planned but never ran: the next
    # turn's hold, with no move of its own, is refused again.
    brain, provider, backend, _ = _live(
        [
            "hold mouse left\nmove 90 40\n",
            "hold mouse left\nmove 90 40\nrelease mouse\n",
            "move 60 40\nhold mouse left\nrelease mouse\n",
        ],
        max_turns=3,
    )
    asyncio.run(brain.run("select the height on the page"))
    assert len(provider.calls) == 3
    kinds = [e.kind for e in backend.posted]
    assert kinds.count("mouse_down") == 1  # only the third turn's, after its own move
    assert "mouse_move" in kinds[: kinds.index("mouse_down")]


@pytest.mark.parametrize("reason", ["needs_replan", "user key_down"])
def test_a_move_cut_by_an_interrupt_gives_the_next_turns_hold_no_point(reason):
    from test_takeover_recovery import Idle, make

    # The interrupt lands after the click (the first 12 characters stream
    # first): the move and the hold after it are skipped, never run.
    brain, provider, printed = make(
        [
            "click 10 10\nmove 500 500\nhold mouse left\n",
            "hold mouse left\nrelease mouse\n",
            "move 100 100\nhold mouse left\nrelease mouse\n",
        ],
        reason=reason,
        idle=Idle(5.0),
        max_turns=3,
    )
    provider.chunk = 12
    asyncio.run(brain.run("select the height on the page"))
    assert len(provider.calls) == 3, printed
    # Turn 2's bare hold was refused for having no point; turn 3 moved first.
    assert MOVE_FIRST in provider.calls[2]["messages"][1].content
    assert any("hold mouse needs a move or click first" in line for line in printed), printed


def test_the_brain_stops_once_holds_with_no_point_pass_the_limit():
    scripts = [f"hold mouse {b}\n" for b in ("left", "right", "middle", "left", "right")]
    brain, provider, backend, _ = _live(scripts, max_turns=6)
    result = asyncio.run(brain.run("select the height on the page"))
    assert result.status == "stopped", result
    assert len(provider.calls) == HOLD_POINT_RECOVERIES + 1
    assert not any(e.kind == "mouse_down" for e in backend.posted)
