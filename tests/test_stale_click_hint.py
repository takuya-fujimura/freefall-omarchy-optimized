"""A click refused as stale names the element at its point (Brain._stale_click_hint).

A live Finder move: `click 480 191` selected the file, `press cmd+c` copied
it, and `click 264 338` on the Documents row of the sidebar was refused by
the client as stale_target: once the list took the click, Finder dimmed the
sidebar's highlight, so the screen there was not the one the line was
written on. The paste after it was skipped, and the planner wrote the same
four lines again and again. The feedback now names the element of the
turn's table at that point as `press #N` (checked on the screen as it is
when it runs) and says the lines after it did not run. Feedback only.

No model calls, no network, no OS input: a recording sink stands in for the
client.
"""

import asyncio

import brain_host
import pytest

from freefall.act.executor import ExecResult
from test_named_press import el, make, table, told


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


def run(script, t, error="stale_target"):
    brain, provider, sink = make(script, t)
    brain.stops_on_refused_line = False  # the session brain goes on after a refusal, as in Drive
    plain = sink.execute

    async def execute(cmd, frame):
        if cmd.verb == "click":
            return ExecResult(cmd, error=error)
        return await plain(cmd, frame)

    sink.execute = execute
    asyncio.run(brain.run("Move setup-notes.txt from Downloads to Documents"))
    return provider


DOCS = el(2, "", role="AXStaticText", value="Documents")  # x 60..140, y 100..124


def test_a_stale_click_names_the_element_there_as_press_n():
    provider = run(["press cmd+c\nclick 70 110\npress cmd+option+v\n", 'done "stopped"\n'], table(el(1, "Back"), DOCS))
    note = told(provider)
    assert "click 70 110 failed: stale_target. The screen there changed" in note
    assert "the lines after it did not run" in note
    assert "write press #2 to press it" in note


def test_a_stale_click_on_nothing_listed_reads_as_before():
    provider = run(["click 900 700\n", 'done "stopped"\n'], table(el(1, "Back"), DOCS))
    note = told(provider)
    assert "click 900 700 failed: stale_target" in note and "write press #" not in note


def test_another_refusal_reads_as_before():
    provider = run(["click 70 110\n", 'done "stopped"\n'], table(DOCS), error="off_target_window: blocked")
    note = told(provider)
    assert "click 70 110 failed: off_target_window: blocked" in note and "write press #" not in note


def _hint_on(old, new):
    """The stale-click note computed on `old` and shown with `new` (the next turn's list)."""
    from freefall.commands import parse_line
    from test_named_press import H, W

    brain, _, _ = make(['done "x"\n'], old)
    brain.table = old
    cmd = parse_line("click 70 110", width=W, height=H)
    brain.feedback = ["click 70 110 failed: stale_target" + brain._stale_click_hint(cmd, "stale_target")]
    brain._renumber_stale_hints(new)
    return brain.feedback[0]


SEEK = el(2, "0 Minutes 2 Seconds of 3 Minutes 33 Seconds")  # x 60..140, y 100..124


def test_the_note_numbers_the_element_from_the_list_sent_with_it():
    # real-204: the note said #31 for the seek button, but in the list sent
    # with it #31 was "Channel watermark" and the seek button #35.
    later = table(el(2, "Channel watermark"), el(5, "0 Minutes 2 Seconds of 3 Minutes 33 Seconds"), tid="t2")
    note = _hint_on(table(el(1, "Back"), SEEK), later)
    assert "write press #5 to press it" in note and "#2" not in note
    assert "\x00" not in note


def test_with_no_one_row_of_that_name_the_note_names_it_with_no_number():
    for later in (table(el(2, "Channel watermark"), tid="t2"), None):
        note = _hint_on(table(el(1, "Back"), SEEK), later)
        assert "write press #" not in note and "#2" not in note and "\x00" not in note
        assert 'write press "0 Minutes 2 Seconds of 3 Minutes 33 Seconds"' in note
    twice = table(el(4, SEEK["title"]), el(6, SEEK["title"]), tid="t3")  # two of them: never guessed
    assert "write press #" not in _hint_on(table(el(1, "Back"), SEEK), twice)


def test_a_password_field_there_is_never_named():
    secret = el(2, "", role="AXSecureTextField")
    provider = run(["click 70 110\n", 'done "stopped"\n'], table(secret))
    assert "write press #" not in told(provider)
