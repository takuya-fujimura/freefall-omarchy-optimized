"""A live CLI line that moves the screen under the lines planned after it ends
the turn's lines (public #3172, the two Windows 11 runs that still failed).

1. Browser minimised: the planner's click landed on the taskbar. Windows
   restored the browser, or showed a thumbnail popup, while the lines planned
   after the click (cmd+l, the address, Return) went out at once, to whatever
   was in front then. Now a click on the taskbar or the desktop skips the
   rest of the turn; the window in front must read the same several times in
   a row and a frame captured after that must arrive before the next turn.
2. "Open Calculator" through the Start search: a Return sent into the Start
   search closes it and may open an app. A key line planned after it went to
   whatever was in front before the app had focus. Now the rest of the turn
   is skipped and the next turn waits for a window that is not the search,
   then a fresh frame (as the Mac app waits after `open`).
3. The click that brings the terminal forward from the Start search to answer
   `[y/N]`: the front can pass through another shell window on its way. A
   single read of that window made the answering click a takeover, and the
   approved line was dropped as `stop_skipped`. The front now counts only
   once it reads the same twice.

The screen is a fake: no real window is activated, no pointer moves and
nothing is typed into a real app.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from freefall.act import focus
from freefall.brain import loop
from freefall.clock import SessionClock
from freefall.safety.gate import Verdict
from freefall.types import Frame

from brain_host import as_brain_host
from test_brain import DISPLAY
from test_cli_refocus_planned import (
    BROWSER,
    FLYOUT,
    OTHER,
    SEARCH,
    TERMINAL,
    B,
    FakeScreen,
    O,
    P,
    S,
    T,
    screen_brain,
)
from test_stop_before_send import dispatch

TASKBAR = 99  # the taskbar: no app window (window_at reads None there)
EXPLORER = 800  # explorer.exe, the shell, passing through on the way to the terminal


@pytest.fixture(autouse=True)
def fast_settle(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(loop, "RETARGET_WAIT_S", 0.0)
    monkeypatch.setattr(focus, "REFOCUS_POLL_S", 0.0)
    monkeypatch.setattr(focus.time, "sleep", lambda s: None)
    monkeypatch.setattr(loop, "SCREEN_SETTLE_EVERY_S", 0.0, raising=False)
    monkeypatch.setattr(loop, "SCREEN_FRAME_WAIT_S", 0.0, raising=False)


class MainScreen(FakeScreen):
    """FakeScreen with the taskbar, read as dev main reads it: no shell
    reader. `at=TASKBAR`: the click point is on it. `after_click`: the
    windows the next front_window reads return after a click (a restore, a
    thumbnail), the last one staying in front. `after_return`: the same
    after a Return (the Start search closes)."""

    def __init__(self, *a, after_click=(), after_return=(), **kw):
        super().__init__(*a, **kw)
        self.after_click = list(after_click)
        self.after_return = list(after_return)
        self.reads: list[int | None] = []

    def front_window(self):
        win = super().front_window()
        self.reads.append(win[0] if win else None)
        return win


class ShellScreen(MainScreen):
    """MainScreen with the shell reader (WindowsFrontApp.shell_at)."""

    def shell_at(self, x, y):
        return self.at == TASKBAR


def live_brain(screen, **kw):
    brain, sink, ks, sent, printed = screen_brain(screen, **kw)
    brain.cfg = replace(brain.cfg, dry_run=False)  # the live CLI
    logged: list[tuple[str, dict]] = []
    brain._log = lambda type_, **fields: logged.append((type_, fields))
    execute = sink.execute

    async def moving(cmd, frame):
        res = await execute(cmd, frame)
        if cmd.verb == "click" and screen.after_click:
            screen.pending, screen.after_click = list(screen.after_click), []
            screen.front_win = screen.pending[-1]
        elif cmd.verb == "press" and "return" in cmd.args["keys"] and screen.after_return:
            screen.pending, screen.after_return = list(screen.after_return), []
            screen.front_win = screen.pending[-1]
        return res

    sink.execute = moving
    return brain, sink, ks, sent, printed, logged


def events(logged, type_):
    return [f for t, f in logged if t == type_]


def allow_lines(brain):
    """Every line allowed without a prompt (a Return the gate lets go, or
    confirmations the user turned off): the Return reaches the Start search."""

    async def allowed(cmd, verdict):
        return Verdict("allow", "allowed in this test")

    brain._finalize = allowed


# The reporter's batch with the browser minimised: the click is on the taskbar.
MINIMISED_BATCH = ["click 640 790", "press cmd+l", 'type "freefall"', "press return"]


# ------------------------------------------------ 1. a click on the taskbar
@pytest.mark.parametrize(
    "after",
    [
        pytest.param((B, B, B), id="browser_restored"),
        pytest.param((T, B, B, B), id="restore_still_animating"),
        pytest.param((P, P, P), id="thumbnail_popup"),
    ],
)
def test_lines_after_a_taskbar_click_are_not_sent(after):
    screen = ShellScreen(front=T, at=TASKBAR, after_click=after)
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    timings = [dispatch(brain, line) for line in MINIMISED_BATCH]
    # Only the click went out: cmd+l, the address and Return were planned on
    # the screen before the restore, and none reached the popup or a
    # half-restored window.
    assert [s for s, _ in sink.sent] == ["click 640 790"]
    assert sink.prompts == []
    assert all(t.extra.get("screen_moved_skipped") for t in timings[1:])
    assert not ks.stopped  # the run goes on: the next turn plans on the new screen
    moved = events(logged, "screen_moved")
    assert len(moved) == 1 and moved[0]["kind"] == "shell" and moved[0]["settled"]
    assert len(events(logged, "screen_moved_skipped")) == 3
    feedback = loop.SCREEN_MOVED_FEEDBACK.format(line="click 640 790", why=loop.SCREEN_MOVED_WHY["shell"])
    assert brain.feedback.count(feedback) == 1  # told once, not per line


def test_before_this_fix_the_lines_after_a_taskbar_click_went_to_the_popup():
    # The same batch without the shell reader (dev main reads no taskbar):
    # cmd+l and the address go out at once, into the thumbnail popup.
    screen = MainScreen(front=T, at=TASKBAR, after_click=(P, P, P))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    for line in MINIMISED_BATCH[:-1]:
        dispatch(brain, line)
    assert [s for s, _ in sink.sent] == MINIMISED_BATCH[:-1]
    assert sent[1:] == [P, P]  # typed into the popup
    assert events(logged, "screen_moved") == []


class SetClock(SessionClock):
    """A session clock that reads `t` until the test moves it. The real one
    ticks about every 15 ms on Windows, so the settle could read the same
    time as the frame the brain started with, and that older frame then
    passed for the fresh one."""

    def __init__(self, t: float) -> None:
        super().__init__()
        self.t = t

    def now(self) -> float:
        return self.t


def test_the_next_turn_waits_for_the_front_to_settle_then_a_fresh_frame(monkeypatch):
    monkeypatch.setattr(loop, "SCREEN_FRAME_WAIT_S", 1.0, raising=False)
    screen = ShellScreen(front=T, at=TASKBAR, after_click=(T, B, B, B))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    # The brain's first frame was captured before the click; the settle
    # comes a second later, on any clock.
    brain.clock = SetClock(brain.ring.newest().t + 1.0)
    first = len(screen.reads)
    pushed = {}

    def front_window():
        win = ShellScreen.front_window(screen)
        # The capturer pushes a frame while the restore settles: only one
        # captured after the settle counts.
        if len(screen.reads) - first == 2 and not pushed:
            f = Frame(b"\xff\xd8jpeg", 1280, 831, brain.clock.now() + 0.5, seq=7, display=DISPLAY)
            brain.ring.push(f)
            pushed["seq"] = f.seq
        return win

    screen.front_window = front_window
    dispatch(brain, "click 640 790")
    moved = events(logged, "screen_moved")[0]
    assert moved["settled"] and moved["fresh_frame"] == pushed["seq"]
    # T once, then the browser three times in a row.
    assert screen.reads[first:][-3:] == [B, B, B]


def test_a_front_that_never_settles_ends_the_wait_at_the_cap(monkeypatch):
    monkeypatch.setattr(loop, "SCREEN_SETTLE_AT_MOST_S", 0.0, raising=False)
    flicker = [B, P] * 20
    screen = ShellScreen(front=T, at=TASKBAR, after_click=flicker)
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    dispatch(brain, "click 640 790")
    t = dispatch(brain, 'type "freefall"')
    assert events(logged, "screen_moved")[0]["settled"] is False
    assert t.extra.get("screen_moved_skipped") and [s for s, _ in sink.sent] == ["click 640 790"]


def test_a_click_in_an_app_window_runs_the_rest_of_the_turn_as_before():
    screen = ShellScreen(front=T, at=B)
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    for line in MINIMISED_BATCH[:-1]:
        dispatch(brain, line)
    assert [s for s, _ in sink.sent] == MINIMISED_BATCH[:-1]
    assert sent[1:] == [B, B]
    assert events(logged, "screen_moved") == []


def test_a_release_after_the_taskbar_click_still_lets_go():
    screen = ShellScreen(front=T, at=TASKBAR, after_click=(B, B, B))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    for line in ["hold shift", "click 640 790", 'type "x"', "release shift"]:
        dispatch(brain, line)
    assert [s for s, _ in sink.sent] == ["hold shift", "click 640 790", "release shift"]
    assert "shift" not in brain.gate.held


def test_done_after_a_taskbar_click_is_not_taken():
    # The done was written for the screen before the restore: the next turn
    # judges the new one.
    screen = ShellScreen(front=T, at=TASKBAR, after_click=(B, B, B))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    dispatch(brain, "click 640 790")
    dispatch(brain, 'done "opened the browser"')
    assert brain._done_summary is None


def test_a_dry_run_or_a_reader_without_windows_changes_nothing():
    for kw in ({"windows": False}, {}):
        screen = ShellScreen(front=T, at=TASKBAR, after_click=(P, P, P))
        brain, sink, ks, sent, printed, logged = live_brain(screen, **kw)
        if kw == {}:
            brain.cfg = replace(brain.cfg, dry_run=True)
        for line in MINIMISED_BATCH[:-1]:
            dispatch(brain, line)
        assert [s for s, _ in sink.sent] == MINIMISED_BATCH[:-1]
        assert events(logged, "screen_moved") == []


def test_a_new_turn_runs_its_lines_again():
    screen = ShellScreen(front=T, at=TASKBAR, after_click=(B, B, B))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    dispatch(brain, "click 640 790")
    assert brain._screen_moved is not None
    brain._screen_moved = None  # what _run does at the start of every turn
    screen.at = B
    dispatch(brain, 'type "freefall"')
    assert [s for s, _ in sink.sent] == ["click 640 790", 'type "freefall"'] and sent[-1] == B


# ------------------------------------------------ 2. a Return into the Start search
def test_a_key_after_a_return_into_the_start_search_waits_for_the_opened_window():
    # press win / type calculator / press return / type 2+2: the Start search
    # closes on Return; Calculator (OTHER here) comes after the search and
    # the window that was behind it.
    screen = ShellScreen(front=S, at=S, after_return=(S, T, O, O, O))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    allow_lines(brain)
    dispatch(brain, "press return")
    t = dispatch(brain, 'type "2+2"')
    assert [s for s, _ in sink.sent] == ["press return"]
    assert t.extra.get("screen_moved_skipped")
    moved = events(logged, "screen_moved")[0]
    assert moved["kind"] == "launcher" and moved["settled"]
    assert screen.reads[-3:] == [O, O, O]  # the opened window, never the search
    assert (
        loop.SCREEN_MOVED_FEEDBACK.format(line="press return", why=loop.SCREEN_MOVED_WHY["launcher"]) in brain.feedback
    )


def test_before_this_fix_the_key_after_the_return_went_to_the_closing_search():
    screen = ShellScreen(front=S, at=S, after_return=(S,))
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    allow_lines(brain)
    brain._front_kind = lambda: None  # a reader that names no Start search (main's check)
    dispatch(brain, "press return")
    dispatch(brain, 'type "2+2"')
    assert [s for s, _ in sink.sent] == ["press return", 'type "2+2"'] and sent[-1] == S


def test_a_return_in_an_app_window_runs_the_rest_of_the_turn_as_before():
    screen = ShellScreen(front=B, at=B)
    brain, sink, ks, sent, printed, logged = live_brain(screen)
    allow_lines(brain)
    dispatch(brain, "press return")
    dispatch(brain, 'type "x"')
    assert [s for s, _ in sink.sent] == ["press return", 'type "x"']
    assert events(logged, "screen_moved") == []


# ------------------------------------------------ 3. the answering click from the Start search
class Reads:
    """A front reader that returns the scripted pids in order (the last one
    stays), and names a short-lived surface for the ones in `kinds`."""

    def __init__(self, pids, kinds=None):
        self.pids = list(pids)
        self.kinds = kinds or {}
        self.now = None

    def front_pid(self):
        if self.pids:
            self.now = self.pids.pop(0)
        return self.now

    def transient_front(self):
        return self.kinds.get(self.now)


@pytest.mark.parametrize(
    "pids, kinds",
    [
        pytest.param([EXPLORER, TERMINAL, TERMINAL], {}, id="through_the_shell"),
        pytest.param([FLYOUT, TERMINAL, TERMINAL], {FLYOUT: "popup"}, id="through_a_flyout"),
        pytest.param([SEARCH, None, TERMINAL, TERMINAL], {SEARCH: "search"}, id="search_then_nothing"),
    ],
)
def test_the_answering_click_is_read_once_the_front_settles(monkeypatch, pids, kinds):
    monkeypatch.setattr(loop, "RETARGET_WAIT_S", 0.5)
    monkeypatch.setattr(loop, "RETARGET_POLL_S", 0.05)
    screen = FakeScreen(front=S)
    brain, sink, ks, sent, printed = screen_brain(screen)
    brain._refocus_target = SEARCH
    brain.front_app = Reads(pids, kinds)
    # The terminal, not the shell window the front passed through: the click
    # that brought it to answer is excused (#2997), not a takeover.
    assert brain._front_after_click() == TERMINAL


def test_a_click_that_leaves_another_app_in_front_is_still_that_app(monkeypatch):
    monkeypatch.setattr(loop, "RETARGET_WAIT_S", 0.5)
    monkeypatch.setattr(loop, "RETARGET_POLL_S", 0.05)
    screen = FakeScreen(front=S)
    brain, sink, ks, sent, printed = screen_brain(screen)
    brain._refocus_target = SEARCH
    brain.front_app = Reads([BROWSER, BROWSER])
    assert brain._front_after_click() == BROWSER  # not the terminal: not excused


def test_with_no_time_to_wait_the_single_read_stands():
    # RETARGET_WAIT_S is 0 in these tests' harness: one read, taken as it is.
    screen = FakeScreen(front=S)
    brain, sink, ks, sent, printed = screen_brain(screen)
    brain._refocus_target = SEARCH
    brain.front_app = Reads([OTHER])
    assert brain._front_after_click() == OTHER
