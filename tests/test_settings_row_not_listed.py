"""real-046 (test runs, "set the volume to 50%"): System Settings
listed its sidebar only down to Notifications; Sound was out of view.
open "Sound" got the pane hint with no row, press "Sound" waited 6 s and
failed four times, scrolls landed outside the sidebar, and the search
field was typed into on the last turn only. With System Settings in front
and no row of the pane's name, open says the pane has no row in the list
and to type the name into the search field (its #N when listed); a press
by name gets the same note (tests/test_named_press.py). Rows are
from a test run's turn 3 table.

No TCP, model or OS input: the session's command requests are stubbed.
"""

import pytest

from freefall import named_press
from freefall.brain import loop
from test_open_in_front_and_reload import run


def el(role, title="", value=None, x=10):
    e = {"role": role, "title": title, "x": x, "y": 10, "w": 8, "h": 8}
    if value is not None:
        e["value"] = value
    return e


SIDEBAR = {
    1: el("AXSearchField", "Search", x=10),
    9: el("AXButton", "Language & Region", x=20),
    24: el("AXStaticText", "com.apple.systempreferences.GeneralSettings", "General", x=30),
    33: el("AXStaticText", "com.apple.Notifications-Settings.extension", "Notifications", x=40),
}


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(named_press, "NAMED_WAIT_S", 0.3)


MISSING = loop.SETTINGS_PANE_UNLISTED.format(name="Sound", field=" (#1)")


def test_open_of_a_pane_out_of_view_names_the_search_field(monkeypatch):
    turns = [['open "Sound"'], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, app="System Settings", els=SIDEBAR, errors={'open "Sound"': "open_not_found"})
    assert loop.SETTINGS_PANE_HINT.format(name="Sound", row="") + " " + MISSING in seen[1][1]


def test_no_out_of_view_note_when_the_row_is_listed_or_elsewhere(monkeypatch):
    listed = {**SIDEBAR, 34: el("AXStaticText", "com.apple.Sound-Settings.extension", "Sound", x=50)}
    turns = [['open "Sound"'], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, app="System Settings", els=listed, errors={'open "Sound"': "open_not_found"})
    assert loop.SETTINGS_PANE_HINT.format(name="Sound", row=" (#34 in this list)") in seen[1][1]
    assert "has no row in the element list" not in seen[1][1]
    _, _, seen = run(monkeypatch, turns, app="Finder", els=SIDEBAR, errors={'open "Sound"': "open_not_found"})
    assert "has no row in the element list" not in seen[1][1], "only with System Settings in front"
    turns = [['press "Pancakes"'], ['done "x"']]
    _, _, seen = run(monkeypatch, turns, app="System Settings", els=SIDEBAR)
    assert "has no row in the element list" not in seen[1][1], "not a pane"


def test_the_note_names_no_return_send_or_delete():
    for word in ("return", "send", "delete"):
        assert word not in loop.SETTINGS_PANE_UNLISTED.lower()


def test_a_pressed_text_row_in_settings_names_a_click_on_its_centre(monkeypatch):
    # real-046 (two test runs): press #30 on the Sound row listed as
    # text did nothing; a click on its centre opened the pane.
    rows = {**SIDEBAR, 30: el("AXStaticText", "com.apple.Sound-Settings.extension", "Sound", x=50)}
    turns = [["press #30"], ['done "x"']]
    _, lines, seen = run(monkeypatch, turns, app="System Settings", els=rows, moving=True, fresh_table=True)
    assert "press #30" in lines
    assert loop.SETTINGS_TEXT_ROW_CLICK.format(x=54, y=14) in seen[1][1]
    _, _, seen = run(monkeypatch, [["press #30"], ['done "x"']], app="Finder", els=rows, moving=True, fresh_table=True)
    assert "which is text, not a control" in seen[1][1]
    assert "opens with a click on it" not in seen[1][1], "only in System Settings"
