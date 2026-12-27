"""Probe P2 (#620 review): "click A; wait 2000; click X Y" on the app path.

The wait runs in full as the client's own line, so the second click is
planned on a frame over 1.5 s old; where the screen changed under it, the
brain refuses it as stale_target (server/dispatch.py `stale`) instead of
posting it, exactly as on main."""

import asyncio

from brain_host import as_brain_host
from freefall.providers.fake import FakeProvider
from test_server import ack, client, frame, send, until


def test_p2_a_pixel_click_after_a_wait_on_a_changed_spot_is_refused_as_stale(monkeypatch):
    asked = []

    class Planner(FakeProvider):
        async def stream(self, messages, **kwargs):
            asked.append("\n".join(str(m.content) for m in messages))
            async for piece in super().stream(messages, **kwargs):
                yield piece

    planner = Planner(script=["click 2 3\nwait 2000\nclick 40 30\n", 'done "ok"'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="test")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 2 3"
            await ack(ws, c)
            await ws.send(frame(18, "red"))  # the click changed the whole screen
            await send(ws, "media.frame.meta", seq=18, display=7)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "wait 2000"  # the client's own wait, in full
            await asyncio.sleep(1.6)  # the client runs it
            await ack(ws, c)
            # The click on the old frame never goes out: the next command is
            # the next turn's (`until` fails on any other computer.commands).
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'done "ok"'
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            assert "stale_target" in asked[1]

    asyncio.run(run())


def test_a_command_batch_hands_each_wait_exactly_the_lines_after_it(monkeypatch):
    # MCP and Live act batches (SessionBrain.raw): a wait before a pixel
    # click runs in full; only a wait before element lines may end early.
    async def run():
        as_brain_host(monkeypatch, "macos")
        async with client(platform="macos") as (ws, s):
            await send(ws, "client.state", frontmost_app="Finder")
            brain = s.brain()
            seen = []

            async def dispatch(cmd, timing, frame):
                seen.append((cmd.raw, [c.raw for c in brain._lines_after()]))
                timing.extra["verdict"] = "allow"
                brain.timings.append(timing)

            monkeypatch.setattr(brain, "_dispatch", dispatch)
            await brain.raw(["click 2 3", "wait 2000", "click 40 30"])
            return seen

    seen = asyncio.run(run())
    assert seen == [
        ("click 2 3", ["wait 2000", "click 40 30"]),
        ("wait 2000", ["click 40 30"]),
        ("click 40 30", []),
    ]
