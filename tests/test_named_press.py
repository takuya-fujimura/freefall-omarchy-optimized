"""`press "Name"`: a control pressed by name, found after the screen settles
(named_press.py, Brain._dispatch_named, docs/named-press.md).

The planner names a control it knows will appear after an earlier line of
the same reply; the brain waits (bounded) for a table read after that line,
finds the one control of that name and sends it as `press #N` on that table,
through the same safety gate as any `press #N`. No model calls, no network,
no OS input: a recording sink stands in for the client.
"""

import asyncio
import time

import brain_host
import pytest

from freefall import named_press
from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig, loop
from freefall.brain.prompt import system_prompt
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import NAMED_VERB, Command, LineParser, Rejected, parse_line
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, parse_table
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

W, H = 1280, 831
DISPLAY = DisplayGeometry(0, 0.0, 0.0, 1280.0, 831.0, 2.0)


def el(n, title, role="AXButton", **kw):
    return {"n": n, "role": role, "title": title, "x": 40 + 10 * n, "y": 40 + 30 * n, "w": 80, "h": 24, **kw}


def table(*els, tid="t1", seq=1, offscreen=()):
    return parse_table(
        {
            "table": tid,
            "frame_seq": seq,
            "frame": [W, H],
            "elements": [dict(e) for e in els],
            "offscreen": [dict(e) for e in offscreen],
        }
    )


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


# ------------------------------------------------------------------ parser
@pytest.mark.parametrize(
    "line, name, role",
    [
        ('press "Directions"', "Directions", None),
        ('press button "Save as"', "Save as", "button"),
        ('click "Walking"', "Walking", None),
        ('Press tab "General"', "General", "tab"),
        ('press check box "Remember me"', "Remember me", "checkbox"),
        ("press 'New Folder'", "New Folder", None),
        ('press "  Two   spaces "', "Two spaces", None),
    ],
)
def test_a_named_press_parses_with_an_optional_role(line, name, role):
    cmd = parse_line(line, named=True)
    assert isinstance(cmd, Command) and cmd.verb == NAMED_VERB
    assert cmd.args == {"name": name, "role": role}


@pytest.mark.parametrize(
    "line", ["press return", "press cmd+s", "press tab", 'type "hello"', "click 10 20", "press #3"]
)
def test_other_lines_read_as_before(line):
    t = table(el(3, "Go"))
    assert parse_line(line, named=True, elements=t) == parse_line(line, elements=t)


@pytest.mark.parametrize("line", ['press foo "x"', 'rightclick "x"', 'press ""', 'press "' + "x" * 200 + '"'])
def test_a_bad_named_press_is_rejected_with_a_reason(line):
    p = parse_line(line, named=True)
    assert isinstance(p, Rejected) and p.reason


def test_without_the_flag_a_quoted_press_reads_as_before():
    # MCP, Live, routines and the pointer lane parse without `named`: the
    # line stays what it was (a bad key), and never reaches a client.
    p = parse_line('press "Save"')
    assert isinstance(p, Rejected) and "unknown key" in p.reason
    assert parse_line('click "Save"') is None
    lp = LineParser(width=W, height=H, named=True)
    assert [c.verb for c in lp.feed('press "Save"\n')] == [NAMED_VERB]


# ---------------------------------------------------------------- resolver
def test_the_one_control_of_that_name_is_found_whole_name_any_case():
    t = table(el(1, "Save…"), el(2, "Save as"), el(3, "Cancel"))
    assert named_press.resolve(t, "save").n == 1
    assert named_press.resolve(t, "SAVE AS").n == 2
    assert not named_press.resolve(t, "Sav").found  # never a prefix


def test_a_role_narrows_the_match():
    t = table(el(1, "Walking", role="AXRadioButton"), el(2, "Walking", role="AXStaticText"))
    assert named_press.resolve(t, "Walking").n == 1
    assert named_press.resolve(t, "Walking", "radio").n == 1
    assert named_press.resolve(t, "Walking", "tab").n == 1  # web tabs are radio buttons on macOS
    assert not named_press.resolve(t, "Walking", "button").found


def test_two_controls_of_one_name_are_refused_with_both():
    t = table(el(1, "Delete"), el(2, "Delete"), el(3, "Keep"))
    res = named_press.resolve(t, "Delete")
    assert res.kind == "ambiguous" and len(res.candidates) == 2
    assert all('"Delete"' in c for c in res.candidates)


def test_one_more_scrolled_out_of_view_is_refused():
    t = table(el(1, "Remove"), offscreen=[el(9, "Remove")])
    assert named_press.resolve(t, "Remove").kind == "hidden"


def test_disabled_and_password_controls_are_refused():
    t = table(el(1, "Continue", enabled=False), el(2, "", role="AXSecureTextField", label="Password"))
    assert named_press.resolve(t, "Continue").kind == "disabled"
    # A password field is listed by role and frame only: no name reaches it.
    assert not named_press.resolve(t, "Password", "field").found


def test_what_is_on_top_wins_a_tie_the_planner_saw():
    t = table(el(1, "Save", layer="sheet"), el(2, "Save"))
    assert named_press.resolve(t, "Save").n == 1
    assert named_press.resolve(t, "Save", seen_layers=frozenset({"sheet"})).n == 1


def test_a_dialog_that_opened_since_takes_the_press_it_does_not_hold():
    t = table(el(1, "Replace", layer="dialog", dialog="“a.txt” already exists."), el(2, "Save"))
    res = named_press.resolve(t, "Save", seen_layers=frozenset())
    assert res.kind == "behind_layer" and "dialog" in res.reason and "already exists" in res.reason
    assert any('"Replace"' in c for c in res.candidates)
    # The planner saw that dialog: its own choice stands, as press #N would.
    assert named_press.resolve(t, "Save", seen_layers=frozenset({"dialog"})).n == 2


def test_nothing_of_that_name_names_what_is_close():
    t = table(el(1, "Directions from here"), el(2, "Search"))
    res = named_press.resolve(t, "Directions")
    assert res.kind == "missing" and any("Directions from here" in c for c in res.candidates)
    text = named_press.refusal('press "Directions"', res, 1.5)
    assert "did not run" in text and "after 1.5 s" in text and "skipped" in text


def test_a_name_missing_from_a_cut_short_table_says_to_click_it_in_the_screenshot():
    # calendar-002 and real-237: Calendar in Year view filled the list with
    # day cells; press "Day" found nothing three turns running and the run
    # stopped. The note says the control may have no row, and how to reach it.
    cells = [el(n, "", role="AXStaticText", value=str(n), label=day) for n, day in ((1, "Sunday"), (2, "Monday"))]
    payload = {"table": "t1", "frame_seq": 1, "frame": [W, H], "elements": cells, "truncated": True}
    res = named_press.resolve(parse_table(payload), "Day")
    assert res.kind == "missing" and res.reason.endswith("(the table was cut short)")
    text = named_press.refusal('press "Day"', res, 6.0)
    assert text.endswith(named_press.CUT_SHORT_HINT)
    assert "use the app's menu bar or its keyboard shortcut (to change the view" in text
    assert "click it at its place in the screenshot" in text
    # A whole table that lacks the name gets no such note: the control is not there.
    whole = named_press.resolve(table(*cells), "Day")
    assert whole.kind == "missing" and named_press.CUT_SHORT_HINT not in named_press.refusal('press "Day"', whole, 6.0)


def test_a_name_only_on_text_is_not_pressed_without_a_role():
    t = table(el(1, "Layers", role="AXStaticText"))
    res = named_press.resolve(t, "Layers")
    assert res.kind == "missing" and "statictext" in res.reason


def test_window_chrome_is_never_pressed_by_name():
    t = table(el(1, "WindowSharingSessionButton"))
    assert not named_press.resolve(t, "WindowSharingSessionButton").found


def test_a_second_name_never_matches_when_the_control_shows_another():
    # Help, id or ancestor count only for an element with no title.
    t = table(el(1, "Archive", help="Delete"), el(2, "", id="delete-button"), el(3, "", ancestor="Message actions"))
    assert named_press.resolve(t, "Delete").kind == "missing"  # #1 shows "Archive"
    assert named_press.resolve(t, "delete-button").n == 2  # no title: its id is its name
    assert named_press.resolve(t, "Message actions").n == 3  # no name at all: its ancestor


# GitHub's "Filter by labels" menu in Safari (as recorded in a live run): each
# label is a text row in the open dialog, named "<label> Popular" in the
# Popular group and "<label>" in the full list; the dialog's own captions
# have a value and no name.
def gh(n, label, value=None, **kw):
    e = {
        "n": n,
        "role": "AXStaticText",
        "label": label,
        "layer": "dialog",
        "x": 520,
        "y": 240 + 36 * (n % 15),
        "w": 230,
        "h": 30,
    }
    if value is not None:
        e["value"] = value
    return {**e, **kw}


def gh_menu(*rows, tid="gh1", offscreen=()):
    head = [
        {
            "n": 1,
            "role": "AXComboBox",
            "label": "Filter labels",
            "layer": "dialog",
            "x": 520,
            "y": 190,
            "w": 250,
            "h": 30,
        },
        {
            "n": 2,
            "role": "AXStaticText",
            "value": "Filter by label",
            "layer": "dialog",
            "x": 520,
            "y": 160,
            "w": 100,
            "h": 20,
        },
    ]
    page = [{"n": 40, "role": "AXPopUpButton", "label": "Filter by labels", "x": 800, "y": 415, "w": 60, "h": 22}]
    return parse_table(
        {
            "table": tid,
            "frame_seq": 1,
            "frame": [W, H],
            "elements": head + [dict(r) for r in rows] + page,
            "offscreen": [dict(r) for r in offscreen],
        }
    )


def test_a_web_menus_text_row_is_pressed_by_its_label():
    t = gh_menu(
        gh(4, "bug Popular", "bug Issue identified by VS Code Team member as probable bug"),
        gh(5, "insiders-released Popular", "insiders-released Patch has been released"),
        gh(6, "No labels"),
    )
    assert named_press.resolve(t, "bug").n == 4  # the one row whose name starts with "bug"
    assert named_press.resolve(t, "No labels").n == 6  # a whole name, as any control
    assert named_press.resolve(t, "bug", "item").n == 4
    assert not named_press.resolve(t, "bug", "button").found
    # A caption of the menu (a value, no name) is no row.
    assert not named_press.resolve(t, "Filter by label").found


def test_the_whole_label_wins_over_rows_that_start_with_it():
    t = gh_menu(gh(4, "bug Popular"), gh(9, "bug"), gh(10, "bug-fix"))
    assert named_press.resolve(t, "bug").n == 9


def test_two_rows_that_start_with_the_name_are_refused():
    t = gh_menu(gh(4, "bug Popular"), gh(5, "bug report Popular"), gh(6, "bug-fix"))
    res = named_press.resolve(t, "bug")
    assert res.kind == "ambiguous" and "2 rows start with" in res.reason
    assert any("bug Popular" in c for c in res.candidates) and any("bug report" in c for c in res.candidates)


def test_a_row_that_starts_with_the_name_out_of_view_is_refused():
    t = gh_menu(gh(4, "bug Popular"), offscreen=[gh(30, "bug")])
    assert named_press.resolve(t, "bug").kind == "hidden"


def test_first_words_count_only_inside_an_open_layer():
    t = table(el(1, "bug report"), el(2, "bug Popular", role="AXStaticText", label="bug Popular"))
    assert named_press.resolve(t, "bug").kind == "missing"  # no layer: whole names only, no text


@pytest.mark.parametrize("role, word", [("button", "button"), ("link", "link"), ("checkbox", "checkbox")])
def test_windows_and_linux_roles_resolve_the_same_way(role, word):
    t = table(el(1, "OK", role=role), el(2, "Cancel", role=role))
    assert named_press.resolve(t, "OK").n == 1
    assert named_press.resolve(t, "OK", word).n == 1


# ------------------------------------------------------------------- brain
class Sink(Executor):
    """Records element lines (a client would press them) and runs a hook
    after each, which may change the screen."""

    def __init__(self, clock, ks, after=None):
        super().__init__(DryRunBackend(), clock, ks)
        self.sent: list[tuple[str, int | None, str | None]] = []
        self.after = after
        # What the client's ack says for each element line, in order (none: {}).
        self.observed: list[dict] = []
        # Run before an element line is acked (the app drew something first).
        self.during = None

    async def execute(self, cmd, frame):
        if cmd.verb.startswith("el_"):
            self.sent.append((cmd.verb, cmd.args.get("el"), cmd.args.get("table")))
            if self.during is not None:
                await self.during(cmd)
            res = ExecResult(cmd, posted_t=self.clock.now())
            if self.observed:
                res.observed = self.observed.pop(0)
        else:
            res = await super().execute(cmd, frame)
        if self.after is not None:
            asyncio.get_running_loop().create_task(self.after(cmd))
        return res


def make(script, first, *, after=None, elements=True, asked=None, answer=False, max_turns=2, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8one", W, H, clock.now(), display=DISPLAY), seq=1)
    store = ElementStore() if elements else None
    if store is not None:
        store.put(first)
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})

    async def confirm(cmd, verdict):
        if asked is not None:
            asked.append((cmd.as_written, verdict.reason))
        return answer

    provider = FakeProvider(script=script, chunk=7)
    sink = Sink(clock, ks)
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=sink,
        gate=SafetyGate(decider, live=True, confirm=confirm, mode="mutating", platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(
            max_turns=max_turns,
            dry_run=False,
            app_response_timeout_s=0.05,
            early_done_threshold=None,
            verify_done=False,
            replan_check=False,
            **cfg,
        ),
        printer=lambda msg: None,
        elements=store,
    )
    if after is not None:

        async def hook(cmd, after=after):
            await after(brain, cmd)

        sink.after = hook
    return brain, provider, sink


def show(brain, t, *, delay=0.0):
    """After `delay`, a new frame and its table: the screen the line brought up."""

    async def go():
        await asyncio.sleep(delay)
        f = brain.ring.push(Frame(b"\xff\xd8" + t.table.encode(), W, H, brain.clock.now() + 0.001, display=DISPLAY))
        f.changed = True
        t.frame_seq = f.seq
        brain.elements.put(t)

    return go()


NEW = el(1, "New Folder")
SAVE = el(5, "Create")


async def bump(brain, delay=0.05):
    """A changed frame after a line (the app reacted), its table unchanged."""
    await asyncio.sleep(delay)
    t = brain.elements.latest
    f = brain.ring.push(Frame(b"\xff\xd8bump", W, H, brain.clock.now() + 0.001, display=DISPLAY))
    f.changed = True
    if t is not None:
        t.frame_seq = f.seq


def told(provider, call=1):
    return "\n".join(str(m.content) for m in provider.calls[call]["messages"])


def test_a_chain_presses_a_control_that_appears_after_the_line_before_it():
    after_new = table(el(4, "Name", role="AXTextField"), SAVE, tid="t2")

    async def after(brain, cmd):
        if cmd.args.get("el") == 1:
            await show(brain, after_new, delay=0.3)
        else:
            await bump(brain)

    brain, provider, sink = make(['press #1\npress "Create"\ndone "made it"\n'], table(NEW), after=after, max_turns=1)
    result = asyncio.run(brain.run("Make a new folder"))
    assert result.status == "done"
    assert sink.sent == [("el_press", 1, "t1"), ("el_press", 5, "t2")]
    assert len(provider.calls) == 1  # one planner turn did both steps
    named = [t for t in result.timings if t.command == 'press "Create"'][0]
    assert named.extra["named"]["kind"] == "found"
    assert named.extra["named"]["waited_ms"] >= 250  # it waited for the new table


def test_a_control_that_never_appears_stops_the_chain_with_the_reason():
    after_new = table(el(4, "Name", role="AXTextField"), el(6, "Cancel"), tid="t2")

    async def after(brain, cmd):
        if cmd.args.get("el") == 1:
            await show(brain, after_new, delay=0.05)

    brain, provider, sink = make(
        ['press #1\npress "Create"\npress return\ndone "made it"\n', 'done "ok"\n'], table(NEW), after=after
    )
    t0 = time.monotonic()
    result = asyncio.run(brain.run("Make a new folder"))
    assert sink.sent == [("el_press", 1, "t1")]
    assert time.monotonic() - t0 < named_press.NAMED_WAIT_S + 2.5  # bounded wait, then the next turn
    assert len(provider.calls) == 2 and result.status == "done"
    note = told(provider)
    assert 'press "Create" did not run: nothing on screen is called "Create"' in note
    assert "The lines after it were skipped" in note
    assert "press return" not in [t.command for t in result.timings if t.extra.get("verdict") == "allow"]


def test_two_of_that_name_on_the_planners_own_table_refuse_at_once():
    brain, provider, sink = make(['press "Delete"\n', 'done "ok"\n'], table(el(1, "Delete"), el(2, "Delete")))
    t0 = time.monotonic()
    asyncio.run(brain.run("Delete it"))
    assert sink.sent == []
    assert time.monotonic() - t0 < 1.0  # no wait: only a line could change that table
    note = told(provider)
    assert "2 controls are called" in note and "#1 button" in note and "#2 button" in note


def test_esc_twice_ends_the_wait_at_once_and_nothing_more_is_sent():
    async def after(brain, cmd):
        if cmd.args.get("el") == 1:
            await asyncio.sleep(0.2)
            brain.killswitch.trigger("Esc twice")

    brain, provider, sink = make(['press #1\npress "Create"\ndone "x"\n'], table(NEW), after=after)
    t0 = time.monotonic()
    result = asyncio.run(brain.run("Make a new folder"))
    assert time.monotonic() - t0 < 1.0
    assert sink.sent == [("el_press", 1, "t1")]
    assert result.status != "done"


def test_a_label_typed_into_githubs_menu_is_pressed_on_the_rows_new_id():
    # Typing into "Filter labels" re-renders the list, so the ids
    # the planner saw move. `press "bug"` is found on the table read after
    # the typing, where #4 is now another label.
    shown = gh_menu(gh(4, "bug Popular"), gh(5, "insiders-released Popular"), gh(6, "No labels"), tid="gh1")
    typed = gh_menu(gh(4, "debug"), gh(5, "bug Popular"), gh(6, "chat-cloud-agent"), tid="gh2")

    async def after(brain, cmd):
        if cmd.verb == "el_type":
            await show(brain, typed, delay=0.2)
        else:
            await bump(brain)

    brain, provider, sink = make(['type #1 "bug"\npress "bug"\n', 'done "ok"\n'], shown, after=after)
    result = asyncio.run(brain.run("show only the issues labeled bug"))
    assert sink.sent == [("el_type", 1, "gh1"), ("el_press", 5, "gh2")]
    named = [t for t in result.timings if t.command == 'press "bug"'][0]
    assert named.extra["named"]["kind"] == "found" and named.extra.get("verdict") == "allow"


# ------------------------------------------------------- row redraw wait
# GitHub's label menu draws the check box a moment after the click on a row,
# after the client acks it: the np217 run planned its next turn on a frame
# from before the check and pressed the row again, clearing it. After a
# click on a page's text row (`text_click: web` in the ack), the next turn
# waits, at most REDRAW_WAIT_S, for a frame where the row looks different.
ROW4 = gh(4, "bug Popular")  # x 520, y 384, 230 x 30
CLICK4 = (ROW4["x"] + ROW4["w"] // 2, ROW4["y"] + ROW4["h"] // 2)


def jpeg(check=False, at_pointer=False, elsewhere=False):
    """A plain frame; `check`: a check box drawn left in row 4's band;
    `at_pointer`: a mark in the pointer's box at the click; `elsewhere`: one off the row."""
    from io import BytesIO

    from PIL import Image, ImageDraw

    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    if check:
        d.rectangle((ROW4["x"] + 2, ROW4["y"] + 7, ROW4["x"] + 18, ROW4["y"] + 23), fill="black")
    if at_pointer:
        d.rectangle((CLICK4[0] - 4, CLICK4[1] - 4, CLICK4[0] + 20, CLICK4[1] + 20), fill="black")
    if elsewhere:
        d.rectangle((100, 700, 200, 760), fill="black")
    out = BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()


def test_a_band_change_is_seen_at_the_row_and_nowhere_else():
    from freefall.brain.redraw import band_changed

    plain, rect, size = jpeg(), (ROW4["x"], ROW4["y"], ROW4["w"], ROW4["h"]), (W, H)
    assert band_changed(plain, jpeg(check=True), rect, size, CLICK4)
    assert not band_changed(plain, plain, rect, size, CLICK4)
    assert not band_changed(plain, jpeg(at_pointer=True), rect, size, CLICK4), "the pointer is left out"
    assert band_changed(plain, jpeg(at_pointer=True), rect, size, None), "without a click point it counts"
    assert not band_changed(plain, jpeg(elsewhere=True), rect, size, CLICK4)
    assert not band_changed(plain, b"\xff\xd8not a picture", rect, size, CLICK4)


def redraw_case(monkeypatch, frames_after, *, during=None, observed=None, cap=0.4, quiet=None, turn_cap=None):
    """press #4 on the bug row, then `frames_after` (JPEGs pushed 0.1 s apart
    after the ack); the brain's history and the frame turn 2 planned on."""
    import freefall.brain.loop as loop_mod

    monkeypatch.setattr(loop_mod, "REDRAW_WAIT_S", cap)
    if quiet is not None:
        monkeypatch.setattr(loop_mod, "REDRAW_QUIET_S", quiet)
    if turn_cap is not None:
        monkeypatch.setattr(loop_mod, "TURN_WAIT_S", turn_cap)
    menu = gh_menu(ROW4, gh(5, "debug"))
    planned: list = []

    async def after(brain, cmd):
        if cmd.verb != "el_press":
            return
        for pic in frames_after:
            await asyncio.sleep(0.1)
            t = brain.elements.latest
            f = brain.ring.push(Frame(pic, W, H, brain.clock.now() + 0.001, display=DISPLAY))
            f.changed = True
            if t is not None:
                t.frame_seq = f.seq

    brain, provider, sink = make(["press #4\n", 'done "ok"\n'], menu, after=after, max_turns=2)
    brain.ring.push(Frame(jpeg(), W, H, brain.clock.now(), display=DISPLAY)).changed = True
    menu.frame_seq = brain.ring.newest().seq
    sink.observed = [observed if observed is not None else {"via": "hid-events", "text_click": "web"}]
    if during is not None:
        sink.during = lambda cmd: during(brain)
    real = brain._frames_after_row_redraw

    async def watch(frames, frame, table, until):
        got = await real(frames, frame, table, until)
        planned.append(got[1])
        return got

    brain._frames_after_row_redraw = watch
    t0 = time.monotonic()
    asyncio.run(brain.run("show only the issues labeled bug"))
    return brain, planned, time.monotonic() - t0


def press_status(brain):
    return [h for h in brain._planner_history() if h.startswith("#4 ")][0]


def test_the_next_turn_plans_on_the_frame_that_shows_the_check(monkeypatch):
    # The np217 shape: the first frame after the ack still shows the row as
    # it was, the next one has the check box.
    brain, planned, _ = redraw_case(monkeypatch, [jpeg(), jpeg(check=True)])
    assert planned and planned[0].jpeg == jpeg(check=True)
    assert press_status(brain).endswith("(ok, the row's look changed after the press)")


def test_no_change_within_the_cap_plans_as_before_and_says_so(monkeypatch):
    brain, planned, took = redraw_case(monkeypatch, [jpeg(), jpeg(at_pointer=True)], cap=0.4)
    assert planned and planned[0].jpeg != jpeg(check=True)
    assert press_status(brain).endswith("(ok, no change was seen at the row yet)")
    assert "checked" not in press_status(brain)


def test_a_row_drawn_before_the_ack_is_not_waited_for(monkeypatch):
    # The second np217 press: the page had already drawn the change when
    # the client acked the click.
    async def drew(brain):
        brain.ring.push(Frame(jpeg(check=True), W, H, brain.clock.now(), display=DISPLAY)).changed = True

    brain, planned, took = redraw_case(monkeypatch, [], during=drew, cap=2.0)
    assert press_status(brain).endswith("(ok, the row's look changed after the press)")
    assert took < 1.5, "no wait up to the cap"


def test_a_still_screen_ends_the_wait_before_the_cap(monkeypatch):
    # A click on plain text changes nothing: no frame changes after the ack,
    # so the wait ends after REDRAW_QUIET_S, not at the 1 s cap.
    brain, planned, took = redraw_case(monkeypatch, [], cap=3.0, quiet=0.3)
    assert press_status(brain).endswith("(ok, no change was seen at the row yet)")
    assert took < 2.0


def test_the_wait_never_outlasts_the_turns_shared_cap(monkeypatch):
    # Every wait before planning shares TURN_WAIT_S from the turn's start.
    brain, planned, took = redraw_case(monkeypatch, [], cap=3.0, quiet=5.0, turn_cap=0.2)
    assert press_status(brain).endswith("(ok, no change was seen at the row yet)")
    assert took < 2.0


def test_the_row_redraw_and_table_frame_waits_share_one_until(monkeypatch):
    # A row click and a line that moved the view in the same turn: both waits
    # get the same end, TURN_WAIT_S from the turn's start, so they never add up.
    import freefall.brain.loop as loop_mod

    monkeypatch.setattr(loop_mod, "TURN_WAIT_S", 0.7)
    brain, _, _ = make(['done "ok"\n'], gh_menu(ROW4, gh(5, "debug")), max_turns=1)
    got = {}

    async def row(frames, frame, table, until):
        got["row"] = until
        return frames, frame, table

    async def after_table(frames, frame, table, until=None):
        got["table"] = until
        return frames, frame, table

    brain._frames_after_row_redraw, brain._frames_after_table = row, after_table
    brain._row_redraw = object()
    brain._view_moved, brain._table_before_move = True, "an older table"
    start = brain.clock.now()
    asyncio.run(brain._waits_before_planning([], None, None))
    assert got["row"] == got["table"] and got["row"] - start == pytest.approx(0.7, abs=0.05)
    assert brain._view_moved is False


def test_a_press_that_did_not_click_page_text_waits_for_nothing(monkeypatch):
    brain, planned, _ = redraw_case(monkeypatch, [jpeg(check=True)], observed={"via": "ax-press"})
    assert planned == []
    assert press_status(brain).endswith("(ok)")


def test_a_risky_web_menu_row_asks_as_press_n_on_it():
    # A text row is gated as the press #N it becomes: the name floor reads it.
    menu = gh_menu(gh(4, "Delete repository"), gh(5, "Archive Popular"))
    asked: list = []
    brain, _, sink = make(['press "Delete repository"\n', 'done "ok"\n'], menu, asked=asked, max_turns=1)
    asyncio.run(brain.run("tidy up"))
    asked_n: list = []
    brain2, _, sink2 = make(
        ["press #4\n", 'done "ok"\n'], gh_menu(gh(4, "Delete repository")), asked=asked_n, max_turns=1
    )
    asyncio.run(brain2.run("tidy up"))
    assert sink.sent == [] and sink2.sent == []
    assert asked and asked_n and asked[0][1] == asked_n[0][1]


def test_a_risky_named_press_asks_exactly_as_press_n():
    t = table(el(1, "Delete"), el(2, "Keep"))
    asked: list = []
    brain, provider, sink = make(['press "Delete"\n', 'done "ok"\n'], t, asked=asked, max_turns=1)
    asyncio.run(brain.run("Clean up"))
    assert sink.sent == []  # the user said no
    assert asked and asked[0][0] == 'press "Delete"'
    # The same question as for the line written by id, with the same reason.
    asked_n: list = []
    brain2, _, sink2 = make(
        ["press #1\n", 'done "ok"\n'], table(el(1, "Delete"), el(2, "Keep")), asked=asked_n, max_turns=1
    )
    asyncio.run(brain2.run("Clean up"))
    assert sink2.sent == [] and asked_n and asked_n[0][1] == asked[0][1]


def test_a_risky_named_press_the_user_confirms_is_sent_once():
    asked: list = []
    brain, _, sink = make(
        ['press "Send"\ndone "sent"\n'],
        table(el(1, "Send"), el(2, "Draft")),
        asked=asked,
        answer=True,
        after=lambda brain, cmd: bump(brain),
    )
    asyncio.run(brain.run("Send the message"))
    assert len(asked) == 1 and sink.sent == [("el_press", 1, "t1")]


def test_the_gate_reads_the_screen_the_control_was_found_on():
    # Turn table: a harmless button. The new screen: a Pay button. The gate
    # judges the press by the new table's element, never the turn's.
    asked: list = []

    async def after(brain, cmd):
        if cmd.args.get("el") == 1:
            await show(brain, table(el(3, "Pay now", dialog="Pay $20.00"), tid="t2"), delay=0.05)

    brain, _, sink = make(
        ['press #1\npress "Pay now"\n', 'done "ok"\n'], table(el(1, "Next")), after=after, asked=asked
    )
    asyncio.run(brain.run("Buy it"))
    assert ("el_press", 3, "t2") not in sink.sent
    assert any(line == 'press "Pay now"' for line, _ in asked)


def test_without_element_tables_it_is_not_supported_here():
    brain, provider, sink = make(['press "Save"\n', 'done "ok"\n'], table(NEW), elements=False)
    asyncio.run(brain.run("Save"))
    assert sink.sent == []
    assert "not supported here" in told(provider)


def test_guide_mode_never_resolves_or_presses():
    brain, provider, sink = make(['press "Save"\ndone "x"\n'], table(el(1, "Save")), guide=True, max_turns=1)
    asyncio.run(brain.run("How do I save?"))
    assert sink.sent == []


def test_off_switch_reads_the_line_as_before():
    brain, provider, sink = make(['press "Save"\n', 'done "ok"\n'], table(el(1, "Save")), named_press=False)
    asyncio.run(brain.run("Save"))
    assert sink.sent == []
    assert "unknown key" in told(provider)


def test_a_second_named_press_waits_for_the_screen_after_the_first():
    t2 = table(el(7, "Directions"), tid="t2")
    t3 = table(el(8, "Walking", role="AXRadioButton"), tid="t3")

    async def after(brain, cmd):
        if cmd.args.get("table") == "t1":
            await show(brain, t2, delay=0.1)
        elif cmd.args.get("table") == "t2":
            await show(brain, t3, delay=0.2)
        else:
            await bump(brain)

    brain, provider, sink = make(
        ['press #1\npress "Directions"\npress radio "Walking"\ndone "walking"\n'],
        table(el(1, "Search")),
        after=after,
        max_turns=1,
    )
    result = asyncio.run(brain.run("walking directions"))
    assert sink.sent == [("el_press", 1, "t1"), ("el_press", 7, "t2"), ("el_press", 8, "t3")]
    assert result.status == "done" and len(provider.calls) == 1


# ------------------------------------------------------------------ prompt
def test_the_planner_is_told_about_named_presses_only_with_tables_and_the_flag():
    assert 'press "Name"' in system_prompt(elements=True, named=True)
    assert 'press "Name"' not in system_prompt(elements=True, named=False)
    assert 'press "Name"' not in system_prompt(elements=False, named=True)
    assert 'press "Name"' not in system_prompt(elements=True, named=True, guide=True)


# ------------------------------------------- results pages and skip buttons
ADDRESS = {"title": "Address and search bar", "role": "AXTextField", "value": "youtube.com/results?search_query=tie"}
WINDSOR = "How to Tie a Tie | Windsor (aka Full Windsor or Double Windsor) | For Beginners 2 minutes, 26 seconds"
EASY = "How to Tie a Tie | Easy Windsor Knot Step-by-Step Guide 2 minutes"


def link(n, title, **kw):
    return el(n, title, role="AXLink", **kw)


def address(value=ADDRESS["value"]):
    return el(1, ADDRESS["title"], role="AXTextField", value=value)


def results(*rows, tid="r1", **kw):
    return table(address(), *rows, tid=tid, **kw)


def test_one_result_that_starts_with_the_name_is_found():
    t = results(link(2, WINDSOR), link(3, EASY), link(4, "Shorts"))
    res = named_press.resolve(t, "How to tie a tie | windsor")
    assert res.n == 2 and res.by_start
    assert named_press.resolve(t, "How to Tie a Tie | Easy", "link").n == 3
    assert not named_press.resolve(t, "How to Tie a Tie | Easy", "button").found
    assert named_press.resolve(t, "Shorts").by_start is False  # a whole name, as before
    # The title as the planner's list shows it, cut in the middle of a word.
    assert WINDSOR[59].isalnum() and WINDSOR[60].isalnum()
    assert named_press.resolve(t, WINDSOR[:60]).n == 2


def test_two_results_that_start_with_the_name_are_refused_with_both():
    t = results(link(2, WINDSOR), link(3, EASY))
    res = named_press.resolve(t, "How to Tie a Tie")
    assert res.kind == "ambiguous" and "2 rows start with" in res.reason and len(res.candidates) == 2
    # One listed and one more scrolled out of view: which is not known either.
    t = results(link(2, WINDSOR), offscreen=[link(9, EASY)])
    assert named_press.resolve(t, "How to Tie a Tie").kind == "hidden"


@pytest.mark.parametrize("name", ["Tie a Tie", "How to Tie a Tie | Wind", "How to cook"])
def test_words_no_result_starts_with_are_refused(name):
    assert named_press.resolve(results(link(2, WINDSOR), link(3, EASY)), name).kind == "missing"


def test_one_word_never_matches_a_longer_title_by_its_start():
    # Any address with q=, k=, p= or text= reads as a results page: a shop's too.
    shop = address("shop.example.com/list?k=shoes&p=2")
    page = table(shop, link(2, "Next day delivery"))
    assert named_press.resolve(page, "Next").kind == "missing"
    assert named_press.resolve(page, "Next", "link").kind == "missing"
    assert named_press.resolve(page, "Next day").n == 2
    # The whole name still counts, beside such a link.
    assert named_press.resolve(table(shop, link(2, "Next day delivery"), link(3, "Next")), "Next").n == 3


def test_first_words_count_only_on_a_results_address_and_only_for_links_and_rows():
    watch = table(address("youtube.com/watch?v=HXJx8j7JpKY"), link(2, WINDSOR))
    assert named_press.resolve(watch, "How to Tie a Tie").kind == "missing"
    # A search suggestion is a button, a snippet is text: neither is a result.
    t = results(el(2, "how to tie a tie easy"), el(3, WINDSOR, role="AXStaticText"))
    assert not named_press.resolve(t, "How to tie a tie").found
    assert named_press.resolve(results(el(2, EASY, role="AXRow")), "How to Tie a Tie").n == 2


def test_a_dialog_the_planner_never_saw_still_takes_the_press_of_a_result():
    t = results(link(2, WINDSOR), el(3, "Accept all", layer="dialog"))
    assert named_press.resolve(t, "How to Tie", seen_layers=frozenset()).kind == "behind_layer"


AD = el(8, "", role="AXStaticText", value="Sponsored")


@pytest.mark.parametrize("wanted", ["Skip Ad", "skip ads", "Skip"])
@pytest.mark.parametrize("shown", ["Skip Ad", "Skip Ads", "Skip"])
def test_skip_ad_finds_the_ads_button_by_any_of_its_names(wanted, shown):
    t = table(el(2, "Skip navigation"), el(3, shown), AD)
    assert named_press.resolve(t, wanted).n == 3


@pytest.mark.parametrize("wanted", ["Skip Ad", "Skip"])
def test_skip_never_means_skip_navigation(wanted):
    rows = [el(2, "Skip navigation"), link(3, "Skip to main content"), el(4, "Skip navigation", layer="dialog"), AD]
    assert not named_press.resolve(table(*rows), wanted).found
    assert not named_press.resolve(results(link(2, "Skip navigation"), link(3, "Skip to content")), wanted).found


def test_skip_ad_is_not_a_setup_windows_skip_and_two_are_refused():
    assert not named_press.resolve(table(el(2, "Skip")), "Skip Ad").found  # no ad on screen
    assert named_press.resolve(table(el(2, "Skip"), el(3, "Skip Ads"), AD), "Skip Ad").kind == "ambiguous"


HOME = table(address("youtube.com"), link(2, "Learn more"), link(3, "Update setting"), tid="home")
STALE = results(link(2, "Learn more"), link(3, "Update setting"), tid="stale")
LOADED = results(link(2, WINDSOR), link(3, EASY), tid="loaded")
OPEN_WINDSOR = 'press return\npress "How to Tie a Tie | Windsor"\n'


def fresh(t):
    """A copy: `show` writes the frame's number into the table it puts."""
    from dataclasses import replace

    return replace(t)


def on_return(*steps):
    """After a Return, each (delay, table) in turn; a bump after other lines."""

    async def after(brain, cmd):
        if cmd.verb != "press":
            return await bump(brain)
        for delay, t in steps:
            await show(brain, fresh(t), delay=delay)

    return after


def named_kind(result):
    return [t.extra["named"] for t in result.timings if "named" in t.extra][0]


def test_a_result_is_pressed_as_soon_as_its_page_has_loaded_past_the_old_cap():
    after = on_return((0.05, STALE), (1.9, LOADED))
    brain, provider, sink = make([OPEN_WINDSOR], fresh(HOME), after=after, max_turns=1, answer=True)
    result = asyncio.run(brain.run("play a video on how to tie a tie"))
    assert ("el_press", 2, "loaded") in sink.sent and len(sink.sent) == 1
    assert named_kind(result)["kind"] == "found"
    assert 1900 <= named_kind(result)["waited_ms"] < 3200  # not the whole 6 s


def test_a_second_result_that_loads_late_refuses_the_first_words():
    first = results(link(2, WINDSOR), tid="part")
    after = on_return((0.05, first), (0.3, LOADED))
    script = ['press return\npress "How to Tie a Tie"\n', 'done "ok"\n']
    brain, provider, sink = make(script, fresh(HOME), after=after, answer=True)
    result = asyncio.run(brain.run("play a video on how to tie a tie"))
    assert sink.sent == [] and named_kind(result)["kind"] == "ambiguous"
    assert named_kind(result)["waited_ms"] < 2500  # both are listed: no wait to the cap
    assert "2 rows start with" in told(provider)


def test_the_wait_ends_at_six_seconds():
    assert named_press.NAMED_WAIT_S == 6.0
    brain, provider, sink = make(['press "Skip Ad"\n', 'done "ok"\n'], table(el(1, "Skip navigation")))
    result = asyncio.run(brain.run("skip the ad"))
    assert sink.sent == [] and named_kind(result)["kind"] == "missing"
    assert 5900 <= named_kind(result)["waited_ms"] < 7000
    assert 'press "Skip Ad" did not run' in told(provider)


def _cut(app):
    cells = [el(n, "", role="AXStaticText", value=str(n), label=day) for n, day in ((1, "Sunday"), (2, "Monday"))]
    return parse_table(
        {"table": "t1", "frame_seq": 1, "frame": [W, H], "elements": cells, "truncated": True, "app": app}
    )


def test_a_name_missing_from_an_apps_cut_list_is_refused_at_once():
    # calendar-002 and real-237: Calendar's Year view, press "Day" waited
    # 6 s per turn for a row the cut list never gets. Refused at once, with
    # the note; nothing is sent, as before.
    brain, provider, sink = make(['press "Day"\n', 'done "ok"\n'], _cut("Calendar"))
    result = asyncio.run(brain.run("add coffee tomorrow at 11 to my calendar"))
    assert sink.sent == [] and named_kind(result)["kind"] == "missing"
    assert named_kind(result)["waited_ms"] < 1000
    assert named_press.CUT_SHORT_HINT.strip() in told(provider)


def _settings(*extra):
    rows = [
        el(1, "Search", role="AXSearchField"),
        el(2, "", role="AXStaticText", id="com.apple.wifi-settings-extension", value="Wi-Fi"),
        el(3, "", role="AXStaticText", id="com.apple.Notifications-Settings.extension", value="Notifications"),
        *extra,
    ]
    return parse_table({"table": "s1", "frame_seq": 1, "frame": [W, H], "elements": rows, "app": "System Settings"})


def test_a_settings_pane_with_no_row_is_refused_at_once_and_points_to_search():
    # real-046: the Sound row was below the sidebar's visible
    # part; press "Sound" waited 6 s, 3 to 4 turns, with the search field #1.
    brain, provider, sink = make(['press "Sound"\n', 'done "ok"\n'], _settings())
    result = asyncio.run(brain.run("set the volume to 50%"))
    assert sink.sent == [] and named_kind(result)["kind"] == "missing"
    assert named_kind(result)["waited_ms"] < 1000
    assert loop.SETTINGS_PANE_UNLISTED.format(name="Sound", field=" (#1)") in told(provider)


def test_a_settings_pane_listed_or_another_name_is_judged_as_before():
    settings_pane_unlisted = loop.settings_pane_unlisted
    listed = _settings(el(4, "", role="AXStaticText", id="com.apple.Sound-Settings.extension", value="Sound"))
    assert settings_pane_unlisted(listed, "Sound") is None
    assert settings_pane_unlisted(_settings(), "Volume slider") is None  # not a pane name
    other = parse_table({"table": "x", "frame_seq": 1, "frame": [W, H], "elements": [], "app": "Music"})
    assert settings_pane_unlisted(other, "Sound") is None  # not System Settings


def test_a_browsers_cut_list_still_waits_for_the_name():
    # A page may still load the control (Skip Ad): the wait is unchanged.
    brain, provider, sink = make(['press "Skip Ad"\n', 'done "ok"\n'], _cut("Safari"))
    result = asyncio.run(brain.run("skip the ad"))
    assert sink.sent == [] and named_kind(result)["kind"] == "missing"
    assert 5900 <= named_kind(result)["waited_ms"] < 7000


@pytest.mark.parametrize("how", ["stop", "interrupt"])
def test_a_stop_ends_a_long_wait_at_once(how):
    async def go():
        brain, provider, sink = make(['press "Skip Ad"\n', 'done "ok"\n'], table(el(1, "Play")), max_turns=1)
        task = asyncio.create_task(brain.run("skip the ad"))
        await asyncio.sleep(0.4)
        t0 = time.monotonic()
        brain.killswitch.trigger("Esc twice") if how == "stop" else brain.interrupt("the user spoke")
        await task
        return sink, time.monotonic() - t0

    sink, took = asyncio.run(go())
    assert sink.sent == [] and took < 2.5


def test_skip_ad_is_pressed_when_its_button_appears():
    playing = table(el(1, "Pause"), AD, tid="ad")

    async def go():
        brain, provider, sink = make(['press "Skip Ad"\n'], playing, max_turns=1)
        task = asyncio.create_task(brain.run("skip the ad"))
        await show(brain, table(el(1, "Pause"), el(5, "Skip"), AD, tid="skippable"), delay=2.0)
        return sink, await task

    sink, result = asyncio.run(go())
    assert sink.sent == [("el_press", 5, "skippable")]
    assert named_kind(result)["waited_ms"] < 3500


@pytest.mark.parametrize("title", ["Buy now with one click", "Delete account permanently", "Send money to Ann"])
def test_the_gate_judges_a_result_by_its_whole_title(title):
    first, asked, by_number = title.rsplit(" ", 1)[0], [], []
    page = results(link(2, title), link(3, "Weather"))
    brain, _, sink = make([f'press "{first}"\n'], fresh(page), asked=asked, max_turns=1)
    asyncio.run(brain.run("look at the results"))
    other, _, sink2 = make(["press #2\n"], fresh(page), asked=by_number, max_turns=1)
    asyncio.run(other.run("look at the results"))
    assert [r for _, r in asked] == [r for _, r in by_number]  # the same question, or none
    assert sink.sent == sink2.sent
    if title.startswith(("Buy", "Delete")):
        assert asked and sink.sent == []


def test_a_denied_result_or_skip_button_is_not_pressed():
    from freefall.safety.gate import Verdict

    for name, page in (("How to Tie", results(link(2, WINDSOR))), ("Skip Ad", table(el(2, "Skip Ads"), AD))):
        brain, _, sink = make([f'press "{name}"\n'], page, max_turns=1)
        judged = []

        async def assess(cmd, frame, context, judged=judged, **kw):
            judged.append(cmd.args["el"])
            return Verdict("deny", "test")

        brain.gate.assess = assess
        asyncio.run(brain.run("go"))
        assert judged == [2] and sink.sent == []


def planned_after_return(steps, first=HOME):
    """The table turn 2 plans on after `press return`, and how long it took."""
    seen = []

    async def go():
        brain, _, _ = make(["press return\n", 'done "ok"\n'], fresh(first), after=on_return(*steps), answer=True)
        real = brain._frames_after_results

        async def watch(frames, frame, t):
            t0 = time.monotonic()
            got = await real(frames, frame, t)
            seen.append((got[2].table, time.monotonic() - t0))
            return got

        brain._frames_after_results = watch
        await brain.run("search")

    asyncio.run(go())
    return seen[1]


def test_the_turn_after_return_waits_for_the_results_pages_own_links():
    tid, took = planned_after_return([(0.02, STALE), (1.6, LOADED)])
    assert tid == "loaded" and took < 3.0  # past the 1 s cap of the other waits, ends on the rows


def test_the_turn_after_return_waits_no_longer_than_its_cap(monkeypatch):
    import freefall.brain.loop as loop_mod

    monkeypatch.setattr(loop_mod, "RESULTS_WAIT_S", 1.0)
    tid, took = planned_after_return([(0.02, STALE)])
    assert tid == "stale" and took < 1.3


@pytest.mark.parametrize("page", [LOADED, table(address("example.com"), tid="other")])
def test_no_results_wait_once_rows_are_listed_or_on_another_page(page):
    tid, took = planned_after_return([(0.02, page)])
    assert tid == page.table and took < 0.3


def test_no_results_wait_when_the_address_did_not_change():
    tid, took = planned_after_return([(0.02, fresh(LOADED))], first=LOADED)
    assert tid == "loaded" and took < 0.3


def test_a_stop_ends_the_wait_for_results_at_once():
    async def go():
        brain, provider, _ = make(
            ["press return\n", 'done "ok"\n'], fresh(HOME), after=on_return((0.02, STALE)), answer=True
        )
        waiting, real = asyncio.Event(), brain._frames_after_results

        async def watch(*args):
            waiting.set() if brain._return_t is not None else None
            return await real(*args)

        brain._frames_after_results = watch
        task = asyncio.create_task(brain.run("search"))
        await asyncio.wait_for(waiting.wait(), 5)
        await asyncio.sleep(0.2)
        t0 = time.monotonic()
        brain.killswitch.trigger("Esc twice")
        await task
        return provider, time.monotonic() - t0

    provider, took = asyncio.run(go())
    assert took < 1.5


@pytest.mark.parametrize(
    "windows_after, kept", [([[0, 0, 900, 700]], True), ([[0, 0, 900, 700], [9, 9, 50, 50]], False)]
)
def test_a_loading_page_does_not_end_the_wait_as_an_unexpected_change(windows_after, kept):
    """The page a named press waits for changes the screen: with the same
    windows that is expected; a new window is still asked about."""
    after = on_return((0.05, STALE), (1.6, LOADED))
    brain, provider, sink = make([OPEN_WINDSOR], fresh(HOME), after=after, max_turns=1, answer=True)
    brain.cfg.replan_check = True
    asked, reads = [], []

    async def windows(frame):
        reads.append(frame)
        return [[0, 0, 900, 700]] if len(reads) == 1 else windows_after

    async def decide(questions, **kw):
        asked.append(questions)
        return None

    brain.target_windows, brain._decide = windows, decide
    brain._small_change = lambda f, base: False
    brain._outside_target = lambda f, base, wins: False

    async def moving():
        for _ in range(30):  # the page redraws while it loads
            await asyncio.sleep(0.1)
            await bump(brain, 0)

    async def go():
        noise = asyncio.create_task(moving())
        await brain.run("play a video on how to tie a tie")
        noise.cancel()

    asyncio.run(go())
    assert len(reads) > 1  # the watch did look at the changed frames
    assert (asked == []) is kept


# Two recorded runs of "play the first video in these results" in Safari.
LOFI = "lofi hip hop radio 📚 beats to relax/study to"
SAFARI = el(9, "smart search field", role="AXTextField", value="https://www.youtube.com/results?search_query=lofi+hip")


def watch_page(chat, *rows, tid):
    """The video's page with an ad playing: the title is text (its press was
    refused three times, inside a group with no name), the live chat moves."""
    title = el(24, "", role="AXStaticText", value=LOFI)
    return table(el(20, "Chat actions"), el(21, "Pause (k)"), AD, title, el(23, f"@{chat}"), *rows, tid=tid)


def test_the_ads_skip_button_is_pressed_while_a_live_chat_keeps_changing_the_list():
    async def go():
        brain, _, sink = make(['press "Skip Ad"\n'], watch_page("a", tid="w0"), max_turns=1)
        task = asyncio.create_task(brain.run("play the first video in these results"))
        for i in range(1, 60):  # a new list every 0.1 s: it is never quiet
            skip = [el(22, "Skip")] if i > 10 else []
            await show(brain, watch_page(f"m{i}", *skip, tid=f"w{i}"), delay=0.1)
            if task.done():
                break
        return sink, await task

    sink, result = asyncio.run(go())
    assert [s[:2] for s in sink.sent] == [("el_press", 22)]
    assert named_kind(result)["waited_ms"] < 4000  # about 1 s for the button, then at most 1.5 s


def test_the_first_lofi_result_is_named_by_its_first_words_or_refused():
    rows = [link(4, LOFI), link(5, "Lofi Girl"), link(6, "lofi hip hop radio – beats to sleep/study/relax to ☕")]
    t = table(SAFARI, *rows)
    assert named_press.resolve(t, "lofi hip hop radio 📚 beats").n == 4
    assert named_press.resolve(t, "lofi hip hop radio").kind == "ambiguous"
    # The other run: a mix and a player preview repeat the title.
    t = table(SAFARI, link(4, LOFI), link(5, f"Mix - {LOFI}"), link(6, f"{LOFI} · 0:00"))
    assert named_press.resolve(t, LOFI).n == 4  # the whole title: one row
    assert named_press.resolve(t, "lofi hip hop radio 📚 beats").kind == "ambiguous"
