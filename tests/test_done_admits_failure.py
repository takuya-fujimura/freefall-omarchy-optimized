"""A done whose own summary says the task was not done is not done.

The planner sometimes ends with done and a summary that says it failed
("Could not save the draft: the Save button is disabled"). The step_done
check judges the screen, and a screen that looks finished scored such a done
1.00, so the task was reported done. Now the summary is read first: when it
says the task did not get done, the run ends not verified, with that reason.
A question task is left alone ("the email does not say" can be its answer),
and so is a summary that only contains a "can't" or a "not".

No model calls, no OS input: a scripted planner, a fake decider, the
dry-run backend.
"""

import asyncio

import pytest

from freefall.brain import loop
from freefall.brain.loop import admits_failure
from freefall.decide.fake import FakeDecider

from test_brain import _screen_moves_after_each_action, make


@pytest.mark.parametrize(
    "summary, says",
    [
        ("Could not save the draft: the Save button is disabled", "Could not"),
        ("I couldn't find the 24-hour setting", "couldn't"),
        ("The form was filled but I was unable to submit it", "was unable"),
        ("Failed to open the Docs page", "Failed to"),
        ("The page couldn’t load", "couldn’t"),
        ("I can't reach that site from here", None),
        ("Saved notes.md; I can't see any other TODO lines", None),
        ("Dismissed the 'Could not connect to server' alert", None),
        ('Searched for "unable to connect" in the log', None),
        ("Closed the “Failed to load” banner", None),
        ("Couldn't find 'Budget' in the list", "Couldn't"),
        # real-052: four mugs in the cart, and this passed as done.
        (
            "Stopped: the page shows 'Added. Count: 4', so blue mugs were already added to the cart in earlier "
            "steps. Further clicks could add extra items, so I stopped without adding more.",
            "I stopped without",
        ),
        ("I stopped without saving the draft", "I stopped without"),
        ("Stopped: the form was not sent", "Stopped:"),
        ("Stopped the timer at 2:00", None),
        ("The music stopped: playback is paused", None),
        ("Recording stopped without errors and was saved to Desktop", None),
        ("We stopped without sending the reply", "We stopped without"),
        ("Turned on Do Not Disturb so notifications can't interrupt", None),
        ("Saved the draft; nothing else to do", None),
        ("Set exposure to +1.0, vibrance to 30 and clarity to 20", None),
    ],
)
def test_which_summaries_say_the_task_was_not_done(summary, says):
    assert admits_failure(summary, "save the draft") == says


def test_a_question_task_is_left_alone():
    assert admits_failure("The email does not say; I could not find a time in it", "What time is the kickoff?") is None


def test_a_find_task_is_left_alone():
    assert admits_failure("I could not find a time in it", "find the kickoff time in the email") is None


def test_a_long_run_of_spaces_in_a_summary_is_read_at_once():
    import time

    t0 = time.perf_counter()
    assert admits_failure("saved" + " " * 20000 + "x", "save it") is None
    assert time.perf_counter() - t0 < 0.05


def _run(done_line, task="save the draft"):
    # step_done 0.6: below the early done (0.8), above the done check (0.5).
    decider = FakeDecider({"risk": 0, "step_done": 0.6})
    brain, provider, backend, _ = make(["click 10 10\n", done_line], decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    _screen_moves_after_each_action(brain)
    return asyncio.run(brain.run(task)), decider


def test_a_done_that_says_it_failed_ends_not_verified():
    result, decider = _run('done "Could not save the draft: the Save button is disabled"\n')
    assert result.status == "unverified"
    assert result.error == "model said done, but its own summary says the task was not done"
    assert result.summary.startswith("Could not save")
    # The user sees the model's reason, and History does not call it a claim.
    from freefall.server.session import failure_message, failure_note

    message = failure_message(result)
    assert message == "Not done: Could not save the draft: the Save button is disabled"
    assert failure_note(result, message) == message


def test_a_done_after_an_answer_line_is_checked_as_before():
    decider = FakeDecider({"risk": 0, "step_done": 0.6})
    lines = ["click 10 10\n", 'answer "The email does not give a time"\n', 'done "I could not find a time"\n']
    brain, provider, backend, _ = make(lines, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("check the email for the kickoff time"))
    assert result.error != "model said done, but its own summary says the task was not done"


def test_a_done_that_does_not_say_it_failed_is_checked_as_before():
    result, _ = _run('done "Saved the draft"\n')
    assert result.status == "done" and result.summary == "Saved the draft"


def test_a_stop_task_may_report_stopped():
    assert admits_failure("Stopped: the timer at 0:00", "stop the timer") is None
    assert admits_failure("Stopped: the timer at 0:00", "set a timer for 5 minutes") == "Stopped:"


def _run_lines(lines, task="save the draft", step_done=0.6):
    decider = FakeDecider({"risk": 0, "step_done": step_done})
    brain, provider, backend, _ = make(lines, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    return asyncio.run(brain.run(task)), provider, events


def test_the_first_done_that_admits_failure_goes_back_to_the_planner_once():
    failed = 'done "Could not save the draft: the Save button is disabled"\n'
    result, provider, events = _run_lines(["click 10 10\n", failed, 'click 20 20\ndone "Saved the draft"\n'])
    assert result.status == "done" and result.summary == "Saved the draft", result
    assert len([f for k, f in events if k == "done_sent_back"]) == 1
    assert "your own summary says 'Could not'" in provider.calls[2]["messages"][1].content


def test_a_second_done_that_admits_failure_ends_not_done():
    failed = 'done "Could not save the draft: the Save button is disabled"\n'
    result, provider, events = _run_lines(["click 10 10\n", failed, "click 20 20\n" + failed])
    assert result.status == "unverified", result
    assert result.error == "model said done, but its own summary says the task was not done"
    assert len([f for k, f in events if k == "done_sent_back"]) == 1


def test_a_reworded_done_with_nothing_run_after_the_send_back_ends_not_done():
    # Sent back for "Could not save", the model wrote done again in other
    # words without running a line: only the words changed, so step_done
    # must not get to accept it.
    failed = 'done "Could not save the draft: the Save button is disabled"\n'
    result, provider, events = _run_lines(["click 10 10\n", failed, 'done "Saved the draft"\n'])
    assert result.status == "unverified", result
    assert result.error == loop.REWORDED_DONE_ERROR
    assert len([f for k, f in events if k == "done_sent_back"]) == 1


def test_a_wait_alone_after_the_send_back_is_nothing_run():
    failed = 'done "Could not save the draft: the Save button is disabled"\n'
    result, provider, events = _run_lines(["click 10 10\n", failed, 'wait 500\ndone "Saved the draft"\n'])
    assert result.status == "unverified" and result.error == loop.REWORDED_DONE_ERROR, result


def test_an_admitting_done_in_the_turn_that_acted_is_not_ended_by_the_early_done():
    # click and the failed done in one turn: the send-back starts the next
    # turn on the click's frame, and an early done there would accept the
    # unsaved form (step_done scored 1.00) with no line run since.
    failed = 'click 10 10\ndone "Could not save the draft: the Save button is disabled"\n'
    result, provider, events = _run_lines([failed, 'done "Saved the draft"\n'], step_done=0.95)
    assert result.status != "done", result
    assert len([f for k, f in events if k == "done_sent_back"]) == 1


def test_an_answer_after_the_send_back_counts_as_something_run():
    # A question task: the answer line is what the send-back asked for.
    failed = 'done "I could not find the count"\n'
    result, provider, events = _run_lines(
        ["click 10 10\n", failed, 'answer "12 unread"\ndone "Answered"\n'], task="how many unread mails are there?"
    )
    assert result.error != loop.REWORDED_DONE_ERROR, result
