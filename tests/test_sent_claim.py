"""Mail-004: Reply pressed in turns 3 and 4 (the
table of turn 4 was read before the first compose window showed), two
compose windows; Send (#12) pressed and confirmed in turn 9, its window
closed and the reply reached the sink. The no-change note ran on the table
from before the press ("press #12 on button "Send" left the element list as
it was"), and the planner said "The reply draft was not sent; the Send
command had no effect", the run's end.

- loop._unchanged_press_note: no note before a table read after the press.
- done_proof.sent_evidence / loop._sent_claim: a not-sent claim after a
  confirmed Send whose window is gone goes back once; on the last turn the
  end says what the screen shows. Never "sent" without that evidence.
- loop._compose_again: Reply again in the next turn, or while a Re: compose
  is listed, is refused once.

Fake provider; no screen, model or input.
"""

import asyncio
from types import SimpleNamespace

from freefall.brain import done_proof, loop, table_proof
from freefall.brain.table_proof import Ran
from freefall.capture.ring import Frame
from freefall.elements import ElementStore

from test_brain import DISPLAY, make
from test_elements import table

CLAIM = "The reply draft was not sent; the Send command had no effect. Check the compose window."
SEND = {"role": "AXButton", "title": "Send", "x": 869, "y": 62, "w": 30, "h": 20}
# Turn 10's table: the front compose is gone, the one behind stays (Send
# disabled, another place), and Mail offers Undo Send.
AFTER = [
    {"role": "AXButton", "title": "Send", "disabled": True, "x": 844, "y": 51, "w": 30, "h": 20},
    {"role": "AXButton", "title": "Undo Send", "x": 288, "y": 596, "w": 60, "h": 20},
    {
        "role": "AXTextField",
        "id": "Mail.subjectField",
        "value": "Re: Project kickoff",
        "x": 520,
        "y": 161,
        "w": 300,
        "h": 20,
    },
]
REPLY = {"role": "AXButton", "title": "Reply", "x": 713, "y": 85, "w": 30, "h": 20}


def _send(asked=True, ok=True, element=SEND):
    return Ran(turn=9, verb="el_press", ok=ok, asked=asked, element=element)


def test_the_claim_words():
    assert done_proof.NOT_SENT_CLAIM.search(CLAIM)
    for said in ("It wasn't sent.", "The message did not send", "Pressing Send did nothing", "it never got sent"):
        assert done_proof.NOT_SENT_CLAIM.search(said), said
    # Another test run, said while Undo Send showed after a confirmed Send.
    r20 = (
        "Bob's kickoff email is open in the message list, but I can't see a compose window or a sent reply "
        "on screen; the last actions didn't confirm a send. Please check Mail before I retry."
    )
    assert done_proof.NOT_SENT_CLAIM.search(r20)
    assert done_proof.NOT_SENT_CLAIM.search("I could not verify the sent message")
    for said in ("The reply was sent.", "Sent the reply to Bob", "I sent it; check the Sent mailbox"):
        assert not done_proof.NOT_SENT_CLAIM.search(said), said


def test_evidence_is_the_send_button_gone_after_a_confirmed_press():
    why = done_proof.sent_evidence([_send()], AFTER)
    assert why == "Send was pressed and its compose window is gone from the screen, and Undo Send shows"
    assert done_proof.sent_evidence([_send()], AFTER[:1]) == (
        "Send was pressed and its compose window is gone from the screen"
    )


def test_no_evidence_without_a_confirmed_send_or_with_its_window_still_there():
    assert done_proof.sent_evidence([_send()], [dict(SEND), *AFTER]) is None  # still there
    assert done_proof.sent_evidence([_send(asked=False)], AFTER) is None
    assert done_proof.sent_evidence([_send(ok=False)], AFTER) is None
    assert done_proof.sent_evidence([_send(element=REPLY)], AFTER) is None
    typed = Ran(turn=10, verb="type", ok=True, asked=False, text="I'll be there")
    assert done_proof.sent_evidence([_send(), typed], AFTER) is None  # something ran after the send
    assert done_proof.sent_evidence([], AFTER) is None


def _brain_after_send(rows, *, fresh=True):
    brain, _, _, _ = make([])
    brain.task = "Reply to Bob's kickoff email saying I'll be there, and send it"
    brain.elements = ElementStore()
    table_proof.record_for(brain).lines.append(_send())
    before = brain.ring.newest()
    brain._seq_at_mutation = before.seq
    brain._last_posted_client_t = None
    brain.said = [CLAIM]
    brain._turn_said_from = 0
    if fresh:
        f = brain.ring.push(Frame(b"sent", before.width, before.height, brain.clock.now(), display=DISPLAY))
        brain.elements.put(table(*[dict(r, n=i) for i, r in enumerate(rows, 1)], seq=f.seq, size=(f.width, f.height)))
    else:
        brain.elements.put(
            table(*[dict(r, n=i) for i, r in enumerate(rows, 1)], seq=before.seq, size=(before.width, before.height))
        )
    return brain


def test_the_claim_is_read_on_a_table_after_the_press():
    brain = _brain_after_send(AFTER)
    assert asyncio.run(brain._sent_claim()).startswith("Send was pressed and its compose window is gone")


def test_no_table_after_the_press_gives_no_evidence():
    brain = _brain_after_send([dict(SEND)], fresh=False)
    done_proof.WRITTEN_DONE_FRAME_S, saved = 0.05, done_proof.WRITTEN_DONE_FRAME_S
    try:
        assert asyncio.run(brain._sent_claim()) is None
    finally:
        done_proof.WRITTEN_DONE_FRAME_S = saved


def test_a_say_that_it_was_sent_is_not_read():
    brain = _brain_after_send(AFTER)
    brain.said = ["The reply was sent to Bob."]
    assert asyncio.run(brain._sent_claim()) is None


EVIDENCE = "Send was pressed and its compose window is gone from the screen, and Undo Send shows"


def _claim_run(scripts, max_turns):
    brain, provider, _, _ = make(scripts, app_response_timeout_s=0.05, max_turns=max_turns)
    brain.cfg.dry_run = False

    async def claim():
        said = " ".join(brain.said[brain._turn_said_from :])
        return EVIDENCE if done_proof.NOT_SENT_CLAIM.search(said) else None

    brain._sent_claim = claim
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    result = asyncio.run(brain.run("Reply to Bob's kickoff email saying I'll be there, and send it"))
    told = "\n".join(str(m.content) for c in provider.calls for m in c["messages"])
    return result, events, told


def test_the_claim_goes_back_once_then_the_end_says_what_the_screen_shows():
    say = f'say "{CLAIM}"\n'
    result, events, told = _claim_run([say, say], max_turns=4)
    assert [k for k, _ in events if k == "sent_claim_sent_back"] == ["sent_claim_sent_back"]
    assert loop.SENT_CLAIM_FEEDBACK.format(evidence=EVIDENCE) in told
    assert result.status == "asked"
    assert result.summary == loop.SENT_CLAIM_END.format(evidence=EVIDENCE)


def test_on_the_last_turn_the_end_says_what_the_screen_shows():
    result, events, _ = _claim_run([f'say "{CLAIM}"\n'], max_turns=1)
    assert not [k for k, _ in events if k == "sent_claim_sent_back"]
    assert result.status == "asked" and result.summary == loop.SENT_CLAIM_END.format(evidence=EVIDENCE)


def test_a_planner_that_looks_again_and_says_sent_ends_on_its_words():
    result, _, _ = _claim_run([f'say "{CLAIM}"\n', 'say "The reply was sent."\n'], max_turns=4)
    assert result.summary == "The reply was sent."


def _press(element=REPLY):
    return SimpleNamespace(verb="el_press", args={"element": dict(element)}, as_written="press #4")


def _brain_after_reply(turn, rows=()):
    brain, _, _, _ = make([])
    brain.task = "Reply to Bob's kickoff email saying I'll be there, and send it"
    table_proof.record_for(brain).lines.append(Ran(turn=3, verb="el_press", ok=True, asked=True, element=REPLY))
    brain._turn_no = turn
    brain.table = table(dict(REPLY, n=4), *[dict(r, n=i) for i, r in enumerate(rows, 5)], size=(1280, 831))
    return brain


def test_reply_again_in_the_next_turn_is_refused_once():
    brain = _brain_after_reply(4)
    why = brain._compose_again(_press())
    assert why and why.startswith("press #4 was not run: Reply was already pressed in turn 3"), why
    brain._compose_told.add("reply")
    assert brain._compose_again(_press()) is None


def test_reply_again_later_with_the_compose_listed_is_refused():
    assert _brain_after_reply(6, AFTER[2:])._compose_again(_press()) is not None
    # No compose listed and not the next turn: the first press may have done
    # nothing, so it runs.
    assert _brain_after_reply(6)._compose_again(_press()) is None


def test_another_button_or_no_earlier_press_is_not_refused():
    assert _brain_after_reply(4)._compose_again(_press(SEND)) is None
    brain = _brain_after_reply(4)
    table_proof.record_for(brain).lines.clear()
    assert brain._compose_again(_press()) is None
