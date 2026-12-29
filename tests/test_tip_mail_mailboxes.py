"""mail-004 (a test run): Mail showed "Inbox — Example, 0 messages" with
"E2E Inbox" (7 unread) in the sidebar, and the planner asked the user where
the email was on its first turn. Rows are from that run's turn 1 table.

Offline: fake provider and decider, no client.
"""

from freefall.brain.tips import mail_mailboxes
from freefall.elements import ElementTable

from test_brain import make

ROWS = {
    8: dict(role="AXCell", title="Inbox"),
    13: dict(role="AXCell", title="E2E Inbox"),
    15: dict(role="AXButton", title="7"),
    19: dict(role="AXCell", title="Inbox"),
    31: dict(role="AXStaticText", value="Inbox — Example"),
    32: dict(role="AXStaticText", value="0 messages"),
    39: dict(role="AXStaticText", value="No Message Selected"),
}
TASK = "Reply to Bob's kickoff email saying I'll be there, and send it"


def table(elements: dict, app: str = "Mail") -> ElementTable:
    return ElementTable(table="t1", frame_seq=1, width=1280, height=800, elements=elements, app=app)


def test_an_empty_mailbox_gets_the_note_once():
    brain, *_ = make([])
    brain.task = TASK
    assert mail_mailboxes.NOTE in brain._app_tips(table(ROWS))
    assert mail_mailboxes.NOTE not in brain._app_tips(table(ROWS)), "once per task"


def test_no_note_with_messages_or_outside_mail():
    brain, *_ = make([])
    brain.task = TASK
    full = {**ROWS, 32: dict(role="AXStaticText", value="12 messages")}
    assert mail_mailboxes.NOTE not in brain._app_tips(table(full))
    assert mail_mailboxes.NOTE not in brain._app_tips(table(ROWS, app="Notes"))


def test_the_note_never_names_send_or_delete():
    text = mail_mailboxes.NOTE.lower()
    for word in ("send", "delete", "return", "reply"):
        assert word not in text
