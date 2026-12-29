"""multi-005 (a test run): open "Notes" left Safari in front (the table was
still Safari's), so Notes was the app key lines expected. A press cmd+c in
Safari was refused with "write open Safari"; that open "Safari" was then
skipped as already in front, and cmd+c stayed refused for three turns. An
open skipped because its app is in front now makes that app the one key
lines expect. Keys still go only to the app in front: each key line runs
only when a fresh report names that app.

No TCP, model or OS input: the session's command requests are stubbed.
"""

import asyncio

from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client

SAFARI = {
    9: {
        "role": "textfield",
        "label": "smart search field",
        "value": "127.0.0.1:8080/news.html",
        "x": 60,
        "y": 5,
        "w": 8,
        "h": 8,
    },
    14: {"role": "statictext", "value": "News", "x": 10, "y": 20, "w": 8, "h": 8},
    15: {"role": "statictext", "value": "Local library opens late", "x": 10, "y": 30, "w": 8, "h": 8},
    16: {"role": "statictext", "value": "From Monday until nine.", "x": 10, "y": 40, "w": 8, "h": 8},
}


def run(monkeypatch, turns, *, focus_after=None):
    """Run `turns` with Safari in front and its table shown throughout. An
    open "Notes" reports Notes opened (that run's client said ok) while the
    client keeps reporting Safari in front. `focus_after`: (line, app), the
    app the client reports in front after that line ran. Returns the lines
    sent and the planner calls."""
    as_brain_host(monkeypatch, "macos")
    seen, lines = [], []
    planner(monkeypatch, turns, seen)
    state = {}

    async def request(key, kind, timeout, *, cmds):
        line = cmds[0]["line"]
        if not line.startswith(("say ", "done ")):
            lines.append(line)
        s = state["s"]
        if focus_after and line == focus_after[0]:
            s.state["frontmost_app"] = focus_after[1]
        if line == 'open "Notes"':
            return {"ok": True, "observed": {"open": "app", "opened_app": "Notes"}}
        return {"ok": True}

    async def go():
        async with client("drive", platform="macos", drive_consent=True) as (_, s):
            state["s"] = s
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            s.cfg.app_response_timeout_s = 0.01
            monkeypatch.setattr(s, "request", request)
            s.state["frontmost_app"] = "Safari"
            s.state_t = float("inf")  # every report counts as fresh
            brain = s.brain(planning=True)
            brain.elements = ElementStore()
            brain.elements.put(ElementTable("t1", 17, 128, 96, SAFARI, app="Safari"))
            return await brain.run("Copy the first headline into a new note called Headline")

    asyncio.run(go())
    return lines, seen


def test_a_copy_after_the_skipped_open_of_the_app_in_front_runs(monkeypatch):
    turns = [['open "Notes"'], ['open "Safari"', "press cmd+c"], ['done "x"']]
    lines, seen = run(monkeypatch, turns)
    assert 'open "Safari"' not in lines, "skipped: Safari is in front"
    assert "press cmd+c" in lines, "keys now expect Safari, which is in front"
    assert all("is in front, not Notes" not in s[1] for s in seen[2:])


def test_without_the_skip_the_copy_is_refused_as_before(monkeypatch):
    # No open of the app in front: keys still expect Notes, Safari is in
    # front, so cmd+c is refused and the planner told to open one of them.
    turns = [['open "Notes"'], ["press cmd+c"], ['done "x"']]
    lines, seen = run(monkeypatch, turns)
    assert lines == ['open "Notes"'], "cmd+c is never posted"


def test_keys_still_go_only_to_the_app_in_front(monkeypatch):
    # After the skip, a press brings TextEdit forward: the copy expects
    # Safari, the report names TextEdit, so it is refused, never posted.
    turns = [['open "Notes"'], ['open "Safari"', "press #15", "press cmd+c"], ['done "x"']]
    lines, _ = run(monkeypatch, turns, focus_after=("press #15", "TextEdit"))
    assert lines == ['open "Notes"', "press #15"], "cmd+c is never posted to TextEdit"
