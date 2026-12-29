"""One ask for a whole Start-menu launch on Windows (public #3519).

The reporter's two runs ("open Calculator and work out 100+300", "open
Notepad and type hello"): press win, type the app's name, press return. The
Return asks (the focused element is unknown on Windows); the user answers by
clicking the terminal, which closes the Start search, so the Return is
refused (`transient_target_closed`) and the app never opens. Every
Start-menu launch that needs a yes ended this way.

Now the question is asked once, before `press win`, for the whole sequence.
It names the exact text and says Return launches it. The yes binds to that
sequence only; any deviation voids it and the Return asks as before. A no or
no answer presses nothing. macOS, Linux, the app and every other ask are
unchanged.

The screen is a fake: no real window is activated, no pointer moves and
nothing is typed into a real app.
"""

from __future__ import annotations

import asyncio
import io
import time
from dataclasses import replace

import pytest

from freefall.act import focus
from freefall.brain import loop, start_launch
from freefall.clock import ActionTiming
from freefall.commands import parse_line
from freefall.safety.gate import UNKNOWN_FOCUS, Verdict, confirm_prompt

from brain_host import as_brain_host
from test_cli_closed_surface import ShellScreen
from test_cli_refocus_planned import WINDOWS, O, S, T, screen_brain

LAUNCH = ["press win", 'type "{text}"', "press return"]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(loop, "RETARGET_WAIT_S", 0.0)
    monkeypatch.setattr(loop, "START_HOLD_S", 0.0)
    monkeypatch.setattr(loop, "SHELL_KEY_WAIT_S", 0.2)
    monkeypatch.setattr(loop, "START_LAUNCH_WAIT_S", 0.0, raising=False)  # raising=False: the repro runs on main too
    for name in ("START_RESULTS_MIN_S", "START_RESULTS_QUIET_S", "START_RESULTS_MAX_S"):
        monkeypatch.setattr(loop, name, 0.0, raising=False)
    monkeypatch.setattr(focus, "REFOCUS_POLL_S", 0.0)
    monkeypatch.setattr(focus.time, "sleep", lambda s: None)
    monkeypatch.setattr(loop, "SCREEN_SETTLE_EVERY_S", 0.0, raising=False)
    monkeypatch.setattr(loop, "SCREEN_FRAME_WAIT_S", 0.0, raising=False)


def launch_brain(platform="windows", answer=True, front=T, on_prompt=None, **kw):
    """The live CLI on Windows with the terminal in front. Every Return asks
    for the unknown focus (no focused element is reported). The user answers
    each prompt by clicking the terminal: the Start search closes. `answer`:
    the yes or no; an exception is no answer (Ctrl+C, a timeout)."""
    screen = ShellScreen(front=front, at=front)

    also = on_prompt

    def on_prompt(s):
        if also is not None:
            also(s)
        if isinstance(answer, BaseException):
            raise answer
        if s.front_win == S:
            s.close(S)  # the click on the terminal closes the Start search

    brain, sink, ks, sent, printed = screen_brain(screen, on_prompt=on_prompt, **kw)
    brain.cfg = replace(brain.cfg, platform=platform, dry_run=False)
    brain.table = None  # nothing reports focus: the Return asks (UNKNOWN_FOCUS)
    brain.tty = io.StringIO()  # the interactive terminal, under the scrubbed console
    brain._raw_terminal = lambda: brain.tty
    if not answer:
        confirm = brain.gate.confirm

        async def refuse(cmd, verdict):
            await confirm(cmd, verdict)
            return False

        brain.gate.confirm = refuse
    logged: list[tuple[str, dict]] = []
    brain._log = lambda type_, **fields: logged.append((type_, fields))
    execute = sink.execute

    async def shell(cmd, frame):
        res = await execute(cmd, frame)
        if cmd.verb == "press" and cmd.args["keys"] == ["cmd"]:
            screen.windows[S] = WINDOWS[S]
            screen.front_win = S  # Start opens with its search
        elif cmd.verb == "press" and cmd.args["keys"] == ["return"] and screen.front_win == S:
            screen.close(S)  # the search launches the app it found
            screen.front_win = O
        return res

    sink.execute = shell
    return screen, brain, sink, ks, printed, logged


def run_turn(brain, lines, turn=1, ended=True):
    """Dispatch a reply's lines in order, as the turn's dispatcher does: each
    line sees the lines queued behind it."""
    brain._turn_no = turn
    brain._refused_turn = False
    brain._screen_moved = None
    cmds = [parse_line(line) for line in lines]
    timings = []
    for i, cmd in enumerate(cmds):
        brain._lines_queued = lambda rest=cmds[i + 1 :]: (list(rest), ended)
        frame = brain.ring.newest()
        t = ActionTiming(turn, i + 1, cmd.raw, frame.t, frame.t, frame.t, frame.t, frame.t)
        asyncio.run(brain._dispatch(cmd, t, frame))
        timings.append(t)
    brain._lines_queued = lambda: ([], True)
    return timings


def press_win_ahead_of(brain, ahead, turn=1):
    """Dispatch `press win` with `ahead` queued behind it (what the one ask
    is for); the lines that really come next are dispatched by the test."""
    brain._turn_no = turn
    queued = [parse_line(line) for line in ahead]
    brain._lines_queued = lambda: (queued, True)
    cmd = parse_line("press win")
    frame = brain.ring.newest()
    asyncio.run(
        brain._dispatch(cmd, ActionTiming(turn, 1, cmd.raw, frame.t, frame.t, frame.t, frame.t, frame.t), frame)
    )
    brain._lines_queued = lambda: ([], True)


def sent_lines(sink):
    return [s for s, _ in sink.sent]


def results(logged, kind="refocus"):
    return [f.get("result") for t, f in logged if t == kind]


def kinds(logged):
    return [t for t, _ in logged]


# ------------------------------------------------ the reporter's two runs
@pytest.mark.parametrize("text", ["calculator", "notepad", "计算器", "记事本"])
def test_a_start_menu_launch_completes_after_one_yes(text):
    screen, brain, sink, ks, printed, logged = launch_brain()
    lines = [line.format(text=text) for line in LAUNCH]
    run_turn(brain, lines)
    assert sink.prompts == ["press win"]  # one ask, before the Start search exists
    assert sent_lines(sink) == lines  # all three ran
    assert screen.front_win == O  # the app the search found is open
    assert "transient_target_closed" not in results(logged)
    assert not ks.stopped
    assert "start_launch_covered" in kinds(logged)


def test_before_this_fix_the_return_asked_and_was_refused():
    # The same run with the one ask turned off (as on main): the Return asks,
    # the answer closes the search, the Return is refused, the app never opens.
    screen, brain, sink, ks, printed, logged = launch_brain()
    brain._start_launch_planned = lambda cmd, v: _none()
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert sink.prompts == ["press return"]
    assert sent_lines(sink) == ["press win", 'type "calculator"']
    assert "transient_target_closed" in results(logged)
    assert screen.front_win != O


async def _none():
    return None


def test_the_question_names_the_exact_text_and_says_return_launches_it():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, [line.format(text="计算器") for line in LAUNCH])
    (shown,) = sink.shown
    note = brain.tty.getvalue()
    assert 'press win, type "计算器", press return' in note
    assert 'Return launches what the Start search finds for "计算器"' in note
    assert shown.startswith("\n[confirm] press win") and start_launch.REASON in shown
    assert " into " not in shown  # the Start key acts on the shell, not on a window
    asked = [f for t, f in logged if t == "confirm_asked"]
    assert asked == [{"line": "press win", "ok": True, "start_launch": True}]


# ------------------------------------------------ a no, or no answer: nothing is pressed
@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(False, id="no"),
        pytest.param(asyncio.TimeoutError(), id="timeout"),
        pytest.param(EOFError(), id="eof"),
    ],
)
def test_a_no_or_no_answer_presses_nothing(answer):
    screen, brain, sink, ks, printed, logged = launch_brain(answer=answer)
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert sink.prompts == ["press win"]
    assert sent_lines(sink) == []  # not the Start key, not the name, not Return
    assert ks.stopped  # a denied line stops the run, as before
    assert brain._start_launch is None


# ------------------------------------------------ the yes binds to that exact sequence only
def test_another_line_between_the_name_and_return_voids_the_yes():
    # A yes for win / type / return; a different result is selected (Down)
    # before Return: the Return asks again.
    screen, brain, sink, ks, printed, logged = launch_brain()
    press_win_ahead_of(brain, ['type "calculator"', "press return"])  # the look-ahead saw the exact launch
    assert sink.prompts == ["press win"] and brain._start_launch is not None
    run_turn(brain, ['type "calculator"', "press down", "press return"])
    assert sink.prompts == ["press win", "press return"]
    assert ("start_launch_void", {"why": start_launch.VOID_OTHER_LINE}) in logged


def test_other_text_than_the_question_named_voids_the_yes():
    screen, brain, sink, ks, printed, logged = launch_brain()
    press_win_ahead_of(brain, ['type "calculator"', "press return"])
    assert brain._start_launch is not None and brain._start_launch.text == "calculator"
    run_turn(brain, ['type "cmd"', "press return"])
    assert ("start_launch_void", {"why": start_launch.VOID_OTHER_LINE}) in logged
    # Asked again, naming the text that would really be typed.
    assert sink.prompts == ["press win", 'type "cmd"']
    assert brain.tty.getvalue().rstrip().endswith('Start search finds for "cmd".')


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["press win", 'type "calculator"', "press down", "press return"], id="down_before_return"),
        pytest.param(["press win", 'type "calculator"', "press tab"], id="no_return"),
        pytest.param(["press win+s", 'type "calculator"', "press return"], id="win_s_not_the_start_key"),
        pytest.param(["press win", r'type "a\nb"', "press return"], id="two_lines_typed"),
        pytest.param(["press win", 'type "' + "x" * 61 + '"', "press return"], id="too_long_for_a_name"),
    ],
)
def test_anything_but_the_exact_sequence_is_not_asked_ahead(lines):
    # No ask before press win: the lines ask as they did before.
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, lines)
    assert "press win" not in sink.prompts and brain._start_launch is None
    assert not any(f.get("start_launch") for t, f in logged if t == "confirm_asked")


# ------------------------------------------------ Start opened on an earlier turn (the Live run's shape)
def test_a_launch_split_over_two_turns_completes_after_one_yes():
    # The planner presses win alone, sees Start, then types and presses
    # Return on the next turn. One ask before the typed line; the answer's
    # click closes Start, so the Start key is pressed again, as the question
    # says, and the launch runs.
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, ["press win"])
    assert sink.prompts == [] and screen.front_win == S
    run_turn(brain, ['type "calculator"', "press return"], turn=2)
    assert sink.prompts == ['type "calculator"']
    assert 'press win, type "calculator", press return' in brain.tty.getvalue()
    assert sent_lines(sink) == ["press win", "press win", 'type "calculator"', "press return"]
    assert screen.front_win == O
    assert "start_launch_covered" in kinds(logged) and not ks.stopped
    assert "transient_target_closed" not in results(logged)


def test_before_this_fix_the_split_launch_was_refused_too():
    screen, brain, sink, ks, printed, logged = launch_brain()
    brain._start_launch_planned = lambda cmd, v: _none()
    run_turn(brain, ["press win"])
    run_turn(brain, ['type "calculator"', "press return"], turn=2)
    assert sink.prompts == ["press return"]
    assert sent_lines(sink) == ["press win", 'type "calculator"']
    assert "transient_target_closed" in results(logged) and screen.front_win != O


# The Windows Live run's own plan: a wait after the Start key and after the name.
LIVE_PLAN = ["press win", "wait 800", 'type "calculator"', "wait 800", "press return"]


# Characters that do not show as themselves: the shown name could read
# differently from the typed one (a right-to-left override), so no ask ahead.
HIDDEN = {
    "rlo_u202e": "\u202e",
    "zero_width_u200b": "\u200b",
    "csi_u009b": "\u009b",
    "del_u007f": "\u007f",
    "lri_u2066": "\u2066",
    "bom_ufeff": "\ufeff",
    "line_sep_u2028": "\u2028",
}


def _asks(lines_per_turn, ahead=True):
    screen, brain, sink, ks, printed, logged = launch_brain()
    if not ahead:
        brain._start_launch_planned = lambda cmd, v: _none()
    for turn, lines in enumerate(lines_per_turn, 1):
        run_turn(brain, lines, turn=turn)
    return brain, sink, logged


@pytest.mark.parametrize("ch", list(HIDDEN.values()), ids=list(HIDDEN))
def test_a_name_with_a_hidden_character_is_not_asked_ahead_and_asks_as_before(ch):
    text = "calc" + ch + "exe"
    typed = parse_line(f'type "{text}"')
    assert typed.args == {"text": text}  # the parser keeps the character
    assert start_launch.typed_name(typed) is None
    turns = [["press win", f'type "{text}"', "press return"]]
    brain, sink, logged = _asks(turns)
    _, before_sink, _ = _asks(turns, ahead=False)
    assert "press win" not in sink.prompts and sink.prompts  # it still asks, at a later line
    assert sink.prompts == before_sink.prompts and sent_lines(sink) == sent_lines(before_sink)  # as before
    assert brain.tty.getvalue() == ""  # nothing shown, nothing consented to
    assert not any(t.startswith("start_launch") for t in kinds(logged))


@pytest.mark.parametrize("ch", list(HIDDEN.values()), ids=list(HIDDEN))
def test_a_hidden_character_in_an_open_search_is_not_asked_ahead(ch):
    turns = [["press win"], [f'type "calc{ch}"', "press return"]]
    brain, sink, logged = _asks(turns)
    _, before_sink, _ = _asks(turns, ahead=False)
    assert sink.prompts and sink.prompts == before_sink.prompts
    assert sent_lines(sink) == sent_lines(before_sink)
    assert brain.tty.getvalue() == ""


def test_look_alike_letters_show_the_true_text():
    # Note only: a Cyrillic "с" reads the same, and the question shows the
    # text that will really be typed.
    text = "\u0441alc"
    assert start_launch.typed_name(parse_line(f'type "{text}"')) == text


def test_the_covered_return_waits_for_the_search_results(monkeypatch):
    # Windows Live: a Return 60 ms after the name opened nothing (the search
    # had not listed Calculator yet). The covered Return waits for the
    # results first: at least the minimum after the typed line, and a quiet
    # screen; never past the cap.
    monkeypatch.setattr(loop, "START_RESULTS_MIN_S", 0.3)
    monkeypatch.setattr(loop, "START_RESULTS_QUIET_S", 0.05)
    monkeypatch.setattr(loop, "START_RESULTS_MAX_S", 1.0)
    screen, brain, sink, ks, printed, logged = launch_brain()
    sent_at = {}
    real = sink.execute

    async def timed(cmd, frame):
        sent_at[cmd.raw] = time.monotonic()
        return await real(cmd, frame)

    sink.execute = timed
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert sink.prompts == ["press win"] and screen.front_win == O
    gap = sent_at["press return"] - sent_at['type "calculator"']
    assert 0.3 <= gap < 1.0
    (wait,) = [f for t, f in logged if t == "start_results_wait"]
    assert 300 <= wait["ms"] < 1000


def test_the_live_plan_with_waits_completes_after_one_yes():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, LIVE_PLAN)
    assert sink.prompts == ["press win"]
    assert sent_lines(sink) == LIVE_PLAN
    assert screen.front_win == O and not ks.stopped
    assert "start_launch_covered" in kinds(logged)


def test_before_this_fix_the_live_plan_was_refused():
    screen, brain, sink, ks, printed, logged = launch_brain()
    brain._start_launch_planned = lambda cmd, v: _none()
    run_turn(brain, LIVE_PLAN)
    assert sink.prompts == ["press return"]
    assert "press return" not in sent_lines(sink)
    assert "transient_target_closed" in results(logged) and screen.front_win != O


def test_the_live_plan_split_over_two_turns_completes_after_one_yes():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, ["press win", "wait 800"])
    run_turn(brain, ['type "calculator"', "wait 800", "press return"], turn=2)
    assert sink.prompts == ['type "calculator"']
    assert sent_lines(sink) == ["press win", "wait 800", "press win", 'type "calculator"', "wait 800", "press return"]
    assert screen.front_win == O and not ks.stopped


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["press win", "wait 3001", 'type "calculator"', "press return"], id="wait_over_3s_after_win"),
        pytest.param(["press win", 'type "calculator"', "wait 5000", "press return"], id="wait_over_3s_before_return"),
    ],
)
def test_a_long_wait_between_the_steps_is_not_asked_ahead_at_press_win(lines):
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, lines)
    assert "press win" not in sink.prompts


@pytest.mark.parametrize("answer", [pytest.param(False, id="no"), pytest.param(asyncio.TimeoutError(), id="timeout")])
def test_a_no_in_an_open_search_presses_nothing_more(answer):
    screen, brain, sink, ks, printed, logged = launch_brain(answer=answer)
    run_turn(brain, ["press win"])
    run_turn(brain, ['type "calculator"', "press return"], turn=2)
    assert sink.prompts == ['type "calculator"']
    assert sent_lines(sink) == ["press win"]  # no second Start key, no name, no Return
    assert ks.stopped


def test_start_that_does_not_open_again_voids_the_yes_and_types_nowhere():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, ["press win"])
    real = sink.execute

    async def start_stays_closed(cmd, frame):
        res = await real(cmd, frame)
        if cmd.verb == "press" and cmd.args["keys"] == ["cmd"]:
            screen.close(S)
            screen.front_win = T  # Start did not come
        return res

    sink.execute = start_stays_closed
    run_turn(brain, ['type "calculator"', "press return"], turn=2)
    assert ("start_launch_void", {"why": start_launch.VOID_SEARCH_CLOSED}) in logged
    assert sent_lines(sink) == ["press win", "press win"]  # the name was typed nowhere
    assert results(logged)[-1] == "surface_closed" and ks.stopped


def test_a_typed_line_with_no_start_search_open_is_not_asked_ahead():
    screen, brain, sink, ks, printed, logged = launch_brain(front=O)
    run_turn(brain, ['type "calculator"', "press return"])
    assert 'type "calculator"' not in sink.prompts
    assert not any(t.startswith("start_launch") for t in kinds(logged))


def test_the_start_search_closed_before_return_voids_the_yes():
    screen, brain, sink, ks, printed, logged = launch_brain()
    lines = [line.format(text="calculator") for line in LAUNCH]
    real = sink.execute

    async def closes_after_typing(cmd, frame):
        res = await real(cmd, frame)
        if cmd.verb == "type":
            screen.close(S)  # Start closed on its own (or the user clicked away)
            screen.front_win = O
        return res

    sink.execute = closes_after_typing
    run_turn(brain, lines)
    assert sink.prompts == ["press win", "press return"]  # asked again
    assert ("start_launch_void", {"why": start_launch.VOID_SEARCH_CLOSED}) in logged
    # The new question names where Return would go now; the user decides again.
    assert "press return into notepad.exe, notes.txt - Notepad" in sink.shown[-1]


def test_a_return_that_asks_for_another_reason_asks_again():
    # The confirm list is unchanged: a Return that asks because it may send,
    # delete, pay, enter credentials or always asks is asked at the Return.
    screen, brain, sink, ks, printed, logged = launch_brain()
    assess = brain.gate.assess

    async def sends(cmd, *a, **kw):
        v = await assess(cmd, *a, **kw)
        if cmd.verb == "press" and cmd.args["keys"] == ["return"]:
            return Verdict("confirm", "sends: return", force=True)
        return v

    brain.gate.assess = sends
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert sink.prompts == ["press win", "press return"]
    assert ("start_launch_void", {"why": start_launch.VOID_REASON}) in logged


def test_the_yes_does_not_carry_to_the_next_turn():
    screen, brain, sink, ks, printed, logged = launch_brain()
    press_win_ahead_of(brain, ['type "calculator"', "press return"])
    run_turn(brain, ['type "calculator"', "press return"], turn=2)
    assert ("start_launch_void", {"why": start_launch.VOID_TURN}) in logged
    assert sink.prompts == ["press win", 'type "calculator"']  # asked again on the new turn


def test_the_yes_answers_one_return_only():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert sink.prompts == ["press win"]
    screen.front_win = O
    run_turn(brain, ["press return"], turn=1)
    assert sink.prompts == ["press win", "press return"]  # never a wider permission


def test_the_yes_is_used_only_when_the_return_asks_for_the_unknown_focus():
    assert UNKNOWN_FOCUS == "the focused element is unknown"
    launch = start_launch.StartLaunch("calculator", 1, stage="asking", typed_ok=True)
    screen, brain, sink, ks, printed, logged = launch_brain()
    brain._start_launch = launch
    ok = asyncio.run(brain._start_launch_covers(parse_line("press return"), Verdict("confirm", "risk 0.9")))
    assert not ok and brain._start_launch is None


def test_a_streaming_reply_is_waited_for_and_an_unfinished_one_asks_as_before():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, ["press win", 'type "calculator"'], ended=False)  # the Return never came in time
    assert sink.prompts == [] and brain._start_launch is None
    assert sent_lines(sink) == ["press win", 'type "calculator"']


# ------------------------------------------------ nothing else changes
@pytest.mark.parametrize("platform", ["macos", "linux"])
def test_macos_and_linux_are_unchanged(platform):
    screen, brain, sink, ks, printed, logged = launch_brain(platform=platform)
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert "press win" not in sink.prompts
    assert not any(t.startswith("start_launch") for t in kinds(logged))


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param({"at_terminal": False}, id="prompt_not_at_a_terminal"),
        pytest.param({"windows": False}, id="no_window_readers"),
    ],
)
def test_only_the_live_cli_answering_at_a_terminal_asks_ahead(setup):
    screen, brain, sink, ks, printed, logged = launch_brain(**setup)
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert "press win" not in sink.prompts
    assert not any(t.startswith("start_launch") for t in kinds(logged))


def test_the_answer_click_on_the_terminal_already_in_front_is_not_a_takeover():
    # Live run: the terminal was in front when the one ask opened (nothing
    # clicked yet); the user clicks it and types y. That click is the answer,
    # not the user taking over, so the launch runs.
    holder = {}

    def click(s):
        holder["brain"].interrupt("user mouse_down", None, time.monotonic())

    screen, brain, sink, ks, printed, logged = launch_brain(on_prompt=click)
    holder["brain"] = brain
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert not brain.interrupted.is_set()
    assert ("interrupt_ignored", {"reason": "user mouse_down", "why": "prompt_focus_click", "moves": 0}) in logged
    assert sent_lines(sink) == [line.format(text="calculator") for line in LAUNCH]
    assert screen.front_win == O


@pytest.mark.parametrize("shell, takeover", [(False, True), (True, False)])
def test_any_other_prompt_keeps_the_click_rule(shell, takeover):
    # Only the Start-menu launch ask excuses a click on a terminal that was
    # the target already; every other prompt raises it as before.
    screen, brain, sink, ks, printed, logged = launch_brain()

    async def settle():
        done = asyncio.get_running_loop().create_future()
        done.set_result(screen.windows[T])
        brain._prompt_mouse = ["user mouse_down"]
        brain._prompt_click = done
        brain._refocus_target = brain._answered_in = screen.windows[T]
        await brain._settle_prompt_mouse(shell=shell)

    asyncio.run(settle())
    assert brain.interrupted.is_set() is takeover


def test_stdout_not_a_terminal_asks_nothing_ahead():
    # The name can be shown only on an interactive terminal (the console is
    # scrubbed of typed text); redirected, the lines ask as before.
    screen, brain, sink, ks, printed, logged = launch_brain()
    brain._raw_terminal = lambda: None
    run_turn(brain, [line.format(text="calculator") for line in LAUNCH])
    assert sink.prompts == ["press return"]
    assert not any(t.startswith("start_launch") for t in kinds(logged))


def test_the_name_never_goes_to_the_run_log_or_the_console():
    screen, brain, sink, ks, printed, logged = launch_brain()
    run_turn(brain, [line.format(text="notepad") for line in LAUNCH])
    assert "notepad" in brain.tty.getvalue()
    assert "notepad" not in repr(logged)
    assert not any("notepad" in p and "Start-menu launch" in p for p in printed)


def test_the_real_terminal_reader_sees_through_the_scrubbed_console(monkeypatch):
    from freefall.typed_text import ScrubbedStream

    class Tty(io.StringIO):
        def isatty(self):
            return True

    tty = Tty()
    monkeypatch.setattr(loop.sys, "stdout", ScrubbedStream(tty))
    assert loop._raw_terminal() is tty
    monkeypatch.setattr(loop.sys, "stdout", ScrubbedStream(io.StringIO()))
    assert loop._raw_terminal() is None


def test_the_app_and_background_mode_are_unchanged():
    for cfg in ({"app_client": True}, {"background": True}, {"dry_run": True}):
        screen, brain, sink, ks, printed, logged = launch_brain()
        brain.cfg = replace(brain.cfg, **cfg)
        text = asyncio.run(brain._start_launch_planned(parse_line("press win"), Verdict("allow", "")))
        assert text is None


def test_planned_matches_only_the_exact_three_lines():
    win, ret = parse_line("press win"), parse_line("press return")
    typed = parse_line('type "calculator"')
    assert start_launch.planned(win, [typed, ret]) == "calculator"
    assert start_launch.planned(win, [typed, ret, parse_line('type "x"')]) == "calculator"
    assert start_launch.planned(win, [typed]) == start_launch.MORE  # the Return has not come yet
    assert start_launch.planned(win, [parse_line("wait 800"), typed, parse_line("wait 800"), ret]) == "calculator"
    assert start_launch.planned(win, [typed, parse_line("wait 3001"), ret]) is None
    assert start_launch.planned(parse_line("press win+r"), [typed, ret]) is None
    assert start_launch.planned(win, [parse_line("press return"), typed]) is None
    assert start_launch.planned(win, [parse_line('type "   "'), ret]) is None


def test_the_confirm_prompt_text_is_unchanged_for_other_lines():
    v = Verdict("confirm", UNKNOWN_FOCUS)
    assert confirm_prompt(parse_line("press return"), v) == (
        "\n[confirm] press return  (the focused element is unknown). Run it? [y/N] "
    )
