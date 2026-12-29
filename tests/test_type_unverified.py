"""Public #3454: a type line the client sent but could not read back
(observed.verified false, with an observed.unverified code) is never proof
that the text is there. An instant "type ..." is done only when the screen
shows a change, as an instant scroll; the planner is told to check the
screenshot. A verified line, and a client that sends no such field (macOS,
Linux), are unchanged."""

import asyncio
import json

from freefall.live.agent import LiveAgent, act_unverified
from freefall.live.fake import FakeLiveBackend
from freefall.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_elements import client as element_client
from test_instant import NoNetwork, client, page_moved
from test_server import send, until

UNREAD = {"via": "pid-events", "verified": False, "unverified": "read_failed"}


async def ack_observed(ws, c, observed):
    r = dict(cmd_id=c["cmd_id"], at=1, ok=True)
    if observed is not None:
        r["observed"] = observed
    await send(ws, "computer.command.results", results=[r])


def notes(s):
    return " ".join(n for t in s.tasks.list() for n in s.tasks.notes(t.id))


def test_an_unverified_instant_type_is_done_only_when_the_screen_changes(monkeypatch):
    NoNetwork(monkeypatch)

    async def type_banana(ws, s, observed, then_frame):
        await send(ws, "input.text.append", text="type banana")
        c = (await until(ws, "computer.commands"))["cmds"][0]
        assert c["line"] == 'type "banana"'
        await ack_observed(ws, c, observed)
        if then_frame is not None:
            await page_moved(ws, s, then_frame)

    async def run():
        async with client("background") as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            # Not read back, and the screen changed: done.
            await type_banana(ws, s, UNREAD, "gray")
            await until(ws, "task.updated", title="type banana", state="done")
            await asyncio.wait_for(s.job, 2)
            assert "(sent, not verified (read_failed))" in notes(s)
            # Not read back, and the next frame is the same picture: not done.
            await type_banana(ws, s, UNREAD, "gray")
            err = await until(ws, "error", code="instant")
            assert "could not be read back and nothing on screen changed" in err["message"]
            await asyncio.wait_for(s.job, 2)
            assert s.stopped
            # Not read back, and no new frame at all: not done either.
            s.stopped.clear()
            await type_banana(ws, s, UNREAD, None)
            err = await until(ws, "error", code="instant")
            assert "no new screen frame came to check it" in err["message"]
            await asyncio.wait_for(s.job, 2)
            assert s.stopped
            # Read back and shown: done at once, as before.
            s.stopped.clear()
            await type_banana(ws, s, {"via": "pid-events", "verified": True}, None)
            await until(ws, "task.updated", title="type banana", state="done")
            await asyncio.wait_for(s.job, 2)
            assert not s.stopped
            # A client that says nothing about it (macOS, Linux): as before.
            await type_banana(ws, s, {"via": "pid-events"}, None)
            await until(ws, "task.updated", title="type banana", state="done")
            await asyncio.wait_for(s.job, 2)
            assert not s.stopped

    asyncio.run(run())


def test_an_unverified_code_is_kept_only_when_it_is_a_short_code(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            await send(ws, "input.text.append", text="type banana")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ack_observed(ws, c, {"via": "pid-events", "verified": False, "unverified": "the field said banana"})
            await page_moved(ws, s, "gray")
            await until(ws, "task.updated", title="type banana", state="done")
            await asyncio.wait_for(s.job, 2)
            assert "(sent, not verified (unknown))" in notes(s) and "the field said" not in notes(s)

    asyncio.run(run())


def test_live_act_stops_after_an_unverified_type_and_says_sent_not_failed(monkeypatch):
    # Windows Background, Live: type "hi" then press return, and the control
    # cannot be read back. Return never runs (nobody saw the text arrive), and
    # the model is told the line was sent but not verified, never that it
    # failed, so it checks the field instead of typing the text a second time.
    as_brain_host(monkeypatch, "windows")
    sent = []

    async def run():
        async with element_client(platform="windows") as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            agent = LiveAgent(s, FakeLiveBackend(), None, None)
            act = asyncio.create_task(agent.tool_act(['type "hi"', "press return"]))
            async with asyncio.timeout(8):
                while not act.done():
                    try:
                        event = json.loads(await asyncio.wait_for(ws.recv(), 0.2))
                    except TimeoutError:
                        continue
                    if event["type"] == "computer.commands":
                        for c in event["data"]["cmds"]:
                            sent.append(c["line"])
                            await ack_observed(ws, c, UNREAD)
            return await act

    out = asyncio.run(run())
    assert sent == ['type "hi"']
    assert out["ok"] is True and out["verified"] is False and "error" not in out
    assert out["done"] == ['type "hi" (sent, not verified (read_failed))']
    assert out["not_run"] == ["press return"]
    assert "Check the field on the screen before typing again" in out["note"]
    assert act_unverified(out["done"][0]) and not act_unverified('type "hi" (ok)')
    # A typed text that only quotes the words is not the brain's outcome.
    assert not act_unverified('type "x (sent, not verified (read_failed))" (ok)')


def test_the_planner_is_told_an_unverified_type_is_not_proof(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": 0.1, "step_done": 1.0}))
    planner = FakeProvider(script=['type "hello"\n', 'done "typed hello"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "windows")

    async def run():
        async with element_client(decider="fake", platform="windows") as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            await send(ws, "input.text.append", text="Write hello.")
            async with asyncio.timeout(8):
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "computer.commands":
                        for c in data["cmds"]:
                            await ack_observed(ws, c, UNREAD)
                    elif kind == "task.updated" and data.get("state") in ("done", "stopped"):
                        return

    asyncio.run(run())
    turn2 = planner.calls[1]["messages"][1].content
    assert 'type "hello" (sent, not verified (read_failed))' in turn2
    assert "could not be read back, so it is not known that the text arrived" in turn2
