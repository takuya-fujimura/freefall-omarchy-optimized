"""Text sent to the planner never names the Escape key, not even as a warning:
a planner told about Escape presses it, and Escape throws a new Calendar event
away. Code that handles the key itself is not text and is not checked here."""

import re

import pytest
from test_open_in_front_and_reload import run

from freefall.brain import done_proof, done_state, loop, setting_value, table_proof
from freefall.server import dispatch

ESCAPE_WORD = re.compile(r"(?i)(?<![a-z])esc(?:ape)?(?![a-z])")
# The one exception: Finder's rename refusal fires only while a name field is
# open, where Escape cancels a wrong name and no new event can be lost.
ALLOWED = {(dispatch, "FINDER_RENAME_CLIP")}


def module_texts(module):
    """Every module-level string: the notes, refusals and feedback the planner reads."""
    return {name: value for name, value in vars(module).items() if isinstance(value, str) and not name.startswith("__")}


@pytest.mark.parametrize("module", [loop, done_proof, done_state, setting_value, table_proof, dispatch])
def test_no_planner_note_or_refusal_names_escape(module):
    named = {
        name: text
        for name, text in module_texts(module).items()
        if ESCAPE_WORD.search(text) and (module, name) not in ALLOWED
    }
    assert named == {}, named


def test_the_finder_rename_refusal_keeps_escape():
    assert "Press escape" in dispatch.FINDER_RENAME_CLIP


def test_the_notes_that_named_escape_say_what_to_click():
    assert "click outside the menu to close it" in loop.MENU_OPENER_AGAIN
    assert "click in the document first" in loop.HELP_SEARCH_NOTE
    assert "click an empty part of the calendar" in loop.QUICK_EVENT_REFUSED


def test_the_corner_click_refusal_names_no_escape(monkeypatch):
    _, _, seen = run(monkeypatch, [["click 0 0", "press #3"], ['done "x"']], app="System Settings")
    note = seen[1][1]
    assert "the top-left corner of the screen is not a target" in note
    assert "press its close button" in note and not ESCAPE_WORD.search(note)
