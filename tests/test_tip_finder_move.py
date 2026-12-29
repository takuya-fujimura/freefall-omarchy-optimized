"""finder-004 (a test run): click the file, cmd+c, press Documents; next turn
the planner went back to Downloads and pressed cmd+v there. The first Finder
turn after a Finder cmd+c with no cmd+option+v since gets one note. Rows are
from that run's turn 3 and 4 tables.

Offline: fake provider and decider, no client.
"""

from freefall.brain import table_proof
from freefall.brain.tips import finder_move
from freefall.commands import parse_line
from freefall.elements import ElementTable

from test_brain import make

TASK = "Move setup-notes.txt from Downloads to Documents"
DOWNLOADS = {
    14: dict(role="AXTextField", value="setup-notes.txt"),
    24: dict(role="AXStaticText", value="Downloads"),
    56: dict(role="AXStaticText", value="Documents"),
}
DOCUMENTS = {
    15: dict(role="AXTextField", value="Invoices"),
    22: dict(role="AXStaticText", value="Documents"),
    45: dict(role="AXStaticText", value="Downloads"),
}


def table(elements: dict, app: str = "Finder", tid: str = "t1") -> ElementTable:
    return ElementTable(table=tid, frame_seq=1, width=1280, height=800, elements=elements, app=app)


def ran(brain, turn: int, line: str, t: ElementTable, error: str | None = None) -> None:
    table_proof.record_for(brain).note(turn, parse_line(line), None, error, t, brain.task)


def test_the_turn_after_a_finder_copy_gets_the_move_note_once():
    brain, *_ = make([])
    brain.task = TASK
    down = table(DOWNLOADS)
    assert finder_move.NOTE not in brain._app_tips(down), "nothing copied yet"
    ran(brain, 3, "click 480 191", down)
    ran(brain, 3, "press cmd+c", down)
    ran(brain, 3, "click 321 309", down)  # the Documents row in the sidebar
    got = brain._app_tips(table(DOCUMENTS, tid="t2"))
    assert finder_move.NOTE in got
    assert "cmd+option+v" in finder_move.NOTE
    assert finder_move.NOTE not in brain._app_tips(table(DOCUMENTS, tid="t3")), "once per task"


def test_no_note_once_the_move_paste_ran_or_the_copy_failed():
    brain, *_ = make([])
    brain.task = TASK
    down = table(DOWNLOADS)
    ran(brain, 3, "press cmd+c", down)
    ran(brain, 4, "press cmd+option+v", table(DOCUMENTS, tid="t2"))
    assert finder_move.NOTE not in brain._app_tips(table(DOCUMENTS, tid="t3"))
    brain2, *_ = make([])
    brain2.task = TASK
    ran(brain2, 3, "press cmd+c", down, error="stale_target")
    assert finder_move.NOTE not in brain2._app_tips(table(DOCUMENTS, tid="t2")), "a copy that did not run"


def test_no_note_outside_a_move_task_or_for_a_copy_in_another_app():
    brain, *_ = make([])
    brain.task = "copy setup-notes.txt to Documents"
    ran(brain, 3, "press cmd+c", table(DOWNLOADS))
    assert finder_move.NOTE not in brain._app_tips(table(DOCUMENTS, tid="t2"))
    brain2, *_ = make([])
    brain2.task = TASK
    ran(brain2, 3, "press cmd+c", table(DOWNLOADS, app="TextEdit"))
    assert finder_move.NOTE not in brain2._app_tips(table(DOCUMENTS, tid="t2"))
    assert finder_move.NOTE not in brain2._app_tips(table(DOCUMENTS, app="Safari", tid="t3"))


def test_the_note_names_no_delete_send_or_return():
    for word in ("delete", "send", "return", "trash"):
        assert word not in finder_move.NOTE.lower()
