"""The checks a written done gets also hold before an early done, and a done
sent back for a reason the screen still shows ends unverified.

- An early done (step_done, or the element table, accepting the whole task
  with no planner done) is refused while done_proof.written_done_check finds
  a reason on the newest table, read as before an early done (Notes kept the
  typed word under the autocorrection bubble and step_done said 0.95).
- An early done is refused while the planner's latest written done says the
  task failed or could not be finished (a 15-second video, "I could not skip
  to it", then the table accepted the task after one more press).
- A written done sent back once with a reason, then written again while the
  newest table still gives that reason, ends unverified.

Fake provider and decider; no screen, model or input.
"""

import asyncio

from freefall.decide.fake import FakeDecider

from test_brain import _screen_moves_after_each_action, make

WHY = "the word typed last is still under the system's autocorrection suggestion"


def _live(scripts, *, early=True):
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, provider, backend, _ = make(scripts, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    if not early:
        brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    return brain, provider, events


def _checks(brain, answers):
    """_written_done_check answers in turn (the last one repeats); records each call's early flag."""
    calls = []

    async def check(answer="", play_only=False, *, early=False):
        if play_only:
            return None  # no ad or Play button in these runs
        calls.append(early)
        return answers[min(len(calls), len(answers)) - 1]

    brain._written_done_check = check
    return calls


def test_an_early_done_the_table_contradicts_is_refused():
    brain, provider, events = _live(["click 10 10\n", 'click 20 20\ndone "added"\n'])
    calls = _checks(brain, [WHY, None])
    result = asyncio.run(brain.run("Add milk to my shopping list note"))
    refused = [f for k, f in events if k == "early_done_refused"]
    assert refused and refused[0]["reason"] == WHY
    assert calls[0] is True  # read as before an early done (no unpressed_commit)
    assert result.turns == 2 and not any(k == "early_done" and f["turn"] == 2 for k, f in events)


def test_an_early_done_with_no_reason_is_still_taken():
    brain, provider, events = _live(["click 10 10\n", 'click 20 20\ndone "added"\n'])
    _checks(brain, [None])
    result = asyncio.run(brain.run("Add milk to my shopping list note"))
    assert result.status == "done" and result.turns == 1
    assert any(k == "early_done" for k, _ in events)


def test_an_early_done_after_a_done_that_admits_failure_is_refused():
    # The planner's done says it could not do the task: sent back once. One
    # more press, then step_done says done: refused, the planned turn runs and
    # its second such done ends the task as not done.
    lines = [
        'click 10 10\ndone "The video is only 15 seconds long; I could not skip to it."\n',
        "click 20 20\n",
        'done "The video is only 15 seconds long; I could not skip to it."\n',
    ]
    brain, provider, events = _live(lines)
    _checks(brain, [None])
    result = asyncio.run(brain.run("skip to 2 minutes into this video"))
    refused = [f for k, f in events if k == "early_done_refused"]
    assert refused and refused[0]["reason"] == "the planner's last done says it was not done"
    assert not any(k == "early_done" for k, _ in events)
    assert result.status == "unverified", result


def test_a_second_done_while_the_table_still_gives_the_reason_ends_unverified():
    brain, provider, events = _live(['click 10 10\ndone "added"\n', 'done "added"\n'], early=False)
    calls = _checks(brain, [WHY])
    result = asyncio.run(brain.run("Add milk to my shopping list note"))
    assert [f["reason"] for k, f in events if k == "done_sent_back"] == [WHY]
    assert (
        result.status == "unverified" and result.error == f"model said done again after it was sent back, but {WHY}"
    ), result
    assert calls == [False, True]


def test_a_second_done_after_the_reason_cleared_is_judged_as_always():
    brain, provider, events = _live(['click 10 10\ndone "added"\n', 'click 30 30\ndone "added"\n'], early=False)
    _checks(brain, [WHY, None])
    result = asyncio.run(brain.run("Add milk to my shopping list note"))
    assert len([k for k, _ in events if k == "done_sent_back"]) == 1
    assert result.status == "done", result


def test_another_reason_at_the_second_done_does_not_end_it():
    brain, provider, events = _live(['click 10 10\ndone "added"\n', 'click 30 30\ndone "added"\n'], early=False)
    _checks(brain, [WHY, "the task asks to save and no line of this run saved"])
    result = asyncio.run(brain.run("Add milk to my shopping list note"))
    assert result.status == "done", result
