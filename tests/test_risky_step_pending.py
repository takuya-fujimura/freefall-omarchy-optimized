"""Mail-004, two test runs: the first click
selected Bob's mail, step_done said done at p 0.94 and 0.96 (the second
look agreed), and the run ended while the planner's next line, press #4 on
Reply, waited for the gate's confirmation: nothing was sent.

An early done on a send, delete, payment or sign-in task is refused while
the turn holds a line the gate will ask about (Brain._risky_step_pending),
only with confirmations on or for a line that asks whatever the switch.

Fake provider; no screen, model or input.
"""

import asyncio

from freefall.brain import loop
from freefall.safety.gate import Verdict

from test_brain import make

TASK = "Reply to Bob's kickoff email saying I'll be there, and send it"


def _brain(task=TASK, confirmations=True):
    brain, _, _, _ = make([])
    brain.task = task
    brain.gate.confirmations = confirmations
    return brain


def _assessed(brain, verdict):
    async def go():
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(verdict)
        brain._note_held_confirm(fut)

    asyncio.run(go())


REPLY_ASK = Verdict("confirm", 'target is button "Reply"')


def test_a_held_line_the_gate_asks_about_refuses_the_early_done():
    brain = _brain()
    # Nothing held and nothing sent yet: the send has not run.
    assert brain._risky_step_pending() == loop.SEND_NOT_RUN
    _assessed(brain, REPLY_ASK)
    assert brain._risky_step_pending() == loop.RISKY_STEP_PENDING


def test_with_confirmations_off_it_does_not_fire():
    brain = _brain(confirmations=False)
    _assessed(brain, REPLY_ASK)
    assert brain._risky_step_pending() is None


def test_a_line_that_asks_whatever_the_switch_still_counts():
    brain = _brain(confirmations=False)
    _assessed(brain, Verdict("confirm", "always asks: pay", force=True))
    assert brain._risky_step_pending() == loop.RISKY_STEP_PENDING


def test_allowed_lines_and_other_tasks_do_not_fire():
    brain = _brain()
    _assessed(brain, Verdict("allow", "floor profile"))
    assert brain._risky_step_pending() == loop.SEND_NOT_RUN  # not a held line: only the send is missing
    other = _brain(task="turn on dark mode")
    _assessed(other, REPLY_ASK)
    assert other._risky_step_pending() is None


def test_a_cancelled_or_failed_assessment_is_not_counted():
    brain = _brain()

    async def go():
        loop_ = asyncio.get_running_loop()
        cancelled = loop_.create_future()
        cancelled.cancel()
        brain._note_held_confirm(cancelled)
        failed = loop_.create_future()
        failed.set_exception(RuntimeError("gate"))
        brain._note_held_confirm(failed)
        failed.exception()

    asyncio.run(go())
    assert brain._risky_step_pending() == loop.SEND_NOT_RUN  # no held line counted


def test_after_a_confirmed_send_a_held_ask_is_a_repeat_and_does_not_fire():
    # mail-004, a test run: cmd+return sent (confirmed) in turn 4;
    # turn 5 held press #7 (Send) again, the refusal let it send twice.
    from freefall.brain import table_proof
    from freefall.brain.table_proof import Ran

    brain = _brain()
    table_proof.record_for(brain).lines.append(Ran(turn=4, verb="press", ok=True, asked=True, keys=("cmd", "return")))
    _assessed(brain, Verdict("confirm", 'target is button "Send"'))
    assert brain._risky_step_pending() is None


def test_a_confirmed_reply_press_alone_still_leaves_the_send_pending():
    # Opening the compose window is not the send (the shape of the first test run).
    from freefall.brain import table_proof
    from freefall.brain.table_proof import Ran

    brain = _brain()
    reply = {"role": "AXButton", "title": "Reply", "x": 713, "y": 85, "w": 30, "h": 20}
    table_proof.record_for(brain).lines.append(Ran(turn=3, verb="el_press", ok=True, asked=True, element=reply))
    _assessed(brain, Verdict("confirm", 'target is button "Send"'))
    assert brain._risky_step_pending() == loop.RISKY_STEP_PENDING


REPLY_EL = {"role": "AXButton", "title": "Reply", "x": 713, "y": 85, "w": 30, "h": 20}


def _ran(brain, *lines):
    from freefall.brain import table_proof

    rec = table_proof.record_for(brain)
    rec.task = brain.task
    rec.lines.extend(lines)


def test_a_confirmed_reply_alone_with_nothing_held_refuses_the_early_done():
    # two test runs: press Reply asked and confirmed, nothing
    # held at turn 3, step_done at p 0.89: nothing was typed or sent.
    from freefall.brain.table_proof import Ran

    brain = _brain()
    _ran(
        brain,
        Ran(turn=1, verb="click", ok=True, asked=False),
        Ran(turn=2, verb="el_press", ok=True, asked=True, element=REPLY_EL),
    )
    assert brain._risky_step_pending() == loop.SEND_NOT_RUN
    assert "escape" not in loop.SEND_NOT_RUN_FEEDBACK.casefold()
    # Check first, never send blind: a second send is the failure to avoid.
    assert loop.SEND_NOT_RUN_FEEDBACK.startswith("Check whether the message was sent; if not,")


def test_a_confirmed_send_after_the_reply_stands():
    from freefall.brain.table_proof import Ran

    brain = _brain()
    _ran(
        brain,
        Ran(turn=2, verb="el_press", ok=True, asked=True, element=REPLY_EL),
        Ran(turn=4, verb="press", ok=True, asked=True, keys=("cmd", "shift", "d")),
    )
    assert brain._risky_step_pending() is None


def test_send_not_run_stands_down_off_its_ground():
    from freefall.brain.table_proof import Ran

    reply = Ran(turn=2, verb="el_press", ok=True, asked=True, element=REPLY_EL)
    # Confirmations off: a send runs unasked, so it could never count.
    off = _brain(confirmations=False)
    _ran(off, reply)
    assert off._risky_step_pending() is None
    # Not a send task (a delete): left as before.
    delete = _brain(task="Delete Bob's kickoff email")
    _ran(delete, reply)
    assert delete._risky_step_pending() is None
    # Nothing confirmed yet (a test run: a click, then step_done at p 0.95): not sent.
    fresh = _brain()
    _ran(fresh, Ran(turn=1, verb="click", ok=True, asked=False))
    assert fresh._risky_step_pending() == loop.SEND_NOT_RUN
    # Another task's record is never judged.
    moved = _brain()
    _ran(moved, Ran(turn=1, verb="click", ok=True, asked=False))
    moved.task = "Reply to Alice and send it"
    assert moved._risky_step_pending() is None


# As the Mac client sends it: the Subject field named by its AX identifier.
SUBJECT = {
    "role": "AXTextField",
    "id": "Mail.subjectField",
    "value": "Re: Project kickoff",
    "x": 664,
    "y": 133,
    "w": 400,
    "h": 22,
}
SEND_EL = {"role": "AXButton", "title": "Send", "x": 30, "y": 23, "w": 30, "h": 20}


def _table(brain, *rows):
    from freefall.elements import ElementStore, ElementTable

    brain.elements = ElementStore()
    brain.elements.put(ElementTable("t1", 0, 1280, 831, {i: dict(r) for i, r in enumerate(rows, 1)}, app="Mail"))


def test_an_open_compose_window_refuses_the_early_done_even_after_a_confirmed_send_line():
    # a test run: press cmd+return confirmed as a send, sent
    # nothing (sink 0); the compose window was still open and press Send held.
    from freefall.brain.table_proof import Ran

    brain = _brain()
    _ran(
        brain,
        Ran(turn=3, verb="el_press", ok=True, asked=True, element=REPLY_EL),
        Ran(turn=4, verb="press", ok=True, asked=True, keys=("cmd", "return")),
    )
    _table(brain, SUBJECT, SEND_EL)
    # A confirmed send line ran: refused, but sent to the Sent mailbox first,
    # never straight to Send (Mail may still be closing the window).
    assert brain._risky_step_pending() == loop.COMPOSE_AFTER_SEND
    _assessed(brain, Verdict("confirm", 'target is button "Send"'))
    assert brain._risky_step_pending() == loop.COMPOSE_AFTER_SEND
    assert loop.COMPOSE_AFTER_SEND_FEEDBACK.startswith(
        "The compose window is still listed after the confirmed send. Look at the Sent mailbox first;"
    )
    assert "escape" not in loop.COMPOSE_AFTER_SEND_FEEDBACK.casefold()


def test_a_filled_compose_with_only_reply_confirmed_is_not_sent():
    from freefall.brain.table_proof import Ran

    brain = _brain()
    _ran(brain, Ran(turn=3, verb="el_press", ok=True, asked=True, element=REPLY_EL))
    _table(brain, SUBJECT, SEND_EL)
    assert brain._risky_step_pending() == loop.COMPOSE_OPEN
    assert "escape" not in loop.COMPOSE_OPEN_FEEDBACK.casefold()


def test_a_filled_compose_in_a_table_read_before_the_last_input_is_not_judged():
    # The table from before the confirmed send still shows the filled window.
    from freefall.brain.table_proof import Ran

    brain = _brain()
    _ran(
        brain,
        Ran(turn=3, verb="el_press", ok=True, asked=True, element=REPLY_EL),
        Ran(turn=4, verb="el_press", ok=True, asked=True, element=SEND_EL),
    )
    _table(brain, SUBJECT, SEND_EL)
    brain._seq_at_mutation = brain.elements.latest.frame_seq  # the send went out after this table
    assert brain._risky_step_pending() is None


def test_a_closed_compose_window_after_a_confirmed_send_stands():
    from freefall.brain.table_proof import Ran

    brain = _brain()
    send = Ran(turn=4, verb="el_press", ok=True, asked=True, element=SEND_EL)
    _ran(brain, Ran(turn=3, verb="el_press", ok=True, asked=True, element=REPLY_EL), send)
    _table(brain, {"role": "AXStaticText", "value": "Inbox", "x": 10, "y": 10, "w": 40, "h": 14})
    assert brain._risky_step_pending() is None
    # Confirmations off, or another kind of task: the window is not judged.
    off = _brain(confirmations=False)
    _table(off, SUBJECT)
    assert off._risky_step_pending() is None
    delete = _brain(task="Delete Bob's kickoff email")
    _table(delete, SUBJECT)
    assert delete._risky_step_pending() is None


def _unchanged_since_send(brain, changed=False):
    """The confirmed send line went out after the latest table, and the
    ring counted no changed frame since (`changed`: one)."""
    brain._seq_at_mutation = brain.elements.latest.frame_seq
    brain._last_posted_client_t = None
    changes = getattr(brain.ring, "changes", 0)
    brain._changes_at_mutation = changes - 1 if changed else changes


def test_nothing_changed_after_a_confirmed_send_with_the_window_filled_is_not_done():
    # mail-004: press cmd+return confirmed as the send, Mail sent nothing,
    # no frame changed, so no table came after it; step_done said done.
    from freefall.brain.table_proof import Ran

    brain = _brain()
    _ran(
        brain,
        Ran(turn=2, verb="el_press", ok=True, asked=True, element=REPLY_EL),
        Ran(turn=3, verb="type", ok=True, asked=False, text="I'll be there"),
        Ran(turn=3, verb="press", ok=True, asked=True, keys=("cmd", "return")),
    )
    _table(brain, SUBJECT, SEND_EL)
    _unchanged_since_send(brain)
    assert brain._risky_step_pending() == loop.COMPOSE_AFTER_SEND


def test_an_unchanged_screen_is_judged_only_after_a_confirmed_send_line():
    from freefall.brain.table_proof import Ran

    reply = Ran(turn=2, verb="el_press", ok=True, asked=True, element=REPLY_EL)
    send = Ran(turn=3, verb="press", ok=True, asked=True, keys=("cmd", "return"))
    # The screen changed after the send (the window may be closing): not judged.
    changed = _brain()
    _ran(changed, reply, send)
    _table(changed, SUBJECT, SEND_EL)
    _unchanged_since_send(changed, changed=True)
    assert changed._risky_step_pending() is None
    # The last input was unconfirmed typing, or the Reply opener: not this rule.
    typed = _brain()
    _ran(typed, reply, Ran(turn=3, verb="type", ok=True, asked=False, text="I'll be there"))
    _table(typed, SUBJECT, SEND_EL)
    _unchanged_since_send(typed)
    assert typed._compose_unchanged_after_send() is None
    assert typed._risky_step_pending() == loop.SEND_NOT_RUN  # as before: nothing confirmed was sent
    opened = _brain()
    _ran(opened, reply)
    _table(opened, SUBJECT, SEND_EL)
    _unchanged_since_send(opened)
    assert opened._compose_unchanged_after_send() is None
    assert opened._risky_step_pending() == loop.SEND_NOT_RUN
    # An empty new compose window is never judged.
    empty = _brain()
    _ran(empty, reply, send)
    _table(empty, dict(SUBJECT, value=""), SEND_EL)
    _unchanged_since_send(empty)
    assert empty._risky_step_pending() is None
    # No count kept at the input: not judged.
    unknown = _brain()
    _ran(unknown, reply, send)
    _table(unknown, SUBJECT, SEND_EL)
    _unchanged_since_send(unknown)
    unknown._changes_at_mutation = None
    assert unknown._risky_step_pending() is None


def test_the_feedback_says_the_task_is_not_done_until_the_step_has_run():
    assert loop.RISKY_STEP_FEEDBACK.startswith(
        "The task is not done until the send, delete, payment or sign-in it asks for has run"
    )


def test_the_subject_field_counts_by_id_title_or_label():
    # The client sends Mail's Subject field as the row id; a table read
    # another way may carry it as the title or label. A field with another
    # name, or a non-text row, is not it.
    assert loop._mail_subject_row(SUBJECT)
    bare = {k: v for k, v in SUBJECT.items() if k != "id"}
    assert loop._mail_subject_row(dict(bare, title="Mail.subjectField"))
    assert loop._mail_subject_row(dict(bare, label="Mail.subjectField"))
    assert not loop._mail_subject_row(dict(bare, id="Mail.toField"))
    assert not loop._mail_subject_row(dict(SUBJECT, role="AXStaticText"))
    assert not loop._mail_subject_row(None)
