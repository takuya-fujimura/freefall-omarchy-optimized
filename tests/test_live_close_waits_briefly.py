"""Live's close never waits forever on a pump.

close() cancelled the microphone, frame and event pumps and then gathered them
with no timeout. A backend whose send does not come back (a library that
swallows the cancellation, a socket stuck in its own retry) therefore held
live_stop, and with it the session's stop: Esc twice did nothing, and a client
disconnect never finished closing.

A pump now gets PUMP_CLOSE_WAIT_S to finish what it is doing and stop; one that
will not stop is left behind, the same rule session.py already applies to Live
tools.
"""

import asyncio

from test_live import local_session, tone


def test_a_pump_that_ignores_the_cancellation_does_not_hold_the_stop():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        released = asyncio.Event()

        async def deaf(pcm, rate):
            # A send that will not come back, and that swallows the cancellation.
            try:
                await released.wait()
            except asyncio.CancelledError:
                await released.wait()

        agent.backend.send_audio = deaf
        agent.feed_audio(tone(0.1))
        await asyncio.sleep(0.05)
        try:
            await asyncio.wait_for(s.live_stop(), 6)  # a stop that waits for the pump never returns
        finally:
            released.set()
            await asyncio.sleep(0.05)
        assert s.live is None

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_normal_close_still_stops_every_pump():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        await s.live_stop()
        assert all(t.done() for t in agent.loops)
        assert s.live is None

    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_pump_that_fails_after_the_stop_is_retrieved():
    async def run():
        seen = []
        asyncio.get_running_loop().set_exception_handler(lambda _l, ctx: seen.append(ctx.get("message")))
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        released = asyncio.Event()

        async def late_failure(pcm, rate):
            try:
                await released.wait()
            except asyncio.CancelledError:
                pass
            raise ConnectionError("provider socket closed")

        agent.backend.send_audio = late_failure
        agent.feed_audio(tone(0.1))
        await asyncio.sleep(0.05)
        await asyncio.wait_for(s.live_stop(), 6)  # a stop that waits for the pump never returns
        released.set()
        await asyncio.sleep(0.1)
        assert seen == [], seen

    asyncio.run(asyncio.wait_for(run(), 12))


def test_an_event_pump_left_behind_never_acts_after_the_close():
    # The bound lets close() return while a deaf event pump still runs. A tool
    # call it delivers afterwards must not reach the session: nothing acts
    # once Live is off.
    from freefall.live.base import LiveEvent

    async def run():
        s, _ = local_session()
        released = asyncio.Event()
        acted = []

        async def deaf_events():
            try:
                await released.wait()
            except asyncio.CancelledError:
                await released.wait()
            yield LiveEvent("tool_call", call_id="late", name="act", args={"lines": ["click 10 10"]})
            yield LiveEvent("tool_call", call_id="late2", name="draw", args={"lines": ["dot 10 10"]})

        async def live_act(lines):
            acted.append(lines)
            return ["click 10 10 (ok)"]

        s.live_act = live_act
        await s.live_start()
        agent = s.live
        agent.backend.events = deaf_events
        agent.loops[0].cancel()  # the fixture pump, replaced by the deaf one
        agent.loops[0] = asyncio.create_task(agent._events())
        await asyncio.sleep(0.05)
        await asyncio.wait_for(s.live_stop(), 6)
        assert s.live is None and agent.closed
        released.set()
        await asyncio.sleep(0.2)
        assert acted == []
        assert not agent.tasks
        assert {"after_close": "act"} in [{k: v for k, v in e.items() if k != "t"} for e in agent.trace]

    asyncio.run(asyncio.wait_for(run(), 12))


def test_a_tool_that_starts_after_the_close_does_not_act():
    async def run():
        s, _ = local_session()
        acted = []

        async def live_act(lines):
            acted.append(lines)
            return ["click 10 10 (ok)"]

        s.live_act = live_act
        await s.live_start()
        agent = s.live
        await s.live_stop()
        assert await agent.tool_act(["click 10 10"]) == {"ok": False, "done": [], "error": "stopped: Live is off"}
        assert (await agent.tool_draw(["dot 10 10"]))["ok"] is False
        assert acted == []

    asyncio.run(asyncio.wait_for(run(), 5))


def test_the_bound_still_cancels_tools_lets_go_of_the_turn_and_closes_the_backend():
    # A deaf pump must not make close() skip what releases input: the running
    # tool is cancelled, the one acting turn is let go, the backend is closed.
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        released = asyncio.Event()
        closed = []

        async def deaf(pcm, rate):
            try:
                await released.wait()
            except asyncio.CancelledError:
                await released.wait()

        real_close = agent.backend.close

        async def close():
            closed.append(1)
            await real_close()

        agent.backend.send_audio = deaf
        agent.backend.close = close
        agent.feed_audio(tone(0.1))
        holding = asyncio.Event()

        async def tool():
            with s.live_turn() as held:
                assert held
                holding.set()
                await asyncio.Future()

        t = asyncio.create_task(tool())
        agent.tasks.add(t)
        await holding.wait()
        assert s.acting
        try:
            await asyncio.wait_for(s.live_stop(), 6)
            await asyncio.sleep(0)
            assert t.cancelled()
            assert not s.acting and s.acting_owner is None
            assert closed == [1]
        finally:
            released.set()
            await asyncio.sleep(0.05)

    asyncio.run(asyncio.wait_for(run(), 12))
