"""Recovery: an open of the app already in front, and a page that failed to load.

- An `open "App"` line, first in its turn, asking for the app this turn's
  element table is read from (the whole screen shared: the table names the
  app in front) is not run: the app is in front. The model is told so and
  that the client state line is from when the task began. The lines after it
  run. A folder, an app the table does not name, a table with next to no
  rows, Background mode and an open after another acting line still run.
- A turn that gives up on a browser page that failed to load (it asks the
  user or says done, acts on nothing, and names an error page) with no reload
  in the task gets one more turn, told to reload once and to cancel if the
  browser asks to send a form again. Only when the app in front now (this
  turn's table, not the client state from the task's start) is a browser,
  and never on a page with money words (a failed payment says "something
  went wrong" too). After a reload, or the second time, the question ends
  the run as before.
- The client state hint says it is from when the task began.

No TCP, model or OS input: the session's command requests are stubbed and no
frame arrives after the first, so the screen is still.
"""

import asyncio

import pytest

from freefall.brain import prompt
from freefall.brain.loop import ALREADY_IN_FRONT, money_words, names_app
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client

IN_FRONT = "is already in front (the element list above is read from it"
RELOAD = "Reload it once (press cmd+r)"
RESEND = "If the browser asks to send a form again, cancel and tell the user."


def table(app, rows=(3, 5, 7), title="Item"):
    """An element table for the test client's 128x96 frame, read from `app`."""
    els = {n: {"role": "button", "title": f"{title} {n}", "x": 10 * n, "y": 10, "w": 8, "h": 8} for n in rows}
    return ElementTable("t1", 17, 128, 96, els, app=app)


def run(
    monkeypatch,
    turns,
    *,
    app="Notes",
    rows=(3, 5, 7),
    mode="drive",
    max_turns=5,
    task="add milk to my list",
    fail=None,
    title="Item",
    start_front=None,
    els=None,
    errors=None,
    moving=False,
    local=False,
    observed=None,
    fresh_table=False,
):
    """Run `turns` (the last one repeats); every line that is sent runs,
    but `fail` fails with stale_target and a line in `errors` with its
    error. `start_front`: the app the client reported in front as the task
    began. `els`: the table's rows instead of `rows`. `moving`: every line
    changes a frame (a page that keeps moving). `local`: the brain acts on
    its own machine, as a session with no app client does. `observed`: a
    line's observed report (an open that showed a folder). `fresh_table`: after each line the table holds for a newer frame (the client's unchanged update). Returns the
    result, the lines sent and the planner calls."""
    as_brain_host(monkeypatch, "macos")
    seen, lines = [], []
    planner(monkeypatch, turns, seen)

    async def request(key, kind, timeout, *, cmds):
        if not cmds[0]["line"].startswith(("say ", "done ")):
            lines.append(cmds[0]["line"])  # acting lines only
        if moving and brain is not None:
            brain.ring.changes += 1
        if fresh_table and brain is not None and brain.elements.latest is not None:
            brain.elements.latest.frame_seq = brain.ring.newest().seq + 1
        if errors and cmds[0]["line"] in errors:
            return {"ok": False, "error": errors[cmds[0]["line"]]}
        if observed and cmds[0]["line"] in observed:
            return {"ok": True, "observed": observed[cmds[0]["line"]]}
        return {"ok": False, "error": "stale_target"} if cmds[0]["line"] == fail else {"ok": True}

    brain = None

    async def go():
        nonlocal brain
        consent = {"drive_consent": True} if mode == "drive" else {}
        async with client(mode, platform="macos", **consent) as (_, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = max_turns
            s.cfg.app_response_timeout_s = 0.01
            monkeypatch.setattr(s, "request", request)
            if start_front:
                s.state["frontmost_app"] = start_front
            brain = s.brain(planning=True)
            if local:
                brain.cfg.app_client = False
            brain.elements = ElementStore()
            brain.elements.put(ElementTable("t1", 17, 128, 96, els, app=app) if els else table(app, rows, title))
            return await brain.run(task)

    return asyncio.run(go()), lines, seen


def test_names_app_is_whole_words_and_never_a_folder_through_finder():
    assert names_app("Notes", "Notes") and names_app("safari.app", "Safari")
    assert names_app("Chrome", "Google Chrome") and names_app("System Settings", "System Settings")
    assert not names_app("Note", "Notes") and not names_app("Documents", "Finder")
    assert not names_app("Mail", "Mailspring") and not names_app("", "Notes")
    # Never more than the app's name: "Mail Archive" is another app.
    assert not names_app("Mail Archive", "Mail") and not names_app("Google Chrome", "Chrome")


def test_an_open_of_the_app_in_front_is_skipped_and_the_rest_runs(monkeypatch):
    # `open "Notes"` again with Notes on screen re-activated it, cut the
    # turn and made the next line miss.
    result, lines, seen = run(monkeypatch, [['open "Notes"', "press #3"], ['done "added"']])
    assert 'open "Notes"' not in lines and "press #3" in lines
    assert ALREADY_IN_FRONT.format(line='open "Notes"', app="Notes") in seen[1][1]
    assert result.status != "stuck"


def test_open_then_done_with_the_app_in_front_reaches_the_done_check(monkeypatch):
    # "open Notes" with Notes in front: the open is the task, already done.
    result, lines, seen = run(monkeypatch, [['open "Notes"', 'done "Notes is open"']], task="open Notes")
    assert lines == [] and result.status != "stuck"
    assert "skipped a third attempt" not in (result.error or "")


def test_two_turns_of_only_that_open_end_as_stuck_with_the_app_named(monkeypatch):
    result, lines, seen = run(monkeypatch, [['open "Notes"']])
    assert lines == [] and result.status == "stuck" and len(seen) == 2
    assert result.error.startswith("the app was already in front, and opening it again was skipped")


@pytest.mark.parametrize(
    "turn, app, rows",
    [
        (['open "Documents"'], "Finder", (3, 5, 7)),  # a folder opens in Finder: never skipped
        (['open "Notes"'], "TextEdit", (3, 5, 7)),  # another app
        (['open "Mail Archive"'], "Mail", (3, 5, 7)),  # more than the app's name
        # Finder's table lists desktop icons with no Finder window open: the
        # last window closed, `open "Finder"` is what opens one.
        (['open "Finder"'], "Finder", (3, 5, 7)),
        (['open "Explorer"'], "Explorer", (3, 5, 7)),
        (['open "Notes"'], None, (3, 5, 7)),  # a client bound to one app names none
        (['open "Notes"'], "Notes", (3,)),  # next to no rows: maybe no window, open gives one
        (["press #3", 'open "Notes"'], "Notes", (3, 5, 7)),  # a line before it may have moved the front
    ],
)
def test_other_opens_still_run(monkeypatch, turn, app, rows):
    _, lines, seen = run(monkeypatch, [turn, ['done "ok"']], app=app, rows=rows)
    assert turn[-1] in lines
    assert IN_FRONT not in seen[1][1]


def test_background_opens_still_run(monkeypatch):
    # Background never brings an app forward: its open is how keys reach it.
    _, lines, _ = run(monkeypatch, [['open "Notes"'], ['done "ok"']], mode="background")
    assert 'open "Notes"' in lines


def test_a_question_about_an_error_page_gets_one_turn_to_reload(monkeypatch):
    # "Amazon is showing an error page ... please provide the results" with
    # no reload. One more turn, told to reload and to cancel a form sent
    # again; asking again after the reload ends the run as asked.
    ask = ['say "Amazon is showing an error page, please reload it."']
    result, lines, seen = run(monkeypatch, [ask, ["press cmd+r"], ask], app="Safari")
    assert RELOAD in seen[1][1] and RESEND in seen[1][1]
    assert lines == ["press cmd+r"]
    assert result.status == "asked" and len(seen) == 3


def test_an_error_page_done_with_nothing_done_is_sent_back_once(monkeypatch):
    gave_up = ['done "Could not sort the results because Amazon returned an error page."']
    _, _, seen = run(monkeypatch, [gave_up, ["press cmd+r"], ['done "sorted"']], app="Safari")
    assert RELOAD in seen[1][1]


def test_the_reload_turn_comes_once_per_task(monkeypatch):
    ask = ['say "The page failed to load."']
    result, lines, seen = run(monkeypatch, [ask], app="Safari")
    assert result.status == "asked" and len(seen) == 2 and lines == []


@pytest.mark.parametrize(
    "turns, app",
    [
        ([["press cmd+r"], ['say "Amazon is still showing an error page."']], "Safari"),  # reloaded already
        ([['say "Something went wrong saving the note."']], "Notes"),  # not a browser
        ([['say "Which list should I add milk to?"']], "Safari"),  # a question, no failed page
        ([["press #3", 'say "The page failed to load."']], "Safari"),  # it acted this turn
        # A failed payment shows "something went wrong" too: a reload offers
        # to send the form again, behind a Continue with no charge word.
        ([['say "Payment failed: something went wrong."']], "Safari"),
        ([['say "Something went wrong. Your card was not charged."']], "Safari"),
        ([['say "Server error while placing your order."']], "Safari"),
    ],
)
def test_other_questions_end_the_run_as_before(monkeypatch, turns, app):
    result, _, seen = run(monkeypatch, turns, app=app)
    assert all(RELOAD not in s[1] for s in seen)
    if turns[-1][0].startswith("say") and len(turns[-1]) == 1:
        assert result.status == "asked"


@pytest.mark.parametrize(
    "turn, app, rest",
    [
        # The replies the offline replay still re-opened in (recorded frames,
        # real planner): each open is the turn's first acting line.
        (['open "System Settings"', "press #3", 'type #3 "natural scrolling"'], "System Settings", ["press #3"]),
        (['say "I will open the address in a browser."', 'open "Safari"', "wait 100"], "Safari", []),
        (
            ["The Finder window is in front, not the editor.", 'open "Visual Studio Code"', "press #3"],
            "Visual Studio Code",
            ["press #3"],
        ),
    ],
)
def test_the_reopens_left_in_the_replay_are_skipped_too(monkeypatch, turn, app, rest):
    _, lines, seen = run(monkeypatch, [turn, ['done "ok"']], app=app)
    opened = next(ln for ln in turn if ln.startswith("open "))
    assert opened not in lines and all(r in lines for r in rest)
    assert IN_FRONT in seen[1][1]


def test_a_skip_never_hides_a_line_that_failed_after_it(monkeypatch):
    # The skip only drops the open: a later line that fails ends the turn
    # exactly as the same turn without the open does.
    with_open, lines, _ = run(monkeypatch, [['open "Notes"', "press #3"], ['done "added"']], fail="press #3")
    without, lines0, _ = run(monkeypatch, [["press #3"], ['done "added"']], fail="press #3")
    assert lines == lines0 == ["press #3"]
    assert (with_open.status, with_open.error, with_open.summary) == (without.status, without.error, without.summary)
    assert with_open.status != "done"


def test_a_skipped_open_is_listed_as_skipped_never_as_run(monkeypatch):
    _, _, seen = run(monkeypatch, [['open "Notes"', "press #3"], ['done "added"']])
    assert 'open "Notes" (skipped: "Notes" is already in front)' in seen[1][1]
    assert 'open "Notes" (ok)' not in seen[1][1]


def test_a_reload_turn_never_turns_a_failure_into_done(monkeypatch):
    # After the reload the model gives up again: the run ends as it did
    # before this change (asked), never done.
    ask = ['say "Amazon is showing an error page."']
    result, _, seen = run(monkeypatch, [ask, ["press cmd+r"], ask], app="Safari")
    assert result.status == "asked" and result.summary == "Amazon is showing an error page."


@pytest.mark.parametrize("title", ["Place your order", "Pay now", "Order total $19.99", "Card declined", "Checkout"])
def test_no_reload_turn_on_a_page_whose_table_names_money(monkeypatch, title):
    ask = ['say "Something went wrong, the page shows a server error."']
    result, lines, seen = run(monkeypatch, [ask], app="Safari", title=title)
    assert all(RELOAD not in s[1] for s in seen) and lines == []
    assert result.status == "asked" and len(seen) == 1


def test_the_reload_turn_reads_the_app_in_front_now_not_at_the_start(monkeypatch):
    # The task began in Safari, but the table is read from Notes now: no
    # browser in front, so no reload turn.
    ask = ['say "The page failed to load."']
    result, _, seen = run(monkeypatch, [ask], app="Notes", start_front="Safari")
    assert result.status == "asked" and len(seen) == 1


def test_money_words_reads_the_gate_names_prices_and_charges():
    for text in ("Payment failed", "Place your order", "$19.99", "You will be charged", "Card declined", "Buy now"):
        assert money_words(text), text
    for text in ("Amazon is showing an error page", "Sorry, something went wrong", "Continue", ""):
        assert not money_words(text), text


@pytest.mark.parametrize("platform, key", [("macos", "cmd+r"), ("windows", "ctrl+r"), ("linux", "ctrl+r")])
def test_the_prompt_says_reload_once_and_never_send_a_form_again(platform, key):
    text = prompt.system_prompt("pixels", platform=platform)
    assert f"reload it once (press {key})" in text and RESEND in text
    assert "but never on a payment, order or checkout page" in text
