"""Public #1297: done needs a change on screen, and a refused line says why.

1. A click (or Return) that changed nothing is not done, and neither is a
   later `done` while the screen has stayed the same: a `wait` before it, or
   a click the repeat guard skipped, changes nothing. The second such done
   ends the task as not done (`no_effect`), with the line that changed
   nothing, whatever step_done says (the offline decider answers 0.5).
2. A line the client refuses in Drive mode stops the task with the line and
   the client's reason, not only "command failed or denied" (public #928).
"""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.server.dispatch import refusal_reason
from freefall.server.session import failure_message, failure_note
from freefall.brain.loop import RunResult
from freefall.types import Frame
from test_background_recovery import planner, refuse
from test_brain import _clicks, _live, _screen_moves_after_each_action
from test_server import client, send, until

# The run in public #1297: the same click twice, then (the repeat guard skips a
# third copy) only a wait and done. The local decider's 0.5 tie passed it.
ISSUE_1297 = [
    'click 102 390 left\ndone "Navigated to Wi-Fi settings."\n',
    'click 102 390 left\nwait 1000\ndone "Navigated to Wi-Fi settings."\n',
    'click 102 390 left\nwait 1000\ndone "Navigated to Wi-Fi settings."\n',
]
TIE = {"risk": 0, "step_done": 0.5}  # decide/local.py: 0.5 for a predicate it cannot see


@pytest.mark.parametrize("verify_done", [True, False])
def test_the_1297_run_ends_not_done(verify_done):
    brain, provider, backend, _ = _live(
        ISSUE_1297, decider=FakeDecider(TIE), early_done_threshold=None, verify_done=verify_done
    )
    result = asyncio.run(brain.run("Can you show me the Wi-Fi configuration?"))
    assert result.status == "no_effect", result
    assert result.status != "done" and result.turns == 2 and _clicks(backend) == 2
    assert "click 102 390 left changed nothing on screen" in result.error
    assert "not done" in result.error
    # The model was told after the first done, and why.
    assert "done is accepted only after an action that changes the screen" in provider.calls[1]["messages"][1].content


@pytest.mark.parametrize(
    "second",
    [
        'done "Navigated to Wi-Fi settings."\n',  # done alone
        'wait 1000\ndone "Navigated to Wi-Fi settings."\n',  # a wait changes nothing
        'click 300 300\ndone "Navigated to Wi-Fi settings."\n',  # another click that changes nothing
    ],
    ids=["done-alone", "wait-then-done", "another-dead-click"],
)
def test_done_after_a_click_that_changed_nothing_never_passes(second):
    brain, provider, _, _ = _live(["click 102 390 left\n", second], decider=FakeDecider({"risk": 0, "step_done": 0.99}))
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert result.status == "no_effect", result
    assert "changed nothing on screen" in result.error


def test_a_skipped_repeat_then_done_is_not_done():
    """The repeat guard skips the third copy of a dead click, so the turn is
    only `done`: nothing ran, nothing changed, the task is not done."""
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", "click 102 390 left\n", 'click 102 390 left\ndone "Navigated."\n'],
        decider=FakeDecider(TIE),
        early_done_threshold=None,
    )
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert result.status in ("no_effect", "stuck"), result
    assert _clicks(backend) == 2


def test_early_step_done_does_not_pass_a_click_that_changed_nothing():
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", 'done "x"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.95}),
        early_done_threshold=0.8,
    )
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert result.status == "no_effect" and "step_done" not in result.summary


def test_a_later_action_that_changes_the_screen_allows_done():
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", 'click 60 300\ndone "Navigated."\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
    )
    _screen_moves_after_each_action(brain, only={"click 60 300"})
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert result.status == "done" and result.summary == "Navigated." and result.turns == 2


def test_a_late_change_after_the_click_allows_done():
    """A slow app: the click's change shows up after the settle wait. The
    screen did change, so a done after it goes on to the verifier."""
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", 'wait 500\ndone "Navigated."\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
    )
    # With only done after it, the wait reaches the executor as `wait 0` and
    # the act-or-wait check does the waiting (brain/loop.py _wait_line).
    _screen_moves_after_each_action(brain, only={"wait 500", "wait 0"})
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert result.status == "done" and result.summary == "Navigated."


def test_done_with_no_action_at_all_is_unchanged():
    """No click ever changed nothing: done alone goes to the verifier, as before."""
    brain, provider, _, _ = _live(['done "already open"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}))
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert result.status == "done" and result.summary == "already open"


def test_no_effect_tells_the_user_it_was_not_done():
    r = RunResult("no_effect", summary="Navigated to Wi-Fi settings.")
    r.error = "click 102 390 left changed nothing on screen, and done was written again with no change since"
    message = failure_message(r)
    assert message.startswith("Not done: click 102 390 left changed nothing on screen")
    assert failure_note(r, message) == message  # never the model's claim as a result


# ------------- rule 1 for type: keys reported ok that typed nothing (#214, #2809)

TYPED = "KIEMTRA private words"


def _after_each(brain, lines, changed):
    """After each line in `lines`, a newer frame arrives: the same picture
    (changed False, diff 0) or a changed one."""
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.raw in lines:
            last = brain.ring.newest()
            jpeg = last.jpeg + (bytes([brain.ring.seq]) if changed else b"")
            brain.ring.push(
                Frame(jpeg, last.width, last.height, brain.clock.now() + 0.001, display=last.display, changed=changed)
            )
        return res

    brain.executor.execute = execute


TYPE_LINE = f'type "{TYPED}"'


def test_a_type_that_shows_nothing_on_screen_is_not_done():
    """Public #214: `type` reported ok through pid-events, nothing appeared,
    and the task ended done. Now the done is refused, then the task ends not
    done, and the typed text is never quoted in the reason."""
    brain, provider, backend, _ = _live(
        [f'{TYPE_LINE}\ndone "Typed it into the page."\n', 'done "Typed it into the page."\n'],
        decider=FakeDecider(TIE),
        early_done_threshold=None,
    )
    _after_each(brain, {TYPE_LINE}, changed=False)
    result = asyncio.run(brain.run("type a word into the page"))
    assert result.status == "no_effect", result
    assert result.error.startswith("type [redacted] changed nothing on screen")
    assert "KIEMTRA" not in result.error and "private" not in result.error
    assert "the text did not appear anywhere on screen" in provider.calls[1]["messages"][1].content


def test_a_type_that_shows_up_is_done_as_before():
    brain, provider, backend, _ = _live(
        [f'{TYPE_LINE}\ndone "Typed."\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}), early_done_threshold=None
    )
    _after_each(brain, {TYPE_LINE}, changed=True)
    result = asyncio.run(brain.run("type a word into the page"))
    assert result.status == "done" and result.summary == "Typed."


def test_a_type_with_no_newer_frame_cannot_be_judged_and_is_done_as_before():
    """No frame after the keys (a client that has not sent one yet): it
    cannot tell, so typing is not called a failure on no evidence."""
    brain, provider, backend, _ = _live(
        [f'{TYPE_LINE}\ndone "Typed."\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}), early_done_threshold=None
    )
    result = asyncio.run(brain.run("type a word into the page"))
    assert result.status == "done"


def test_an_unconfirmed_type_with_no_change_is_not_done():
    """The Mac client reports keys it could not read back as unconfirmed
    (no readable field): the screen decides, and nothing appeared."""
    brain, provider, backend, _ = _live(
        [f'{TYPE_LINE}\ndone "Typed."\n', 'done "Typed."\n'], decider=FakeDecider(TIE), early_done_threshold=None
    )
    _after_each(brain, {TYPE_LINE}, changed=False)
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb == "type":
            res.unconfirmed = True
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("type a word into the page"))
    assert result.status == "no_effect" and "KIEMTRA" not in result.error


def test_text_typed_into_a_password_field_is_not_judged_by_the_screen():
    """Password fields are blacked out in every frame: no change is expected."""
    brain, provider, backend, _ = _live(
        [f'{TYPE_LINE}\ndone "Typed."\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}), early_done_threshold=None
    )
    _after_each(brain, {TYPE_LINE}, changed=False)
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb == "type":
            res.observed = {"focus_secure": "true", "focus_role": "AXSecureTextField"}
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("type a word into the page"))
    assert result.status == "done"


# ------------------------------------------------- rule 2: refusals say why


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize(
    "error",
    [
        "off_target_window: blocked by another app's window",
        (
            "off_target_window: that point is not on a visible part of System Settings's windows (a gap or the border "
            "around them); aim inside a visible part of the app"
        ),
        "no_target_app",
    ],
)
def test_a_drive_refusal_stops_with_the_line_and_the_reason(monkeypatch, error):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 50 40 left"], ['done "x"']], seen)  # inside the 128x96 fixture frame

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="Can you show me the Wi-Fi configuration?")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await refuse(ws, c, error)
            failed = await until(ws, "error")
            stopped = await until(ws, "task.updated", state="stopped")
            return failed, stopped

    failed, stopped = asyncio.run(run())
    assert len(seen) == 1  # still fail closed in Drive: no retry
    want = f"click 50 40 left did not run: {error}"[:200]
    assert want in failed["message"] and "command failed or denied" not in failed["message"]
    assert any(want in n for n in stopped["notes"]), stopped["notes"]


def test_a_refused_type_never_quotes_the_text():
    reason = refusal_reason(parse_line('type "hunter2 secret"'), "no_target_app: keys refused")
    assert reason == "type [redacted] did not run: no_target_app"
    assert "hunter2" not in reason
    denied = refusal_reason(parse_line('type "hunter2"'), 'denied: typing "hunter2" into a password field')
    assert "hunter2" not in denied and denied.endswith("did not run: denied")
    click = refusal_reason(parse_line("click 10 20"), "off_target_window: blocked by another app's window")
    assert click == "click 10 20 did not run: off_target_window: blocked by another app's window"
    assert refusal_reason(parse_line("click 10 20"), None) == "click 10 20 did not run: denied"


def test_a_denied_line_says_the_check_asked_and_nobody_confirmed():
    """Public #2596 (typed path), #1849: the stop said only "command failed or
    denied". It now names the check's reason and that it was not confirmed;
    typed values are scrubbed from it."""
    from freefall.typed_text import remember

    remember("KIEM TRA", "text")
    why = refusal_reason(parse_line('type "KIEM TRA"'), None, "the focused element is unknown (not confirmed)")
    assert why == (
        "type [redacted] did not run: it needed your confirmation and was not confirmed "
        "(the focused element is unknown). Nothing was sent"
    )
    leaked = refusal_reason(parse_line('type "KIEM TRA"'), None, 'always asks: typing "KIEM TRA" (not confirmed)')
    assert "KIEM TRA" not in leaked and "not confirmed" in leaked
    hard = refusal_reason(parse_line("click 10 20"), None, "deletes: cmd+delete")
    assert hard == "click 10 20 did not run: the safety check refused it (deletes: cmd+delete). Nothing was sent"
    # A client error still wins over the check's reason.
    assert refusal_reason(parse_line("click 10 20"), "no_target_app", "x") == "click 10 20 did not run: no_target_app"


def test_an_unanswered_confirmation_stops_the_task_with_its_reason(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    planner(monkeypatch, [['type "KIEM TRA"'], ['done "x"']], [])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="Type KIEM TRA into this blank page, then stop.")
            q = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            failed = await until(ws, "error")
            stopped = await until(ws, "task.updated", state="stopped")
            return q, failed, stopped

    q, failed, stopped = asyncio.run(run())
    assert "command failed or denied" not in failed["message"]
    assert "needed your confirmation and was not confirmed" in failed["message"], failed
    assert any("needed your confirmation" in n for n in stopped["notes"]), stopped["notes"]
    assert all("KIEM" not in n for n in stopped["notes"]) and "KIEM" not in failed["message"]


# ---------------------------------------- a drawing answers a show-me task ------
@pytest.mark.parametrize("verify_done", [True, False])
def test_a_drawing_that_answers_a_show_task_after_a_dead_click_is_done(verify_done):
    """A drawing alone can answer "show me". A click
    before it that changed nothing does not make that drawing not done: the
    drawing is the answer, not an action on the app."""
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", 'box 90 380 60 20 "Wi-Fi"\ndone "The Wi-Fi settings are here."\n'],
        decider=FakeDecider(TIE),
        early_done_threshold=None,
        verify_done=verify_done,
    )
    result = asyncio.run(brain.run("Show me where the Wi-Fi settings are"))
    assert result.status == "done", result
    assert result.summary == "The Wi-Fi settings are here."


def test_a_drawing_with_an_answer_to_a_question_after_a_dead_click_is_done():
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", 'box 90 380 60 20 "Wi-Fi"\nanswer "It is the Wi-Fi row."\ndone "Answered."\n'],
        decider=FakeDecider(TIE),
        early_done_threshold=None,
    )
    result = asyncio.run(brain.run("Which row is the Wi-Fi setting?"))
    assert result.status == "done", result


def test_a_drawing_does_not_pass_a_dead_click_in_an_action_task():
    """The same run for a task that asks for an action: the drawing does not
    do it, and the dead click is still not done."""
    brain, provider, backend, _ = _live(
        ["click 102 390 left\n", 'box 90 380 60 20 "Wi-Fi"\ndone "Opened the Wi-Fi settings."\n'],
        decider=FakeDecider(TIE),
        early_done_threshold=None,
    )
    result = asyncio.run(brain.run("Open the Wi-Fi settings"))
    assert result.status != "done", result
