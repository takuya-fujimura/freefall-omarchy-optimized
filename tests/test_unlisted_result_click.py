"""A coordinate click on no listed element of a search results page, on the
row of a listed result link, is refused before the gate and the planner is
told to press that row (set g web real-302 p1 and p2: a YouTube thumbnail
was clicked, the table listed the result's title link on the same row but
not the picture, the gate asked about a possible Send and the run ended).
Refuse-only: nothing runs that did not run before.

Fake planner and executor results: no model, screen or input."""

import asyncio

from freefall.brain import loop
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_brain import _live

ADDRESS = {
    "role": "AXTextField",
    "title": "Address and search bar",
    "value": "youtube.com/results?search_query=how+to+tie+a+tie",
    "x": 270,
    "y": 70,
    "w": 500,
    "h": 24,
}
TITLE = {"role": "AXLink", "title": "How to Tie a Tie | Windsor", "x": 580, "y": 214, "w": 520, "h": 24}
CHANNEL = {"role": "AXLink", "title": "defragmenteur", "x": 610, "y": 278, "w": 66, "h": 20}
CHIP = {"role": "AXRadioButton", "title": "Videos", "x": 320, "y": 165, "w": 58, "h": 24}


def run(monkeypatch, script, rows=None):
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script, platform="macos")
    brain.elements = ElementStore()
    els = rows if rows is not None else {11: dict(ADDRESS), 25: dict(CHIP), 31: dict(TITLE), 35: dict(CHANNEL)}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app="Google Chrome"))
    sent = []
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb != "done":
            sent.append(cmd.raw)
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("search YouTube for how to tie a tie and play the first video"))
    told = "\n".join(str(m.content) for c in provider.calls[1:] for m in c["messages"])
    return sent, told


def test_a_thumbnail_click_beside_a_listed_result_is_refused_with_its_row(monkeypatch):
    sent, told = run(monkeypatch, ["click 320 226\nwait 1000\n", 'done "x"\n'])
    assert "click 320 226" not in sent and "wait 1000" not in sent
    assert loop.RESULT_ROW_CLICK.format(line="click 320 226", n=31) in told
    assert "press #31" in told


def test_a_click_on_a_listed_element_runs(monkeypatch):
    sent, told = run(monkeypatch, ["click 700 226\n", 'done "x"\n'])
    assert "click 700 226" in sent
    assert "no listed element of a results page" not in told


def test_no_link_on_the_row_no_refusal(monkeypatch):
    sent, told = run(monkeypatch, ["click 320 400\n", 'done "x"\n'])
    assert "no listed element of a results page" not in told


def test_not_a_results_address_no_refusal(monkeypatch):
    home = {**ADDRESS, "value": "youtube.com"}
    sent, told = run(monkeypatch, ["click 320 226\n", 'done "x"\n'], rows={11: home, 31: dict(TITLE)})
    assert "no listed element of a results page" not in told


def test_a_link_to_the_left_does_not_count(monkeypatch):
    left = {**TITLE, "x": 40, "w": 200}
    sent, told = run(monkeypatch, ["click 320 226\n", 'done "x"\n'], rows={11: dict(ADDRESS), 31: left})
    assert "no listed element of a results page" not in told


def test_a_google_search_address_counts(monkeypatch):
    google = {**ADDRESS, "value": "google.com/search?q=tie+knots"}
    sent, told = run(monkeypatch, ["click 320 226\n", 'done "x"\n'], rows={11: google, 31: dict(TITLE)})
    assert loop.RESULT_ROW_CLICK.format(line="click 320 226", n=31) in told
