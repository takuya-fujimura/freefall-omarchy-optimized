"""real-402: the planner pressed a reminder's "Add Date" field six times
looking for a date picker, then asked the user to set the date. In this
macOS Reminders the date is typed into the field (a probe set "tomorrow"
that way). The first turn whose table is Reminders' with an "Add Date"
field gets one note saying how, once per task.

Offline: fake provider and decider, no client.
"""

from freefall.brain.loop import REMINDERS_DATE_NOTE
from freefall.elements import ElementTable

from test_brain import make

EDITING = {
    13: dict(role="AXCell", title="Incomplete, Reminders, Today"),
    14: dict(role="AXTextField", title="_NS:31"),
    19: dict(role="AXTextField", title="Add Date", value="Today"),
    20: dict(role="AXTextField", title="Add Time"),
}


def table(elements: dict, app: str | None = "Reminders") -> ElementTable:
    return ElementTable(table="t1", frame_seq=1, width=1280, height=800, elements=elements, app=app)


def test_a_reminder_being_edited_gets_the_note_once_per_task():
    brain, *_ = make([])
    brain.task = "remind me to call mum tomorrow at 9 am"
    assert brain._reminders_date_note(table(EDITING)) == REMINDERS_DATE_NOTE
    assert brain._reminders_date_note(table(EDITING)) is None, "once per task"
    brain.task = "remind me to water the plants on Friday"
    assert brain._reminders_date_note(table(EDITING)) == REMINDERS_DATE_NOTE, "a new task gets it again"


def test_no_note_without_the_date_field_or_outside_reminders():
    brain, *_ = make([])
    brain.task = "remind me to call mum tomorrow at 9 am"
    listing = {k: v for k, v in EDITING.items() if v["title"] not in ("Add Date", "Add Time")}
    assert brain._reminders_date_note(table(listing)) is None, "no reminder being edited"
    assert brain._reminders_date_note(table(EDITING, app="Calendar")) is None
    assert brain._reminders_date_note(None) is None
    button = {1: dict(role="AXButton", title="Add Date")}
    assert brain._reminders_date_note(table(button)) is None, "only the text field"


def test_the_note_says_to_type_the_date_then_reopen_for_the_time():
    # A probe on macOS 26.6.2: "tomorrow" typed into Add Date, then Return or
    # Tab, set the due date and ended editing (the keyboard went to the list).
    assert "Add Date" in REMINDERS_DATE_NOTE and 'type "tomorrow"' in REMINDERS_DATE_NOTE
    assert "focus #N on its title field" in REMINDERS_DATE_NOTE, "a press on a closed title only selects the row"
    assert "Add Time" in REMINDERS_DATE_NOTE and "press tab, type the time" not in REMINDERS_DATE_NOTE


# real-402 turn 3: "call mum" was typed and Return pressed, which saved it and
# started a new empty reminder below. The Edit Details and Add Date listed are
# that empty one's; the planner pressed them for "call mum", and the date and
# time went on the empty reminder.
AFTER_RETURN = {
    15: dict(role="AXCell", title="Incomplete, New Reminder, Tomorrow"),
    17: dict(role="AXTextField", title="_NS:31", value="New Reminder"),
    18: dict(role="AXCell", title="Incomplete, call mum"),
    19: dict(role="AXTextField", title="_NS:31", value="call mum"),
    23: dict(role="AXCell", title="Incomplete"),
    27: dict(role="AXTextField", title="_NS:31"),
    28: dict(role="AXButton", title="Edit Details"),
    30: dict(role="AXTextField", title="Notes"),
    31: dict(role="AXTextField", title="Add Date"),
    32: dict(role="AXTextField", title="Add Location"),
}


def test_after_return_on_a_title_the_note_says_the_fields_are_the_new_empty_reminders():
    brain, *_ = make([])
    brain.task = "remind me to call mum tomorrow at 9 am"
    note = brain._reminders_date_note(table(AFTER_RETURN))
    assert note == REMINDERS_DATE_NOTE
    assert "act only on it" in note, "the fields belong to one reminder"
    assert "starts a new empty reminder below" in note, "what Return after a title does"
    assert "press its Add Date field instead of return" in note
    assert "focus #N on that reminder's title first" in note, "how to edit the one meant"
