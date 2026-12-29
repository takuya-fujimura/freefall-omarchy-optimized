"""A done on a jump-to-a-section task, after a Find-bar search with no
section in the browser address, goes back (done_proof.find_bar_section;
real-317 p1, W-ac2: Find stopped on "Cause of death" in the infobox). Only
ever a reason to send a done back."""

from types import SimpleNamespace

import pytest

from freefall.brain import done_proof as dp
from freefall.brain.table_proof import Ran

TASK = "open Wikipedia's article on Marie Curie and jump to the part about her death"


def address(value):
    return {"role": "AXTextField", "label": "Address and search bar", "value": value}


ARTICLE = [address("en.wikipedia.org/wiki/Marie_Curie")]
SECTION = [address("en.wikipedia.org/wiki/Marie_Curie#Death")]


def ran(turn, verb, text="", keys=()):
    return Ran(turn=turn, verb=verb, ok=True, asked=False, text=text, keys=tuple(keys))


# real-317 p1: the article opened, then Cmd+F, "Death", Return, Return.
FOUND = [
    ran(1, "type", text="en.wikipedia.org/wiki/Marie_Curie"),
    ran(1, "press", keys=("return",)),
    ran(2, "press", keys=("cmd", "f")),
    ran(3, "type", text="Death"),
    ran(3, "press", keys=("return",)),
    ran(4, "press", keys=("return",)),
]


def test_a_find_bar_match_is_not_the_section():
    assert dp.find_bar_section(TASK, FOUND, ARTICLE) == dp.FIND_BAR_SECTION
    start = [address("chrome://newtab")]  # the run began on a new tab
    assert dp.written_done_check(TASK, FOUND, ARTICLE, start) == dp.FIND_BAR_SECTION


def test_the_early_done_is_refused_too():
    after = SimpleNamespace(elements=dict(enumerate(ARTICLE)))
    assert dp.contradicts(TASK, FOUND, after, acting_turn=4) == dp.FIND_BAR_SECTION


@pytest.mark.parametrize(
    "task, lines, rows",
    [
        # the address names the section (the contents entry was pressed, or a #link)
        (TASK, FOUND, SECTION),
        # the contents entry was pressed after the find search
        (TASK, [*FOUND, ran(5, "el_press")], SECTION),
        (TASK, [*FOUND, ran(5, "click")], ARTICLE),
        # no find search at all
        (TASK, FOUND[:2] + [ran(2, "el_press")], ARTICLE),
        # the find search was not the last acting turn
        (TASK, [*FOUND, ran(5, "scroll")], ARTICLE),
        # a task that does not ask for a part of the page
        ("find the word death on this page", FOUND, ARTICLE),
        ("open Wikipedia's article on Marie Curie", FOUND, ARTICLE),
        # no address field read on the judged table nor on any planned-on table
        (TASK, FOUND, [{"role": "AXStaticText", "value": "Death"}]),
    ],
)
def test_nothing_else_is_sent_back(task, lines, rows):
    assert dp.find_bar_section(task, lines, rows) is None


@pytest.mark.parametrize(
    "task",
    [
        "go to the section on the history of the city",
        "scroll to the part about the Nobel prizes",
        "skip to the paragraph about the trial",
    ],
)
def test_other_section_wordings(task):
    assert dp.find_bar_section(task, FOUND, ARTICLE) == dp.FIND_BAR_SECTION


def _table(*rows):
    return SimpleNamespace(elements=dict(enumerate(rows)))


def test_the_latest_planned_on_address_stands_in_while_the_find_bar_hides_it():
    # Chrome lists no address field while its Find bar is open (real-317 p1).
    lines = [Ran(t.turn, t.verb, t.ok, t.asked, text=t.text, keys=t.keys, table=_table(*ARTICLE)) for t in FOUND]
    find_bar_only = [{"role": "AXTextField", "label": "Find", "value": "Death"}]
    assert dp.find_bar_section(TASK, lines, find_bar_only) == dp.FIND_BAR_SECTION
    at_section = [Ran(t.turn, t.verb, t.ok, t.asked, text=t.text, keys=t.keys, table=_table(*SECTION)) for t in FOUND]
    assert dp.find_bar_section(TASK, at_section, find_bar_only) is None


FIND_BAR_ONLY = [{"role": "AXTextField", "label": "Find", "value": "Death"}]


def _planned(turn, verb, table, text="", keys=()):
    return Ran(turn, verb, True, False, text=text, keys=tuple(keys), table=table)


def test_only_the_find_lines_own_table_stands_in():
    # The find line was planned on a table with no address; an earlier turn's
    # table read the article without a fragment. Nothing stands in.
    old = _table(*ARTICLE)
    none = _table({"role": "AXStaticText", "value": "Marie Curie"})
    lines = [
        _planned(1, "type", old, text="en.wikipedia.org/wiki/Marie_Curie"),
        _planned(1, "press", old, keys=("return",)),
        _planned(2, "press", none, keys=("cmd", "f")),
        _planned(3, "type", none, text="Death"),
        _planned(3, "press", none, keys=("return",)),
    ]
    assert dp.find_bar_section(TASK, lines, FIND_BAR_ONLY) is None


def test_a_turn_that_navigates_before_the_find_gets_no_stand_in():
    # One batched turn: cmd+l, type, Return, cmd+f, type. Its table is the
    # old page (an address with no fragment); after it no address field is
    # listed. The searched page is not the old one: no send-back.
    old = _table(*ARTICLE)
    lines = [
        _planned(1, "press", old, keys=("cmd", "l")),
        _planned(1, "type", old, text="en.wikipedia.org/wiki/Marie_Curie#Death"),
        _planned(1, "press", old, keys=("return",)),
        _planned(1, "press", old, keys=("cmd", "f")),
        _planned(1, "type", old, text="Death"),
    ]
    assert dp.find_bar_section(TASK, lines, FIND_BAR_ONLY) is None
    after = SimpleNamespace(elements=dict(enumerate(FIND_BAR_ONLY)))
    assert dp.contradicts(TASK, lines, after, acting_turn=1) is None


def test_a_wait_before_the_find_still_lets_its_table_stand_in():
    old = _table(*ARTICLE)
    lines = [
        _planned(2, "wait", old),
        _planned(2, "press", old, keys=("cmd", "f")),
        _planned(3, "type", old, text="Death"),
        _planned(3, "press", old, keys=("return",)),
    ]
    assert dp.find_bar_section(TASK, lines, FIND_BAR_ONLY) == dp.FIND_BAR_SECTION
