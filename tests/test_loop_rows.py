"""Loops the guards missed, one rule each (Drive, macOS).

- An open "Music" that showed the home folder, not the app, tells
  the model to write open "Music.app", once per name per task.
- Cmd+S while this turn's table shows the Save sheet open is not run; the
  model is told the sheet is open and where its name field and Save button
  are. The lines after it run (they were planned for that sheet).
- Finder's Cmd+Shift+N while an untitled folder is listed is not run; the
  model is told to rename that folder. The rest of the reply is refused (it
  was planned for a new folder's name field).
- An `open "Name"` the client did not find, when the home folder has a
  folder of that name, tells the model its ~/ path, only in a local session
  (no app client: the brain runs on the machine it acts on).
- Turns in a row that only zoom in (inspect) and run no acting line: after
  3 the model is told to act on what it read (or answer and write done, or
  scroll or search instead of zooming the same area), again after 5. Never
  skipped.
- An `open "Name"` the client did not find that names a System Settings
  pane (open "Sound") says it is a pane, and names its sidebar row when the
  table lists it.
- An inspect over table rows whose text the prompt cut short (60 characters)
  also gives their whole text, so a line cut off at the screen's edge is read.
- The first `copy X Y W H` of a task tells the model it copied a picture,
  not text.
- A `type #N` into Calendar's quick event field that holds a length ("for
  30 minutes") is not run, nor the rest of the reply: the field keeps the
  length in the event title. The model is told to type title, day and time.
  A bare `type` is judged the same when the reply's last `#N` line pressed
  or focused that field, or before any line the table marks it focused.
- A turn of only element presses after which the element table is the same
  gets a note (text rows: not a control; others: check it did what it
  meant). Never skipped: a press that moves a caret leaves the table as it
  was.

No TCP, model or OS input: the session's command requests are stubbed.
"""

from types import SimpleNamespace

import pytest

from freefall.brain import loop
from freefall.commands import parse_line
from test_open_in_front_and_reload import run


def el(role, title="", value=None, layer=None, x=10):
    e = {"role": role, "title": title, "x": x, "y": 10, "w": 8, "h": 8}
    if value is not None:
        e["value"] = value
    if layer:
        e["layer"] = layer
    return e


SHEET = {
    1: el("AXTextField", "saveAsNameTextField", "Untitled", "sheet", 10),
    6: el("AXButton", "Cancel", layer="sheet", x=20),
    7: el("AXButton", "Save", layer="sheet", x=30),
    9: el("AXTextArea", "document", x=40),
}
FOLDER = {
    13: el("AXTextField", value="untitled folder", x=10),
    14: el("AXTextField", value="b.pdf", x=20),
    15: el("AXTextField", value="a.pdf", x=30),
}


def test_cmd_s_with_the_save_sheet_open_is_not_run_and_the_sheet_is_named(monkeypatch):
    turns = [["press cmd+s", 'type #1 "meeting"', "press #7"], ['done "saved"']]
    _, lines, seen = run(monkeypatch, turns, app="TextEdit", els=SHEET)
    assert "press cmd+s" not in lines
    assert 'type #1 "meeting"' in lines and "press #7" in lines  # planned for the open sheet: they run
    assert loop.SAVE_SHEET_OPEN.format(line="press cmd+s", where="its name field is #1, Save is #7") in seen[1][1]


def test_cmd_s_without_a_save_sheet_runs(monkeypatch):
    _, lines, seen = run(monkeypatch, [["press cmd+s"], ['done "saved"']], app="TextEdit", els={9: SHEET[9]})
    assert "press cmd+s" in lines and "Save sheet is already open" not in seen[1][1]


def test_cmd_s_after_another_line_ran_is_not_judged_by_the_old_table(monkeypatch):
    # A line before it may have closed the sheet: the turn's table is old.
    _, lines, _ = run(monkeypatch, [["press #6", "press cmd+s"], ['done "saved"']], app="TextEdit", els=SHEET)
    assert lines == ["press #6", "press cmd+s"]


def test_cmd_s_after_a_skipped_open_of_the_app_in_front_is_still_judged(monkeypatch):
    # The recorded loop: open "TextEdit" (skipped, in front), then Cmd+S.
    turns = [['open "TextEdit"', "press cmd+s"], ['done "saved"']]
    _, lines, seen = run(monkeypatch, turns, app="TextEdit", els=SHEET)
    assert lines == [] and "Save sheet is already open" in seen[1][1]


def test_finder_new_folder_with_an_untitled_folder_listed_is_not_run(monkeypatch):
    turns = [["press cmd+shift+n", 'type "PDFs"', "press return"], ['done "made"']]
    _, lines, seen = run(monkeypatch, turns, app="Finder", els=FOLDER)
    assert lines == []  # the name and Return were planned for a new folder: refused too
    assert loop.NEW_FOLDER_SHOWN.format(line="press cmd+shift+n", name="untitled folder", where="#13") in seen[1][1]


@pytest.mark.parametrize(
    "app, els",
    [
        ("Finder", {14: FOLDER[14], 15: FOLDER[15]}),  # no untitled folder
        ("TextEdit", FOLDER),  # not Finder: Cmd+Shift+N is another command there
    ],
)
def test_other_new_folder_presses_run(monkeypatch, app, els):
    _, lines, _ = run(monkeypatch, [["press cmd+shift+n"], ['done "made"']], app=app, els=els)
    assert "press cmd+shift+n" in lines


def test_background_never_judges_keys_by_the_table(monkeypatch):
    _, lines, _ = run(monkeypatch, [["press cmd+s"], ['done "saved"']], app="TextEdit", els=SHEET, mode="background")
    assert "press cmd+s" in lines


def test_an_open_not_found_names_the_home_folder_path_in_a_local_session(monkeypatch, tmp_path):
    (tmp_path / "Projects").mkdir()
    monkeypatch.setattr(loop.Path, "home", classmethod(lambda cls: tmp_path))
    turns = [['open "Projects"'], ['done "opened"']]
    _, _, seen = run(monkeypatch, turns, errors={'open "Projects"': "open_not_found"}, local=True)
    assert loop.HOME_FOLDER_HINT.format(name="Projects") in seen[1][1]


def test_no_home_hint_with_an_app_client(monkeypatch, tmp_path):
    # The brain may run on another host than the client: its home folder is
    # the wrong one, and its folder names are not the user's to see.
    (tmp_path / "Projects").mkdir()
    monkeypatch.setattr(loop.Path, "home", classmethod(lambda cls: tmp_path))
    turns = [['open "Projects"'], ['done "opened"']]
    _, _, seen = run(monkeypatch, turns, errors={'open "Projects"': "open_not_found"})
    assert "in your home folder" not in seen[1][1]


@pytest.mark.parametrize("name", ["Nothing Here", "~/Projects", "https://example.com"])
def test_no_home_hint_without_such_a_folder_or_for_a_path(monkeypatch, tmp_path, name):
    (tmp_path / "Projects").mkdir()
    monkeypatch.setattr(loop.Path, "home", classmethod(lambda cls: tmp_path))
    errors = {f'open "{name}"': "open_not_found"}
    _, _, seen = run(monkeypatch, [[f'open "{name}"'], ['done "x"']], errors=errors, local=True)
    assert "in your home folder" not in seen[1][1]


def test_pressing_text_that_changes_nothing_on_a_moving_page_is_told(monkeypatch):
    els = {4: el("AXStaticText", "bug Popular", x=10), 5: el("AXCheckBox", "bug", x=20), 6: el("AXButton", "x", x=30)}
    _, lines, seen = run(
        monkeypatch, [["press #4"], ['done "x"']], app="Safari", els=els, moving=True, fresh_table=True
    )
    assert lines == ["press #4"]  # told, never skipped
    assert "which is text, not a control, and the element list did not change" in seen[1][1]


def test_a_control_press_that_changes_nothing_is_told_to_check(monkeypatch):
    els = {4: el("AXButton", "Labels", x=10), 5: el("AXCheckBox", "bug", x=20), 6: el("AXButton", "x", x=30)}
    _, _, seen = run(monkeypatch, [["press #4"], ['done "x"']], app="Safari", els=els, moving=True, fresh_table=True)
    assert '#4 button "Labels" was pressed and left the element list as it was' in seen[1][1]


def test_a_press_on_a_still_screen_gets_no_extra_note(monkeypatch):
    # No frame moved: the no-progress guards speak there, not this note.
    els = {4: el("AXStaticText", "bug Popular", x=10), 5: el("AXCheckBox", "bug", x=20), 6: el("AXButton", "x", x=30)}
    _, _, seen = run(monkeypatch, [["press #4"], ['done "x"']], app="Safari", els=els)
    assert "the element list did not change" not in seen[1][1]


def test_three_inspect_only_turns_get_the_act_on_what_you_read_note(monkeypatch):
    turns = [["inspect 10 10 40 40"], ["inspect 10 20 40 40"], ["inspect 10 10 40 40", 'say "checking"']] * 3
    result, lines, seen = run(monkeypatch, turns, max_turns=6)
    note = loop.INSPECT_NOTE.format(n=3, keys="cmd+f")
    assert all(note not in s[1] for s in seen[:3]) and note in seen[3][1]
    assert loop.INSPECT_AGAIN.format(n=5) in seen[5][1]
    assert sum(s[1].count("You zoomed in") for s in seen) == 2  # once at 3, once at 5
    assert len([ln for ln in lines if ln.startswith("inspect ")]) == 6  # every inspect ran: never skipped


def test_an_acting_line_starts_the_inspect_count_over(monkeypatch):
    turns = [
        ["inspect 10 10 40 40"],
        ["inspect 10 10 40 40"],
        ["press #3"],
        ["inspect 10 10 40 40"],
        ["inspect 1 1 9 9"],
    ]
    els = {3: el("AXButton", "Next", x=10), 5: el("AXButton", "Back", x=20), 7: el("AXButton", "x", x=30)}
    _, _, seen = run(monkeypatch, turns, els=els, max_turns=5)
    assert all("You zoomed in" not in s[1] for s in seen)


def test_the_first_copy_says_it_copied_a_picture_not_text(monkeypatch):
    turns = [["copy 10 10 40 20"], ["copy 10 30 40 20"], ['done "x"']]
    _, lines, seen = run(monkeypatch, turns)
    assert lines[:2] == ["copy 10 10 40 20", "copy 10 30 40 20"]  # never refused
    note = loop.COPY_IS_PICTURE.format(line="copy 10 10 40 20", keys="cmd+c")
    assert note in seen[1][1] and "put a picture" not in seen[2][1]  # once per task


def test_an_open_of_a_settings_pane_not_found_says_it_is_a_pane(monkeypatch):
    els = {
        12: el("AXStaticText", "com.apple.Sound-Settings.extension", "Sound", x=10),
        13: el("AXStaticText", "com.apple.Focus-Settings.extension", "Focus", x=20),
        14: el("AXButton", "x", x=30),
    }
    turns = [['open "Sound"'], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, app="System Settings", els=els, errors={'open "Sound"': "open_not_found"})
    assert loop.SETTINGS_PANE_HINT.format(name="Sound", row=" (#12 in this list)") in seen[1][1]


def test_a_pane_hint_without_the_row_when_the_table_does_not_list_it(monkeypatch):
    turns = [['open "Bluetooth"'], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, app="Finder", errors={'open "Bluetooth"': "open_not_found"})
    assert loop.SETTINGS_PANE_HINT.format(name="Bluetooth", row="") in seen[1][1]


def test_no_pane_hint_for_a_name_that_is_not_a_pane(monkeypatch):
    turns = [['open "Pancakes"'], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, errors={'open "Pancakes"': "open_not_found"})
    assert "pane of System Settings" not in seen[1][1]


LONG = "Refunds: once the parcel is back with us, your refund code is R-4417. Keep it for support."


def test_an_inspect_over_a_cut_row_gives_its_whole_text(monkeypatch):
    els = {
        29: el("AXStaticText", value=LONG, x=10),
        30: el("AXStaticText", value="Help", x=60),
        31: el("AXButton", "x", x=90),
    }
    _, _, seen = run(monkeypatch, [["inspect 0 0 40 40"], ['done "x"']], app="Safari", els=els)
    assert f'#29 "{LONG}"' in seen[1][1] or LONG in seen[1][1]
    assert "R-4417" in seen[1][1]
    assert '#30 "Help"' not in seen[1][1]  # short rows are already whole in the list


def test_an_inspect_elsewhere_adds_no_row_text(monkeypatch):
    els = {
        29: el("AXStaticText", value=LONG, x=10),
        30: el("AXStaticText", value="Help", x=60),
        31: el("AXButton", "x", x=90),
    }
    _, _, seen = run(monkeypatch, [["inspect 50 50 40 40"], ['done "x"']], app="Safari", els=els)
    assert "R-4417" not in seen[1][1]


QUICK = {
    1: {**el("AXTextField", value="", x=10), "id": "QuickEventCell", "label": "New Quick Event"},
    2: el("AXButton", "Add Event", x=40),
}


@pytest.mark.parametrize(
    "text, length, example",
    [
        (
            "Coffee with Sam tomorrow at 11 for 30 minutes on Home",
            "for 30 minutes",
            "Coffee with Sam tomorrow at 11 on Home",
        ),
        ("Gym at 7am for an hour", "for an hour", "Gym at 7am"),
        ("Call Bob Friday 3pm for 45 min", "for 45 min", "Call Bob Friday 3pm"),
        ("Review Monday 9am for 1 hour 30 minutes", "for 1 hour 30 minutes", "Review Monday 9am"),
    ],
)
def test_a_length_typed_into_the_quick_event_field_is_not_run(monkeypatch, text, length, example):
    turns = [["focus #1", f'type #1 "{text}"', "press return"], ['done "added"']]
    _, lines, seen = run(monkeypatch, turns, app="Calendar", els=QUICK)
    assert lines == ["focus #1"]  # the type and its Return are refused
    line = f'type #1 "{text}"'
    assert loop.QUICK_EVENT_REFUSED.format(line=line, length=length, example=example) in seen[1][1]


@pytest.mark.parametrize(
    "text, els",
    [
        ("Coffee with Sam tomorrow at 11", QUICK),  # no length
        ("Coffee for 30 minutes", {1: el("AXTextField", value="", x=10)}),  # another field
        ("Dinner for two at 8pm", QUICK),  # "for two" is not a length
    ],
)
def test_other_quick_event_and_field_types_run(monkeypatch, text, els):
    _, lines, _ = run(monkeypatch, [[f'type #1 "{text}"'], ['done "added"']], app="Calendar", els=els)
    assert lines == [f'type #1 "{text}"']


FOLDER_OPEN = {"open": "folder", "via": "workspace"}


def test_an_open_of_music_that_showed_the_folder_says_how_to_open_the_app(monkeypatch):
    turns = [['open "Music"'], ['open "Music"'], ['done "playing"']]
    obs = {'open "Music"': FOLDER_OPEN}
    _, _, seen = run(monkeypatch, turns, app="Finder", observed=obs)
    note = loop.FOLDER_NOT_APP.format(line='open "Music"', name="Music")
    assert note in seen[1][1]
    assert 'write open "Music.app"' in seen[1][1]
    assert 'write open "Music.app"' not in seen[2][1]  # once per name per task


@pytest.mark.parametrize(
    "line, obs",
    [
        ('open "Music"', {"open": "app", "via": "workspace"}),  # the app opened
        ('open "Downloads"', FOLDER_OPEN),  # a folder that is no app's name
        ('open "~/Music"', FOLDER_OPEN),  # a path: the folder was meant
        ('open "Home"', FOLDER_OPEN),  # open "home" means the home folder
    ],
)
def test_other_opens_get_no_folder_note(monkeypatch, line, obs):
    _, _, seen = run(monkeypatch, [[line], ['done "x"']], app="Finder", observed={line: obs})
    assert '.app"' not in seen[1][1]


CAL_POPUP = {
    23: {**el("AXPopUpButton", "calendar-button", value="Home", x=10), "id": "calendar-button"},
    24: el("AXTextField", "New Event", value="Coffee with Sam", x=40),
}


def test_a_popup_press_that_shows_no_menu_names_its_value(monkeypatch):
    # A test run: the calendar popup, already Home, pressed four turns running.
    turns = [["press #23"], ["press #23"], ['done "added"']]
    _, lines, seen = run(monkeypatch, turns, app="Calendar", els=CAL_POPUP)
    assert lines[0] == "press #23"  # a note only: the press runs
    assert ' was pressed and showed no menu in the element list, and it reads "Home"' in seen[1][1]
    assert 'it reads "Home"' not in seen[2][1]  # once per line and task


def test_a_popup_press_that_opened_a_menu_gets_no_popup_note(monkeypatch):
    els = {**CAL_POPUP, 30: el("AXMenuItem", "Work", layer="menu", x=70)}
    _, _, seen = run(monkeypatch, [["press #23"], ['done "x"']], app="Calendar", els=els)
    assert "showed no menu" not in seen[1][1]


def test_a_button_press_gets_no_popup_note(monkeypatch):
    els = {2: el("AXButton", "Add Event", x=10)}
    _, _, seen = run(monkeypatch, [["press #2"], ['done "x"']], app="Calendar", els=els)
    assert "showed no menu" not in seen[1][1]


def test_the_quick_event_note_says_to_save_and_never_names_escape():
    # macOS 26.6.2: a new event is not saved while its popover is open; a
    # click outside saves it, Return in its title only sometimes (calendar-002
    # and real-237: two Returns each), Escape throws it away. Planner text
    # never names Escape, not even as a warning.
    note = loop.QUICK_EVENT_REFUSED
    # calendar-002: told only to click outside, the model typed the
    # right text and never pressed Return; the Quick Event field creates the
    # event only on Return. The click is for the event's popover after that.
    assert "Then press Return in the Quick Event field: that creates the event" in note
    assert "If the event's popover then stays open, click an empty part of the calendar" in note
    assert "escape" not in note.casefold() and "Check the event in the calendar view, then write done" in note
    # calendar-002: told to set the end time, the model spent its turns on the
    # date controls. Quick Event reads a time range (calendar-002 made
    # 11:00 to 11:30), so a length goes in as a range, not the end time field.
    for text in (note, loop.QUICK_EVENT_NOTE):
        assert '"11am to 11:30am"' in text and "Quick Event reads" in text
        assert "hour long" not in text and "escape" not in text.casefold()
    assert "press Return in that field" in loop.QUICK_EVENT_NOTE


# calendar-002, turn 3: the Quick Event made the right event and its
# popover was open (Event / Reminder switch) when the reply pressed a key that
# closed it unsaved, then wrote done.
NEW_EVENT = {
    1: {**el("AXRadioButton", value="1", x=10), "label": "Event", "layer": "popover"},
    2: {**el("AXRadioButton", value="0", x=20), "label": "Reminder", "layer": "popover"},
    3: {**el("AXTextField", value="Coffee with Sam", x=30), "placeholder": "New Event", "layer": "popover"},
    4: el("AXButton", "Add Event", x=40),
}


def test_a_key_that_would_close_the_new_event_unsaved_is_not_pressed(monkeypatch):
    turns = [["press esc", 'done "added"'], ['done "added"']]
    _, lines, seen = run(monkeypatch, turns, app="Calendar", els=NEW_EVENT, task=COFFEE_TASK)
    assert "press esc" not in lines
    assert loop.NEW_EVENT_KEY_REFUSED in seen[1][1]
    assert "escape" not in loop.NEW_EVENT_KEY_REFUSED.casefold()
    assert "click an empty part of the calendar to save it" in loop.NEW_EVENT_KEY_REFUSED


@pytest.mark.parametrize(
    "app, els",
    [
        ("Calendar", {4: NEW_EVENT[4]}),  # no new event popover: the key runs
        ("Notes", NEW_EVENT),  # another app
    ],
)
def test_the_key_runs_without_a_new_event_popover(monkeypatch, app, els):
    _, lines, _ = run(monkeypatch, [["press esc"], ['done "x"']], app=app, els=els, task=COFFEE_TASK)
    assert lines == ["press esc"]


# The new event popover expanded by a press on its date button: no Event /
# Reminder switch, the title field and the All-day checkbox in the open popover.
EXPANDED_EVENT = {
    3: {**el("AXTextField", value="Coffee with Sam", x=30), "placeholder": "New Event", "layer": "popover"},
    5: {**el("AXCheckBox", value="0", x=50), "id": "allday-checkbox", "layer": "popover"},
    6: {**el("AXPopUpButton", value="Home", x=60), "id": "calendar-button", "layer": "popover"},
    4: el("AXButton", "Add Event", x=40),
}


def test_the_key_is_not_pressed_on_the_expanded_new_event_popover(monkeypatch):
    turns = [["press esc", 'done "added"'], ['done "added"']]
    _, lines, seen = run(monkeypatch, turns, app="Calendar", els=EXPANDED_EVENT, task=COFFEE_TASK)
    assert "press esc" not in lines
    assert loop.NEW_EVENT_KEY_REFUSED in seen[1][1]


def test_the_key_runs_once_the_expanded_popover_is_closed(monkeypatch):
    closed = {n: {k: v for k, v in r.items() if k != "layer"} for n, r in EXPANDED_EVENT.items()}
    _, lines, _ = run(monkeypatch, [["press esc"], ['done "x"']], app="Calendar", els=closed, task=COFFEE_TASK)
    assert lines == ["press esc"]


def test_a_done_after_a_key_closed_a_popover_opened_in_the_same_reply_is_refused(monkeypatch):
    # The popover opened after the table was read (type, Return, then the key):
    # the key runs, and the done after it is refused (done_state).
    from freefall.brain import done_state

    b = loop.Brain.__new__(loop.Brain)
    b.cfg = SimpleNamespace(dry_run=False, platform="macos")
    b.table = type("T", (), {"elements": {4: NEW_EVENT[4]}, "app": "Calendar"})()
    b.elements = None
    b._turn_event_input = False
    b._event_closed_by_key = False
    logs = []
    b._log = lambda kind, **kw: logs.append((kind, kw))
    b.task = COFFEE_TASK
    for text in ('type "Coffee with Sam tomorrow 11am to 11:30am"', "press return"):
        assert b._calendar_escape(parse_line(text)) is None
    assert b._calendar_escape(parse_line("press esc")) is None  # nothing listed to refuse on
    assert b._event_closed_by_key is True
    assert done_state.unconfirmed(b) == done_state.EVENT_CLOSED_UNSAVED
    note = done_state.feedback(done_state.EVENT_CLOSED_UNSAVED)
    assert "escape" not in note.casefold() and "clicking an empty part of the calendar" in note
    # A line run after the key (the event made again) clears it.
    b._calendar_escape(parse_line("click 300 300"))
    assert b._event_closed_by_key is False
    # A key with no type or Return before it in the reply marks nothing.
    b._turn_event_input = False
    b._calendar_escape(parse_line("press esc"))
    assert b._event_closed_by_key is False


def test_a_past_tasks_key_refuses_no_done_in_the_next_run(monkeypatch):
    # The mark is per run: a Brain that ran a task whose key closed an event
    # popover takes the next task's first done as any other.
    turns = [['done "added"']]
    els = {4: NEW_EVENT[4]}
    result, _, seen = run(monkeypatch, turns, app="Calendar", els=els, task=COFFEE_TASK)
    assert result.status == "done"
    from test_named_press import make, table
    from test_named_press import el as nel

    brain, _, _ = make(['done "added"\n'], table(nel(1, "Add Event")))
    brain._event_closed_by_key = True  # left from an earlier task on this Brain
    import asyncio

    again = asyncio.run(brain.run(COFFEE_TASK))
    assert again.status == "done" and brain._event_closed_by_key is False


COFFEE_QE = "Coffee with Sam tomorrow at 11 am for 30 minutes"


@pytest.mark.parametrize("target", ["press #1", "focus #1"])
def test_a_bare_type_into_the_quick_event_field_just_pressed_is_not_run(monkeypatch, target):
    # calendar-002: press #3 on the field, then a bare type with the length,
    # then Return: the event became "Coffee with Sam for 30 minutes".
    turns = [[target, f'type "{COFFEE_QE}"', "press return"], ['done "added"']]
    _, lines, seen = run(monkeypatch, turns, app="Calendar", els=QUICK)
    assert lines == [target]  # the type and its Return are refused
    note = loop.QUICK_EVENT_REFUSED.format(
        line=f'type "{COFFEE_QE}"', length="for 30 minutes", example="Coffee with Sam tomorrow at 11 am"
    )
    assert note in seen[1][1]


COFFEE_TASK = "Add Coffee with Sam tomorrow at 11 am for 30 minutes to my Home calendar"


def test_the_quick_event_note_comes_once_before_the_first_type(monkeypatch):
    # calendar-002: the length refusal cost the first turn in all three
    # calendar-002 runs. The note comes with the first table that lists the field.
    turns = [["press #2"], ["press #2"], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, app="Calendar", els=QUICK, task=COFFEE_TASK)
    note = loop.QUICK_EVENT_NOTE.format(length="for 30 minutes")
    assert note in seen[0][1] and note not in seen[1][1]  # once per task
    assert "escape" not in note.casefold()


@pytest.mark.parametrize(
    "task, app, els",
    [
        ("Add Coffee with Sam tomorrow at 11 am to my Home calendar", "Calendar", QUICK),  # no length
        (COFFEE_TASK, "Calendar", {2: QUICK[2]}),  # no Quick Event field listed
        (COFFEE_TASK, "Notes", QUICK),  # not Calendar
    ],
)
def test_no_quick_event_note_otherwise(monkeypatch, task, app, els):
    _, _, seen = run(monkeypatch, [['done "x"']], app=app, els=els, task=task)
    assert "Quick Event field reads the day" not in seen[0][1]


class _Table:
    elements = QUICK

    def get(self, n):
        return QUICK.get(n)


def _guard(monkeypatch, lines, focus_row=None, dry_run=False):
    """The quick event guard's answer for each line, as _dispatch runs them in
    order (a line it refuses ends the reply, as there)."""
    b = loop.Brain.__new__(loop.Brain)
    b.cfg = SimpleNamespace(dry_run=dry_run, platform="macos")
    b._turn_field, b._turn_field_set = None, False
    b.table = _Table()
    monkeypatch.setattr(loop.Brain, "_focus_row", lambda self, table: focus_row)
    out = []
    for text in lines:
        cmd = parse_line(text, width=1280, height=800, elements=_Table())
        why = b._quick_event_length(cmd)
        out.append(why)
        if why is not None:
            break
        b._note_typing_target(cmd)
    return out


@pytest.mark.parametrize(
    "turn",
    [
        ["press #1", "click 300 300", f'type "{COFFEE_QE}"'],  # a click may have moved focus: unknown
        ["press #1", "press tab", f'type "{COFFEE_QE}"'],  # a key moved focus
        ["press #2", f'type "{COFFEE_QE}"'],  # the Add Event button, not the field
        [f'type "{COFFEE_QE}"'],  # nothing pressed, no focus mark: unknown, never guessed
        ["press #1", 'type "Coffee with Sam tomorrow at 11 am"'],  # no length
    ],
)
def test_other_bare_types_pass_the_guard(monkeypatch, turn):
    assert _guard(monkeypatch, turn) == [None] * len(turn)


def test_a_bare_type_after_typing_into_the_field_is_still_judged(monkeypatch):
    turn = ["focus #1", 'type "Coffee with Sam"', 'type " tomorrow at 11 am for 30 minutes"']
    assert _guard(monkeypatch, turn)[:2] == [None, None] and _guard(monkeypatch, turn)[2] is not None


def test_the_typing_target_comes_from_the_focus_mark_before_any_line(monkeypatch):
    # calendar-002: the table marked the Quick Event field "(keyboard focus)".
    assert _guard(monkeypatch, [f'type "{COFFEE_QE}"'], focus_row=1)[0] is not None
    # Once a line moved focus, the mark is old: the button press leaves it unknown.
    assert _guard(monkeypatch, ["press #2", f'type "{COFFEE_QE}"'], focus_row=1) == [None, None]
    # Dry run judges nothing.
    assert _guard(monkeypatch, [f'type "{COFFEE_QE}"'], focus_row=1, dry_run=True) == [None]


def test_no_note_before_a_table_read_after_the_press(monkeypatch):
    # mail-004: the note ran on the table from before the Send
    # press, whose window closed, and the planner said nothing was sent.
    els = {4: el("AXButton", "Labels", x=10), 5: el("AXCheckBox", "bug", x=20), 6: el("AXButton", "x", x=30)}
    _, _, seen = run(monkeypatch, [["press #4"], ['done "x"']], app="Safari", els=els, moving=True)
    assert "left the element list as it was" not in seen[1][1]
