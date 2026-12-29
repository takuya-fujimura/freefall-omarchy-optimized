"""step_done may not end a run while the planner's latest words name a step
it has not run (done_plan): it will check the result by looking again, or a
part is not set as asked yet. The words of recorded runs are the cases."""

import asyncio

from freefall.brain import done_plan
from freefall.decide.base import Answer
from test_brain import _live, _screen_moves_after_each_action


def test_the_recorded_false_dones_are_refused():
    # real-237: the event sat on the wrong day; the planner meant to look again.
    words = [
        "The Dentist event already appears on Dec 29 at 3:00PM in the calendar, which matches the day after "
        "tomorrow (Tuesday 29 Dec) at 15:00 \u2014 but the popover shows it's still being created. I'll confirm "
        "via the accessibility list."
    ]
    assert "check the result" in done_plan.pending_step([[], words])
    # calendar-002: a bare reply after the words carries on their plan.
    l6 = [
        "The event popover is open with calendar set to Home already, and the date/time shows Dec 29 "
        "11:00AM\u201312:00PM. The title is fine, but the duration needs to be 30 minutes, so I'll open the "
        "time button to adjust."
    ]
    assert "not done yet" in done_plan.pending_step([l6, []])
    l2 = ['The event popover is open with the calendar popup at #3 showing "Work"; I need to set it to Home.']
    assert "not done yet" in done_plan.pending_step([l2, []])


def test_a_check_done_by_a_line_or_a_retype_is_no_reason():
    kept = [
        (
            "The draft window is already open with the recipient and subject filled, so I'll confirm the To field "
            "and save the draft."
        ),
        "The label checkbox appears checked already; I'll confirm by pressing escape to close the dropdown.",
        "The list still shows only one budget.csv. I'll verify by pressing cmd+d again on the selected file.",
        'The subject reads "HelloHello", so I need to fix the subject before saving.',
        "I'll click the Add Event button.",
        "The event is on Wednesday 30 December at 3:00 PM.",
    ]
    for words in kept:
        assert done_plan.pending_step([[words]]) is None, words


def test_only_the_latest_words_count():
    old = ["I need to set it to Home."]
    assert done_plan.pending_step([old, [], []]) is None  # two bare replies later
    assert done_plan.pending_step([old, ["The calendar is Home now."]]) is None
    assert done_plan.pending_step([]) is None


def test_the_reason_never_quotes_the_words():
    secret = "I need to set it to Zorblat-Quince."
    why = done_plan.pending_step([[secret]])
    assert why is not None and "Zorblat" not in why


# ------------------------------------------------------------------ the loop
class Decider:
    name = "fake"

    def __init__(self, step_done):
        self.step_done = list(step_done) if isinstance(step_done, (list, tuple)) else [step_done]

    async def decide(self, questions, *, text="", images=(), state=None):
        out = []
        for q in questions:
            a = Answer(q.name, q.kind, backend=self.name)
            if q.name == "step_done":
                a.probability = self.step_done.pop(0) if len(self.step_done) > 1 else self.step_done[0]
            else:
                a.probability = 0.0
            out.append(a)
        return out


def run(script, task, step_done=0.95, **cfg):
    brain, provider, _backend, _ = _live(script, decider=Decider(step_done), **cfg)
    _screen_moves_after_each_action(brain)
    events = []
    brain._log = lambda kind, **f: events.append((kind, f))
    return asyncio.run(brain.run(task)), events, provider


def test_an_early_done_while_the_planner_means_to_check_is_refused():
    script = [
        "The event looks added, but I'll confirm via the accessibility list.\nclick 40 40\n",
        'done "Added Dentist on Wednesday at 15:00."\n',
    ]
    result, events, provider = run(script, "put Dentist in my calendar the day after tomorrow at 15:00")
    refused = [f for k, f in events if k == "early_done_refused"]
    assert refused and "check the result" in refused[0]["reason"], events
    assert len(provider.calls) == 2 and result.status == "done", result
    assert result.summary == "Added Dentist on Wednesday at 15:00.", result


def test_an_early_done_after_plain_words_is_taken_as_before():
    script = ["I'll click the Add Event button.\nclick 40 40\n", 'done "x"\n']
    result, events, provider = run(script, "put Dentist in my calendar the day after tomorrow at 15:00")
    assert not [1 for k, _ in events if k == "early_done_refused"]
    assert result.status == "done" and "without another planner turn" in result.summary, result
