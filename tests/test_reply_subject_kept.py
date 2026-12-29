"""mail-004 (a test run, a false done): after Reply the planner wrote
focus #27 and type #27 with the reply's text; #27 was the Subject field
("Re: Project kickoff"), so the subject became the reply, it sent and wrote
done. Now a type line that would go into a reply's or forward's Subject
field, in a task that names no subject, is refused before it runs, with the
way to the body; and a done after a send is refused when typed text of the
task went into such a field. Rows are from that run's turn 5 table.

No TCP, model or OS input: the session's command requests are stubbed.
"""

from freefall.brain import mail_subject, table_proof
from freefall.brain.table_proof import Ran

from test_brain import make
from test_open_in_front_and_reload import run

TASK = "Reply to Bob's kickoff email saying I'll be there, and send it"


def el(role, title="", value=None, x=10, y=10):
    e = {"role": role, "title": title, "x": x, "y": y, "w": 8, "h": 8}
    if value is not None:
        e["value"] = value
    return e


SUBJECT = el("AXTextField", "Mail.subjectField", "Re: Project kickoff", x=20)
COMPOSE = {
    7: el("AXButton", "Send", x=10),
    21: el("AXTextField", "Mail.toField", "\ufffc", x=30),
    27: SUBJECT,
    29: el("AXTextArea", "message body", x=40, y=40),
}


def refused_note(n_body=29):
    return mail_subject.REFUSED.format(
        line='type #27 "I will be there!"', n=27, how=f'write type #{n_body} "..." (the message body)'
    )


def test_a_type_into_the_reply_subject_is_refused_with_the_body_named(monkeypatch):
    turns = [["focus #27", 'type #27 "I will be there!"', "press #7"], ['done "x"']]
    _, lines, seen = run(monkeypatch, turns, app="Mail", els=COMPOSE, task=TASK)
    assert lines == ["focus #27"], "the type and the Send after it never run"
    assert refused_note() in seen[1][1]


def test_a_plain_type_after_focusing_the_subject_is_refused(monkeypatch):
    turns = [["focus #27", 'type "I will be there!"', "press #7"], ['done "x"']]
    _, lines, seen = run(monkeypatch, turns, app="Mail", els=COMPOSE, task=TASK)
    assert lines == ["focus #27"]
    assert "is the Subject field of this reply" in seen[1][1]


def test_the_body_and_a_named_subject_still_run(monkeypatch):
    turns = [['type #29 "I will be there!"'], ['done "x"']]
    _, lines, _ = run(monkeypatch, turns, app="Mail", els=COMPOSE, task=TASK)
    assert 'type #29 "I will be there!"' in lines
    task = "Reply to Bob's kickoff email and change the subject to Kickoff moved"
    _, lines, _ = run(monkeypatch, [['type #27 " moved"'], ['done "x"']], app="Mail", els=COMPOSE, task=task)
    assert 'type #27 " moved"' in lines, "the task names the subject"
    new = {**COMPOSE, 27: el("AXTextField", "Mail.subjectField", "", x=20)}
    _, lines, _ = run(
        monkeypatch, [['type #27 "Lunch"'], ['done "x"']], app="Mail", els=new, task="email Bob about lunch"
    )
    assert 'type #27 "Lunch"' in lines, "a new message's empty subject is the planner's to write"


def test_focus_then_tab_then_type_goes_to_the_body():
    lines = [
        Ran(5, "el_focus", True, False, element=SUBJECT),
        Ran(5, "press", True, False, keys=("tab",)),
    ]
    assert mail_subject.typing_into("type", None, lines) is None
    lines = [Ran(5, "el_focus", True, False, element=SUBJECT), Ran(5, "press", True, False, keys=("cmd", "a"))]
    assert mail_subject.typing_into("type", None, lines) is SUBJECT, "select all keeps the focus"


def test_a_done_after_a_send_with_text_in_the_subject_is_refused():
    brain, *_ = make([])
    brain.task = TASK
    rec = table_proof.record_for(brain)
    rec.lines.append(Ran(5, "el_focus", True, False, element=SUBJECT))
    rec.lines.append(Ran(5, "el_type", True, False, element=SUBJECT, text="I will be there!"))
    assert brain._sent_with_typed_subject() is None, "nothing sent"
    brain._sent.append((5, ("press #7", "Mail: button Send", "i will be there!")))
    got = brain._sent_with_typed_subject()
    assert got is not None and "went into the Subject field of the reply" in got
    brain2, *_ = make([])
    brain2.task = TASK
    table_proof.record_for(brain2).lines.append(Ran(5, "el_type", True, False, element=COMPOSE[29], text="hi"))
    brain2._sent.append((5, ("press #7", "Mail: button Send", "hi")))
    assert brain2._sent_with_typed_subject() is None, "the body is fine"


def test_kept_subject_only_for_replies_and_forwards_without_a_named_subject():
    assert mail_subject.kept_subject(SUBJECT, TASK)
    assert mail_subject.kept_subject(dict(SUBJECT, value="Fwd: Invoice"), "forward the invoice to Ana")
    assert not mail_subject.kept_subject(dict(SUBJECT, value="Lunch"), TASK), "not a reply"
    assert not mail_subject.kept_subject(SUBJECT, "reply and set the subject to Moved")
    assert not mail_subject.kept_subject(COMPOSE[29], TASK)


def test_the_notes_name_no_escape_or_return():
    for text in (mail_subject.REFUSED, mail_subject.DONE_REFUSED):
        assert "escape" not in text.lower() and "return" not in text.lower()


# The row as the client sent it in the second false done (mail-004, a test
# run): Mail.subjectField is the element's AX id, it has no title.
CLIENT_SUBJECT = {
    "role": "AXTextField",
    "id": "Mail.subjectField",
    "value": "Re: Project kickoff",
    "x": 20,
    "y": 10,
    "w": 8,
    "h": 8,
}
CLIENT_COMPOSE = {
    4: el("AXButton", "Reply", x=60),
    7: el("AXButton", "Send", x=10),
    27: CLIENT_SUBJECT,
    29: el("AXTextArea", "message body", x=40, y=40),
}


def test_the_client_row_shape_with_the_id_is_the_subject(monkeypatch):
    assert mail_subject.is_subject(CLIENT_SUBJECT) and mail_subject.kept_subject(CLIENT_SUBJECT, TASK)
    turns = [["focus #27", "press #27", 'type #27 "I will be there"', "press #7"], ['done "x"']]
    _, lines, seen = run(monkeypatch, turns, app="Mail", els=CLIENT_COMPOSE, task=TASK)
    assert lines == ["focus #27", "press #27"], "the type and the Send after it never run"
    assert "is the Subject field of this reply" in seen[1][1]


def test_a_done_after_a_send_with_text_in_the_client_row_is_refused():
    brain, *_ = make([])
    brain.task = TASK
    rec = table_proof.record_for(brain)
    rec.lines.append(Ran(4, "el_focus", True, False, element=CLIENT_SUBJECT))
    rec.lines.append(Ran(4, "el_type", True, False, element=CLIENT_SUBJECT, text="I will be there"))
    brain._sent.append((4, ("press #7", 'mail: button "send"', "i will be there")))
    assert brain._sent_with_typed_subject() is not None
