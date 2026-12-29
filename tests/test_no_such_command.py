"""A reply that ran no line because its words were not commands (`find
"refund"`, `triple 193 155`) is told which command does it, once per word per
task (NO_SUCH_COMMAND); a `copy X Y W H` rejected for its size is told how to
copy the selection (COPY_SELECTION_NOTE). Feedback only: nothing runs that
did not run before (set f real-116 p2, multi-005 p3).

Fake planner: no model, screen or input."""

import asyncio

from freefall.brain import loop
from brain_host import as_brain_host
from test_brain import make


def told(monkeypatch, script, platform="macos", turn=1):
    as_brain_host(monkeypatch, platform)
    cfg = {"platform": platform}
    brain, provider, backend, _ = make(script, **cfg)
    asyncio.run(brain.run("what is the refund code on this help page?"))
    return "\n".join(str(m.content) for m in provider.calls[turn]["messages"]), provider, backend


def test_find_is_told_to_use_the_find_bar(monkeypatch):
    text, _, backend = told(monkeypatch, ['find "refund"\n', 'done "x"\n'], platform="macos")
    assert 'There is no "find" command: to search the page, press cmd+f, type the words, then press return.' in text
    assert "no valid command lines" in text
    assert not backend.posted  # nothing ran


def test_the_model_line_itself_is_never_quoted(monkeypatch):
    text, _, _ = told(monkeypatch, ['find "refund code"\n', 'done "x"\n'], platform="macos")
    assert "refund code" not in text.split("Feedback", 1)[-1]


def test_ctrl_off_macos(monkeypatch):
    text, _, _ = told(monkeypatch, ['search "refund"\n', 'done "x"\n'], platform="windows")
    assert "press ctrl+f" in text


def test_triple_and_select(monkeypatch):
    text, _, _ = told(monkeypatch, ["triple 193 155\n", 'done "x"\n'], platform="macos")
    assert 'There is no "triple" command: to triple-click, write click X Y left x3.' in text
    text, _, _ = told(monkeypatch, ['select "Local library opens late"\n', 'done "x"\n'], platform="macos")
    assert 'There is no "select" command: to select text, drag across it, or press cmd+a' in text


def test_once_per_word_per_task(monkeypatch):
    script = ['find "refund"\n', 'find "refund"\n', 'done "x"\n']
    first, provider, _ = told(monkeypatch, script, platform="macos", turn=1)
    second = "\n".join(str(m.content) for m in provider.calls[2]["messages"])
    note = 'There is no "find" command'
    assert note in first and note not in second
    assert "no valid command lines" in second


def test_a_reply_that_ran_a_line_gets_no_note(monkeypatch):
    # Prose that starts with a known word, next to a real line: nothing to explain.
    text, _, _ = told(
        monkeypatch, ["select is not a command, so I click it\nclick 10 10\n", 'done "x"\n'], platform="macos"
    )
    assert "There is no" not in text


def test_other_prose_gets_only_the_generic_line(monkeypatch):
    text, _, _ = told(monkeypatch, ["I will look at the page first\n", 'done "x"\n'], platform="macos")
    assert "There is no" not in text and "no valid command lines" in text


def test_a_copy_with_no_area_is_told_to_copy_the_selection(monkeypatch):
    text, _, _ = told(monkeypatch, ["copy 0 0 0 0\n", 'done "x"\n'], platform="macos")
    assert "rejected 'copy 0 0 0 0'" in text
    assert loop.COPY_SELECTION_NOTE.format(mod="cmd") in text
