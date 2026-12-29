"""`press "Name"` on a Finder icon (named_press.finder_icon,
Brain._finder_icon_press).

Finder lists files, folders and apps as images, which a named press refuses:
a live rename run had `press "Reports"` refused, then double-clicked the
window title. With Finder in front, a name on no control but on exactly one
icon is sent as `press #N` on it, through the gate, which selects it. It is
never opened: Finder hides ".app" and may hide a file's extension, so an
open could launch an app ("Music" in Applications) or run a file ("Notes"
with its extension hidden), and the gate would see only a key chord.

No model calls, no network, no OS input: a recording sink stands in for the
client.
"""

import asyncio

import brain_host
import pytest

from freefall import named_press
from test_named_press import el, make, table, told

FINDER = "com.apple.finder"
TASK = "Rename q4-draft.txt in Documents/Reports to q4-final.txt"
NOT_OPENED = "in Finder and did not open it"


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


def icon(n, name):
    return el(n, name, role="AXImage")


def run(script, t, task, front=FINDER):
    brain, provider, sink = make(script, t)
    brain.last_front_bundle = lambda: front
    result = asyncio.run(brain.run(task))
    keys = [x.command for x in result.timings if x.command.startswith(("press cmd", "press return", "double"))]
    return result, provider, sink, keys


def test_the_one_icon_of_that_name_is_found_never_two():
    t = table(icon(1, "Invoices"), icon(2, "Reports"))
    assert named_press.finder_icon(t, "reports") == 2
    assert named_press.finder_icon(table(icon(1, "Reports"), icon(2, "Reports")), "Reports") is None
    assert named_press.finder_icon(table(icon(1, "Reports"), offscreen=[icon(9, "Reports")]), "Reports") is None
    assert named_press.finder_icon(table(el(1, "Reports")), "Reports") is None  # a button is the named press's own


@pytest.mark.parametrize(
    "name, others, task",
    [
        ("Reports", ["Invoices"], TASK),  # a folder in the task's own path
        ("Music", ["Mail", "Safari"], "Rename Music in Applications to Songs"),  # an app, ".app" hidden
        ("Home", ["Music", "Notes"], "Rename Home to House"),  # an app named like a home folder
        ("Notes", ["Ideas"], "Rename the file in Projects/Notes to Notes-old"),  # a file, extension hidden
        ("q4-draft.txt", ["q3-summary.txt"], TASK),
    ],
)
def test_every_icon_is_selected_through_the_gate_and_never_opened(name, others, task):
    t = table(*[icon(i + 1, o) for i, o in enumerate(others)], icon(9, name))
    result, provider, sink, keys = run([f'press "{name}"\n', 'done "stopped"\n'], t, task)
    assert sink.sent == [("el_press", 9, "t1")]  # the press #N on the icon, nothing else
    assert keys == [], keys  # no cmd+down, no Return, no double-click was sent for it
    named = [x for x in result.timings if x.command == f'press "{name}"'][0]
    assert named.extra["named"]["kind"] == "finder_icon"
    assert NOT_OPENED in told(provider)


def test_outside_finder_an_icon_is_refused_as_before():
    result, provider, sink, keys = run(
        ['press "Reports"\n', 'done "stopped"\n'], table(icon(2, "Reports")), TASK, front="com.apple.TextEdit"
    )
    assert sink.sent == []
    assert 'press "Reports" did not run' in told(provider)
