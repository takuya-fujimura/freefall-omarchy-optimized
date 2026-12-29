"""Return after Cmd+L and a verified type, in Drive (a live run's Return in
the browser's address bar asked "the focused element is unknown").

The Return's plan is made when the line streams in, before Cmd+L runs. In
Drive a shortcut may bring another app forward (keeps_app), so that plan has
no app, and a Return with no app is the forced unknown-focus ask, which the
verified-focus pass returns unchanged. At dispatch the brain now takes the app
from the client's report read after the line just before
(Brain._with_reported_app, SessionBrain.app_after_last_line), assesses the
line again with it, then runs the verified-focus pass. With no such report
(older than the last line, or none), the ask stays.
"""

import asyncio
import json

import pytest

from brain_host import as_brain_host
from freefall.decide.fake import FakeDecider
from test_background_recovery import planner
from test_server import client, send, until

CHROME = "com.google.Chrome"
BAR = {"focus_role": "AXTextField", "focus_name": "Address and search bar", "focus_editable": "true"}
TASK = "search Wikipedia for the Eiffel Tower"
TURNS = [["press cmd+l", 'type "Eiffel Tower"', "press return"], ['done "x"']]


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


async def chrome_state(ws, after=None):
    """The client's report: Chrome in front, its page focused before the
    task, or the address bar read after the line `after` ran."""
    ax = dict(role="AXWebArea", title="Wikipedia, the free encyclopedia")
    if after is not None:
        ax = dict(role=BAR["focus_role"], title=BAR["focus_name"], after_cmd=after["cmd_id"])
    await send(ws, "client.state", held=[], frontmost_app="Google Chrome", frontmost_bundle=CHROME, ax_focus=ax)


async def ack(ws, c, observed):
    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True, observed=observed)])


async def next_event(ws):
    """The Return going out, or the question it asks (declined)."""
    async with asyncio.timeout(3):
        while True:
            e = json.loads(await ws.recv())
            if e["type"] == "confirm.request":
                await send(ws, "confirm.reply", confirm_id=e["data"]["confirm_id"], approved=False)
                return "ASK", json.dumps(e["data"])
            if e["type"] == "computer.commands":
                return "SENT", e["data"]["cmds"][0]["line"]


def drive(monkeypatch, report_after):
    """Cmd+L (ack: focus moved to the address bar), then the type (ack:
    focus_verified), then the Return. `report_after` picks the line the
    client's last report before the Return was read after: "type" (the line
    just before) or "cmd+l" (older than the last line)."""
    planner(monkeypatch, TURNS, [])
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)

    async def go():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await chrome_state(ws)
            await send(ws, "input.text.append", text=TASK)
            key = (await until(ws, "computer.commands"))["cmds"][0]
            assert key["line"] == "press cmd+l"
            await ack(ws, key, {**BAR, "focus_changed": "true"})
            await chrome_state(ws, key)
            typed = (await until(ws, "computer.commands"))["cmds"][0]
            assert typed["line"] == 'type "Eiffel Tower"'
            # The live run's report after the type came 1.8 s after Cmd+L ran
            # and 0.9 s after the type's ack.
            await asyncio.sleep(1.3)
            await ack(ws, typed, {**BAR, "focus_verified": "true"})
            await asyncio.sleep(0.2)
            await chrome_state(ws, typed if report_after == "type" else key)
            return await next_event(ws)

    return asyncio.run(go())


def test_return_after_a_verified_type_takes_the_app_from_the_report_after_it(monkeypatch):
    kind, what = drive(monkeypatch, "type")
    assert (kind, what) == ("SENT", "press return"), what


def test_a_report_older_than_the_last_line_keeps_the_ask(monkeypatch):
    kind, what = drive(monkeypatch, "cmd+l")
    assert kind == "ASK" and "press return" in what and "the focused element is unknown" in what, what
