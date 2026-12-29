"""A run whose done the loop did not accept never shows the model's claim as
its result: the summary, the error the app shows and the History note say
the task is not finished, and why. Shapes from the day's false dones:
real-237, editor-009 and real-056 (unverified), and calendar-002
(no_effect)."""

import asyncio

import pytest
from test_brain import make

from freefall.decide.fake import FakeDecider
from freefall.brain.loop import ADMITS_FAILURE_ERROR, RunResult, settle_unaccepted_done
from freefall.server.session import failure_message, failure_note

SHAPES = [
    (
        "real-237",
        RunResult(
            "unverified",
            summary="Added the event",
            error="the app does not show the task done: the new item is not saved yet: its popover is still open",
        ),
        "Not finished: the app does not show the task done: the new item is not saved yet: its popover is still open",
    ),
    (
        "editor-009",
        RunResult("unverified", summary="Saved the file", error="model said done but step_done p=0.31 < 0.5"),
        "Not finished: the screen did not show the task done",
    ),
    (
        "real-056",
        RunResult(
            "unverified",
            summary="Renamed the note",
            error="model said done again after it was sent back, but the title still reads the old name",
        ),
        "Not finished: the title still reads the old name",
    ),
    (
        "calendar-002",
        RunResult(
            "no_effect",
            summary="Created the coffee event",
            error="press return changed nothing on screen, and done was written again with no change since, "
            "so the task was not done",
        ),
        "Not finished: press return changed nothing on screen, and done was written again with no change since, "
        "so the task was not done",
    ),
]


@pytest.mark.parametrize(("case", "result", "summary"), SHAPES, ids=[s[0] for s in SHAPES])
def test_an_unaccepted_done_says_not_finished_and_why(case, result, summary):
    claim = result.summary
    settle_unaccepted_done(result)
    assert result.summary == summary and result.claim == claim
    shown = failure_message(result)
    note = failure_note(result, shown)
    for text in (result.summary, shown, note):
        assert claim not in text, (case, text)
    assert note == shown
    assert shown.startswith("Not finished: " if result.status == "unverified" else "Not done: ")
    settle_unaccepted_done(result)  # twice changes nothing
    assert result.summary == summary and result.claim == claim


def test_a_change_the_check_could_not_read_is_left_as_it_was():
    r = RunResult("unverified", summary="Turned on Do Not Disturb", error="could not confirm the change: no control")
    settle_unaccepted_done(r)
    assert r.summary == "Turned on Do Not Disturb" and r.claim == ""
    shown = failure_message(r)
    assert shown == "Task ended without verification: could not confirm the change: no control"
    assert failure_note(r, shown) == "Not verified: Turned on Do Not Disturb"


@pytest.mark.parametrize(
    "why",
    [
        "no control with a readable value is on screen",
        "the control the task names is not on screen",
        "the control could not be checked (TimeoutError)",
    ],
)
def test_each_could_not_read_reason_keeps_the_carve_out(why):
    r = RunResult("unverified", summary="Turned on Dark Mode", error=f"could not confirm the change: {why}")
    settle_unaccepted_done(r)
    assert r.summary == "Turned on Dark Mode" and r.claim == ""


def test_a_control_read_in_the_wrong_state_ends_as_not_finished():
    # setting_value.unconfirmed's fourth reason: the control was read, and reads wrong.
    why = 'checkbox "Dark" = "0" is not the state the task asks for'
    r = RunResult("unverified", summary="Turned on Dark Mode", error=f"could not confirm the change: {why}")
    settle_unaccepted_done(r)
    assert r.summary == f"Not finished: could not confirm the change: {why}" and r.claim == "Turned on Dark Mode"
    shown = failure_message(r)
    assert shown == r.summary and failure_note(r, shown) == shown and "Turned on Dark Mode" not in shown


def test_a_verified_done_an_ask_and_the_models_own_not_done_are_kept():
    for status in ("done", "asked"):
        r = RunResult(status, summary="Added the event")
        settle_unaccepted_done(r)
        assert r.summary == "Added the event" and r.claim == ""
    own = RunResult("unverified", summary="Could not save: the Save button is disabled", error=ADMITS_FAILURE_ERROR)
    settle_unaccepted_done(own)
    assert own.summary == "Could not save: the Save button is disabled" and own.claim == ""
    assert failure_message(own) == "Not done: Could not save: the Save button is disabled"


def test_a_run_that_ends_on_a_refused_done_reports_not_finished():
    # The done check refuses every done (step_done 0.1): the run ends without
    # a verified done, and its summary is not the claim.
    brain, provider, backend, decider = make(
        ['click 10 10\ndone "Added the event"\n'] * 4, decider=FakeDecider({"risk": 0, "step_done": 0.1}), max_turns=2
    )
    result = asyncio.run(brain.run("add the dentist event"))
    assert result.status == "unverified", result.status
    assert result.summary == "Not finished: the screen did not show the task done"
    assert result.claim == "Added the event"


def test_a_verified_done_keeps_its_summary():
    brain, provider, backend, decider = make(
        ['click 10 10\ndone "Added the event"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.99}), max_turns=2
    )
    result = asyncio.run(brain.run("add the dentist event"))
    assert result.status == "done" and result.summary == "Added the event" and result.claim == ""


def test_a_run_out_of_steps_or_time_says_not_finished():
    from freefall.brain.loop import settle_no_done_end

    for status, text in (
        ("max_turns", "Not finished: ran out of steps before the task was done"),
        ("timeout", "Not finished: ran out of time before the task was done"),
    ):
        r = RunResult(status)
        settle_no_done_end(r)
        assert r.summary == text
    kept = RunResult("max_turns", summary="the user took over")
    settle_no_done_end(kept)
    assert kept.summary == "the user took over"
    done = RunResult("done", summary="Added the event")
    settle_no_done_end(done)
    assert done.summary == "Added the event"


def test_a_run_that_runs_out_of_turns_ends_with_the_plain_text():
    # Each turn acts and never writes done: the run ends at max_turns.
    brain, provider, backend, decider = make(
        ["click 10 10\n", "click 20 20\n"], decider=FakeDecider({"risk": 0, "step_done": 0.1}), max_turns=2
    )
    result = asyncio.run(brain.run("add the dentist event"))
    assert result.status == "max_turns", result.status
    assert result.summary == "Not finished: ran out of steps before the task was done"


def test_task_memory_keeps_the_planners_last_words_after_a_run_out_of_steps():
    # N27: the plain max_turns text must not push the last say lines out of
    # task memory, which a follow-up ("try again") reads.
    from freefall.server.session import memory_outcome

    out = RunResult("max_turns", summary="Not finished: ran out of steps before the task was done")
    assert memory_outcome(out, "The headline is copied; opening Notes.") == (
        "not finished (max_turns); The headline is copied; opening Notes."
    )
    assert memory_outcome(out, "") == "not finished (max_turns)"
    done = RunResult("done", summary="Added the event")
    assert memory_outcome(done, "Adding it.") == "Added the event"
    unfinished = RunResult("unverified", summary="Not finished: the screen did not show the task done")
    assert (
        memory_outcome(unfinished, "x")
        == "not finished (unverified); Not finished: the screen did not show the task done"
    )
