"""A type line whose text went into the Help menu's search field
(_SC_SEARCH_FIELD on macOS) tells the next turn where it went and how to get
back to the document (set g real-053 p1: cmd+shift+/ opened Help's search,
the note's title was typed there, and the run wandered). Feedback only, once
per task: cmd+shift+/ and the typing still run (a passing run used Help's
search to find "Reopen Closed Tab").

Fake planner and executor results: no model, screen or input."""

import asyncio

from freefall.act.executor import ExecResult
from freefall.brain import loop
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_brain import _live

HELP_FIELD = {"role": "AXSearchField", "title": "_SC_SEARCH_FIELD", "x": 400, "y": 36, "w": 172, "h": 20}


def run(monkeypatch, script, *, focus_name="_SC_SEARCH_FIELD", focus=None, rows=None):
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script, platform="macos")
    if rows is not None:
        brain.elements = ElementStore()
        brain.elements.put(ElementTable("t1", 0, 1280, 831, rows, app="Notes"))
    if focus is not None:
        brain.client_focus = lambda: focus
    sent = []
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb != "done":
            sent.append(cmd.raw)
        if cmd.verb in ("type", "el_type"):
            res = ExecResult(cmd)
            res.observed = {"focus_role": "AXTextField", "via": "hid-events"}
            if focus_name:
                res.observed["focus_name"] = focus_name
            return res
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("copy the pancake ingredients into a new note called Pancakes"))
    calls = ["\n".join(str(m.content) for m in c["messages"]) for c in provider.calls]
    return sent, calls


def test_typing_into_help_search_is_explained(monkeypatch):
    sent, calls = run(monkeypatch, ['press cmd+shift+/\ntype "Pancakes"\n', 'done "x"\n'])
    assert sent == ["press cmd+shift+/", 'type "Pancakes"']  # nothing refused
    assert loop.HELP_SEARCH_NOTE in calls[1]
    assert "click in the document first" in calls[1] and "escape" not in loop.HELP_SEARCH_NOTE.casefold()


def test_once_per_task(monkeypatch):
    script = ['type "Pancakes"\n', 'type "Pancakes again"\n', 'done "x"\n']
    _, calls = run(monkeypatch, script)
    assert loop.HELP_SEARCH_NOTE in calls[1]
    assert loop.HELP_SEARCH_NOTE not in calls[2]


def test_typing_elsewhere_gets_no_note(monkeypatch):
    _, calls = run(monkeypatch, ['type "Pancakes"\n', 'done "x"\n'], focus_name="Note Body")
    assert loop.HELP_SEARCH_NOTE not in calls[1]


def test_the_focus_before_the_line_counts_when_the_ack_names_no_field(monkeypatch):
    focus = {"role": "AXTextField", "title": "_SC_SEARCH_FIELD"}
    _, calls = run(monkeypatch, ['type "Pancakes"\n', 'done "x"\n'], focus_name=None, focus=focus)
    assert loop.HELP_SEARCH_NOTE in calls[1]


def test_type_into_the_listed_help_field_counts(monkeypatch):
    _, calls = run(monkeypatch, ['type #3 "Pancakes"\n', 'done "x"\n'], focus_name=None, rows={3: dict(HELP_FIELD)})
    assert loop.HELP_SEARCH_NOTE in calls[1]
