"""mail-005: the message went out, Mail listed Undo Send while the Sent list
did not show it yet, and the planner wrote a second message and sent it
(the repeat-send ask was answered yes). A send task's first turn whose
table lists Undo Send after a confirmed send line gets UNDO_SEND_NOTE, once
per run (Brain._undo_send_note). Planner text only.

Fake provider; no screen, model or input.
"""

from freefall.brain import loop, table_proof
from freefall.brain.table_proof import Ran
from freefall.elements import ElementTable

from test_brain import make

TASK = "Send a new email to dana@example.com with the subject Report saying The report is ready."
REPLY_EL = {"role": "AXButton", "title": "Reply", "x": 700, "y": 80, "w": 30, "h": 20}
UNDO = {"role": "AXButton", "title": "Undo Send", "x": 250, "y": 590, "w": 80, "h": 20}
SENT = {"role": "AXStaticText", "value": "Sent", "x": 450, "y": 80, "w": 40, "h": 14}


def _brain(task=TASK, confirmations=True):
    brain, _, _, _ = make([])
    brain.task = task
    brain.gate.confirmations = confirmations
    return brain


def _ran(brain, *lines):
    rec = table_proof.record_for(brain)
    rec.task = brain.task
    rec.lines.extend(lines)


def _table(*rows):
    return ElementTable("t1", 0, 1280, 831, {i: dict(r) for i, r in enumerate(rows, 1)}, app="Mail")


SEND = Ran(turn=3, verb="el_press", ok=True, asked=True, element={"role": "AXButton", "title": "Send"})


def test_undo_send_after_a_confirmed_send_tells_the_planner_once():
    brain = _brain()
    _ran(brain, SEND)
    assert brain._undo_send_note(_table(SENT, UNDO)) == loop.UNDO_SEND_NOTE
    assert brain._undo_send_note(_table(SENT, UNDO)) is None  # once per run
    assert "escape" not in loop.UNDO_SEND_NOTE.casefold()
    assert "do not start another message or press Send again" in loop.UNDO_SEND_NOTE
    # Done only when the send was the last step: a task with steps after it goes on.
    assert "If the send was the task's last step and it went out, write done; otherwise go on with the next step." in (
        loop.UNDO_SEND_NOTE
    )
    assert "if it went out, write done." not in loop.UNDO_SEND_NOTE


def test_no_note_without_undo_send_or_a_confirmed_send():
    brain = _brain()
    _ran(brain, SEND)
    assert brain._undo_send_note(_table(SENT)) is None
    assert brain._undo_send_note(None) is None
    # Only the Reply opener was confirmed: nothing was sent by this run.
    opened = _brain()
    _ran(opened, Ran(turn=2, verb="el_press", ok=True, asked=True, element=REPLY_EL))
    assert opened._undo_send_note(_table(SENT, UNDO)) is None
    # Nothing confirmed at all.
    fresh = _brain()
    _ran(fresh, Ran(turn=1, verb="click", ok=True, asked=False))
    assert fresh._undo_send_note(_table(SENT, UNDO)) is None


def test_other_tasks_and_confirmations_off_get_no_note():
    other = _brain(task="Delete the newsletter email")
    _ran(other, SEND)
    assert other._undo_send_note(_table(SENT, UNDO)) is None
    off = _brain(confirmations=False)
    _ran(off, SEND)
    assert off._undo_send_note(_table(SENT, UNDO)) is None
