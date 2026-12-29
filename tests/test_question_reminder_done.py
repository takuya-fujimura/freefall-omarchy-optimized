"""Two Daily false dones from a test build.

- real-116 "what is the ... code on this help page?": the only
  say came before the search ("I haven't found a ... code on this page
  yet; I'll search the page for it."), then cmd+f, type, Return and an early
  done. The question guard (done_proof.contradicts) took that say as the
  answer. Now only an answer line, or a say that does not open as a plan or
  a not-found (loop.PLAN_SAY), counts (Brain._answer_said).
- real-402 "remind me to call mum tomorrow at 9 am": the run only
  opened Reminders; the reminder listed for tomorrow was titled "9:00 AM",
  and done_state passed it (done_state.reminder_untitled).

Fake provider; no screen, model or input.
"""

import asyncio

from freefall.brain import done_state, loop
from freefall.decide.fake import FakeDecider

from test_brain import make

PLAN = "I haven't found a refund code on this page yet; I'll search the page for it."


def test_a_plan_opener_with_an_answer_after_it_counts():
    # A review case: ":" or " is " after the opener is an answer.
    assert not loop.plan_only("Looking at the page, the code is R-4417.")
    assert not loop.plan_only("I'll answer: R-4417")
    assert loop.plan_only(PLAN)
    assert loop.plan_only("I'll check the page")
    assert not loop.plan_only("The refund code is R-4417.")


def test_a_plan_or_not_found_say_is_not_an_answer():
    for said in (PLAN, "I'll check the page", "Let me look at the help page", "Searching the page now"):
        assert loop.PLAN_SAY.match(said), said
    for said in (
        "The refund code is R-4417.",
        "Bob's email says the project kickoff is on Monday at 10:00 in room 4.",
        "The code is R-4417. I will close the find bar.",
        "I could not find a refund code on this page.",
    ):
        assert not loop.PLAN_SAY.match(said), said


def _said(script):
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, _, _, _ = make(script, decider=decider, app_response_timeout_s=0.05, max_turns=2)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    asyncio.run(brain.run("what is the refund code on this help page?"))
    return brain._answer_said


def test_only_an_answer_or_an_answering_say_counts():
    assert not _said([f'say "{PLAN}"\nclick 10 10\n', "wait 100\n"])
    assert _said(['say "The refund code is R-4417."\ndone "R-4417"\n'])
    assert _said(['answer "R-4417"\ndone "R-4417"\n'])


TASK = "remind me to call mum tomorrow at 9 am"
AT_DONE = [  # real-402's table at the done
    {"role": "AXButton", "title": "Scheduled, 1 reminder"},
    {"role": "AXCell", "label": "Incomplete, 9:00 AM, Tomorrow"},
    {"role": "AXTextField", "id": "_NS:31", "value": "9:00 AM"},
]


def test_the_reminder_words():
    assert done_state.reminder_words(TASK) == ["call", "mum"]
    assert done_state.reminder_words("Remind me about the dentist on Friday") == ["dentist"]
    assert done_state.reminder_words("remind me to call my mum tomorrow") == ["call", "mum"]
    assert done_state.reminder_words("set a reminder for 9") == []


def test_a_reminder_on_the_day_without_the_task_words_is_refused():
    why = done_state.reminder_untitled(TASK, AT_DONE)
    assert why == 'no reminder for tomorrow has "call mum" in its title'
    assert done_state.against_task(TASK, AT_DONE) == why
    assert done_state.feedback(why).startswith(f"You wrote done, but the app does not show it: {why}.")
    # Never "add a new reminder": that can leave a duplicate in Reminders.
    assert "add a new reminder" not in done_state.feedback(why)
    assert "fix it in its own field" in done_state.feedback(why)


def _titled(task, title):
    return done_state.reminder_untitled(task, [{"role": "AXCell", "label": f"Incomplete, {title}, Tomorrow"}])


def test_a_title_in_other_words_is_not_refused():
    # A review case: function words, "&", case, plurals and mum/mom.
    assert _titled("remind me to buy milk and eggs tomorrow", "Buy milk & eggs") is None
    assert _titled("remind me to email Bob about the report tomorrow", "Email Bob re: report") is None
    assert _titled("remind me to call mom tomorrow at 9 am", "Call Mum") is None
    assert _titled("remind me to water the plants tomorrow", "Water plant") is None
    # Two thirds of the content words, rounded up: one of three is not enough.
    assert _titled("remind me to email Bob about the report tomorrow", "Email Alice") is not None
    assert _titled(TASK, "9:00 AM") == 'no reminder for tomorrow has "call mum" in its title'


def test_the_right_title_or_another_day_or_no_day_is_not_refused():
    ok = [{"role": "AXCell", "label": "Incomplete, Call Mum, Reminders, Tomorrow at 9:00 AM"}]
    assert done_state.reminder_untitled(TASK, ok) is None
    assert done_state.reminder_untitled(TASK, [*AT_DONE[:1], *ok, AT_DONE[1]]) is None  # one of them is it
    assert done_state.reminder_untitled(TASK, [{"role": "AXCell", "label": "Incomplete, 9:00 AM, Today"}]) is None
    assert done_state.reminder_untitled(TASK, [{"role": "AXCell", "label": "Incomplete, 9:00 AM"}]) is None
    popover = [{"role": "AXCell", "label": "Incomplete, 9:00 AM, Tomorrow", "dialog": "Suggestions"}]
    assert done_state.reminder_untitled(TASK, popover) is None
    assert done_state.reminder_untitled("remind me tomorrow at 9", AT_DONE) is None  # no words to look for
