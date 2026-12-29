"""r21-R p3 real-402 (candidate 0c1c42e3): "Added a reminder to call mum ...
at <time>" was taken as done while reminder_exists (tomorrow, 09:00)
failed: done_state had rules for an undated reminder and a wrong day, none
for the time (done_state.reminder_wrong_time).

Fake provider; no screen, model or input.
"""

from freefall.brain import done_state

TASK = "remind me to call mum tomorrow at 9 am"


def test_the_asked_time():
    assert done_state.asked_time(TASK) == (9, 0)
    assert done_state.asked_time("remind me at 9:30pm to stretch") == (21, 30)
    assert done_state.asked_time("remind me at 21:30 to stretch") == (21, 30)
    assert done_state.asked_time("remind me at noon to eat") == (12, 0)
    assert done_state.asked_time("remind me tomorrow to call mum") is None
    assert done_state.asked_time("remind me at 9 am and at 5 pm") is None  # two times: not judged


def test_another_time_is_refused():
    row = {"role": "AXCell", "label": "Incomplete, call mum, Reminders, Tomorrow at 10:00 AM"}
    why = done_state.reminder_wrong_time(TASK, [row])
    assert why == "the reminder shows another time than 9:00 AM"
    assert done_state.against_task(TASK, [row]) == why
    assert done_state.feedback(why).startswith(f"You wrote done, but the app does not show it: {why}.")
    field = {"role": "AXTextField", "placeholder": "Add Time", "value": "9:00 PM"}
    assert done_state.reminder_wrong_time(TASK, [field]) == why


def test_the_asked_time_or_no_time_shown_is_not_refused():
    ok = {"role": "AXCell", "label": "Incomplete, call mum, Reminders, Tomorrow at 9:00 AM"}
    assert done_state.reminder_wrong_time(TASK, [ok]) is None
    # The title is never read as a time (real-402: titled "9:00 AM").
    assert (
        done_state.reminder_wrong_time(
            "remind me to stretch at 5 pm", [{"role": "AXCell", "label": "Incomplete, 9:00 AM, Tomorrow"}]
        )
        is None
    )
    assert done_state.reminder_wrong_time(TASK, [{"role": "AXCell", "label": "Incomplete, call mum, Tomorrow"}]) is None
    popover = {"role": "AXCell", "label": "Incomplete, call mum, Tomorrow at 10:00 AM", "dialog": "Suggestions"}
    assert done_state.reminder_wrong_time(TASK, [popover]) is None
    assert (
        done_state.reminder_wrong_time(TASK, [ok, {"role": "AXCell", "label": "Incomplete, gym, Today at 6:00 PM"}])
        is None
    )
