"""mail-004 (a test run): the reply went out on turn 4 (cmd+return) and again
on turn 5 (Send), then the planner pressed Reply on turn 6 and Send on turn
7; each later send asked ("sends again") and the case's scripted yes let a
second reply out. From the turn after a send ran, the planner is told once
per task to check that the message went before any other send, and never
to start another reply unless the task asks for more than one. The gate's
repeat-send ask is unchanged.

Offline: fake provider and decider, no client.
"""

import asyncio

from freefall.brain import loop

from test_brain import make

TASK = "Reply to Bob's kickoff email saying I'll be there, and send it"
KEY = ("press cmd+return", "Mail: textarea message body", "i'll be there")


def test_the_turn_after_a_send_gets_the_note_once():
    brain, *_ = make([])
    brain.task = TASK
    brain._turn_no = 4
    assert brain._sent_note() is None, "nothing sent yet"
    brain._sent.append((4, KEY))
    assert brain._sent_note() is None, "the send is in this turn"
    brain._turn_no = 5
    assert brain._sent_note() == loop.SENT_ONCE_NOTE.format(when="turn 4")
    brain._turn_no = 6
    assert brain._sent_note() is None, "once per task"
    brain.task = "Reply to Alice too"
    assert brain._sent_note() is not None, "a new task gets it again"


def test_a_send_carried_from_a_routine_counts_as_earlier():
    brain, provider, _, _ = make(['done "sent"\n'])
    brain._sent = [(0, KEY)]  # carry_sends: a routine ran the send before the planner
    asyncio.run(brain.run(TASK))
    told = "\n".join(str(m.content) for m in provider.calls[0]["messages"])
    assert loop.SENT_ONCE_NOTE.format(when="an earlier step") in told


def test_the_second_send_still_asks():
    # The note never lets a send through: _resend_verdict still asks.
    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict

    brain, *_ = make([])
    brain.task = TASK
    brain._sent.append((4, KEY))
    brain._turn_no = 5
    v = brain._resend_verdict(parse_line("press cmd+return"), Verdict("allow", "fine", 0.0), KEY)
    assert v.action == "confirm" and "sends again" in v.reason


def test_the_note_never_tells_the_planner_to_send():
    text = loop.SENT_ONCE_NOTE.lower()
    assert "never start another reply" in text and "write done" in text
    for word in ("press send", "send it", "press return", "delete"):
        assert word not in text


def test_no_note_after_only_a_reply_press():
    # The send record holds the Reply press too (the gate asks about it);
    # the note said a message had gone out right after Reply.
    brain, *_ = make([])
    brain.task = TASK
    brain._sent.append((3, ("press #4", 'mail: button "reply"', "")))
    brain._turn_no = 4
    assert brain._sent_note() is None
    brain._sent.append((4, ("press #7", 'mail: button "send"', "i'll be there")))
    brain._turn_no = 5
    assert brain._sent_note() == loop.SENT_ONCE_NOTE.format(when="turn 4")
