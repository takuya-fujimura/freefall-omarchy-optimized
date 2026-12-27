"""Limits on going on after a covered window (Windows app, Background mode).

The task goes on after a refusal for another window in front, but not for ever,
and not blindly: two refusals in a row are told to the model, the third ends
the task; a click that may be half done is never called a line that did not
run; and nothing after a refused line reaches the client in that turn.
Synthetic frames and a scripted model, no app, no input.
"""

import asyncio
import json

import pytest

import brain_host
from freefall.brain.loop import REJECTED_FEEDBACK
from freefall.server.dispatch import MAX_RECOVERIES
from test_frame_hold_recovery import acting_lock  # noqa: F401
from test_server import client, send, until
from test_window_out_of_sight import answer, picture, planner


@pytest.fixture(autouse=True)
def windows_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "windows")


async def serve(ws, work, refuse):
    """Answer every line until the task ends: `refuse(line, i)` gives the error
    for the i-th line, or None to take it. A new picture follows each line.
    Returns the lines the client got."""
    got, seq = [], 17
    while not work.done():
        nxt = asyncio.create_task(until(ws, "computer.commands"))
        await asyncio.wait({work, nxt}, return_when=asyncio.FIRST_COMPLETED)
        if not nxt.done():
            nxt.cancel()
            await asyncio.gather(nxt, return_exceptions=True)
            break
        command = nxt.result()["cmds"][0]
        got.append(command["line"])
        await answer(ws, command, refuse(command["line"], len(got) - 1))
        seq += 1
        await asyncio.sleep(0.05)
        await picture(ws, seq, ("black", "white")[seq % 2])  # every line shows
    return got


@pytest.mark.parametrize(
    "lines", [["click 10 10", "click 20 20", "click 30 30"], ["press down", "press up", "press left"]]
)
def test_the_third_refusal_in_a_row_ends_the_task(lines):
    """Each turn tries another place; the app refuses each one for another window in front."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            b = planner(s, asked=asked)
            b.provider.scripts = [line + "\n" for line in lines] + ['click 40 40\ndone "ok"\n']
            work = asyncio.create_task(b.run("press the button"))
            got = await serve(ws, work, lambda line, i: "off_target_window")
            result = await asyncio.wait_for(work, 5)
            assert result.status == "stopped", result
            assert got == lines  # the fourth turn never came
            assert len(asked) == MAX_RECOVERIES + 1 == 3
            assert all("another window" in prompt for prompt in asked[1:])

    asyncio.run(run())


def test_a_step_that_runs_starts_the_count_again():
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            b = planner(s)
            lines = ["click 10 10", "click 20 20", "click 30 30", "click 40 40"]
            b.provider.scripts = [line + "\n" for line in lines] + ['click 50 50\ndone "ok"\n']
            work = asyncio.create_task(b.run("press the button"))
            got = await serve(
                ws,
                work,
                lambda line, i: "off_target_window" if line in ("click 10 10", "click 20 20", "click 40 40") else None,
            )
            result = await asyncio.wait_for(work, 8)
            assert got == lines + ["click 50 50", 'done "ok"']
            assert result.status == "done", result

    asyncio.run(run())


@pytest.mark.parametrize("line", ["click 10 10", "double 10 10", "scroll 10 10 2 -3"])
def test_a_refused_click_is_told_as_maybe_half_done_never_as_not_run(line):
    """The generic "rejected and did not run" note would contradict it."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            work = asyncio.create_task(planner(s, line, asked=asked).run("press the button"))
            got = await serve(ws, work, lambda sent, i: "off_target_window" if i == 0 else None)
            assert (await asyncio.wait_for(work, 5)).status == "done"
            assert got[0] == line and len(asked) == 2
            assert "It may have been partly done, so look at the new screenshot" in asked[1]
            assert "did not run" not in asked[1] and REJECTED_FEEDBACK not in asked[1]

    asyncio.run(run())


def test_a_key_that_was_refused_is_told_as_not_run():
    """The app looks once before the first key: nothing went out."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            work = asyncio.create_task(planner(s, "press down", asked=asked).run("press the button"))
            await serve(ws, work, lambda sent, i: "off_target_window" if i == 0 else None)
            assert (await asyncio.wait_for(work, 5)).status == "done"
            assert "press down did not run: another window is in front there" in asked[1]
            assert "partly done" not in asked[1]

    asyncio.run(run())


def test_the_lines_after_a_refused_one_never_reach_the_client():
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            work = asyncio.create_task(planner(s, "click 10 10\nclick 30 30\npress enter").run("press the button"))
            got = await serve(ws, work, lambda sent, i: "off_target_window" if i == 0 else None)
            assert (await asyncio.wait_for(work, 5)).status == "done"
            assert got == ["click 10 10", "click 10 10", 'done "ok"']

    asyncio.run(run())


def test_a_refused_drag_still_ends_the_task():
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            work = asyncio.create_task(planner(s, "drag 10 10 50 50", asked=asked).run("move the slider"))
            got = await serve(ws, work, lambda sent, i: "off_target_window")
            assert (await asyncio.wait_for(work, 5)).status == "stopped"
            assert got == ["drag 10 10 50 50"] and len(asked) == 1

    asyncio.run(run())


async def serve_asking(ws, work, refuse, asks):
    """As serve, and say yes to every question, keeping what each one said."""
    got, seq = [], 17
    while not work.done():
        nxt = asyncio.create_task(ws.recv())
        await asyncio.wait({work, nxt}, return_when=asyncio.FIRST_COMPLETED)
        if not nxt.done():
            nxt.cancel()
            await asyncio.gather(nxt, return_exceptions=True)
            break
        event = json.loads(nxt.result())
        data = event["data"]
        if event["type"] == "confirm.request":
            asks.append((len(got), data["summary"]))
            await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=True)
        elif event["type"] == "computer.commands":
            command = data["cmds"][0]
            got.append(command["line"])
            await answer(ws, command, refuse(command["line"], len(got) - 1))
            seq += 1
            await asyncio.sleep(0.05)
            await picture(ws, seq, ("black", "white")[seq % 2])
    return got


@pytest.mark.parametrize("confirmations", [False, True])
def test_a_refused_text_with_a_return_counts_as_sent(confirmations):
    """`type "a\\nb"` in a chat: the Return may have sent "a" before the app
    found the window over the place. Typed again, it asks as a second send."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            b = planner(s)
            b.cfg.confirmations = confirmations
            b.provider.scripts = ['type "a\\nb"\n', 'type "a\\nb"\ndone "sent"\n']
            work = asyncio.create_task(b.run("send Sam a message in the chat"))
            asks = []
            got = await serve_asking(ws, work, lambda line, i: "off_target_window" if i == 0 else None, asks)
            assert (await asyncio.wait_for(work, 5)).status == "done"
            assert got == ['type "a\\nb"', 'type "a\\nb"', 'done "sent"']
            again = [summary for before, summary in asks if before == 1]
            assert again and "sends again" in again[-1], asks

    asyncio.run(run())


def test_control_a_refused_key_posted_nothing_and_does_not_count_as_sent():
    """Return refused before it went out: pressing it again is the first send."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            b = planner(s)
            b.provider.scripts = ["press enter\n", 'press enter\ndone "sent"\n']
            work = asyncio.create_task(b.run("send Sam a message in the chat"))
            asks = []
            got = await serve_asking(ws, work, lambda line, i: "off_target_window" if i == 0 else None, asks)
            assert (await asyncio.wait_for(work, 5)).status == "done"
            assert got == ["press enter", "press enter", 'done "sent"']
            assert not any("sends again" in summary for _, summary in asks), asks

    asyncio.run(run())
