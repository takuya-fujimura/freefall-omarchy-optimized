"""Floor profile: a click whose point only the client's newest table names.

After a search and Return, the turn's table can be read while the results
page is still loading: it lists the page's header (a "Sign in" link) and no
result yet. The planner clicks a result from the screenshot. The newest
table, read for a later frame, has the result there (`_late_name`), so the
gate judges the click by it and it is no unnamed point. The blind-commit
rule (lead ruling W2) then lets it run, as it does for a point the client's
hit test named: the element is not commit-like. It still asks in a task that
sends, in a chat app, after an earlier line this turn, when the newest table
was cut short, or when the element there is commit-like or unnamed.
"""

import asyncio

import brain_host
import pytest

from freefall.commands import parse_line
from freefall.elements import ElementStore
from freefall.safety.gate import SafetyGate

from test_unnamed_click_asks import _brain

W, H = 1280, 800
CHROME = "Google Chrome"
TASK = "use Google to find the official Python website and open it"

# The turn's table: the results page's header only.
HEADER = [
    dict(n=1, role="AXTextArea", title="Search", x=300, y=140, w=320, h=24),
    dict(n=2, role="AXLink", title="Sign in", x=1080, y=140, w=48, h=20),
    dict(n=3, role="AXButton", title="Search by voice", x=820, y=140, w=20, h=20),
]
POINT = (231, 303)
RESULT_TEXT = dict(role="AXStaticText", value="Welcome to Python.org", x=150, y=290, w=250, h=26)
RESULT_LINK = dict(role="AXLink", title="Welcome to Python.org", x=150, y=290, w=250, h=26)


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


def late_click(late, *, task=TASK, app=CHROME, earlier=(), truncated=False, point=POINT):
    """A floor brain after typing, the turn's table with the header only, a
    newer table with `late` added (None: no newer table): the plan, and the
    verdict after the gate and the blind-commit rule (W2)."""
    store = ElementStore()
    store.receive(dict(table="t1", frame_seq=1, frame=[W, H], elements=[dict(e) for e in HEADER], app=CHROME))
    first = store.latest
    if late is not None:
        newer = [dict(e) for e in HEADER] + [dict(late, n=len(HEADER) + 1)]
        store.receive(dict(table="t2", frame_seq=2, frame=[W, H], elements=newer, app=CHROME, truncated=truncated))
    brain, _, _ = _brain('done "ok"\n', elements=store)
    brain.gate = SafetyGate(None, platform="macos", profile="floor")
    brain.gate.typed_in_task = True  # the query was typed
    brain.table = first
    brain._table_for = 1
    brain.task = task
    brain.frontmost_app = lambda: app
    cmd = parse_line(f"click {point[0]} {point[1]}", width=W, height=H)
    plan = brain._plan(cmd)
    brain._turn_action_verbs = [*earlier, cmd.verb]

    async def go():
        v = await brain.gate.assess(cmd, None, f"Task: {task}", **plan)
        return brain._blind_commit_verdict(cmd, v)

    return plan, asyncio.run(go())


@pytest.mark.parametrize("late", [RESULT_TEXT, RESULT_LINK], ids=["result-text", "result-link"])
def test_a_result_only_the_newest_table_names_runs_after_typing(late):
    plan, v = late_click(late)
    assert plan["blind"] == ""
    assert v.action == "allow", v


def test_the_turns_table_alone_still_asks():
    _, v = late_click(None)
    assert v.action != "allow", v


@pytest.mark.parametrize(
    "late",
    [
        dict(RESULT_LINK, title="Sign in"),
        dict(RESULT_LINK, role="AXButton", title="Send"),
        dict(RESULT_LINK, role="AXButton", title="Place order"),
        dict(RESULT_TEXT, value="Move to Trash"),
        dict(RESULT_LINK, role="AXButton", title=""),  # no name of its own
    ],
    ids=["sign-in", "send", "order", "trash", "unnamed"],
)
def test_a_commit_like_or_unnamed_element_in_the_newest_table_still_asks(late):
    _, v = late_click(late)
    assert v.action != "allow", (late, v)


@pytest.mark.parametrize(
    "task, app",
    [
        ("send Bob the official Python website", CHROME),
        ("find the official Python website", "Slack"),
    ],
)
def test_send_tasks_and_chat_apps_ask_as_before(task, app):
    _, v = late_click(RESULT_LINK, task=task, app=app)
    assert v.action == "confirm", (task, app, v)


def test_an_earlier_line_this_turn_keeps_the_ask():
    _, v = late_click(RESULT_LINK, earlier=("click",))
    assert v.action == "confirm", v


def test_a_cut_newest_table_keeps_the_ask():
    _, v = late_click(RESULT_LINK, truncated=True)
    assert v.action == "confirm", v


def test_a_point_the_newest_table_has_nothing_at_keeps_the_ask():
    _, v = late_click(RESULT_LINK, point=(700, 600))
    assert v.action != "allow", v
