"""Two ways a run stopped on an ask that should not have been put.

Case real-313: the planner wrote "click; type; press return". The type was
judged before the click ran (unknown focus, an ask). The click opened a
panel, a replan interrupted the turn, and the focus read was dropped, but the
ask was still put; the harness declined it and the run stopped instead of
replanning. A line judged while the turn is stopped or interrupted is now
skipped: never sent, never asked, and the replan goes on.

Case real-311: the click hit the "Add files" button beside Google's search
box. The focus read named the button and the gate asked, correctly; the
declined ask stopped the run. A type line whose focus read names a control
that takes no text is now refused without asking: nothing is typed, the rest
of the turn is skipped, and the model is told to type into the field by row.
"""

import asyncio
import json

import pytest

from freefall.brain.loop import FOCUS_NOT_TEXT, not_text_control
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import UNKNOWN_FOCUS, Verdict
from freefall.server.dispatch import MAX_RECOVERIES, SessionBrain

from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client, send

CHROME = "com.google.Chrome"
SEARCH = dict(role="AXTextArea", title="Search")
ADD_FILES = dict(role="AXButton", title="Add files, tools, and select a model")
IDLE_S = 4.0  # nothing from the brain this long: the run ended or waits


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def drive(monkeypatch, turns, focus, want):
    """A Drive session on a Mac client with the on-demand focus read; the
    planner writes `turns`, every focus read answers `focus`. Runs until
    `want` lines were sent, the brain asks, or it goes quiet. Returns
    (sent, asks, planner inputs, focus queries)."""
    seen = []
    planner(monkeypatch, turns, seen)
    decider = FakeDecider({"risk": 0, "step_done": 0.9, "needs_replan": 0.0})
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)
    monkeypatch.setattr("freefall.brain.loop.Brain._unnamed_point", lambda self, cmd: "")
    sent, asked, queries = [], [], []

    async def go():
        caps = ["ax.query", "focus.bundle", "ax.focus"]
        async with client("drive", platform="macos", drive_consent=True, capabilities=caps) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            web = dict(role="AXWebArea", title="Google", bundle=CHROME)
            state = dict(held=[], frontmost_app="Google Chrome", frontmost_bundle=CHROME, keys_bundle=CHROME)
            await send(ws, "client.state", **state, ax_focus=web)
            await send(ws, "input.text.append", text="search Google Images for red pandas")
            while len(sent) < want:
                try:
                    async with asyncio.timeout(IDLE_S):
                        event = json.loads(await ws.recv())
                except TimeoutError:
                    return
                kind, d = event["type"], event["data"]
                if kind == "ax.query" and d.get("focus"):
                    queries.append(d)
                    got = dict(focus, after_cmd=d["after_cmd"], bundle=CHROME, keys_bundle=CHROME)
                    await send(ws, "ax.result", query_id=d["query_id"], app=None, elements=[], focus=got)
                elif kind == "confirm.request":
                    asked.append(d)
                    await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=False)
                    return
                elif kind == "computer.commands":
                    c = d["cmds"][0]
                    sent.append(c["line"])
                    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                    await send(ws, "client.state", **state, ax_focus=dict(web, after_cmd=c["cmd_id"]))

    asyncio.run(go())
    return sent, asked, seen, queries


# ------------------------------------------------------------- real-311
def test_type_into_a_focused_button_is_refused_without_asking_and_the_turn_replans(monkeypatch):
    turns = [["click 30 40", 'type "red panda"', "press return"], ["click 60 40"], ['done "x"']]
    sent, asked, seen, _ = drive(monkeypatch, turns, ADD_FILES, want=2)
    # Nothing typed, the Return after it never pressed the button, no ask,
    # and the run went on to the next turn.
    assert sent == ["click 30 40", "click 60 40"] and not asked
    told = seen[1][1]
    assert "the keyboard focus is on button" in told and "type #N" in told, told


def test_type_into_a_text_field_read_on_demand_still_runs(monkeypatch):
    turns = [["click 60 40", 'type "red panda"'], ['done "x"']]
    sent, asked, _, queries = drive(monkeypatch, turns, SEARCH, want=2)
    assert sent == ["click 60 40", 'type "red panda"'] and not asked and queries


def test_key_lines_keep_their_own_path(monkeypatch):
    # Only type lines take the new refusal: Return with a button focused is
    # judged as before (here the gate lets it through) and is never refused
    # as "not a text field".
    turns = [["click 30 40", "press return"], ['done "x"']]
    sent, asked, seen, _ = drive(monkeypatch, turns, ADD_FILES, want=2)
    assert sent == ["click 30 40", "press return"] and not asked
    assert all(FOCUS_NOT_TEXT not in str(s) for s in seen)


def test_refusals_in_a_row_stop_the_run_as_other_refusals_do(monkeypatch):
    bad = ["click 30 40", 'type "red panda"']
    turns = [bad] * (MAX_RECOVERIES + 2) + [['done "x"']]
    sent, asked, _, _ = drive(monkeypatch, turns, ADD_FILES, want=MAX_RECOVERIES + 2)
    # Each refused turn sent its click only, never the type, never an ask;
    # refusals in a row end the run (the recovery count, or the repeat guard
    # on the same click) before the turns run out.
    assert sent and set(sent) == {"click 30 40"} and len(sent) <= MAX_RECOVERIES + 1 and not asked


def test_which_focus_reads_are_non_text_controls():
    for role in ("AXButton", "AXLink", "AXCheckBox", "AXPopUpButton", "AXMenuItem", "push button", "link"):
        assert not_text_control(dict(role=role, title="x")), role
    for role in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXSecureTextField", "AXWebArea"):
        assert not not_text_control(dict(role=role, title="x")), role
    # Unknown or group roles are not judged here: they keep the ask.
    for el in (dict(role="AXGroup"), dict(role=""), {}, None, "AXButton"):
        assert not not_text_control(el), el
    assert FOCUS_NOT_TEXT == "the keyboard focus is not a text field"


# ------------------------------------------------------------- real-313
def test_a_line_judged_while_a_replan_interrupts_the_turn_is_skipped_not_asked(monkeypatch):
    orig = SessionBrain._with_read_focus
    judged = []

    async def replan_then_recheck(self, cmd, verdict, *a, **kw):
        if cmd.verb == "type":
            # As in the run: judged before the click ran, so nothing named
            # the focus; then the click changed the screen and a replan
            # interrupted the turn before the read could count.
            verdict = Verdict("confirm", UNKNOWN_FOCUS, 0.0)
            judged.append(verdict.action)
            self.interrupt("needs_replan")
        return await orig(self, cmd, verdict, *a, **kw)

    monkeypatch.setattr(SessionBrain, "_with_read_focus", replan_then_recheck)
    turns = [["click 30 40", 'type "Lisbon"', "press return"], ["click 20 20"], ['done "x"']]
    sent, asked, _, _ = drive(monkeypatch, turns, SEARCH, want=2)
    # The type asked (unknown focus) when it was judged; with the turn
    # interrupted it and the Return after it were never sent and never
    # asked, and the replan ran its own turn.
    assert judged == ["confirm"], judged
    assert sent == ["click 30 40", "click 20 20"] and not asked
