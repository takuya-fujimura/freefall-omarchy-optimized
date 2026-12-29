"""A press #N on a browser page's link, button, row or cell whose centre is
on the edge of the page's visible area is refused before the gate, with a
note to scroll it into view (set g web real-302 B p3: a result link centred
at y 731 of a Chrome window that ended at 732 was pressed twice, the click
landed on the window's edge, nothing opened, and the run ran out of turns).
Refuse-only: nothing runs that did not run before.

Fake planner and executor results: no model, screen or input."""

import asyncio
import sys

from freefall.act.executor import ExecResult
from freefall.brain import loop
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_brain import _live

WINDOW = [36, 27, 1137, 705]  # bottom at 732
EDGE = {"role": "AXLink", "title": "How to tie a tie - Quick and Easy", "x": 580, "y": 721, "w": 226, "h": 20}
SHOWN = {"role": "AXLink", "title": "How to Tie a Tie | Easy Windsor Knot", "x": 580, "y": 468, "w": 400, "h": 20}


def run(monkeypatch, script, rows=None, *, app="Google Chrome", wins=(WINDOW,), queries=None):
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script, platform="macos")
    brain.elements = ElementStore()
    els = rows if rows is not None else {43: dict(EDGE), 37: dict(SHOWN)}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app=app))

    async def target_windows(frame):
        if queries is not None and sys._getframe(1).f_code.co_name == "_edge_band":
            queries.append(frame.seq)  # the edge rules' own queries, not the replan watch's
        return [list(w) for w in wins] if wins is not None else None

    brain.target_windows = target_windows
    sent = []
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb != "done":
            sent.append(cmd.raw)
        if cmd.verb == "el_press":
            return ExecResult(cmd)  # the plain test executor has no element table
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("find a video on how to tie a tie on YouTube and play it"))
    told = "\n".join(str(m.content) for c in provider.calls[1:] for m in c["messages"])
    return sent, told


def test_a_press_on_the_windows_bottom_edge_is_refused_with_the_rest_of_the_reply(monkeypatch):
    sent, told = run(monkeypatch, ["press #43\nwait 1000\n", 'done "x"\n'])
    assert "press #43" not in sent and "wait 1000" not in sent
    assert loop.EDGE_PRESS.format(line="press #43", n=43, edge="bottom", way="down") in told


def test_a_row_well_inside_the_window_runs(monkeypatch):
    sent, told = run(monkeypatch, ["press #37\n", 'done "x"\n'])
    assert "press #37" in sent
    assert "edge of the page's visible area" not in told


def test_a_centre_past_the_windows_bottom_is_refused(monkeypatch):
    below = {**EDGE, "y": 760}  # centre 770: under the window, above its bottom + 120
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], rows={43: below})
    assert "press #43" not in sent


def test_a_window_reaching_the_screens_bottom_takes_a_press_on_its_last_row(monkeypatch):
    # The test frame is 831 high: a window down to 831 has no border below it.
    last = {**EDGE, "y": 816}  # centre 826, 5 px above the window's and the screen's bottom
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], rows={43: last}, wins=([0, 25, 1280, 806],))
    assert "press #43" in sent
    edge = {**EDGE, "y": 819}  # centre 829: within 4 px, still no border below
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], rows={43: edge}, wins=([0, 25, 1280, 806],))
    assert "press #43" in sent


def test_no_window_rects_or_not_a_browser_never_refuses(monkeypatch):
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], wins=None)
    assert "press #43" in sent
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], app="Finder")
    assert "press #43" in sent


def test_a_listed_web_area_gives_both_edges(monkeypatch):
    area = {"role": "AXWebArea", "title": "YouTube", "x": 36, "y": 105, "w": 1137, "h": 627}
    top = {**SHOWN, "y": 98}  # centre 108: on the page's top edge
    sent, told = run(monkeypatch, ["press #5\n", 'done "x"\n'], rows={5: top, 9: area}, wins=None)
    assert "press #5" not in sent
    assert loop.EDGE_PRESS.format(line="press #5", n=5, edge="top", way="up") in told


def test_a_press_in_a_menu_layer_or_on_text_runs(monkeypatch):
    in_menu = {**EDGE, "layer": "menu"}
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], rows={43: in_menu})
    assert "press #43" in sent
    text = {**EDGE, "role": "AXStaticText"}
    sent, _ = run(monkeypatch, ["press #43\n", 'done "x"\n'], rows={43: text})
    assert "press #43" in sent


# The thumbnail row's link on the left, centred at 343,731 (B p3 turn 6 #43).
EDGE_LEFT = {"role": "AXLink", "title": "How to tie a tie - Quick and Easy", "x": 230, "y": 721, "w": 226, "h": 20}
CLICK_ROWS = {43: dict(EDGE_LEFT), 44: dict(EDGE), 37: dict(SHOWN)}


def test_a_click_on_the_windows_bottom_edge_is_refused_with_the_rest_of_the_reply(monkeypatch):
    sent, told = run(monkeypatch, ["click 343 731\nwait 1000\n", 'done "x"\n'], rows=dict(CLICK_ROWS))
    assert "click 343 731" not in sent and "wait 1000" not in sent
    assert loop.EDGE_CLICK.format(line="click 343 731", edge="bottom", way="down") in told


def test_a_click_inside_the_page_runs(monkeypatch):
    sent, told = run(monkeypatch, ["click 700 478\n", 'done "x"\n'], rows=dict(CLICK_ROWS))
    assert "click 700 478" in sent
    assert "edge of the page's visible area" not in told


def test_a_click_low_in_a_window_reaching_the_screens_bottom_runs(monkeypatch):
    low = {"role": "AXLink", "title": "Latest release", "x": 560, "y": 785, "w": 160, "h": 20}
    deep = {**low, "y": 817}  # centre 827: 4 px above the window's and the screen's bottom (831)
    for line, rows in (("click 640 795", {5: low}), ("click 640 827", {5: deep})):
        sent, _ = run(monkeypatch, [f"{line}\n", 'done "x"\n'], rows=rows, wins=([0, 25, 1280, 806],))
        assert line in sent, line


def test_a_click_with_no_known_area_or_off_a_browser_runs(monkeypatch):
    sent, _ = run(monkeypatch, ["click 343 731\n", 'done "x"\n'], rows=dict(CLICK_ROWS), wins=None)
    assert "click 343 731" in sent
    sent, _ = run(monkeypatch, ["click 343 731\n", 'done "x"\n'], rows=dict(CLICK_ROWS), app="Finder")
    assert "click 343 731" in sent


def test_a_click_on_a_row_of_an_open_menu_runs(monkeypatch):
    rows = {43: {**EDGE_LEFT, "layer": "menu"}}
    sent, _ = run(monkeypatch, ["click 343 731\n", 'done "x"\n'], rows=rows)
    assert "click 343 731" in sent


def test_two_lines_on_the_same_frame_make_one_window_query(monkeypatch):
    low = {"role": "AXLink", "title": "Second result", "x": 580, "y": 590, "w": 400, "h": 20}
    lower = {"role": "AXButton", "title": "Action menu", "x": 1100, "y": 620, "w": 40, "h": 20}
    queries = []
    sent, _ = run(monkeypatch, ["press #8\nclick 1120 630\n"], rows={8: low, 9: lower}, queries=queries)
    assert "press #8" in sent and "click 1120 630" in sent  # both well inside the window
    assert len(queries) == 1  # the press and the click share the frame's query
