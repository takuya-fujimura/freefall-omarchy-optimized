"""multi-005 (test runs): the planner made the copied headline the
note's first line, so Notes named the note after it instead of "Headline".
The first Notes turn of a task that names its note gets one note saying the
name goes first. Rows below are from a test run's table (turn 6).

Offline: fake provider and decider, no client.
"""

from freefall.brain import tips
from freefall.brain.tips import notes_title
from freefall.elements import ElementTable

from test_brain import make

TASK = "Copy the first headline from the news page of the test site at 127.0.0.1:8080 into a new note called Headline"

NOTES_ROWS = {
    4: dict(role="AXButton", title="New Note"),
    9: dict(role="AXButton", title="Upgrade"),
    12: dict(role="AXTextArea", value="Local library opens late"),
    27: dict(role="AXStaticText", title="_NS:44", value="Local library opens late"),
}
SAFARI_ROWS = {
    9: dict(role="AXTextField", label="smart search field", value="127.0.0.1:8080/news.html"),
    15: dict(role="AXStaticText", value="Local library opens late"),
}


def table(elements: dict, app: str | None) -> ElementTable:
    return ElementTable(table="t1", frame_seq=1, width=1280, height=800, elements=elements, app=app)


def test_the_first_notes_turn_gets_the_title_note_once_per_task():
    brain, *_ = make([])
    brain.task = TASK
    assert brain._app_tips(table(SAFARI_ROWS, "Safari")) == [], "only in Notes"
    got = brain._app_tips(table(NOTES_ROWS, "Notes"))
    assert got == [notes_title.NOTE.format(name="Headline")]
    assert 'type "Headline\\n"' in got[0]
    assert brain._app_tips(table(NOTES_ROWS, "Notes")) == [], "once per task"
    brain.task = "make a note called Packing list with passport and socks"
    again = brain._app_tips(table(NOTES_ROWS, "Notes"))
    assert again and '"Packing list"' in again[0], "a new task gets it again"


def test_title_and_text_go_in_one_note():
    # A test run put the headline in one new note and "Headline" in another.
    text = notes_title.NOTE
    assert "Title and text go in one new note: never make a second note" in text
    assert "write done" in text


def test_the_name_the_task_gives():
    assert notes_title.asked_name(TASK) == "Headline"
    assert notes_title.asked_name("make a note called Packing list with passport") == "Packing list"
    assert notes_title.asked_name('create a note titled "Q1 plan, draft" in Notes') == "Q1 plan, draft"
    assert notes_title.asked_name("new note named Ideas and add a line about tea") == "Ideas"
    assert notes_title.asked_name("add milk to my groceries note") is None
    assert notes_title.asked_name("make a new note") is None


def test_no_note_without_a_name_or_outside_notes():
    brain, *_ = make([])
    brain.task = "add milk to my groceries note"
    assert brain._app_tips(table(NOTES_ROWS, "Notes")) == []
    brain.task = TASK
    assert brain._app_tips(table(NOTES_ROWS, "Stickies")) == []
    assert brain._app_tips(None) == []


SEND_APPS = (
    "Mail",
    "Messages",
    "Slack",
    "Microsoft Outlook",
    "WhatsApp",
    "Discord",
    "Telegram",
    "Safari",
    "Google Chrome",
)


def test_the_title_newline_never_reaches_a_send_app():
    # The note's type line ends in \n, a Return. It is given only while the
    # table is Notes' own: never in an app where a Return can send, even for
    # a task that names a note and a table that looks like Notes' rows.
    for app in SEND_APPS:
        brain, *_ = make([])
        brain.task = TASK
        assert brain._app_tips(table(NOTES_ROWS, app)) == [], app
        brain.task = "send Bob a note called Headline"
        assert brain._app_tips(table(NOTES_ROWS, app)) == [], app
        assert notes_title.tip(TASK, table(NOTES_ROWS, app), []) is None, app
    for near in ("Notes Mail", "Mail Notes", "notes.app helper", ""):
        assert notes_title.tip(TASK, table(NOTES_ROWS, near), []) is None, near
    assert notes_title.tip(TASK, table(NOTES_ROWS, "notes.app"), []) is not None, "Notes itself"


def test_a_note_that_raises_is_skipped(monkeypatch):
    def boom(task, table, lines):
        raise RuntimeError("bug")

    monkeypatch.setattr(notes_title, "tip", boom)
    assert tips.due(TASK, table(NOTES_ROWS, "Notes"), [], set()) == []


def test_the_note_names_no_send_return_or_delete():
    # Planner text only; the gate never reads it. Its words name no Return
    # key, send or delete; the one Return is the \n of the title's type
    # line, given only in Notes (test above).
    text = notes_title.NOTE.lower()
    for word in ("return", "send", "delete", "enter"):
        assert word not in text
