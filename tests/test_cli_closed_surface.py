"""After the Start search a line was for closed while the user answered, the
run goes on, and the next app is opened through the Run box (public #3172).

The reporter's "open Calculator" run: press win, type calculator, press
return. That Return asks (the focused element is unknown on Windows); the
click that brings the terminal forward to answer closes the Start search, so
the Return is refused (`transient_target_closed`) and nothing is typed. Before
this fix that refusal stopped the run, so the planner could not try again.

Now, for that refusal only:
- the run goes on; the rest of the turn is skipped; every other refused line
  still stops the run;
- the closed target is dropped, and until a click or a new prompt records
  another one only the Start key and win+r pass the refocus check (they act on
  the shell, not on the window in front); typing, Return or any other key is
  refused and stops the run;
- the planner is told, for a closed Start search only, that the Run box stays
  open while the user answers, and to use it only to open the app.

The gate is unchanged: a Return into the Run box still asks. On a yes the
keys go back to that exact Run box window, by its handle, never to another
window of explorer.exe (a folder window, where Return opens the selected
file); if it closed, the line is refused.

The screen is a fake: no real window is activated, no pointer moves and
nothing is typed into a real app.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from freefall.act import focus
from freefall.brain import loop
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate
from freefall.types import Frame

from brain_host import as_brain_host
from test_cli_refocus_planned import BUNDLES, KINDS, FakeScreen, O, P, S, T, ask, screen_brain
from test_stop_before_send import dispatch

EXPLORER = 800
RUN, FOLDER = 81, 82  # the Run box and a folder window: both explorer.exe


@pytest.fixture(autouse=True)
def windows_terminal(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(loop, "RETARGET_WAIT_S", 0.0)
    monkeypatch.setattr(loop, "START_HOLD_S", 0.0)
    monkeypatch.setattr(focus, "REFOCUS_POLL_S", 0.0)
    monkeypatch.setattr(focus.time, "sleep", lambda s: None)
    monkeypatch.setattr(loop, "SCREEN_SETTLE_EVERY_S", 0.0, raising=False)
    monkeypatch.setattr(loop, "SCREEN_FRAME_WAIT_S", 0.0, raising=False)


class ShellScreen(FakeScreen):
    """FakeScreen with explorer.exe's Run box and a folder window. The folder
    window comes first in explorer's window order, so an activation by
    process brings it, not the Run box. `press win` brings the Start search,
    `press win+r` the Run box."""

    def __init__(self, *a, **kw):
        kw.setdefault("order", (FOLDER, RUN))
        super().__init__(*a, **kw)
        self.windows[RUN] = EXPLORER
        self.windows[FOLDER] = EXPLORER
        # The window in front after each shell key (a slow or closed Run box:
        # another app's window stays in front instead).
        self.opens = {"win+r": RUN, "win": S}

    def bundle_id(self, pid):
        return "explorer.exe" if pid == EXPLORER else BUNDLES.get(pid)

    def window_title(self, win, pid):
        if self.windows.get(win) != pid:
            return None
        return {RUN: "Run", FOLDER: "Documents"}.get(win) or super().window_title(win, pid)

    def transient_front(self):
        return KINDS.get(self.front_win)

    def run_box_front(self):
        return self.front_win == RUN


def terminal_brain(screen, platform="windows"):
    brain, sink, ks, sent, printed = screen_brain(screen)
    brain.cfg = replace(brain.cfg, platform=platform, dry_run=False)  # the live CLI
    logged: list[tuple[str, dict]] = []
    brain._log = lambda type_, **fields: logged.append((type_, fields))
    execute = sink.execute

    async def shell(cmd, frame):
        res = await execute(cmd, frame)
        if cmd.verb == "press" and cmd.args["keys"] == ["return"] and screen.front_win == RUN:
            screen.close(RUN)  # the Run box closes and Calculator opens
            screen.front_win = O
        elif cmd.verb == "press" and set(cmd.args["keys"]) == {"cmd", "r"}:
            screen.front_win = screen.opens["win+r"]
        elif cmd.verb == "press" and cmd.args["keys"] == ["cmd"]:
            screen.front_win = screen.opens["win"]
        return res

    sink.execute = shell
    return brain, sink, ks, sent, printed, logged


def results(logged):
    return [f.get("result") for t, f in logged if t == "refocus"]


def new_turn(brain):
    """What _run does at the start of every turn."""
    brain._refused_turn = False
    brain._screen_moved = None


def closed_search(platform="windows"):
    """The reporter's turn: the Start search is in front, the Return asks, the
    user answers in the terminal and the search closes."""
    screen = ShellScreen(front=S, at=S)
    brain, sink, ks, sent, printed, logged = terminal_brain(screen, platform)
    dispatch(brain, 'type "calculator"')
    ask(brain)
    t = dispatch(brain, "press return")
    after = dispatch(brain, 'type "2+2"')  # planned after the Return in the same turn
    brain.gate.decider = FakeDecider({"risk": 0, "step_done": 0.9})
    return screen, brain, sink, ks, sent, printed, logged, t, after


# ------------------------------------------------ (2) only this refusal lets the run go on
def test_a_closed_start_search_refuses_the_return_and_the_run_goes_on():
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search()
    assert sink.prompts == ["press return"]
    assert [s for s, _ in sink.sent] == ['type "calculator"']  # the Return was never sent
    assert "transient_target_closed" in results(logged)
    assert not ks.stopped  # main stopped the run here, so the planner never tried again
    assert brain._refused_turn and after.extra.get("verdict") == "deny"  # the rest of the turn is skipped
    assert any(t == "refocus_go_on" for t, _ in logged)
    assert any(loop.RUN_BOX_HINT in f for f in brain.feedback)


def test_every_other_refused_keyboard_line_still_stops_the_run():
    # The terminal itself was in front at the prompt (target_is_terminal);
    # a closed Run box (target_window_closed) is below.
    screen = ShellScreen(front=T, at=T)
    brain, sink, ks, sent, printed, logged = terminal_brain(screen)
    ask(brain)
    dispatch(brain, "press return")
    assert [s for s, _ in sink.sent] == []
    assert results(logged)[-1] == "target_is_terminal"
    assert ks.stopped
    assert not any(t == "refocus_go_on" for t, _ in logged)


def test_the_run_box_hint_is_only_for_a_closed_start_search_on_windows():
    for platform in ("macos",):
        screen, brain, sink, ks, sent, printed, logged, t, after = closed_search(platform)
        assert not ks.stopped
        assert not any(loop.RUN_BOX_HINT in f for f in brain.feedback)
    # A popup that closed: told to open it again, no Run box.
    screen = ShellScreen(front=P, at=P)
    brain, sink, ks, sent, printed, logged = terminal_brain(screen)
    ask(brain)
    dispatch(brain, "press return")
    assert "transient_target_closed" in results(logged) and not ks.stopped
    assert not any(loop.RUN_BOX_HINT in f for f in brain.feedback)


# ------------------------------------------------ (5) the hint opens apps only
def test_the_hint_names_the_run_box_only_to_open_an_app():
    hint = loop.RUN_BOX_HINT
    assert "To open an app" in hint
    assert "only to open the app the task needs, never to run a command" in hint
    assert "Return still" not in hint  # it says nothing about the gate


# ------------------------------------------------ (4) only win and win+r pass after it
@pytest.mark.parametrize("line", ['type "calc"', "press return", "press cmd+l", "press tab", "press cmd+shift+r"])
def test_after_the_refusal_any_other_keyboard_line_is_refused_and_stops_the_run(line):
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search()
    new_turn(brain)
    # The terminal the user answered in is still in front: a prompt opened
    # now records no new target, so nothing may be typed anywhere.
    dispatch(brain, line)
    assert [s for s, _ in sink.sent] == ['type "calculator"']
    assert results(logged)[-1] == "surface_closed"
    assert ks.stopped


@pytest.mark.parametrize(
    "line, opens", [pytest.param("press win+r", RUN, id="run_box"), pytest.param("press win", S, id="start")]
)
def test_after_the_refusal_win_and_win_r_pass_and_what_they_open_is_the_target(line, opens):
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search()
    new_turn(brain)
    dispatch(brain, line)
    assert [s for s, _ in sink.sent][-1] == line and not ks.stopped
    assert results(logged)[-2:] == ["shell_key", "shell_key_target"]
    assert brain._target_win == (opens, screen.windows[opens])
    dispatch(brain, 'type "calc"')
    assert [s for s, _ in sink.sent][-1] == 'type "calc"' and sent[-1] == opens


@pytest.mark.parametrize(
    "line, key, instead",
    [
        pytest.param("press win+r", "win+r", O, id="run_box_never_came_notepad_in_front"),
        pytest.param("press win+r", "win+r", FOLDER, id="run_box_never_came_folder_in_front"),
        pytest.param("press win+r", "win+r", S, id="win_r_but_the_start_search_in_front"),
        pytest.param("press win", "win", RUN, id="start_key_but_the_run_box_in_front"),
        pytest.param("press win", "win", O, id="start_never_came_notepad_in_front"),
    ],
)
def test_a_window_the_shell_key_did_not_open_never_becomes_the_target(line, key, instead):
    # The key passes, but the surface it opens did not come (slow, or closed
    # already) and another window is in front: that window is never taken.
    # The next keyboard line is refused and stops the run, as on main.
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search()
    new_turn(brain)
    screen.opens[key] = instead
    dispatch(brain, line)
    assert results(logged)[-2:] == ["shell_key", "shell_key_no_target"]
    assert brain._surface_closed and brain._target_win is None
    dispatch(brain, 'type "calc"')
    assert [s for s, _ in sink.sent] == ['type "calculator"', line]  # "calc" was typed nowhere
    assert results(logged)[-1] == "surface_closed"
    assert ks.stopped


def test_on_macos_no_key_passes_after_the_refusal():
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search("macos")
    new_turn(brain)
    dispatch(brain, "press cmd+r")
    assert [s for s, _ in sink.sent] == ['type "calculator"'] and ks.stopped


def test_a_click_chooses_the_next_target():
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search()
    new_turn(brain)
    screen.at = FOLDER
    dispatch(brain, "click 10 10")
    dispatch(brain, 'type "x"')
    assert [s for s, _ in sink.sent][-2:] == ["click 10 10", 'type "x"'] and sent[-1] == FOLDER
    assert not ks.stopped


# ------------------------------------------------ (1) and (3) the Run box Return asks, then goes to that window only
def run_box_turn():
    screen, brain, sink, ks, sent, printed, logged, t, after = closed_search()
    new_turn(brain)
    dispatch(brain, "press win+r")
    dispatch(brain, 'type "calc"')
    return screen, brain, sink, ks, sent, printed, logged


def test_a_return_into_the_run_box_still_asks_with_risk_zero(monkeypatch):
    # The gate is unchanged: on Windows nothing names the Run box's focused
    # field, so Return asks whatever the score.
    as_brain_host(monkeypatch, "windows")
    gate = SafetyGate(FakeDecider({"risk": 0}), platform="windows", confirm=None, live=True)
    frame = Frame(b"\xff\xd8jpeg", 1280, 800, 0.0)
    v = asyncio.run(gate.assess(parse_line("press return"), frame, "Task: open Calculator"))
    assert v.action == "confirm" and "focused element is unknown" in v.reason


def test_on_a_yes_the_return_goes_to_that_run_box_window_by_its_handle():
    screen, brain, sink, ks, sent, printed, logged = run_box_turn()
    ask(brain)
    dispatch(brain, "press return")  # the user answers in the terminal: the Run box stays open
    assert sink.prompts[-1] == "press return"
    assert " into explorer.exe, Run  (" in sink.shown[-1]
    assert [s for s, _ in sink.sent][-1] == "press return" and sent[-1] == RUN
    assert screen.activated[-1] == RUN and FOLDER not in screen.activated
    assert EXPLORER not in screen.apps_activated  # never by process: that brings the folder window
    assert not ks.stopped
    # The Run box closed on Return: the next keys wait for Calculator's window.
    moved = [f for t, f in logged if t == "screen_moved"]
    assert moved and moved[-1]["kind"] == "launcher" and moved[-1]["settled"]


def test_a_closed_run_box_refuses_the_return_and_no_folder_window_gets_it():
    screen, brain, sink, ks, sent, printed, logged = run_box_turn()
    ask(brain)
    brain_confirm = brain.gate.confirm

    async def closes(cmd, verdict):
        screen.close(RUN)  # the user closed the Run box before answering yes
        return await brain_confirm(cmd, verdict)

    brain.gate.confirm = closes
    dispatch(brain, "press return")
    assert [s for s, _ in sink.sent][-1] == 'type "calc"'  # the Return was never sent
    assert results(logged)[-1] == "target_window_closed"
    assert FOLDER not in screen.activated and EXPLORER not in screen.apps_activated
    assert ks.stopped  # an ordinary refusal: it stops the run


def test_any_unbound_line_goes_back_to_the_window_in_front_at_the_prompt():
    # The folder window was in front at the prompt; the Run box is explorer's
    # first window now: the line goes to the folder window, the one the yes
    # named, never to the Run box.
    screen = ShellScreen(front=FOLDER, at=FOLDER, order=(RUN, FOLDER))
    brain, sink, ks, sent, printed, logged = terminal_brain(screen)
    ask(brain)
    dispatch(brain, "press return")
    assert " into explorer.exe, Documents  (" in sink.shown[-1]
    assert sent[-1] == FOLDER and RUN not in screen.activated
