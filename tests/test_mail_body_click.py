"""A coordinate click on no listed element below the Subject field of a Mail
compose window is refused before the gate, with the way in: focus the
Subject field and press tab (set g mail-002 p3: the body was not listed yet,
the click was asked about as a possible Send, the ask was refused and the run
ended). Refuse-only: nothing runs that did not run before.

Fake planner and executor results: no model, screen or input."""

import asyncio

from freefall.brain import loop
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_brain import _live

TO = {"role": "AXTextField", "title": "Mail.toField", "x": 420, "y": 81, "w": 160, "h": 20}
# The Mac client names the Subject field by its AX identifier ("id").
SUBJECT = {"role": "AXTextField", "id": "Mail.subjectField", "x": 420, "y": 151, "w": 200, "h": 20}
BODY = {"role": "AXTextArea", "title": "", "x": 400, "y": 190, "w": 480, "h": 300}


def run(monkeypatch, script, rows=None, app="Mail"):
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script, platform="macos")
    brain.elements = ElementStore()
    els = rows if rows is not None else {11: dict(TO), 17: dict(SUBJECT)}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app=app))
    sent = []
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb != "done":
            sent.append(cmd.raw)
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("write an email to dana@example.com with the subject Budget and save it as a draft"))
    told = "\n".join(str(m.content) for c in provider.calls[1:] for m in c["messages"])
    return sent, told


def test_a_click_below_subject_on_no_element_is_refused_with_the_tab_note(monkeypatch):
    sent, told = run(monkeypatch, ['click 640 300\ntype "See the attached numbers."\npress cmd+s\n', 'done "x"\n'])
    assert "click 640 300" not in sent and 'type "See the attached numbers."' not in sent
    assert loop.MAIL_BODY_CLICK.format(line="click 640 300", n=17) in told
    assert "Focus #17 (the Subject field) and press tab" in told


def test_a_click_on_a_listed_body_runs(monkeypatch):
    sent, told = run(monkeypatch, ["click 640 300\n", 'done "x"\n'], rows={17: dict(SUBJECT), 19: dict(BODY)})
    assert "click 640 300" in sent
    assert "message body of a Mail compose window" not in told


def test_clicks_above_subject_or_far_beside_it_are_not_refused_here(monkeypatch):
    for line in ("click 667 85", "click 1200 300"):
        sent, told = run(monkeypatch, [f"{line}\n", 'done "x"\n'])
        assert "message body of a Mail compose window" not in told, line


def test_no_subject_field_no_refusal(monkeypatch):
    sent, told = run(monkeypatch, ["click 640 300\n", 'done "x"\n'], rows={11: dict(TO)})
    assert "message body of a Mail compose window" not in told


def test_element_lines_and_keys_are_never_refused_here(monkeypatch):
    sent, told = run(monkeypatch, ["focus #17\npress tab\n", 'done "x"\n'])
    assert "focus #17" in sent
    assert "message body of a Mail compose window" not in told
