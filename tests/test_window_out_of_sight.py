"""Background mode while the app's window is covered or put away (minimized, Win+D, another desktop).

The task goes on: the model is told about a place another window covers, and while the client holds its pictures
(client.state, frames_held) the next turn waits for them.
"""

import asyncio

import pytest

import brain_host
from freefall.providers.fake import FakeProvider
from test_frame_hold_recovery import acting_lock, clear  # noqa: F401
from test_frames_held import state
from test_server import client, frame, send, until

AWAY = "the window is minimized or on another desktop"


@pytest.fixture(autouse=True)
def windows_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "windows")


def planner(s, first="click 10 10", limit=5.0, asked=None):
    class Model(FakeProvider):
        async def stream(self, messages, **kwargs):
            if asked is not None:
                asked.append(str(messages[-1].content))
            async for piece in super().stream(messages, **kwargs):
                yield piece

    b = s.brain(planning=True, model=Model(script=[first + "\n", 'click 10 10\ndone "ok"\n'], first_token_s=0.2))
    b.cfg.verify_done = False
    b.cfg.early_done_threshold = None
    b.cfg.replan_check = False
    b.cfg.frames_held_max_s = limit
    return b


async def answer(ws, command, error=None):
    result = dict(cmd_id=command["cmd_id"], at=1, ok=error is None, **({"error": error} if error else {}))
    await send(ws, "computer.command.results", results=[result])


async def picture(ws, seq, color="white"):
    await ws.send(frame(seq, color))
    await send(ws, "media.frame.meta", seq=seq, display=7)


async def finishes(ws, work, on_frame):
    """The click goes out once more, on the right picture, and the task is done."""
    command = (await until(ws, "computer.commands"))["cmds"][0]
    assert command["line"] == "click 10 10" and command["frame_seq"] == on_frame
    await answer(ws, command)
    await picture(ws, on_frame + 1, "black")  # the click shows
    await answer(ws, (await until(ws, "computer.commands"))["cmds"][0])  # the done line
    assert (await asyncio.wait_for(work, 5)).status == "done"


async def refuse_first(ws, line, error):
    command = (await until(ws, "computer.commands"))["cmds"][0]
    assert command["line"] == line
    await answer(ws, command, error)


@pytest.mark.parametrize("line", ["click 10 10", 'type "one\\ttwo"', 'type "one\\ntwo"'])
def test_a_click_where_another_window_is_in_front_is_told_to_the_model(line):
    """Its first half may have gone out, so the next turn waits for a picture from after the refusal.
    The gate asks before a text with a Tab or a Return in it; the user says yes."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            work = asyncio.create_task(planner(s, line, asked=asked).run("press the button"))
            if line.startswith("type"):
                q = await until(ws, "confirm.request")
                await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            await answer(ws, (await until(ws, "computer.commands"))["cmds"][0], "off_target_window")
            await asyncio.sleep(0.4)
            assert len(asked) == 1 and not work.done()
            await picture(ws, 18)
            await finishes(ws, work, on_frame=18)
            assert "another window is over that place. It may have been partly done" in asked[1]
            assert "did not run" not in asked[1]

    asyncio.run(run())


def test_a_place_that_keeps_changing_does_not_end_the_task():
    """A caret or a spinner at the place to click: kept back three times, then it goes out."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            b = planner(s)
            b.provider.scripts = ["click 10 10\n"] * 3 + ['click 10 10\ndone "ok"\n']
            work = asyncio.create_task(b.run("press the button"))
            for i in range(3):
                await refuse_first(ws, "click 10 10", "stale_target")
                await picture(ws, 18 + i, "black" if i == 1 else "white")
            await finishes(ws, work, on_frame=20)

    asyncio.run(run())


def test_no_new_picture_after_a_refused_click_ends_the_task():
    """The screen the model knows may be older than the half of the click that went out."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            work = asyncio.create_task(planner(s, asked=asked).run("press the button"))
            await refuse_first(ws, "click 10 10", "off_target_window")
            result = await asyncio.wait_for(work, 8)
            assert result.status == "stopped" and result.summary == "no fresh frame"
            assert len(asked) == 1

    asyncio.run(run())


def test_a_click_that_ran_after_a_refusal_is_a_plain_repeat_again():
    """Refused, then taken, then written once more on a still screen: that last one is skipped, no refusal."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            b = planner(s)
            b.provider.scripts = ["click 10 10\n", "click 10 10\n", 'click 10 10\ndone "ok"\n']
            b.cfg.max_turns = 3
            work = asyncio.create_task(b.run("press the button"))
            await refuse_first(ws, "click 10 10", "off_target_window")
            await asyncio.sleep(0.1)
            await picture(ws, 18)
            await answer(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await picture(ws, 19)
            last = (await until(ws, "computer.commands"))["cmds"][0]
            assert last["line"] == 'done "ok"'
            await answer(ws, last)
            assert (await asyncio.wait_for(work, 12)).summary != "command failed or denied"

    asyncio.run(run())


@pytest.mark.parametrize("line", ['type "hello"', "press down"])
def test_keys_refused_for_another_window_did_not_run(line):
    """The app looks once, before the first key."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            asked = []
            work = asyncio.create_task(planner(s, line, asked=asked).run("write hello"))
            await refuse_first(ws, line, "off_target_window")
            await finishes(ws, work, on_frame=17)
            assert f"{line} did not run: another window is in front there" in asked[1]

    asyncio.run(run())


def test_the_window_goes_away_while_the_model_thinks():
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            work = asyncio.create_task(planner(s).run("press the button"))
            await state(ws, frames_held=AWAY)
            await asyncio.sleep(0.5)  # the model's click arrives now and is kept back
            assert not work.done(), work.result()
            await clear(ws, s)
            await picture(ws, 18)
            await finishes(ws, work, on_frame=18)

    asyncio.run(run())


@pytest.mark.parametrize("refusal", ["off_target_window", "stale_target"])
def test_the_client_refuses_a_click_while_the_window_is_away(refusal):
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            work = asyncio.create_task(planner(s).run("press the button"))
            command = (await until(ws, "computer.commands"))["cmds"][0]
            await state(ws, frames_held=AWAY)  # the client says so first, then refuses
            await answer(ws, command, refusal)
            await asyncio.sleep(0.3)
            assert not work.done(), work.result()
            await clear(ws, s)
            await picture(ws, 18)
            await finishes(ws, work, on_frame=18)

    asyncio.run(run())


def test_a_window_that_is_back_is_not_named_in_the_next_task():
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            await state(ws, frames_held=AWAY, frames_held_since=1.0)
            assert s.state["frames_held"] == AWAY
            await clear(ws, s)
            assert not {"frames_held", "frames_held_since"} & s.state.keys()

    asyncio.run(run())


def test_a_window_that_stays_away_ends_the_task_with_the_reason():
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            work = asyncio.create_task(planner(s, limit=0.3).run("press the button"))
            await state(ws, frames_held=AWAY)
            result = await asyncio.wait_for(work, 5)
            assert result.status == "error" and AWAY in result.error

    asyncio.run(run())


@pytest.mark.parametrize("error, tries", [("off_target_window", 2), ("element_disabled", 3)])
def test_a_press_the_app_never_took_does_not_end_as_done(error, tries):
    """The model writes the press and done in one turn, every turn. A greyed-out button is tried a third
    time, since nothing ran; a click that may have half run is not. Either way the task stops there."""

    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            work = asyncio.create_task(planner(s, 'click 10 10\ndone "ok"').run("press the button"))
            sent, seq = 0, 17
            while not work.done():
                command = asyncio.create_task(until(ws, "computer.commands"))
                await asyncio.wait({work, command}, return_when=asyncio.FIRST_COMPLETED)
                if not command.done():
                    command.cancel()
                    break
                command = command.result()["cmds"][0]
                click = command["line"].startswith("click")
                sent += click
                await answer(ws, command, error if click else None)
                seq += 1
                await asyncio.sleep(0.05)
                await picture(ws, seq)
            assert sent == tries and work.result().status == "stopped", (sent, work.result())

    asyncio.run(run())


@pytest.mark.parametrize(
    "platform, mode, error",
    [
        ("macos", "background", "off_target_window: the window is not in front"),
        ("macos", "background", "off_target_window"),
        ("windows", "background", "off_target_window: another window came to the front while typing"),
        ("windows", "drive", "off_target_window"),
    ],
)
def test_the_mac_app_and_drive_stop_as_before(monkeypatch, platform, mode, error):
    brain_host.as_brain_host(monkeypatch, platform)
    consent = {"drive_consent": True} if mode == "drive" else {}

    async def run():
        async with client(mode, target_app="FixtureApp", platform=platform, **consent) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"  # Drive takes no scripted planner; the model is still the fake
            work = asyncio.create_task(planner(s).run("press the button"))
            await answer(ws, (await until(ws, "computer.commands"))["cmds"][0], error)
            assert (await asyncio.wait_for(work, 5)).status == "stopped"

    asyncio.run(run())


@pytest.mark.parametrize("line, error", [("drag 10 10 50 50", "off_target_window"), ("click 10 10", "something new")])
def test_a_drag_or_an_unknown_error_still_stops_the_task(line, error):
    async def run():
        async with client("background", target_app="FixtureApp", platform="windows") as (ws, s):
            work = asyncio.create_task(planner(s, line).run("move the slider"))
            await answer(ws, (await until(ws, "computer.commands"))["cmds"][0], error)
            assert (await asyncio.wait_for(work, 5)).status == "stopped"

    asyncio.run(run())
