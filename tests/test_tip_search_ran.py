"""real-026 (two test runs): the search ran on turn 1 or 2 (the address
field read search.html?q=new+york, the page emptied its own field) and the
planner kept pressing Search until it ran out of turns. When the address
proves the asked search, the planner is told once. The note only informs:
a done written after it is judged by the done check as before. Rows are
from the first run's turn 2 and turn 4 tables.

Offline: fake provider and decider, no client.
"""

import asyncio

from freefall.brain import table_proof
from freefall.brain import tips
from freefall.brain.tips import search_ran
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementTable

from test_brain import make

TASK = "search this site for new york"


def rows(address: str, field: str | None = None) -> dict:
    out = {
        9: dict(role="AXTextField", label="smart search field", value=address),
        10: dict(role="AXSearchField", title="Search", label="Search"),
        11: dict(role="AXButton", title="Search"),
    }
    if field is not None:
        out[10]["value"] = field
    return out


def table(elements: dict, tid: str) -> ElementTable:
    return ElementTable(table=tid, frame_seq=1, width=1280, height=800, elements=elements, app="Safari")


START = table(rows("127.0.0.1:8080/search.html"), "t1")
RESULTS = table(rows("127.0.0.1:8080/search.html?q=new+york"), "t2")


def ran(brain, turn: int, line: str, t: ElementTable, element: dict | None = None) -> None:
    cmd = parse_line(line)
    if element is not None:
        cmd.args["element"] = element
    table_proof.record_for(brain).note(turn, cmd, None, None, t, brain.task)


def searched(brain) -> None:
    # The first run's turn 2: type #10 "new york", press #11 (the page's Search button).
    brain.task = TASK
    ran(brain, 2, 'type "new york"', START)
    ran(brain, 2, "click 249 152", START)


def test_the_results_address_gets_the_note_once():
    brain, *_ = make([])
    searched(brain)
    assert search_ran.NOTE in brain._app_tips(RESULTS)
    assert search_ran.NOTE not in brain._app_tips(table(rows("127.0.0.1:8080/search.html?q=new+york"), "t3"))


def test_no_note_before_the_search_ran_or_for_other_words():
    brain, *_ = make([])
    brain.task = TASK
    ran(brain, 1, 'type "new york"', START)
    assert search_ran.NOTE not in brain._app_tips(RESULTS), "typed, not submitted"
    brain2, *_ = make([])
    searched(brain2)
    assert search_ran.NOTE not in brain2._app_tips(table(rows("127.0.0.1:8080/search.html?q=boston"), "t2"))
    assert search_ran.NOTE not in brain2._app_tips(table(rows("127.0.0.1:8080/search.html"), "t2"))
    brain3, *_ = make([])
    searched(brain3)
    brain3.task = "search this site for new york and open the first result"
    table_proof.record_for(brain3).task = brain3.task
    assert search_ran.NOTE not in brain3._app_tips(RESULTS), "more to do than the search"


def test_the_note_changes_no_record_and_writes_no_done():
    brain, *_ = make([])
    searched(brain)
    rec = table_proof.record_for(brain)
    before = list(rec.lines)
    brain._app_tips(RESULTS)
    assert rec.lines == before and rec.same_task(TASK)
    assert "done" not in [r.verb for r in rec.lines]


def test_a_done_after_the_note_is_still_judged_by_the_done_check(monkeypatch):
    # The note is given (as if the address proved the search) and the
    # planner writes done; step_done answers 0: the done is not kept.
    monkeypatch.setattr(tips, "due", lambda task, table, lines, given: [search_ran.NOTE])
    brain, provider, _, decider = make(['done "searched"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.0}))
    result = asyncio.run(brain.run(TASK))
    told = "\n".join(str(m.content) for m in provider.calls[0]["messages"])
    assert search_ran.NOTE in told
    assert result.status == "unverified" and result.verified_p == 0.0
    # And a done the decider accepts is kept as before.
    brain, provider, _, _ = make(['done "searched"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}))
    assert asyncio.run(brain.run(TASK)).status == "done"


def test_the_note_names_no_send_return_or_delete():
    for word in ("send", "return", "delete", "submit"):
        assert word not in search_ran.NOTE.lower()
