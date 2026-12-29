"""A Return or Space judged on planned focus alone is judged again on a read.

Case real-237: turn 2 clicked Add in Calendar (the New Quick Event popover
opened), turn 3 wrote "type #1 ...; press return". The Return was judged on
the brain's planned focus (no client report counted yet after type #1), and
the client's check right before the key refused it: a focus read from before
the popover opened still counted. Now such a line gets an on-demand focus
read; the gate judges it again on that read, the more cautious verdict
stands, and the line carries the read (`expect_focus`) so the client checks
that read's element and container, and every read after it. The client side
is KeyPostFocusTests (FocusGuard.allows(_:readsFrom:)).
"""

import asyncio
from types import SimpleNamespace

import pytest

from freefall.brain.loop import Brain
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import REPORTED_FOCUS, SafetyGate, Verdict

from brain_host import as_brain_host

CAL = "com.apple.iCal"
QUICK = dict(role="AXTextField", title="New Quick Event")
RAW = {"role": "AXTextField", "title": "New Quick Event"}
PLAN = dict(targets=[], held=[], app=CAL, screen=[], blind="", focus=[dict(QUICK)], request="add a dentist event")


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def gate(risk=0.0):
    return SafetyGate(FakeDecider({"risk": risk}), platform="macos")


def fresh(g, line, v, read, read_app=CAL, **plan):
    return asyncio.run(g.with_fresh_read(parse_line(line), v, read, read_app, None, "Task: add an event", **plan))


# ------------------------------------------------------------------ gate unit
def test_the_more_cautious_verdict_stands(monkeypatch):
    g = gate()
    allow = Verdict("allow", "floor profile: not a send", None)
    for again, want in (
        (Verdict("allow", "x", 0.1), allow),
        (Verdict("confirm", "the focused element is button", 0.2), "confirm"),
        (Verdict("deny", "no"), "deny"),
    ):

        async def assess(*a, again=again, **kw):
            return again

        monkeypatch.setattr(g, "assess", assess)
        out = fresh(g, "press return", allow, QUICK, **PLAN)
        assert out.action == (want if isinstance(want, str) else want.action)
    # A confirm never becomes an allow on a read.
    confirm = Verdict("confirm", "risk 0.7", 0.7)

    async def lax(*a, **kw):
        return Verdict("allow", "x", 0.0)

    monkeypatch.setattr(g, "assess", lax)
    out = fresh(g, "press return", confirm, QUICK, **PLAN)
    assert out.action == "confirm" and out.risk == 0.7


def test_a_deny_or_no_read_is_left_alone():
    g = gate()
    deny = Verdict("deny", "x")
    assert fresh(g, "press return", deny, QUICK, **PLAN) is deny
    allow = Verdict("allow")
    assert fresh(g, "press return", allow, None, **PLAN) is allow
    assert fresh(g, "press return", allow, {"title": "no role"}, **PLAN) is allow


def test_the_read_is_judged_with_the_planned_focus(monkeypatch):
    g = gate()
    seen = {}

    async def assess(cmd, frame, context, **known):
        seen.update(known)
        return Verdict("allow", "x", 0.0)

    monkeypatch.setattr(g, "assess", assess)
    fresh(g, "press return", Verdict("allow"), QUICK, read_app="com.example.other", **PLAN)
    assert seen["app"] == "com.example.other"
    assert seen["focus"] == [QUICK, QUICK] and QUICK in seen["targets"]


# ------------------------------------------------------------------ loop path
def brain(read=(dict(QUICK), CAL), client=None, expect=None, verdict_again=None):
    """A stand-in with what Brain._with_fresh_read reads."""
    logs = []

    async def read_focus_now():
        return read

    async def with_fresh_read(cmd, v, read_focus, read_app, frame, context, **plan):
        assert read_focus.get(REPORTED_FOCUS) is (True if cmd.verb in ("type", "el_type") else None)
        return verdict_again or v

    b = SimpleNamespace(
        _expect_focus=dict(expect or {}),
        _client_stale=False,
        client_focus=lambda: client,
        read_focus_now=read_focus_now,
        _stopping=lambda: False,
        gate=SimpleNamespace(with_fresh_read=with_fresh_read),
        _read_raw=dict(RAW),
        _log=lambda kind, **kw: logs.append((kind, kw)),
        table=None,  # a client without element tables: the screen is not fetched again
    )
    for name in ("_screen_for_read", "_read_is_new", "_carry_read"):
        setattr(b, name, getattr(Brain, name).__get__(b))
    return b, logs


def run_fresh(b, line, v, plan=PLAN):
    cmd = parse_line(line)
    out = asyncio.run(Brain._with_fresh_read(b, cmd, v, None, "ctx", plan))
    return cmd, out


def test_a_return_on_planned_focus_reads_and_carries_the_read():
    # The real-237 shape: the popover field read after type #N; the Return
    # then carries it, and the client checks from that read on.
    b, logs = brain()
    cmd, out = run_fresh(b, "press return", Verdict("allow"))
    assert out.action == "allow" and b._expect_focus[id(cmd)] == RAW
    assert logs and logs[0][0] == "fresh_read_verdict"


def test_a_stricter_read_verdict_is_kept_and_still_carries_the_read():
    b, _ = brain(verdict_again=Verdict("confirm", "the focused element is button", 0.3))
    cmd, out = run_fresh(b, "press return", Verdict("allow"))
    assert out.action == "confirm" and b._expect_focus[id(cmd)] == RAW


def test_lines_that_do_not_take_the_path():
    allow = Verdict("allow")
    # A client report counts: judged on it as before.
    b, logs = brain(client=dict(QUICK))
    _, out = run_fresh(b, "press return", allow)
    assert out is allow and not b._expect_focus and not logs
    # Not Return or Space.
    b, logs = brain()
    _, out = run_fresh(b, "click 10 10", allow)
    assert out is allow and not b._expect_focus and not logs
    # A deny stands; a line already judged on a read is not read again.
    b, logs = brain()
    deny = Verdict("deny", "x")
    _, out = run_fresh(b, "press return", deny)
    assert out is deny and not logs
    # No plan, or no read: unchanged, nothing carried (the client checks as before).
    b, logs = brain(read=None)
    _, out = run_fresh(b, "press return", allow)
    assert out is allow and not b._expect_focus
    b, logs = brain()
    _, out = run_fresh(b, "press return", allow, plan=None)
    assert out is allow and not logs


def test_a_line_already_carrying_a_read_is_not_read_again():
    b, logs = brain()
    cmd = parse_line("press return")
    b._expect_focus[id(cmd)] = {"role": "AXTextField", "title": "Search"}
    out = asyncio.run(Brain._with_fresh_read(b, cmd, Verdict("allow"), None, "ctx", PLAN))
    assert out.action == "allow" and b._expect_focus[id(cmd)]["title"] == "Search" and not logs


# ------------------------------------------------- a read in a new container
# Found in review: when the read is in a sheet, dialog, window or popover that
# opened after the line's frame, the second assess judged the old table as
# the screen, and a Return in the new container's field could press its
# default button (Delete, Send, Replace, Don't Save) unseen. Now the screen
# is fetched again after the read; a Return there asks when the new screen
# has a button it may press, or when no new screen came in time, and the
# line carries the new table's frame seq only when it was judged on it (the
# client checks from the read only then: KeyPostFocusTests).
MAIN = [
    {"role": "AXButton", "title": "New Folder", "x": 10, "y": 10, "w": 40, "h": 20},
    {"role": "AXTextField", "title": "Search", "x": 300, "y": 10, "w": 100, "h": 20},
]
NAME = {"role": "AXTextField", "title": "Name"}


def rows(*els):
    return [dict(e, x=e.get("x", 100), y=e.get("y", 100 + 30 * i), w=60, h=20) for i, e in enumerate(els)]


def sheet(button):
    return rows(
        dict(NAME, layer="sheet"),
        {"role": "AXButton", "title": "Cancel", "layer": "sheet"},
        {"role": "AXButton", "title": button, "layer": "sheet"},
    )


class Ring:
    def __init__(self, frame):
        self.frame, self.asked = frame, []

    async def wait_next_after(self, seq, t, timeout, client_t):
        self.asked.append((seq, t))
        return self.frame


class Store:
    def __init__(self, table):
        self.table = table

    async def wait_for(self, seq, width, height, timeout=0.3):
        return self.table


def screen_brain(new_rows, read=NAME, *, came=True, verdict_floor=True):
    """A stand-in with the real read path and a real (floor) gate: its line
    was planned on the main window (MAIN); after the read, the client's next
    frame (seq 41) and its table show `new_rows`."""
    from freefall.elements import ElementTable
    from freefall.types import Frame

    old = ElementTable("t", 40, 1280, 831, {i + 1: dict(e) for i, e in enumerate(rows(*MAIN))})
    new = ElementTable("t2", 41, 1280, 831, {i + 1: dict(e) for i, e in enumerate(new_rows)})
    f40 = Frame(b"", 1280, 831, 1.0, seq=40)
    f41 = Frame(b"", 1280, 831, 6.0, seq=41)
    logs = []

    async def read_focus_now():
        return dict(read), "com.apple.finder"

    b = SimpleNamespace(
        _expect_focus={},
        _client_stale=False,
        client_focus=lambda: None,
        read_focus_now=read_focus_now,
        _stopping=lambda: False,
        gate=SafetyGate(FakeDecider({"risk": 0.0}), platform="macos", profile="floor" if verdict_floor else None),
        _read_raw={"role": read["role"], "title": read.get("title", "")},
        _log=lambda kind, **kw: logs.append((kind, kw)),
        table=old,
        elements=Store(new),
        ring=Ring(f41 if came else None),
        clock=SimpleNamespace(now=lambda: 5.0),
        _ask_new_container=Brain._ask_new_container,
    )
    for name in ("_screen_for_read", "_read_is_new", "_screen_after_read", "_carry_read"):
        setattr(b, name, getattr(Brain, name).__get__(b))
    plan = {**PLAN, "app": "com.apple.finder", "screen": list(old.elements.values()), "focus": []}
    return b, plan, f40, logs


def judged(b, plan, frame, line, path="fresh"):
    cmd = parse_line(line)
    v = Verdict("allow", "floor profile: not a send, delete, purchase, payment or credential", None)
    if path == "fresh":
        out = asyncio.run(Brain._with_fresh_read(b, cmd, v, frame, "Task: rename the file", plan))
    else:
        v = Verdict("confirm", "the focused element is unknown", None)
        out = asyncio.run(Brain._with_read_focus(b, cmd, v, frame, "Task: rename the file", plan))
    return cmd, out


@pytest.mark.parametrize("button", ["Delete", "Replace", "Don't Save", "Send"])
def test_a_return_in_a_new_sheet_with_a_default_button_asks_and_never_posts(button):
    """The review case: a press opened a sheet; the Return was planned on
    the old frame; the read is the sheet's text field."""
    for line in ("press return", 'type "report\\n"'):
        b, plan, frame, _ = screen_brain(sheet(button))
        cmd, out = judged(b, plan, frame, line)
        assert out.action == "confirm" and out.force, (button, line, out)
        assert "opened after the screen" in out.reason and button.split("'")[0] in out.reason
        assert b._expect_focus[id(cmd)]["table_seq"] == 41  # judged on the new table: a yes is checked from the read


def test_a_return_in_a_new_compose_window_with_send_asks():
    compose = rows(
        {"role": "AXTextField", "title": "To"},
        {"role": "AXTextField", "title": "Subject"},
        {"role": "AXButton", "title": "Send"},
    )
    b, plan, frame, _ = screen_brain(compose, read={"role": "AXTextField", "title": "Subject"})
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "confirm" and out.force and 'button "Send"' in out.reason
    assert b._expect_focus[id(cmd)]["table_seq"] == 41


def test_a_new_sheet_with_continue_asks_on_return():
    b, plan, frame, _ = screen_brain(sheet("Continue"))
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "confirm" and out.force and 'button "Continue"' in out.reason
    assert b._expect_focus[id(cmd)]["table_seq"] == 41


def test_a_return_in_a_meeting_name_field_asks_before_join():
    """A Return in a meeting-name field joins the call: a new Join asks, and
    the asked line keeps the read and the new table it was judged on, so a
    yes is checked from the read (KeyPostFocusTests: anApprovedAsk...)."""
    meeting = {"role": "AXTextField", "title": "Meeting name"}
    new = rows(dict(meeting, layer="dialog"), {"role": "AXButton", "title": "Join", "layer": "dialog"})
    b, plan, frame, _ = screen_brain(new, read=meeting)
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "confirm" and out.force and 'button "Join"' in out.reason
    assert b._expect_focus[id(cmd)] == {"role": "AXTextField", "title": "Meeting name", "table_seq": 41}


def test_a_deny_on_the_new_screen_is_not_turned_into_an_ask(monkeypatch):
    b, plan, frame, _ = screen_brain(sheet("Delete"))

    async def deny(*a, **kw):
        return Verdict("deny", "no")

    monkeypatch.setattr(b.gate, "with_fresh_read", deny)
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "deny" and id(cmd) not in b._expect_focus


@pytest.mark.parametrize("name", ["OK", "Post", "Sign In", "Install", "Join", "Join meeting", "Start", "Run", ""])
def test_default_button_names_and_unnamed_buttons_ask(name):
    new = rows(
        dict(NAME, layer="sheet"),
        {"role": "AXButton", "title": name, "layer": "sheet"} if name else {"role": "AXButton", "layer": "sheet"},
    )
    b, plan, frame, _ = screen_brain(new)
    _, out = judged(b, plan, frame, "press return")
    assert out.action == "confirm" and out.force, (name, out)


def test_a_disabled_new_button_does_not_ask():
    """multi-005: a new, disabled "Go forward" in a browser is no button a
    Return can press."""
    new = rows(dict(NAME), {"role": "AXButton", "title": "Go forward", "enabled": False})
    b, plan, frame, _ = screen_brain(new)
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "allow", out
    assert b._expect_focus[id(cmd)]["table_seq"] == 41


def test_a_new_web_button_does_not_ask():
    """New buttons of a page that only change the view (Open sidebar,
    Clear search query, Dismiss) are no default button to fear: the line is
    judged on the new screen and carries its table seq."""
    page = rows(
        dict(NAME),
        {"role": "AXButton", "title": "Open sidebar"},
        {"role": "AXButton", "title": "Clear search query"},
        {"role": "AXButton", "title": "Dismiss"},
    )
    b, plan, frame, _ = screen_brain(page)
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "allow", out
    assert b._expect_focus[id(cmd)]["table_seq"] == 41


def test_no_new_screen_in_time_falls_back_to_the_frame_check():
    """mail-002 t2 shape: the read (Mail's message body) is not on the line's
    table and Mail held frames, so no screen came in time. The line is judged
    as before and carries the read without a table seq: the client checks it
    from its frame, which refuses a key whose container opened after it."""
    body = {"role": "AXWebArea", "title": "message body"}
    b, plan, frame, logs = screen_brain(rows(dict(body)), read=body, came=False)
    cmd, out = judged(b, plan, frame, 'type "the attached numbers"')
    assert out.action == "allow" and not out.force, out
    assert b._expect_focus[id(cmd)] == {"role": "AXWebArea", "title": "message body"}
    assert logs[-1][0] == "fresh_read_verdict"
    # A Return there is not asked about either (no new screen to look at).
    b, plan, frame, _ = screen_brain(sheet("Delete"), came=False)
    cmd, out = judged(b, plan, frame, "press return")
    assert "table_seq" not in b._expect_focus.get(id(cmd), {})


def test_the_unknown_focus_recheck_asks_the_same_way():
    b, plan, frame, _ = screen_brain(sheet("Delete"))
    cmd, out = judged(b, plan, frame, "press return", path="read")
    assert out.action == "confirm" and out.force and 'button "Delete"' in out.reason
    assert b._expect_focus[id(cmd)]["table_seq"] == 41
    b, plan, frame, _ = screen_brain(sheet("Delete"), came=False)
    cmd, out = judged(b, plan, frame, "press return", path="read")
    assert "table_seq" not in b._expect_focus.get(id(cmd), {})


def test_mail_002_new_message_to_field_now_runs():
    """mail-002: New Message opened 0.1 s before the frame the turn was
    planned on, which still showed the viewer. Typed text with spaces (no
    Return) into the To field is judged on the screen fetched after the read
    and carries that table's frame seq, so the client checks from the read."""
    compose = rows(
        {"role": "AXTextField", "title": "To"},
        {"role": "AXTextField", "title": "Subject"},
        {"role": "AXButton", "title": "Send"},
    )
    b, plan, frame, _ = screen_brain(compose, read={"role": "AXTextField", "title": "To"})
    cmd, out = judged(b, plan, frame, 'type "dana@example.com, sam@example.com"')
    assert out.action == "allow", out
    assert b._expect_focus[id(cmd)] == {"role": "AXTextField", "title": "To", "table_seq": 41}
    assert b.ring.asked == [(40, 5.0)]  # a frame after the line's frame, arrived after the read


def test_real_237_popover_return_runs_on_the_new_screen():
    popover = rows({"role": "AXTextField", "title": "New Quick Event", "layer": "popover"})
    b, plan, frame, _ = screen_brain(popover, read=dict(QUICK))
    cmd, out = judged(b, plan, frame, "press return")
    assert out.action == "allow", out
    assert b._expect_focus[id(cmd)]["table_seq"] == 41


def test_a_read_the_line_table_shows_is_judged_as_before():
    """The read is on the line's own table: no new screen, no wait, no table
    seq. The client lets it go when the read's container is one its own
    table covered (real-237 p1: the popover was on the turn's table; see
    KeyPostFocusTests), and checks it from the frame otherwise."""
    b, plan, frame, _ = screen_brain(sheet("Delete"), read={"role": "AXTextField", "title": "Search"})
    cmd, out = judged(b, plan, frame, "press return")
    assert b.ring.asked == []
    assert b._expect_focus[id(cmd)] == {"role": "AXTextField", "title": "Search"}
