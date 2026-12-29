"""The planner's client state line is read each turn.

real-237 (put Dentist in my calendar): the session built the "Client state
(untrusted)" line once, when the task started, so after `open "Calendar"`
every turn's prompt still said Finder was in front while the screenshot and
the element table showed Calendar, and the planner spent turns opening
Calendar again. The line now comes from the client's latest report each turn
(SessionBrain.state_hints); ax_focus stays out of it.

No model calls and no OS input: the fake planner and a scripted client.
"""

import asyncio
import json

from freefall.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_elements import client
from test_server import send


def prompt_of(call) -> str:
    return "\n".join(m.content for m in call["messages"] if isinstance(m.content, str))


def state_line(text: str) -> dict:
    line = next(ln for ln in text.splitlines() if ln.startswith("Client state (untrusted): "))
    return json.loads(line.removeprefix("Client state (untrusted): "))


async def replay(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": 0.0, "step_done": 1.0}))
    planner = FakeProvider(script=['open "Calendar"\n', 'done "added"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "macos")
    finder = dict(held=[], frontmost_app="Finder", frontmost_bundle="com.apple.finder", pointer=dict(x=1, y=1))
    calendar = dict(finder, frontmost_app="Calendar", frontmost_bundle="com.apple.iCal", pointer=dict(x=5, y=6))
    async with client(decider="fake", platform="macos") as (ws, s):
        await send(ws, "client.state", **finder, ax_focus=dict(role="AXGroup", title="desktop"))
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text="put Dentist in my calendar")
        async with asyncio.timeout(8):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        # Calendar comes forward before the line's result arrives.
                        await send(ws, "client.state", **calendar, ax_focus=dict(role="AXList", title="Secret day"))
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return planner


def test_each_turn_shows_the_latest_client_report(monkeypatch):
    planner = asyncio.run(replay(monkeypatch))
    assert len(planner.calls) >= 2
    first, second = prompt_of(planner.calls[0]), prompt_of(planner.calls[1])
    assert state_line(first)["frontmost_app"] == "Finder"
    assert state_line(second)["frontmost_app"] == "Calendar"
    assert state_line(second)["pointer"] == {"x": 5, "y": 6}
    assert second.count("Client state (untrusted)") == 1  # one line, not one per report
    assert "ax_focus" not in state_line(second) and "Secret day" not in second
