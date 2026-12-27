"""A Live backend that cannot take audio or frames stops Live and says so.

The microphone and frame pumps each awaited a backend send with nothing
around it. One raise from the backend killed that pump for the rest of the
session while Live stayed on: the app showed Live, the user talked, and the
model never got the audio, with nothing in the app to say the microphone had
stopped. The event pump already stops Live when the backend reports `closed`;
these pumps now do the same, with a reason.
"""

import asyncio
from unittest.mock import AsyncMock


from freefall.types import Frame

from test_live import jpeg, local_session, tone


def states(session) -> list[dict]:
    return [c.kwargs for c in session.emit.await_args_list if c.args[0] == "live.state"]


def pump(agent, name: str) -> asyncio.Task:
    for task in agent.loops:
        if task.get_coro().__qualname__.endswith(name):
            return task
    raise AssertionError(f"no {name} pump among {agent.loops}")


def test_a_failed_audio_send_stops_live_with_a_reason():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        agent = s.live

        async def refuse(pcm, rate):
            raise ConnectionError("provider socket closed")

        agent.backend.send_audio = refuse
        agent.feed_audio(tone(0.1))
        await asyncio.wait_for(pump(agent, "_audio"), 2)

        assert s.live is None  # Live is off, not showing on with a dead mic
        last = states(s)[-1]
        assert last["on"] is False
        assert last["error"] == "Live stopped: audio could not be sent"
        assert any("audio: ConnectionError" in e for e in agent.metrics.errors)

    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_failed_frame_send_stops_live_with_a_reason():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        agent = s.live

        async def refuse(frame, note=""):
            raise ConnectionError("provider socket closed")

        agent.backend.send_frame = refuse
        s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now()))
        await asyncio.wait_for(pump(agent, "_frames"), 2)

        assert s.live is None
        last = states(s)[-1]
        assert last["on"] is False
        assert last["error"] == "Live stopped: screen could not be sent"
        assert any("screen: ConnectionError" in e for e in agent.metrics.errors)

    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_refused_frame_is_still_not_an_error():
    """send_frame returning False is a backend choice (a crop it will not
    take), not a failure: Live keeps running."""

    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        agent = s.live
        calls = []

        async def skip(frame, note=""):
            calls.append(1)
            return False

        agent.backend.send_frame = skip
        s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now()))
        await asyncio.sleep(0.3)
        assert calls and s.live is agent
        await s.live_stop()

    asyncio.run(asyncio.wait_for(run(), 5))
