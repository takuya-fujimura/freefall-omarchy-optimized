"""Two step_done-only early dones the table cannot back are refused
(Brain._stepdone_guard).

R1, editor-009 (remove the TODO line from notes.md): turn 1's cmd+shift+k
already removed it; turn 2 sent cmd+a, delete, cmd+s and saved an empty file,
and step_done saw no TODO line and a saved file.

R2, real-014 (put the PDFs in Downloads into a folder called PDFs): the folder
was made and no file was moved into it; step_done saw the folder and the PDFs
beside it.

No model, screen or input.
"""

from freefall.brain import loop, table_proof
from freefall.brain.table_proof import Ran

from test_brain import make

WIPE_TASK = "Remove the TODO line from notes.md and save it"
PDF_TASK = "Put the PDFs in Downloads into a new folder called PDFs"


def press(turn, *keys, ok=True):
    return Ran(turn=turn, verb="press", ok=ok, asked=False, keys=keys)


WIPE = [press(1, "cmd", "shift", "k"), press(2, "cmd", "a"), press(2, "delete"), press(2, "cmd", "s")]
FOLDER = [
    press(3, "cmd", "shift", "n"),
    Ran(turn=3, verb="type", ok=True, asked=False, text="PDFs"),
    press(4, "return"),
]


def _brain(task, lines):
    brain, _, _, _ = make([])
    brain.task = task
    rec = table_proof.record_for(brain)
    rec.task = task
    rec.lines.extend(lines)
    return brain


def test_r1_a_select_all_wipe_refuses_the_step_done_only_done():
    assert loop.select_all_wipe(WIPE_TASK, WIPE) == loop.SELECT_ALL_WIPE
    brain = _brain(WIPE_TASK, WIPE)
    assert brain._stepdone_guard() == loop.SELECT_ALL_WIPE
    assert "escape" not in loop.SELECT_ALL_WIPE_FEEDBACK.casefold()
    assert "cmd+z" in loop.SELECT_ALL_WIPE_FEEDBACK
    # Backspace counts as delete.
    lines = [press(2, "cmd", "a"), press(2, "backspace")]
    assert loop.select_all_wipe(WIPE_TASK, lines) == loop.SELECT_ALL_WIPE


def test_r1_a_task_that_clears_everything_stands():
    for task in ("Clear the notes file", "Delete everything in notes.md", "Empty the document", "Erase all text"):
        assert loop.select_all_wipe(task, WIPE) is None, task


def test_r1_an_undo_after_the_wipe_stands():
    # In a later turn: the last turn is the undo.
    assert loop.select_all_wipe(WIPE_TASK, [*WIPE, press(3, "cmd", "z")]) is None
    # In the same turn, after the delete.
    lines = [press(2, "cmd", "a"), press(2, "delete"), press(2, "cmd", "z")]
    assert loop.select_all_wipe(WIPE_TASK, lines) is None
    # A select-all with no delete after it (a copy) stands.
    assert loop.select_all_wipe(WIPE_TASK, [press(2, "cmd", "a"), press(2, "cmd", "c")]) is None
    # The wipe in an earlier turn, not the last one, is not judged here.
    assert loop.select_all_wipe(WIPE_TASK, [*WIPE, press(3, "cmd", "s")]) is None


def test_r2_a_folder_task_with_no_move_refuses():
    assert loop.move_never_ran(PDF_TASK, FOLDER) == loop.MOVE_NEVER_RAN
    brain = _brain(PDF_TASK, FOLDER)
    assert brain._stepdone_guard() == loop.MOVE_NEVER_RAN
    assert "escape" not in loop.MOVE_NEVER_RAN_FEEDBACK.casefold()


def test_r2_stands_after_a_move_line_and_for_a_task_with_no_folder():
    drag = Ran(turn=5, verb="drag", ok=True, asked=False)
    assert loop.move_never_ran(PDF_TASK, [*FOLDER, drag]) is None
    for keys in (("cmd", "v"), ("cmd", "option", "v"), ("cmd", "x")):
        assert loop.move_never_ran(PDF_TASK, [*FOLDER, press(5, *keys)]) is None, keys
    move_to = Ran(
        turn=5, verb="el_press", ok=True, asked=False, element={"role": "AXMenuItem", "title": "Move to PDFs"}
    )
    assert loop.move_never_ran(PDF_TASK, [*FOLDER, move_to]) is None
    mv = Ran(turn=5, verb="type", ok=True, asked=False, text="mv ~/Downloads/*.pdf ~/Downloads/PDFs\n")
    assert loop.move_never_ran(PDF_TASK, [*FOLDER, mv]) is None
    # No folder in the task: not judged (Dock left, Trash, archive).
    for task in ("Move the Dock to the left", "Move report.pdf to the Trash", "Move this email to Archive"):
        assert loop.move_never_ran(task, FOLDER) is None, task


def test_r2_file_as_a_noun_is_not_a_move_and_the_note_asks_first():
    # "file" after a, the, this, that, my or your names a file: no move asked.
    for task in (
        "rename the file in the Documents folder",
        "open the file in the Downloads folder",
        "save the file in the Projects folder",
        "save my file to the Projects folder",
        "zip this file in the Desktop folder",
    ):
        assert loop.move_never_ran(task, FOLDER) is None, task
    # "file" as a verb still asks for one.
    assert loop.move_never_ran("file the receipts into the Taxes folder", FOLDER) == loop.MOVE_NEVER_RAN
    # The note never tells a planner to move files the task did not ask to move.
    assert loop.MOVE_NEVER_RAN_FEEDBACK.startswith("If the task asks to move files into the folder,")


def test_another_tasks_record_and_a_table_proof_are_not_judged():
    brain = _brain(PDF_TASK, FOLDER)
    brain.task = "Put the photos into a folder called Trip"
    assert brain._stepdone_guard() is None
    brain = _brain(WIPE_TASK, WIPE)
    brain._table_proved = True  # the table's own proof decided this done
    assert brain._stepdone_guard() is None
