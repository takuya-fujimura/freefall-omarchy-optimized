"""A done the element table read after the last input contradicts is refused
(brain/done_state.py): a timer task whose timer shows another duration.

Found on "set a timer for 5 minutes": the planner typed
"5" into Clock's timer name field and pressed Start; a 15:00 timer ran and
the early done passed at step_done 1.00.

Fake planner and decider, dry-run backend: no model, screen or input.
"""

import asyncio
import datetime

from freefall.brain import done_state
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.types import Frame
from test_brain import DISPLAY, _live
from test_elements import table

SIZE = (1280, 831)
TASK = "set a timer for 5 minutes"
NAME = dict(n=7, role="AXTextField", title="Timer", value="5", x=500, y=440, w=60, h=24)
START = dict(n=9, role="AXButton", title="Start", x=590, y=620, w=40, h=30)
PAUSE = dict(START, title="Pause")


def left(text):
    return dict(n=11, role="AXStaticText", title=text, x=500, y=370, w=60, h=30)


def test_a_15_minute_timer_is_not_a_5_minute_timer():
    rows = [NAME, PAUSE, left("15:00")]
    assert done_state.timer_mismatch(TASK, rows) == "the timer reads 15:00, not 5 minutes"


def test_a_time_typed_into_the_name_field_is_not_a_reading():
    # "00:05:00" typed into Clock's timer name field while a 15:00 timer ran;
    # the planner said "Timer set to 5 minutes and running".
    rows = [dict(NAME, value="00:05:00"), PAUSE, left("14:51")]
    assert done_state.timer_mismatch(TASK, rows) == "the timer reads 14:51, not 5 minutes"
    for role in sorted(done_state.TYPED_ROLES):
        assert done_state.times_left([dict(role=role, title="Timer", value="0:05:00")]) == [], role
    # The same text shown by the app still counts.
    assert done_state.times_left([dict(role="AXStaticText", value="0:05:00")]) == [(300, "0:05:00")]


def test_a_time_only_typed_into_a_field_is_sent_back_without_quoting_it():
    # "00:15:00" typed into the name field and nothing started: no timer
    # shows a time, so the done is sent back; the reason quotes no typed text.
    why = done_state.timer_mismatch(TASK, [dict(NAME, value="00:15:00"), START])
    assert why == done_state.TYPED_TIME_ONLY and "00:15:00" not in why
    # The asked duration typed into the field is no timer either.
    assert done_state.timer_mismatch(TASK, [dict(NAME, value="0:05:00"), START]) == done_state.TYPED_TIME_ONLY
    # A field holding no time, or no field at all, leaves the done alone.
    assert done_state.timer_mismatch(TASK, [dict(NAME, value="Tea"), START]) is None


def test_a_timer_counting_down_from_the_asked_time_stands():
    for text in ("5:00", "4:59", "4:31", "0:05:00", "00:04:58"):
        assert done_state.timer_mismatch(TASK, [NAME, PAUSE, left(text)]) is None, text


def test_a_timer_far_under_the_asked_time_is_refused():
    assert done_state.timer_mismatch(TASK, [left("1:10")]) == "the timer reads 1:10, not 5 minutes"


def test_no_time_on_screen_leaves_the_done_alone():
    assert done_state.timer_mismatch(TASK, [NAME, START]) is None
    assert done_state.timer_mismatch(TASK, []) is None


def test_times_of_day_are_not_remaining_times():
    rows = [dict(role="AXStaticText", value=v) for v in ("10:41 AM", "Fri 12:04", "12:04 PM", "7")]
    assert done_state.times_left(rows) == []


def test_any_time_that_fits_lets_the_done_stand():
    # A list of earlier timers next to the running one: one of them fits.
    assert done_state.timer_mismatch(TASK, [left("15:00"), dict(left("4:58"), n=12)]) is None


def test_durations_the_task_names():
    cases = {
        "set a timer for 5 minutes": 300,
        "Set a 10 min timer": 600,
        "start a countdown of 90 seconds": 90,
        "timer for an hour": 3600,
        "set a timer for 1 hour 30 minutes": 5400,
        "set a timer for half an hour": 1800,
        "set a timer for five minutes": 300,
        "set a 2.5 minute timer": 150,
        "set a timer for 1h": 3600,
    }
    for task, seconds in cases.items():
        assert done_state.asked_duration(task) == seconds, task


def test_tasks_that_set_no_timer_are_not_judged():
    for task in ("wait 5 minutes then open Mail", "set a timer", "open the Timers tab", "add 5 minutes to the meeting"):
        assert done_state.asked_duration(task) is None, task
        assert done_state.timer_mismatch(task, [left("15:00")]) is None


WIFI = "open the Wi-Fi settings"
SEARCH = dict(role="AXSearchField", placeholder="Search", value="Wi-Fi")
SIDEBAR_WIFI = dict(role="AXStaticText", id="com.apple.wifi-settings-extension", value="Wi\u2011Fi")
RESULT = dict(
    role="AXStaticText", id="com.apple.wifi-settings-extension&Advanced&Wi\u2011Fi MAC Address", value="MAC Address"
)
GENERAL = dict(role="AXStaticText", value="General")
WIFI_HEADING = dict(role="AXStaticText", value="Wi\u2011Fi")


def test_search_results_with_another_pane_open_are_not_the_pane():
    # "Wi-Fi" searched in System Settings: results listed, the pane stayed on General.
    rows = [SEARCH, SIDEBAR_WIFI, RESULT, GENERAL]
    assert done_state.against_task(WIFI, rows) == "the window lists search results, and no Wi-Fi pane is open"
    assert done_state.feedback(done_state.against_task(WIFI, rows)).startswith("You wrote done")
    assert "Click the pane itself" in done_state.feedback(done_state.against_task(WIFI, rows))


def test_the_pane_open_stands_with_or_without_a_search():
    # Its heading (no identifier) names it; a non-breaking hyphen still matches.
    assert done_state.against_task(WIFI, [SEARCH, SIDEBAR_WIFI, RESULT, WIFI_HEADING]) is None
    # No query in the search field, or no result rows: not judged.
    assert done_state.against_task(WIFI, [dict(SEARCH, value=""), SIDEBAR_WIFI, GENERAL]) is None
    assert done_state.against_task(WIFI, [SEARCH, SIDEBAR_WIFI, GENERAL]) is None
    assert done_state.against_task("Open the Wallpaper settings", [dict(SEARCH, value=""), SIDEBAR_WIFI]) is None
    # A task that opens no pane is not judged.
    assert done_state.against_task("search for Wi-Fi", [SEARCH, RESULT, GENERAL]) is None


REMIND = "remind me to call mum tomorrow at 9 am"


def scheduled(n):
    return dict(role="AXButton", label=f"Scheduled, {n} reminder{'' if n == 1 else 's'}")


def test_a_reminder_with_no_date_is_not_done():
    # The whole request typed into the title: the date field empty, Scheduled 0.
    rows = [dict(role="AXButton", label="Today, 0 reminders"), scheduled(0), dict(role="AXTextField", value="x")]
    why = done_state.against_task(REMIND, rows)
    assert why == "no reminder has a date or time: Reminders shows Scheduled, 0 reminders"
    assert "date and time fields" in done_state.feedback(why)


MONDAY = datetime.date(2026, 12, 28)
POPOVER = "Window Suggestions Today 12/28/26 Tomorrow 12/29/26 This Weekend 1/2/27"


def reminder_table(day="Today"):
    # The table at the end of a run that set the time and left the date on
    # Today, with the date suggestions popover still open (its rows name
    # Tomorrow and carry the dialog they sit in).
    return [
        dict(role="AXCell", label="Tomorrow, December 29, 2026", dialog=POPOVER),
        dict(role="AXStaticText", id="_NS:9", value="Tomorrow", dialog=POPOVER),
        dict(role="AXButton", label="Today, 1 reminder, Selected"),
        dict(role="AXButton", label="Scheduled, 1 reminder"),
        dict(role="AXCell", label=f"Incomplete, call mum, Reminders, {day}"),
        dict(role="AXCell", label=f"Incomplete, Reminders, {day} at 9:00\u202fAM"),
        dict(role="AXTextField", placeholder="Add Date", value=day),
        dict(role="AXTextField", placeholder="Add Time", value="9:00\u202fAM"),
    ]


def test_a_reminder_left_on_another_day_is_sent_back():
    why = done_state.reminder_wrong_day(REMIND, reminder_table("Today"), today=MONDAY)
    assert why == "the reminder shows another day than tomorrow"
    assert "date and time fields" in done_state.feedback(why)
    # A weekday asked: "on Wednesday" while Tuesday (Tomorrow) is shown.
    task = "remind me to pay rent on Wednesday at 9 am"
    assert done_state.reminder_wrong_day(task, reminder_table("Tomorrow"), today=MONDAY) == (
        "the reminder shows another day than wednesday"
    )


def test_the_asked_day_stands_however_it_is_shown():
    assert done_state.reminder_wrong_day(REMIND, reminder_table("Tomorrow"), today=MONDAY) is None
    # Tomorrow shown by its weekday, or the weekday asked shown as Tomorrow.
    assert done_state.reminder_wrong_day(REMIND, reminder_table("Tuesday"), today=MONDAY) is None
    task = "remind me to pay rent on Tuesday"
    assert done_state.reminder_wrong_day(task, reminder_table("Tomorrow"), today=MONDAY) is None
    # A date in digits, or no reminder day shown, is not judged.
    assert done_state.reminder_wrong_day(REMIND, reminder_table("12/29/26"), today=MONDAY) is None
    assert done_state.reminder_wrong_day(REMIND, reminder_table()[:4], today=MONDAY) is None
    # No day asked: nothing to compare.
    assert done_state.reminder_wrong_day("remind me to call mum at 9 am", reminder_table(), today=MONDAY) is None


def test_the_asked_day_comes_from_the_schedule_words_only():
    # "Monday's report" names a report, not the day: tomorrow is asked, and
    # a reminder shown for Tomorrow stands (it was sent back before).
    task = "remind me to prep Monday's report tomorrow"
    assert done_state.asked_day(task) == "tomorrow"
    assert done_state.reminder_wrong_day(task, reminder_table("Tomorrow"), today=MONDAY) is None
    assert done_state.reminder_wrong_day(task, reminder_table("Today"), today=MONDAY) is not None
    # A bare weekday after "about" or "for" is not a schedule; on, next or this is.
    assert done_state.asked_day("remind me about Friday's meeting") is None
    assert done_state.asked_day("remind me to book for Friday") is None
    assert done_state.asked_day("remind me next Friday to pay rent") == "friday"
    assert done_state.asked_day("remind me this Friday") == "friday"
    # Two different days: nothing is judged.
    task = "remind me tomorrow to plan on Friday"
    assert done_state.asked_day(task) is None
    assert done_state.reminder_wrong_day(task, reminder_table("Today"), today=MONDAY) is None
    assert done_state.asked_day("remind me today, tonight at 9") == "today"
    assert done_state.asked_day("remind me about tomorrow's call") is None


def test_a_dated_reminder_or_a_reminder_with_no_time_asked_stands():
    assert done_state.against_task(REMIND, [scheduled(1)]) is None
    assert done_state.against_task(REMIND, [scheduled(3)]) is None
    assert done_state.against_task(REMIND, []) is None
    # No day or time in the task: an undated reminder is right.
    assert done_state.against_task("remind me to call mum", [scheduled(0)]) is None
    assert done_state.judged(REMIND) and done_state.judged(WIFI) and not done_state.judged("remind me to call mum")


def run(after, *, early=None, p=0.95):
    """Click Start, then done. After the click the client sends a frame and
    a table with the timer reading `after` (a list: one per click); the done
    turns repeat so a sent-back done can be written again."""
    decider = FakeDecider({"risk": 0, "step_done": p})
    script = ["click 610 635\n", 'done "The 5 minute timer is running."\n'] * 3
    cfg = {"early_done_threshold": early} if early is not None else {"early_done_threshold": None}
    brain, planner, _, _ = _live(script, decider=decider, **cfg)
    brain.elements = ElementStore()
    brain.elements.put(table(NAME, START, seq=1, size=SIZE))
    events = []
    log = brain._log

    def capture(kind, **f):
        events.append((kind, f))
        return log(kind, **f)

    brain._log = capture
    original = brain.executor.execute
    readings = list(after)

    async def execute(cmd, frame):
        res = await original(cmd, frame)
        if cmd.verb == "click":
            brain.ring.push(Frame(b"\xff\xd8t" + bytes([brain.ring.seq]), *SIZE, brain.clock.now(), display=DISPLAY))
            text = readings.pop(0) if len(readings) > 1 else readings[0]
            brain.elements.put(
                table(NAME, PAUSE, left(text), table=f"t{brain.ring.seq}", seq=brain.ring.seq, size=SIZE)
            )
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run(TASK))
    return result, planner, events


def told(planner):
    return "\n".join(c["messages"][1].content for c in planner.calls[1:])


def test_a_written_done_on_a_15_minute_timer_is_sent_back_then_ends_not_done():
    result, planner, events = run(["15:00"])
    assert result.status == "unverified" and "the timer reads 15:00, not 5 minutes" in result.error, result
    refused = [f for k, f in events if k == "done_check" and not f.get("ok", True)]
    assert len(refused) == done_state.SENT_BACK + 1
    assert "timer's own hours, minutes and seconds controls" in told(planner)


def test_a_written_done_on_the_right_timer_is_done():
    result, _, events = run(["4:59"])
    assert result.status == "done" and result.summary == "The 5 minute timer is running.", result
    assert [f["ok"] for k, f in events if k == "done_state"] == [True]


def test_a_sent_back_done_passes_once_the_timer_reads_right():
    result, _, events = run(["15:00", "4:59"])
    assert result.status == "done", result
    assert [f["ok"] for k, f in events if k == "done_state"] == [False, True]


def test_an_early_done_on_a_15_minute_timer_is_not_taken():
    result, planner, events = run(["15:00"], early=0.8)
    refused = [f for k, f in events if k == "early_done_refused"]
    assert refused and refused[0]["reason"] == "the timer reads 15:00, not 5 minutes"
    assert result.status != "done", result


def test_an_early_done_on_the_right_timer_is_taken():
    result, _, events = run(["4:59"], early=0.8)
    assert result.status == "done" and "without another planner turn" in result.summary, result


def test_a_table_read_before_the_last_input_is_not_judged():
    class Brain:
        task, cfg = TASK, type("C", (), {"dry_run": False})()
        _seq_at_mutation = 5
        logged = []

        def _log(self, kind, **f):
            self.logged.append((kind, f))

    b = Brain()
    b.elements = ElementStore()
    b.elements.put(table(NAME, PAUSE, left("15:00"), seq=5, size=SIZE))
    b.ring = type("R", (), {"newest": lambda self: Frame(b"x", *SIZE, 0.0, display=DISPLAY)})()
    assert done_state.unconfirmed(b) is None
    assert b.logged == [("done_state", {"ok": None, "why": "no table read after the last input"})]
    b._seq_at_mutation = 4
    assert done_state.unconfirmed(b) == "the timer reads 15:00, not 5 minutes"


# Calendar's new-event popover, as read after the last input of a run that put
# "Dentist" on the right day and time by Quick Event and wrote done with the
# popover open: the calendar held no such event (a test Mac showed it is
# stored only once the popover closes by a click elsewhere or Return in its
# title; Escape throws it away).
NEW_EVENT_POPOVER = [
    {
        "role": "AXRadioButton",
        "x": 783,
        "y": 442,
        "w": 124,
        "h": 25,
        "label": "Event",
        "value": "1",
        "layer": "popover",
    },
    {
        "role": "AXRadioButton",
        "x": 908,
        "y": 442,
        "w": 124,
        "h": 25,
        "label": "Reminder",
        "value": "0",
        "layer": "popover",
    },
    {
        "role": "AXTextField",
        "x": 791,
        "y": 486,
        "w": 188,
        "h": 19,
        "placeholder": "New Event",
        "id": "title-field",
        "value": "Dentist",
        "layer": "popover",
    },
    {
        "role": "AXButton",
        "x": 791,
        "y": 562,
        "w": 233,
        "h": 16,
        "label": "Dec 30, 2026 3:00PM – 4:00PM",
        "id": "date-time-button",
        "layer": "popover",
    },
    {
        "role": "AXStaticText",
        "x": 688,
        "y": 553,
        "w": 70,
        "h": 15,
        "value": "Dentist",
        "ancestor": "Dentist. Starts on December 30, 2026 at 3:00 PM and ends at 4:00 PM.",
    },
]
DENTIST = "put Dentist in my calendar the day after tomorrow at 15:00"


def test_a_done_with_the_new_event_popover_open_goes_back():
    why = done_state.event_unsaved(DENTIST, NEW_EVENT_POPOVER)
    assert why == done_state.EVENT_UNSAVED == "the new item is not saved yet: its popover is still open"
    assert done_state.judged(DENTIST) and done_state.against_task(DENTIST, NEW_EVENT_POPOVER) == why
    for task in (
        "Add Coffee with Sam tomorrow at 11 am for 30 minutes to my Home calendar",
        "Add Lunch with Ana tomorrow at 12:30",
    ):
        assert done_state.judged(task) and done_state.event_unsaved(task, NEW_EVENT_POPOVER) == why
    note = done_state.feedback(why)
    assert "Click an empty part of the calendar" in note
    assert "escape" not in note.casefold() and "Dentist" not in note


def test_a_saved_event_or_its_editor_stands():
    # Once saved, the event's editor is a popover too, with no Event / Reminder switch.
    editor = [r for r in NEW_EVENT_POPOVER if r["role"] != "AXRadioButton"]
    assert done_state.event_unsaved(DENTIST, editor) is None
    grid = [r for r in NEW_EVENT_POPOVER if not r.get("layer")]
    assert done_state.event_unsaved(DENTIST, grid) is None
    # Calendar's toolbar segments are radios too, outside any popover: never the switch.
    toolbar = [
        {"role": "AXRadioButton", "label": name, "value": "1" if name == "Day" else "0", "x": 286 + 54 * i, "y": 99}
        for i, name in enumerate(("Calendars", "Inbox", "Day", "Week", "Month", "Year"))
    ]
    assert done_state.event_unsaved(DENTIST, [*toolbar, *grid]) is None
    # A task that names no event, day or time is not judged.
    assert done_state.event_unsaved("open the Notes app", NEW_EVENT_POPOVER) is None


def test_the_switch_with_no_popover_layer_still_counts():
    # Set g real-237 p2: the new-item popover read as part of the window, no
    # layer on any row, next to the toolbar segments; step_done took the done.
    p2 = [
        {"role": "AXButton", "label": "Add Event", "x": 358, "y": 99},
        {"role": "AXRadioButton", "label": "Calendars", "value": "0", "x": 286, "y": 99},
        {"role": "AXRadioButton", "label": "Day", "value": "1", "x": 512, "y": 99},
        {"role": "AXRadioButton", "label": "Event", "value": "1", "x": 754, "y": 293},
        {"role": "AXRadioButton", "label": "Reminder", "value": "0", "x": 918, "y": 293},
        {"role": "AXPopUpButton", "id": "calendar-button", "value": "Home", "x": 952, "y": 336},
        {"role": "AXTextField", "placeholder": "New Event", "value": "Dentist", "x": 796, "y": 337},
        {"role": "AXButton", "label": "Wednesday, December 30, 2026 3:00PM – 4:00PM", "x": 799, "y": 412},
    ]
    assert done_state.event_unsaved(DENTIST, p2) == done_state.EVENT_UNSAVED
    flat = [{k: v for k, v in r.items() if k != "layer"} for r in NEW_EVENT_POPOVER]
    assert done_state.event_unsaved(DENTIST, flat) == done_state.EVENT_UNSAVED
    # Both radios are needed: one of them alone is not the switch.
    assert done_state.event_unsaved(DENTIST, [r for r in p2 if r.get("label") != "Reminder"]) is None


QUICK_EVENT = [
    {
        "role": "AXStaticText",
        "x": 403,
        "y": 148,
        "w": 120,
        "h": 16,
        "id": "QuickEventTitle",
        "value": "Create Quick Event",
        "layer": "popover",
    },
    {
        "role": "AXTextField",
        "x": 403,
        "y": 169,
        "w": 220,
        "h": 22,
        "id": "QuickEventCell",
        "label": "New Quick Event",
        "placeholder": "Movie at 7pm on Friday",
        "value": "Dentist on Wednesday at 3pm",
        "layer": "popover",
    },
    {"role": "AXButton", "x": 403, "y": 200, "w": 80, "h": 16, "label": "New Event", "layer": "popover"},
    {"role": "AXButton", "x": 500, "y": 200, "w": 90, "h": 16, "label": "New Reminder", "layer": "popover"},
]


def test_a_done_with_text_left_in_the_quick_event_field_goes_back():
    # cmd+N, text typed, no Return: Calendar has made nothing yet.
    why = done_state.event_unsaved(DENTIST, QUICK_EVENT)
    assert why == done_state.QUICK_EVENT_UNSENT
    assert why == "the new event is not created yet: its text is still in the Quick Event field"
    by_label = [{k: v for k, v in r.items() if k != "id"} for r in QUICK_EVENT]
    assert done_state.event_unsaved(DENTIST, by_label) == why
    assert done_state.against_task(DENTIST, QUICK_EVENT) == why
    note = done_state.feedback(why)
    assert note == (
        "You wrote done, but the new event is not created yet: its text is still in the Quick Event field. "
        "Press Return in that field to create it, then check it in the calendar view before you write done."
    )
    # No Escape, no click elsewhere (that closes the field and creates nothing), no typed text.
    assert "escape" not in note.casefold() and "click" not in note.casefold() and "Dentist" not in note


def test_the_popover_feedback_text_is_pinned():
    # calendar-002 and real-237: two Returns in the title each, the popover
    # stayed open; the click comes first.
    assert done_state.feedback(done_state.EVENT_UNSAVED) == (
        "You wrote done, but the new item is not saved yet: its popover is still open. Click an empty part of "
        "the calendar, away from the popover and any event, to save it (Return in its title does not always "
        "close it), then check it in the calendar view before you write done."
    )


COFFEE = "Add Coffee with Sam tomorrow at 11 am for 30 minutes to my Home calendar"
# calendar-002, turns 4 to 10, as the planner saw them: the event's editor
# read with no layer and no id, its title and the grid's event text.
COFFEE_ROWS = [
    {"role": "AXRadioButton", "label": "Event", "value": "1", "x": 940, "y": 300},
    {"role": "AXRadioButton", "label": "Reminder", "value": "0", "x": 1060, "y": 300},
    {"role": "AXTextField", "placeholder": "New Event", "value": "Coffee with Sam for 30 minutes", "x": 1010, "y": 337},
    {
        "role": "AXStaticText",
        "label": "Coffee with Sam for 30 minutes. Starts on December 29, 2026 at 11:00 AM and ends at 12:00 PM.",
        "x": 654,
        "y": 441,
    },
    {"role": "AXStaticText", "value": "Coffee with Sam for 30 minutes", "x": 656, "y": 436},
]


def test_a_done_whose_event_title_keeps_the_asked_length_goes_back():
    why = done_state.event_title_length(COFFEE, COFFEE_ROWS)
    assert why == 'the event\'s title still holds the length "for 30 minutes"'
    # Before the popover rule: fixing the title is the first thing to do.
    assert done_state.against_task(COFFEE, COFFEE_ROWS) == why
    note = done_state.feedback(why)
    assert note.startswith("You wrote done, but the app does not show it: the event's title still holds")
    assert "click an empty part of the calendar" in note and "escape" not in note.casefold()
    # Each place alone is enough: the editor's title field (by id too), or the grid once saved.
    field = {**COFFEE_ROWS[2], "id": "title-field"}
    field.pop("placeholder")
    assert done_state.event_title_length(COFFEE, [field]) == why
    assert done_state.event_title_length(COFFEE, COFFEE_ROWS[3:4]) == why
    assert done_state.event_title_length(COFFEE, COFFEE_ROWS[4:]) == why


def test_a_title_without_the_length_or_a_task_without_one_stands():
    fixed = [
        {**r, **{k: v.replace(" for 30 minutes", "") for k, v in r.items() if k in ("label", "value")}}
        for r in COFFEE_ROWS
    ]
    assert done_state.event_title_length(COFFEE, fixed) is None
    # The popover rule still speaks for the open editor.
    assert done_state.against_task(COFFEE, fixed) == done_state.EVENT_UNSAVED
    # No length asked: a title that holds one is the user's own.
    assert done_state.event_title_length("Add Coffee with Sam tomorrow at 11 am", COFFEE_ROWS) is None
    # Another length than the asked one is not judged ("for an hour" asked).
    assert done_state.event_title_length("Add Gym tomorrow at 7am for an hour", COFFEE_ROWS) is None
    # Text still in the Quick Event field: event_unsaved says it is not created.
    quick = [{**QUICK_EVENT[1], "value": "Coffee with Sam tomorrow at 11 am for 30 minutes"}]
    assert done_state.event_title_length(COFFEE, quick) is None
    assert done_state.against_task(COFFEE, quick) == done_state.QUICK_EVENT_UNSENT
    # A button or another field that holds the words is not a title.
    others = [
        {"role": "AXButton", "label": "Coffee with Sam for 30 minutes"},
        {"role": "AXTextField", "placeholder": "Add Location or Video Call", "value": "for 30 minutes"},
    ]
    assert done_state.event_title_length(COFFEE, others) is None
    # A task about no event, day or time is not judged.
    assert done_state.event_title_length("note: walk for 30 minutes", COFFEE_ROWS) is None


def test_the_title_rule_only_refuses():
    # Refuse-only: no table passes a done through it, it returns a reason or None.
    for rows in ([], COFFEE_ROWS, QUICK_EVENT, NEW_EVENT_POPOVER):
        assert done_state.event_title_length(COFFEE, rows) in (
            None,
            done_state.EVENT_TITLE_LENGTH.format(length="for 30 minutes"),
        )


def test_an_empty_or_closed_quick_event_field_stands():
    empty = [{**r, "value": ""} if r.get("id") == "QuickEventCell" else r for r in QUICK_EVENT]
    assert done_state.event_unsaved(DENTIST, empty) is None
    closed = [{k: v for k, v in r.items() if k != "layer"} for r in QUICK_EVENT]
    assert done_state.event_unsaved(DENTIST, closed) is None
    # The New Event and New Reminder buttons are not the Event / Reminder switch.
    buttons = [r for r in QUICK_EVENT if r["role"] == "AXButton"]
    assert done_state.event_unsaved(DENTIST, buttons) is None
    assert done_state.event_unsaved("open the Notes app", QUICK_EVENT) is None


# real-237, turn 6: the new event popover in its expanded form, after a press
# on its date button. No Event / Reminder switch is listed; step_done alone
# took the done and the event was not saved.
EXPANDED = [
    {"role": "AXTextField", "placeholder": "New Event", "value": "Dentist", "layer": "popover", "x": 719, "y": 416},
    {"role": "AXPopUpButton", "id": "calendar-button", "value": "Home", "layer": "popover", "x": 836, "y": 414},
    {"role": "AXCheckBox", "id": "allday-checkbox", "value": "0", "layer": "popover", "x": 717, "y": 494},
    {"role": "AXPopUpButton", "id": "recurrence-button", "value": "Never", "layer": "popover", "x": 751, "y": 563},
    {"role": "AXStaticText", "value": "Starts:", "layer": "popover", "x": 678, "y": 516},
    {"role": "AXButton", "label": "Add Event", "x": 403, "y": 99},
]


def test_the_expanded_new_event_popover_is_not_saved_either():
    assert done_state.event_unsaved(DENTIST, EXPANDED) == done_state.EVENT_UNSAVED
    assert done_state.against_task(DENTIST, EXPANDED) == done_state.EVENT_UNSAVED
    by_id = [{**r, "id": "title-field"} if r["role"] == "AXTextField" else r for r in EXPANDED]
    assert done_state.event_unsaved(DENTIST, by_id) == done_state.EVENT_UNSAVED
    # Closed (no row in an open popover), or the title or the All-day box not
    # listed: nothing to read, the done is judged as before.
    closed = [{k: v for k, v in r.items() if k != "layer"} for r in EXPANDED]
    assert done_state.event_unsaved(DENTIST, closed) is None
    assert done_state.event_unsaved(DENTIST, [r for r in EXPANDED if r.get("id") != "allday-checkbox"]) is None
    assert done_state.event_unsaved(DENTIST, [r for r in EXPANDED if r["role"] != "AXTextField"]) is None
    assert done_state.event_unsaved("open the Notes app", EXPANDED) is None
