"""A done while an app menu is still open is sent back, and an early done is
refused (done_proof.menu_open).

Set g notes-002 p3: "Make a new note called Gift ideas that says 'a scarf
for mum'". The run pressed View Options (a menu button), so Notes' menu
opened; it then pressed the note's text area behind the menu and typed the
note. step_done took the done on the next frame with the menu still open, and
the check found no such note. Two passing Finder runs pressed "Duplicate" in
an open context menu as their last line: that runs the item, and it is not
judged. The rows follow those runs' tables.

No model, screen or input.
"""

from freefall.brain import done_proof as dp
from freefall.brain.table_proof import Ran

TASK = "Make a new note called Gift ideas that says 'a scarf for mum'"
MENU = [
    {"role": "AXMenuItem", "x": 689, "y": 272, "w": 160, "h": 20, "label": "View Attachments", "layer": "menu"},
    {"role": "AXMenuItem", "x": 689, "y": 229, "w": 160, "h": 20, "label": "Sort By", "layer": "menu"},
]
NOTES = [
    {"role": "AXTextArea", "x": 860, "y": 453, "w": 392, "h": 458, "value": "Gift ideas\na scarf for mum"},
    {"role": "AXCell", "x": 412, "y": 226, "w": 220, "h": 50, "id": "ICMNoteListCell"},
    {"role": "AXStaticText", "x": 428, "y": 219, "w": 150, "h": 16, "id": "_NS:44", "value": "Gift ideas"},
]
VIEW_OPTIONS = {"role": "AXMenuButton", "x": 623, "y": 169, "w": 30, "h": 30, "label": "View Options"}
TEXT_AREA = {"role": "AXTextArea", "x": 860, "y": 453, "w": 392, "h": 458}


def lines(*last):
    return [
        Ran(turn=1, verb="el_press", ok=True, asked=False, element={"role": "AXButton", "label": "New Note"}),
        Ran(turn=4, verb="el_press", ok=True, asked=False, element=VIEW_OPTIONS),
        *last,
    ]


TYPED = (
    Ran(turn=5, verb="el_press", ok=True, asked=False, element=TEXT_AREA),
    Ran(turn=5, verb="el_type", ok=True, asked=False, element=TEXT_AREA, text="Gift ideas\na scarf for mum"),
)


def test_a_done_with_the_menu_still_open_goes_back():
    assert dp.menu_open(lines(*TYPED), [*MENU, *NOTES]) == dp.MENU_OPEN
    assert "escape" not in dp.MENU_OPEN.casefold()
    # The early check (step_done) and the written one both ask it.
    assert dp.written_done_check(TASK, lines(*TYPED), [*MENU, *NOTES], NOTES, early=True) == dp.MENU_OPEN
    assert dp.written_done_check(TASK, lines(*TYPED), [*MENU, *NOTES], NOTES) == dp.MENU_OPEN


def test_the_menu_closed_or_its_item_pressed_last_stands():
    # The menu closed before the done: not judged.
    assert dp.menu_open(lines(*TYPED), NOTES) is None
    assert dp.written_done_check(TASK, lines(*TYPED), NOTES, NOTES, early=True) is None
    # The last line pressed an item of the open menu (Finder's "Duplicate"):
    # it runs the item, so the done is not judged, even with a menu read.
    duplicate = {"role": "AXMenuItem", "label": "Duplicate", "layer": "menu"}
    pressed = Ran(turn=9, verb="el_press", ok=True, asked=False, element=duplicate)
    assert dp.menu_open(lines(pressed), MENU) is None
    # A popover, sheet or dialog is not a menu.
    popover = [{**r, "layer": "popover"} for r in MENU]
    assert dp.menu_open(lines(*TYPED), popover) is None
    # No table: nothing to judge.
    assert dp.menu_open(lines(*TYPED), None) is None


FILE_MENU = [
    {"role": "AXMenuItem", "x": 120, "y": 40, "w": 200, "h": 20, "label": "New Note", "layer": "menu"},
    {"role": "AXMenuItem", "x": 120, "y": 62, "w": 200, "h": 20, "label": "Close", "layer": "menu"},
]


def test_a_task_that_opens_the_menu_ends_on_it_and_stands():
    # "open the File menu": the last line pressed the menu bar item.
    file_item = {"role": "AXMenuBarItem", "x": 120, "y": 12, "label": "File"}
    opened = Ran(turn=1, verb="el_press", ok=True, asked=False, element=file_item)
    assert dp.menu_open([opened], FILE_MENU) is None
    assert dp.written_done_check("open the File menu", [opened], FILE_MENU, [], early=True) is None
    assert dp.written_done_check("open the File menu", [opened], FILE_MENU, []) is None
    # "open View Options": a menu button; a pop-up button the same.
    for role in ("AXMenuButton", "AXPopUpButton"):
        pressed = Ran(turn=1, verb="el_press", ok=True, asked=False, element={**VIEW_OPTIONS, "role": role})
        assert dp.menu_open([pressed], MENU) is None, role
    # A click on the menu bar that the client says opened a menu.
    clicked = Ran(turn=1, verb="click", ok=True, asked=False, menu="opened")
    assert dp.menu_open([clicked], FILE_MENU) is None
    # Opened earlier, then something else last (notes-002 p3): judged.
    assert dp.menu_open([opened, *TYPED], FILE_MENU) == dp.MENU_OPEN
    assert dp.menu_open([Ran(turn=1, verb="click", ok=True, asked=False, menu="closed")], MENU) == dp.MENU_OPEN


def test_the_record_keeps_what_the_client_said_about_the_menu():
    from types import SimpleNamespace

    from freefall.brain.table_proof import Record

    rec = Record()
    cmd = SimpleNamespace(verb="click", args={})
    rec.note(1, cmd, None, None, None, TASK, observed={"menu": "opened"})
    rec.note(1, cmd, None, None, None, TASK)
    assert [r.menu for r in rec.lines] == ["opened", ""]
