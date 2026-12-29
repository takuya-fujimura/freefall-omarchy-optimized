"""A coordinate click the client holds back as stale_target (the screen near
its point kept changing) on a text field that already has keyboard focus
gets a note naming the field and pointing to type #N, once per line per task,
instead of the generic "re-check the screen" feedback (real-351, a second
display: the planner clicked the focused address bar until max_turns, each
click held back in turn). Nothing else changes: the lines after the click
stay cut.

Fake planner and executor results: no model, screen or input."""

import asyncio

from freefall.act.executor import ExecResult
from freefall.brain import loop
from freefall.commands import parse_line
from freefall.elements import ElementStore, ElementTable
from test_brain import _live

ADDRESS = {"role": "AXTextField", "title": "Address and search bar", "x": 400, "y": 90, "w": 600, "h": 30}
LINK = {"role": "AXLink", "title": "Main Page", "x": 80, "y": 600, "w": 80, "h": 20}
PASSWORD = {"role": "AXSecureTextField", "title": "Password", "x": 400, "y": 90, "w": 600, "h": 30}
FOCUS = {"role": "AXTextField", "title": "Address and search bar"}
CLICK = "click 558 109"


def run(script, *, focus=FOCUS, rows=None, stale=(CLICK,)):
    """Run `script` on a plain brain; lines in `stale` come back stale_target
    (the first time each is sent, and again later), the rest run. `focus`:
    the client's last focus report. Returns the feedback, the lines sent and
    the brain."""
    brain, _, _, _ = _live(script)
    brain.elements = ElementStore()
    els = rows if rows is not None else {10: ADDRESS, 11: LINK}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app="Google Chrome"))
    brain.client_focus = lambda: dict(focus) if focus else None
    original = brain.executor.execute
    sent = []

    async def execute(cmd, frame):
        sent.append(cmd.raw)
        if cmd.raw in stale:
            return ExecResult(cmd, error="stale_target")
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("search Wikipedia for Ada Lovelace"))
    return "\n".join(brain.feedback), sent, brain


def note(line=CLICK, n=10):
    return loop.STALE_FOCUSED_FIELD.format(line=line, n=n, name="Address and search bar")


def test_a_held_back_click_on_the_focused_field_names_it_and_type_n():
    told, sent, _ = run([f'{CLICK}\ntype "Ada Lovelace"\npress return\n', 'done "x"\n'])
    assert note() in told
    assert 'write type #10 "..."' in note()
    assert f"{CLICK} failed: stale_target" not in told
    # Nothing else changes: the lines after the held-back click were not sent.
    assert sent == [CLICK]


def click(line):
    return parse_line(line, width=1280, height=831)


def test_the_note_comes_once_per_line_per_task():
    brain, _, _, _ = _live("click 1 1\n")
    brain.table = ElementTable("t1", 0, 1280, 831, {10: ADDRESS}, app="Google Chrome")
    brain.client_focus = lambda: dict(FOCUS)
    assert brain._stale_focused_note(click(CLICK)) == note()
    assert brain._stale_focused_note(click(CLICK)) is None  # told once in this task
    assert brain._stale_focused_note(click("click 600 100")) == note("click 600 100")
    # A key line or an element press never gets it.
    assert brain._stale_focused_note(click("press return")) is None


def test_no_focus_report_or_another_focused_element_keeps_the_generic_feedback():
    for focus in ({"role": "AXWebArea", "title": "Wikipedia, the free encyclopedia"}, None):
        told, _, _ = run([f"{CLICK}\n", 'done "x"\n'], focus=focus)
        assert f"{CLICK} failed: stale_target" in told
        assert "already has keyboard focus" not in told


def test_a_click_on_another_element_keeps_the_generic_feedback():
    # The click lands on the link while the address bar has focus.
    told, _, _ = run(["click 100 610\n", 'done "x"\n'], stale=("click 100 610",))
    assert "click 100 610 failed: stale_target" in told
    assert "already has keyboard focus" not in told


def test_a_focused_field_with_another_name_keeps_the_generic_feedback():
    told, _, _ = run([f"{CLICK}\n", 'done "x"\n'], focus={"role": "AXTextField", "title": "Search Wikipedia"})
    assert f"{CLICK} failed: stale_target" in told


def test_a_password_field_never_gets_the_note():
    focus = {"role": "AXSecureTextField", "title": "Password"}
    told, _, _ = run([f"{CLICK}\n", 'done "x"\n'], focus=focus, rows={4: PASSWORD})
    assert f"{CLICK} failed: stale_target" in told
    assert "already has keyboard focus" not in told


def test_another_error_keeps_its_own_feedback():
    brain, _, _, _ = _live("click 1 1\n")
    brain.elements = ElementStore()
    brain.elements.put(ElementTable("t1", 0, 1280, 831, {10: ADDRESS}, app="Google Chrome"))
    brain.client_focus = lambda: dict(FOCUS)
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.raw == CLICK:
            return ExecResult(cmd, error="no_target_app")
        return await original(cmd, frame)

    brain.executor.execute = execute
    brain.script = None
    asyncio.run(brain.run("search Wikipedia for Ada Lovelace"))
    assert "already has keyboard focus" not in "\n".join(brain.feedback)


def test_a_noted_refusal_gets_no_generic_rejected_line():
    # A session interrupts the turn as "command rejected" and adds REJECTED_FEEDBACK;
    # after the focused-field note it would say the opposite (re-check, click again).
    for noted in (True, False):
        brain, _, _, _ = _live("click 1 1\n")
        brain._stale_noted = noted
        brain._takeover("command rejected")
        asyncio.run(brain._after_interrupt(brain.clock.now()))
        assert (loop.REJECTED_FEEDBACK in brain.feedback) is not noted
        assert brain._stale_noted is False


def test_a_field_marked_secure_on_an_ordinary_role_never_gets_the_note():
    # A client may send secure: true on an AXTextField (a password field it reads that way).
    secure = {**ADDRESS, "secure": True}
    told, sent, _ = run([f"{CLICK}\n", 'done "x"\n'], rows={10: secure})
    assert f"{CLICK} failed: stale_target" in told
    assert "already has keyboard focus" not in told
