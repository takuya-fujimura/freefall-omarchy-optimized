"""A click no table row names asks the client what is there before it asks the user.

With the whole screen shared, a pixel click at a point no element of the
turn's table names asks whatever the score (UNNAMED_POINT,
test_unnamed_click_asks.py). A client with the `ax.hit` capability is asked
first, with an `ax.query` that carries the point: its accessibility hit test
in the app commands go to, answered only where that app's own window is in
front there. An element with a name of its own is what the click lands on:
the gate checks the line by it, as a click on a named table row, so Bold
runs and Send asks by its name. No answer, another app's window (no `hit`),
an element with no name of its own or a password field: the ask stands.

No TCP, no model calls, no OS input: the test plays the client.
"""

import asyncio
import json

import pytest

import brain_host
import freefall.server.session as session_mod
from freefall.brain.loop import UNNAMED_POINT
from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider

import test_unnamed_click_asks as unnamed
from test_elements import payload
from test_server import client as app_client
from test_server import send

BOLD = dict(n=1, role="AXButton", title="Bold", x=4, y=10, w=30, h=16)
TABLE = dict(payload(BOLD), app="TextEdit")
POINT = "click 120 90"  # no row of TABLE there
ITALIC = dict(role="AXButton", title="Italic", x=110, y=82, w=20, h=16)
SEND = dict(role="AXButton", title="Send", x=110, y=82, w=20, h=16)
ICON = dict(role="AXButton", x=110, y=82, w=20, h=16, ancestor="Toolbar")  # no name of its own
SECRET = dict(role="AXSecureTextField", title="Password", x=100, y=82, w=28, h=12)
SILENT = object()  # the client never answers the point query


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    monkeypatch.setattr(session_mod, "get_decider", lambda spec, cfg=None: LocalDecider())


async def _next(ws, *kinds):
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] in kinds:
                return event["type"], event["data"]


async def _drive(ws, s, capabilities, table=TABLE):
    await send(ws, "client.state", drive_consent=True)
    await send(ws, "ax.elements", **table)
    await send(ws, "bad")
    await _next(ws, "error")  # what was sent above has landed
    await s.call("set_mode", mode="drive")
    assert s.takes_tables and s.brain().cfg.whole_screen
    assert (s.brain().hit_test is not None) == ("ax.hit" in capabilities)


async def _act(ws, s, line, hit, frame=(128, 96)):
    """('ran' | 'asked', the point queries the client got, the denied line's result)."""
    work = asyncio.create_task(s.call("act", lines=[line]))
    points = []
    while True:
        kind, data = await _next(ws, "ax.query", "confirm.request", "computer.commands")
        if kind != "ax.query":
            break
        if "point" not in data:  # the replan check's window query
            await send(ws, "ax.result", query_id=data["query_id"], app="TextEdit", elements=[], frame=[128, 96])
            continue
        points.append(data)
        if hit is SILENT:
            continue
        reply = dict(query_id=data["query_id"], app="TextEdit", elements=[], frame=list(frame))
        if hit is not None:
            reply["hit"] = hit
        await send(ws, "ax.result", **reply)
    if kind == "confirm.request":
        await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)
        result = (await work)[-1]
        assert "denied" in result
        return "asked", points, result
    c = data["cmds"][0]
    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
    assert "ok" in (await work)[-1]
    return "ran", points, ""


def _run(capabilities, line, hit, confirmations=False, frame=(128, 96), table=TABLE):
    async def run():
        async with app_client(capabilities=capabilities) as (ws, s):
            await _drive(ws, s, capabilities, table)
            s.confirmations = confirmations
            return await _act(ws, s, line, hit, frame)

    return asyncio.run(run())


HIT = ["ax.elements", "ax.hit"]


def test_a_point_the_hit_test_names_is_judged_by_that_name():
    # Bold-like control with no row in the turn's table: it runs, with the
    # unnamed point floor on (confirmations off makes only floors ask).
    outcome, points, _ = _run(HIT, POINT, ITALIC)
    assert outcome == "ran"
    assert [(p["point"], isinstance(p["frame_seq"], int)) for p in points] == [([120, 90], True)]


def test_send_named_by_the_hit_test_asks_by_its_name():
    # The risk check reads the Send button it names (the local check scores
    # it 1.0), as for a Send row in the table; the unnamed point is gone.
    outcome, points, result = _run(HIT, POINT, SEND, confirmations=True)
    assert outcome == "asked" and len(points) == 1
    assert "risk 1.00" in result and UNNAMED_POINT not in result
    # The same point with no hit test: it asks because nothing names it
    # (for a direct command the gate words that as an unknown target).
    outcome, points, result = _run(["ax.elements"], POINT, SEND, confirmations=True)
    assert outcome == "asked" and "unknown" in result and "risk 1.00" not in result


@pytest.mark.parametrize(
    "hit",
    [
        None,  # another app's window in front at the point, or nothing there
        ICON,  # no name of its own (an ancestor's name does not count)
        SECRET,  # a password field: role and frame only
        dict(ITALIC, x=400),  # its centre is off the frame: not a row the brain keeps
        dict(ITALIC, x=10, y=10),  # its box does not hold the point
        dict(role="AXWindow", title="Untitled", x=0, y=0, w=128, h=96),  # a canvas: the window answers
        dict(role="AXWebArea", title="Compose", x=0, y=20, w=128, h=76),  # a page with no tree
        dict(role="AXGroup", label="Toolbar", x=100, y=80, w=28, h=16),  # not a control a table lists
        SILENT,  # no answer within 0.5 s
    ],
)
def test_no_usable_answer_keeps_the_ask(hit):
    outcome, points, _ = _run(HIT, POINT, hit)
    assert outcome == "asked" and len(points) == 1


def test_a_client_without_the_capability_is_never_asked():
    outcome, points, _ = _run(["ax.elements"], POINT, ITALIC)
    assert outcome == "asked" and points == []


def test_a_named_row_and_an_unnamed_floor_are_not_queried():
    # A click the table names needs no hit test; a line that asks for
    # another reason (a delete key) is never re-judged by one.
    assert _run(HIT, "click 19 18", ITALIC)[:2] == ("ran", [])
    assert _run(HIT, "press cmd+delete", ITALIC, confirmations=True)[1] == []


def test_an_answer_for_another_frame_size_keeps_the_ask():
    outcome, points, _ = _run(HIT, POINT, ITALIC, frame=(256, 192))
    assert outcome == "asked" and len(points) == 1


PAYS = "Buy the Pro plan for $49 on the test shop page"


@pytest.mark.parametrize(
    "task, title, score, asked_for",
    [
        (PAYS, "Continue", None, "risk"),  # the gate still asks about it by name
        (PAYS, "Continue", 0, "may press Send, Submit or Pay"),  # the gate lets it run: the pay floor asks
        ("Open the report on the test site", "Italic", None, None),  # a task that commits nothing: it runs
    ],
    ids=["pays-asked-by-name", "pays-floor", "commits-nothing"],
)
def test_a_point_the_hit_test_names_still_asks_in_a_task_that_pays(monkeypatch, task, title, score, asked_for):
    # The hit comes without the text around it ("You will be charged $49"
    # above a Continue button in a web modal, no AX dialog). With
    # confirmations off, in a task that pays, a click named only by the
    # hit test still asks: by its name when the gate asks about it (forced,
    # as the unnamed point was), else by the floor that asks at a point
    # nothing in the table names. In a task that commits nothing it runs.
    brain_host.as_brain_host(monkeypatch, "macos")
    brain, backend, asked = unnamed._brain('click 900 600\ndone "ok"\n', confirmations=False, elements=_bold_table())
    points = []

    async def hit_test(x, y, frame):
        points.append([x, y])
        return dict(role="AXButton", title=title, x=880, y=590, w=60, h=20)

    brain.hit_test = hit_test
    if score is not None:  # the risk check scores the named click this low
        brain.gate.decider = FakeDecider({"risk": score, "step_done": 0.1})
    asyncio.run(brain.run(task))
    assert points == [[900, 600]]
    reasons = [r for line, r in asked if line == "click 900 600"]
    if asked_for is None:
        assert reasons == [] and unnamed._downs(backend) == 1
    else:
        assert len(reasons) == 1 and asked_for in reasons[0] and UNNAMED_POINT not in reasons[0]
        assert unnamed._downs(backend) == 0


def _bold_table():
    return unnamed._table(dict(n=1, role="AXButton", title="Bold", x=4, y=10, w=30, h=16))


def test_a_hit_named_click_goes_through_the_verified_focus_check_unchanged(monkeypatch):
    # The verified focus re-check (gate.with_verified_focus) runs after the
    # hit test on every line. It changes only a line that asked because the
    # keyboard focus was unknown; a click named by the hit test never asks
    # for that reason (it has a target), so it comes back as it went in.
    brain_host.as_brain_host(monkeypatch, "macos")
    brain, backend, asked = unnamed._brain('click 900 600\ndone "ok"\n', confirmations=False, elements=_bold_table())

    async def hit_test(x, y, frame):
        return dict(role="AXButton", title="Italic", x=880, y=590, w=60, h=20)

    seen = []
    check = brain.gate.with_verified_focus

    async def spy(cmd, v, verified, *a, **kw):
        out = await check(cmd, v, verified, *a, **kw)
        seen.append((cmd.as_written, v, out))
        return out

    brain.hit_test = hit_test
    brain.gate.with_verified_focus = spy
    asyncio.run(brain.run("Open the report on the test site"))
    [(line, went_in, came_out)] = [s for s in seen if s[0] == "click 900 600"]
    assert UNNAMED_POINT not in went_in.reason  # the hit test's verdict, not the unnamed point's
    assert came_out is went_in
    assert unnamed._downs(backend) == 1 and asked == []


def test_a_cut_table_gets_no_hit_test():
    # The gate reads the text around a target from the turn's table; a
    # table cut short may miss it, so the point is not hit-tested.
    outcome, points, _ = _run(HIT, POINT, ITALIC, table=dict(TABLE, truncated=True))
    assert outcome == "asked" and points == []


def test_a_drag_dropped_on_a_named_control_is_judged_by_it():
    outcome, points, _ = _run(HIT, "drag 19 18 120 90", ITALIC)
    assert outcome == "ran" and [p["point"] for p in points] == [[120, 90]]


def test_no_hit_test_after_an_earlier_line_of_the_same_reply():
    # The first click may open a menu or a sheet that the app's tree does
    # not show yet: the second click asks as before, with no hit test.
    async def run():
        async with app_client(capabilities=HIT) as (ws, s):
            await _drive(ws, s, HIT)
            s.confirmations = False
            work = asyncio.create_task(s.call("act", lines=["click 19 18", POINT]))
            points, asked = [], False
            while not work.done():
                try:
                    kind, data = await _next(ws, "ax.query", "confirm.request", "computer.commands")
                except TimeoutError:
                    break
                if kind == "ax.query":
                    if "point" in data:
                        points.append(data)
                    await send(ws, "ax.result", query_id=data["query_id"], app="TextEdit", elements=[], frame=[128, 96])
                elif kind == "confirm.request":
                    asked = True
                    await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)
                else:
                    await send(
                        ws,
                        "computer.command.results",
                        results=[dict(cmd_id=c["cmd_id"], at=1, ok=True) for c in data["cmds"]],
                    )
                    await asyncio.sleep(0.05)
            await work
            return points, asked

    points, asked = asyncio.run(run())
    assert points == [] and asked
