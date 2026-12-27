"""A capture hold that comes while the model is still writing pauses the task;
it does not end it.

The client stops sending the screen while it cannot check a page or a field
for passwords (client.state `frames_held`). Between turns the run waits for
the screen. A line planned before the hold is refused in the brain, before the
client sees it, and that refusal used to end the whole task. Synthetic frames
and scripted models only: no desktop capture or OS input.
"""

import asyncio
import json

import brain_host
import pytest

from freefall.providers.fake import FakeProvider
from freefall.safety import acting
from test_frame_hold_recovery import clear, hold
from test_server import ack, client, frame


@pytest.fixture(autouse=True)
def acting_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(acting, "lock_path", lambda: tmp_path / "acting.lock")


class Planner(FakeProvider):
    """One scripted reply per turn. `during[n]` runs after the model saw the
    screen for turn n and before its reply arrives."""

    def __init__(self, replies, during):
        super().__init__(script=replies)
        self.replies, self.during = replies, during
        self.prompts, self.seen = [], []

    async def stream(self, messages, *, images=(), **kw):
        turn = len(self.seen)
        self.prompts.append(messages[-1].content)
        self.seen.append(images[0].seq)
        if turn in self.during:
            await self.during[turn]()
        yield self.replies[turn]


async def run_task(ws, s, model, monkeypatch, **cfg):
    """Start a typed task and acknowledge what the client gets, with a new
    screen after each action. Returns the lines sent and the task's row."""
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: model)
    s.cfg.provider = "ollama:recorded"  # a real planner to the session; get_provider above returns `model`
    brain = s.brain

    def quick(*args, **kw):
        b = brain(*args, **kw)
        b.cfg.verify_done = False
        b.cfg.early_done_threshold = None
        b.cfg.replan_check = False
        b.cfg.app_response_timeout_s = 0.05
        for k, v in cfg.items():
            setattr(b.cfg, k, v)
        return b

    monkeypatch.setattr(s, "brain", quick)
    task = await s.start("save the report", user=True)
    lines, errors = [], []

    async def serve():
        async for raw in ws:
            event = json.loads(raw)
            if event["type"] == "error":
                errors.append(event["data"]["message"])
            if event["type"] != "computer.commands":
                continue
            for c in event["data"]["cmds"]:
                lines.append(c["line"])
                await ack(ws, c)
                if c["line"].startswith(("click", "type", "press")):
                    await ws.send(frame(s.ring.seq + 1, "green" if len(lines) % 2 else "blue"))

    serving = asyncio.create_task(serve())
    try:
        async with asyncio.timeout(10):
            await s.job
            await asyncio.sleep(0.05)
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
    row = s.describe_mcp(s.tasks.get(task["task_id"]))
    return lines, row, errors


@pytest.mark.parametrize("mode", ["background", "drive"])
@pytest.mark.parametrize("recovers", ["before the reply", "after the reply"])
def test_a_hold_while_the_model_writes_does_not_end_the_task(monkeypatch, mode, recovers):
    brain_host.as_brain_host(monkeypatch, "macos")

    async def run():
        async with client(mode, platform="macos", target_app="FixtureApp", drive_consent=True) as (ws, s):
            late = []

            async def resume():
                await clear(ws, s)
                await ws.send(frame(40, "red"))

            async def pause():
                await hold(ws, s)
                if recovers == "before the reply":
                    await resume()
                else:

                    async def later():
                        await asyncio.sleep(0.3)
                        await resume()

                    late.append(asyncio.create_task(later()))

            model = Planner(["click 10 10\n", 'click 20 20\ndone "saved"\n'], {0: pause})
            lines, row, errors = await run_task(ws, s, model, monkeypatch)
            assert errors == [] and row["outcome"] == "completed"
            # The line planned before the hold never went out, and the next
            # one was planned on a frame from after it.
            assert lines == ["click 20 20", 'done "saved"']
            assert model.seen == [17, 40]

    asyncio.run(run())
