"""A turn the early check drops unrun (Brain._run, "screen not ready")
leaves no planned state behind: _plan advanced the planned focus and
pointer as its lines streamed in, before any of them ran.

In a chat app the composer has focus; the dropped turn planned a click on
the search field; the replanned turn writes only `press return`. Gated
against the search field, Return would run (a search sends nothing) and
land in the composer, sending the message without asking. Gated against
the real focus, the composer, it asks.

Fake planner, fake decider, the test client. No model, no OS input."""

import asyncio
import json

from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_elements import client, payload
from test_gate_focus_holds import COMPOSE, SEARCH, SEND
from test_server import send

LOW = 0.1 * 4


def test_a_dropped_turns_planned_click_does_not_move_the_focus_the_next_plan_is_gated_on(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 0.1}))
    checks = []
    original = FakeDecider.decide

    async def decide(self, questions, **kw):
        names = [q.name for q in questions]
        if "risk" in names:
            raise RuntimeError("decider down")  # the offline check answers, as in N1
        answers = await original(self, questions, **kw)
        if names[:2] == ["step_done", "page_loading"]:
            checks.append(1)
        for a in answers:
            if a.name == "page_loading":
                # The first early check: the page still loads, so its turn is dropped.
                a.probability = 0.9 if len(checks) == 1 and names[0] == "step_done" else 0.05
            elif a.name in ("sheet_opening", "agent_acting"):
                a.probability = 0.05
        return answers

    monkeypatch.setattr(FakeDecider, "decide", decide)
    search_x, search_y = SEARCH["x"] + 10, SEARCH["y"] + 4
    planner = FakeProvider(
        script=[
            'type #1 "Here is the report"\n',  # the composer has focus
            f"click {search_x} {search_y}\n",  # planned on a loading page: dropped unrun
            'press return\ndone "sent"\n',  # the replanned turn
        ]
    )
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    ran, asked = [], []

    async def run():
        as_brain_host(monkeypatch, "macos")
        async with client(decider="fake", platform="macos") as (ws, s):
            await send(ws, "ax.elements", **payload(COMPOSE, SEND, SEARCH))
            await asyncio.sleep(0.05)
            # A neutral task: no send words for the offline check, so only the
            # focused element decides whether Return asks.
            await send(ws, "input.text.append", text="Tidy up.")
            async with asyncio.timeout(15):
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "computer.commands":
                        for c in data["cmds"]:
                            ran.append(c["line"])
                            result = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                            await send(ws, "computer.command.results", results=[result])
                    elif kind == "confirm.request":
                        asked.append(data["summary"])
                        await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)
                    elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                        return

    asyncio.run(run())
    assert 'type #1 "Here is the report"' in ran
    assert f"click {search_x} {search_y}" not in ran, "the click turn was dropped unrun"
    # Gated against the composer, Return asks; gated against the dropped
    # click's search field, it ran without asking.
    assert "press return" not in ran, ran
    assert asked and asked[0].startswith("press return"), asked
    assert len(planner.calls) == 3, "the click turn was dropped and planned again"
