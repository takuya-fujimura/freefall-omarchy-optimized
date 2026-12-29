"""While the Mac app holds screen frames (it cannot hide a focused password
field, or has no Accessibility access) it says so in client.state. The brain
then starts no turn and Live acts on nothing, since the newest frame may be
stale; once frames flow again only a frame newer than the hold is planned on.
If the hold lasts, the run stops and names the cause."""

import asyncio

import pytest
from test_server import ack, client, frame, send, until

HELD = "frame held: focused password field has no bounds"
NO_ACCESS = "frame held: Accessibility is off, so password fields cannot be hidden"


async def state(ws, **extra):
    await send(ws, "client.state", held=[], frontmost_app=None, pointer={"x": 1, "y": 1}, **extra)
    await asyncio.sleep(0.05)


def test_client_state_starts_and_ends_the_hold():
    async def run():
        async with client("background") as (ws, s):
            await state(ws, frames_held=HELD, frames_held_since=3.5)
            reason, since = s.frames_held
            assert reason == HELD and since >= s.ring.newest().t
            # A changed reason keeps when the hold began.
            await state(ws, frames_held=NO_ACCESS, frames_held_since=3.5)
            assert s.frames_held == (NO_ACCESS, since)
            await state(ws)
            assert s.frames_held is None

    asyncio.run(run())


@pytest.mark.parametrize("bad", [12, "", "x" * 201, "line\nbreak"])
def test_a_malformed_hold_is_refused(bad):
    async def run():
        async with client("background") as (_, s):
            with pytest.raises(ValueError):
                s.note_frames_held(bad)

    asyncio.run(run())


def test_no_turn_plans_on_a_frame_from_before_the_hold():
    async def run():
        async with client("background") as (ws, s):
            await state(ws, frames_held=HELD, frames_held_since=1.0)
            b = s.brain(planning=True)
            waiting = asyncio.create_task(b._wait_frames())
            await asyncio.sleep(0.3)
            assert not waiting.done()  # held: no turn starts
            await state(ws)
            await asyncio.sleep(0.3)
            assert not waiting.done()  # flowing again, but only the old frame so far
            await ws.send(frame(seq=18))
            await send(ws, "media.frame.meta", seq=18, display=7)
            assert await asyncio.wait_for(waiting, 3) is None
            assert s.ring.newest().seq == 18

    asyncio.run(run())


def test_the_run_stops_and_names_the_cause_when_frames_stay_held():
    async def run():
        async with client("background") as (ws, s):
            await state(ws, frames_held=NO_ACCESS, frames_held_since=1.0)
            b = s.brain(planning=True)
            b.cfg.frames_held_max_s = 0.2
            assert await b._wait_frames() == NO_ACCESS
            result = await asyncio.wait_for(b.run("click the Save button"), 10)
            assert result.status == "error"
            assert "stopped sending the screen" in result.error and "Accessibility is off" in result.error
            assert result.commands == 0

    asyncio.run(run())


def test_live_acts_on_nothing_while_frames_are_held():
    async def run():
        async with client("background", target_app="FixtureApp") as (ws, s):
            await state(ws, frames_held=HELD, frames_held_since=1.0)
            out = await s.live_act(["click 10 10"])
            assert len(out) == 1 and out[0].startswith("held: the app is not sending the screen")
            assert HELD in out[0]

    asyncio.run(run())


@pytest.mark.parametrize(
    "op, args", [("observe", {}), ("act", {"lines": ["click 10 10"]}), ("decide", {"questions": ["is it saved?"]})]
)
def test_mcp_shows_judges_and_acts_on_nothing_while_frames_are_held(op, args):
    async def run():
        async with client("background", target_app="FixtureApp") as (ws, s):
            await state(ws, frames_held=HELD, frames_held_since=1.0)
            with pytest.raises(ValueError, match="held: the app is not sending the screen"):
                await s.call(op, **args)

    asyncio.run(run())


def test_a_malformed_hold_rejects_the_whole_report():
    async def run():
        async with client("drive", drive_consent=True) as (ws, s):
            assert s.consent
            # The same report withdraws Drive consent; it is refused as a whole,
            # so nothing in it is half applied.
            await state(ws, frames_held=12, drive_consent=False)
            assert s.frames_held is None and s.consent and s.state.get("drive_consent") is not False

    asyncio.run(run())


def test_done_is_not_judged_from_a_frame_held_back():
    async def run():
        async with client("background") as (ws, s):
            await state(ws, frames_held=HELD, frames_held_since=1.0)
            b = s.brain(planning=True)
            b.cfg.frames_held_max_s = 0.2
            b.task = "save the note"
            assert await b._early_done() is None
            assert await b._verify_done("saved") is None

    asyncio.run(run())


def test_a_done_check_that_times_out_while_held_names_the_hold():
    from test_brain import make

    brain, _, _, _ = make('done "saved"\n', max_turns=1, frames_held_max_s=0.2, verify_done=True, dry_run=False)
    checks = []

    def held():
        # Frames flow while the turn plans; the hold begins before the done check.
        checks.append(1)
        return None if len(checks) == 1 else (HELD, brain.clock.now())

    brain.frames_held = held
    result = asyncio.run(brain.run("save the note"))
    assert result.status == "unverified" and result.verified_p is None
    assert HELD in result.error and "not checked" in result.error


def test_an_instant_command_waits_for_a_frame_from_after_the_hold():
    async def run():
        async with client("background") as (ws, s):
            await state(ws, frames_held=HELD, frames_held_since=1.0)
            await send(ws, "input.text.append", text="next tab")
            await asyncio.sleep(0.3)
            assert not s.job.done() and not s.acted  # nothing planned on the old frame
            await state(ws)
            await ws.send(frame(seq=18))
            await send(ws, "media.frame.meta", seq=18, display=7)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+tab"
            await ack(ws, c)
            await asyncio.wait_for(s.job, 2)

    asyncio.run(run())


def test_an_instant_command_does_nothing_and_names_a_hold_that_lasts():
    async def run():
        async with client("background") as (ws, s):
            await state(ws, frames_held=NO_ACCESS, frames_held_since=1.0)
            make = s.brain

            def brain(*args, **kwargs):
                b = make(*args, **kwargs)
                b.cfg.frames_held_max_s = 0.2
                return b

            s.brain = brain
            await send(ws, "input.text.append", text="next tab")
            err = await until(ws, "error", code="instant")
            assert "stopped sending the screen" in err["message"] and "Accessibility is off" in err["message"]
            await asyncio.wait_for(s.job, 2)
            assert not s.acted

    asyncio.run(run())


def test_initial_hold_never_calls_a_model_or_posts_input():
    from unittest.mock import AsyncMock
    from test_brain import make

    brain, provider, backend, decider = make('done "saved"\n', frames_held_max_s=0)
    brain.ring.wait_first = AsyncMock(return_value=None)
    brain.frames_held = lambda: (HELD, brain.clock.now())
    result = asyncio.run(brain.run("what is this?"))
    assert result.status == "error" and result.error == f"Screen withheld before planning: {HELD}"
    assert not provider.calls and not decider.calls and not backend.posted


def test_missing_first_frame_is_not_diagnosed_as_missing_accessibility():
    from unittest.mock import AsyncMock
    from test_brain import make

    brain, provider, backend, decider = make('done "saved"\n')
    brain.ring.wait_first = AsyncMock(return_value=None)
    result = asyncio.run(brain.run("what is this?"))
    assert result.status == "error"
    assert result.error == "No screen frame arrived before planning; no active capture hold was reported"
    assert not provider.calls and not decider.calls and not backend.posted


def test_initial_hold_recovers_on_first_safe_frame():
    from test_brain import DISPLAY, make
    from freefall.capture.ring import FrameRing
    from freefall.types import Frame

    async def run():
        brain, provider, backend, _ = make('done "verified"\n', frames_held_max_s=1)
        brain.ring = FrameRing()
        held = (HELD, brain.clock.now())
        brain.frames_held = lambda: held

        async def first_wait_timeout(timeout):
            assert timeout == 5.0
            return None

        brain.ring.wait_first = first_wait_timeout
        task = asyncio.create_task(brain.run("test"))
        await asyncio.sleep(0.12)
        assert not task.done() and not provider.calls and not backend.posted
        held = None
        brain.ring.push(Frame(b"synthetic safe frame", 1280, 831, brain.clock.now(), display=DISPLAY))
        result = await asyncio.wait_for(task, 2.0)
        assert result.status == "done" and len(provider.calls) == 1

    asyncio.run(run())


def test_target_grounding_never_sees_a_frame_from_before_the_hold():
    """Public #2980: grounding may call a model, so it waits for the hold too."""
    from test_brain import DISPLAY, make
    from freefall.capture.ring import FrameRing
    from freefall.types import Frame

    async def run():
        brain, provider, backend, _ = make('done "verified"\n', frames_held_max_s=1)
        brain.ring = FrameRing()
        held = (HELD, brain.clock.now())
        brain.frames_held = lambda: held
        grounded = []

        async def ground(utterance, frame):
            grounded.append(frame.jpeg)

        brain.ground_target = ground

        async def first_wait_timeout(timeout):
            return None

        brain.ring.wait_first = first_wait_timeout
        task = asyncio.create_task(brain.run("test"))
        await asyncio.sleep(0.12)
        assert not grounded and not provider.calls
        held = None
        brain.ring.push(Frame(b"after the hold", 1280, 831, brain.clock.now(), display=DISPLAY))
        result = await asyncio.wait_for(task, 2.0)
        assert result.status == "done" and grounded == [b"after the hold"]

    asyncio.run(run())


def test_a_hold_that_starts_after_the_first_frame_delays_grounding():
    """The first frame came, then a hold began: grounding waits for a newer one."""
    from test_brain import DISPLAY, make
    from freefall.capture.ring import FrameRing
    from freefall.types import Frame

    async def run():
        brain, provider, backend, _ = make('done "verified"\n', frames_held_max_s=1)
        brain.ring = FrameRing()
        brain.ring.push(Frame(b"before the hold", 1280, 831, brain.clock.now(), display=DISPLAY))
        held = (HELD, brain.clock.now())
        brain.frames_held = lambda: held
        grounded = []

        async def ground(utterance, frame):
            grounded.append(frame.jpeg)

        brain.ground_target = ground
        task = asyncio.create_task(brain.run("test"))
        await asyncio.sleep(0.12)
        assert not grounded and not provider.calls
        held = None
        await asyncio.sleep(0.01)
        brain.ring.push(Frame(b"after the hold", 1280, 831, brain.clock.now() + 0.01, display=DISPLAY))
        result = await asyncio.wait_for(task, 2.0)
        assert result.status == "done" and grounded == [b"after the hold"]

    asyncio.run(run())


def test_grounding_never_sees_a_frame_from_before_a_hold():
    # Grounding sends a picture to a model of its own, before the first turn.
    from unittest.mock import AsyncMock
    from test_brain import make

    brain, provider, _, _ = make('done "saved"\n', frames_held_max_s=0)  # the ring already has a frame
    brain.ground_target = AsyncMock()
    brain.frames_held = lambda: (HELD, brain.clock.now())
    assert asyncio.run(brain.run("what is this?")).status == "error"
    brain.ground_target.assert_not_awaited()
    assert not provider.calls

    brain, provider, _, _ = make(["click 10 10\n", 'done "saved"\n'])
    brain.ground_target = AsyncMock()
    assert asyncio.run(brain.run("what is this?")).status == "done"
    brain.ground_target.assert_awaited_once()  # once per task, not once per turn
    assert len(provider.calls) == 2
