"""A search task's written done is kept when the browser's address field
shows a new results address, on the right host, whose query holds the asked
words, after the run typed those words and submitted them
(table_proof.search_proved). Only ever a reason to keep a done: anything it
cannot prove goes to step_done as before."""

import pytest

from freefall.brain import table_proof as tp
from freefall.brain.table_proof import Ran


def address(value):
    return {
        "role": "AXTextField",
        "label": "smart search field",
        "id": "WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD",
        "value": value,
    }


SAFARI = address("127.0.0.1:8080/search.html?q=new+york")
START = [address("127.0.0.1:8080/search.html")]  # real-026's start page
PAGE_FIELD = {"role": "AXSearchField", "title": "Search", "label": "Search"}


def ran(turn, verb, text="", keys=()):
    return Ran(turn=turn, verb=verb, ok=True, asked=False, text=text, keys=tuple(keys))


def typed(text):
    return [ran(1, "el_type", text=text), ran(1, "press", keys=("return",))]


TYPED = typed("new york")


def test_real_026_the_results_address_proves_the_search():
    # A test run: the page's own field was empty, step_done said 0.37.
    assert tp.search_proved("search this site for new york", TYPED, [SAFARI, PAGE_FIELD], START)


@pytest.mark.parametrize(
    "task, text, before, value",
    [
        (
            "search Google for the population of Canada",
            "population of Canada",
            [address("https://www.google.com/")],
            "https://www.google.com/search?q=population+of+canada&hl=en",
        ),
        ("look up new york", "new york", [address("https://duckduckgo.com/")], "https://duckduckgo.com/?q=new+york"),
        ("Search for new york.", "New York", START, "127.0.0.1:8080/search.html?q=New+York"),
        ("search for new york", "new york", [address("example.com")], "https://www.bing.com/search?q=new+york"),
    ],
)
def test_other_results_addresses_prove_their_search(task, text, before, value):
    assert tp.search_proved(task, typed(text), [address(value)], before)


@pytest.mark.parametrize(
    "task, lines, rows, before",
    [
        # "this site", proved via a Google results address on another host
        ("search this site for new york", TYPED, [address("https://www.google.com/search?q=new+york")], START),
        # "this site" with no start page to compare
        ("search this site for new york", TYPED, [SAFARI], None),
        # Google named, results on another host
        ("search Google for new york", TYPED, [address("https://duckduckgo.com/?q=new+york")], START),
        # the results address was already there when the run started
        ("search this site for new york", TYPED, [SAFARI], [SAFARI]),
        # the last typing does not hold the asked words
        ("search this site for new york", typed("boston"), [SAFARI], START),
        ("search this site for new york", typed("new"), [SAFARI], START),
        # the query in the address is not what was asked
        ("search this site for new york", TYPED, [address("127.0.0.1:8080/search.html?q=new")], START),
        # no Return or press after the typing: nothing was asked for yet
        ("search this site for new york", [ran(1, "el_type", text="new york")], [SAFARI], START),
        # no typing at all
        ("search this site for new york", [ran(1, "click")], [SAFARI], START),
        # more to do than the search
        (
            "search Google for python and open the first result",
            typed("python"),
            [address("google.com/search?q=python")],
            None,
        ),
        (
            "use Google to find the official Python website and open it",
            typed("python"),
            [address("google.com/search?q=python")],
            None,
        ),
        # not a search task
        ("open new york times", TYPED, [SAFARI], START),
        # the value is in the page's field, not the address field
        ("search this site for new york", TYPED, [dict(PAGE_FIELD, value="?q=new+york")], START),
        # an address being edited (spaces, no results URL)
        ("search this site for new york", TYPED, [address("new york")], START),
    ],
)
def test_nothing_else_is_proved(task, lines, rows, before):
    assert not tp.search_proved(task, lines, rows, before)


# The early done (table_proof.prove): the "page may still load" refusal after
# Return gives way when the address proves the asked search (real-026,
# A test run: q=new+york after turn 1, the early done was refused at p 0.45).
def _early(start_value, after_value, task="search this site for new york", text="new york"):
    from types import SimpleNamespace

    from freefall.elements import parse_table
    from test_elements import H, W, payload

    def row(value):
        return dict(
            n=1,
            role="AXTextField",
            label="smart search field",
            id="WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD",
            value=value,
            x=10,
            y=4,
            w=200,
            h=20,
        )

    page = dict(n=2, role="AXSearchField", title="Search", label="Search", x=10, y=40, w=100, h=20)
    before = parse_table(payload(row(start_value), page, table="t1", seq=1))
    after = parse_table(payload(row(after_value), page, table="t2", seq=3))
    lines = [
        Ran(1, "el_type", True, False, element=before.get(2), text=text, table=before),
        Ran(1, "press", True, False, keys=("return",), table=before),
    ]
    return tp.prove(task, lines, 2, after, SimpleNamespace(seq=3, width=W, height=H))


def test_the_early_done_after_return_is_proved_by_the_results_address():
    assert _early("127.0.0.1:8080/search.html", "127.0.0.1:8080/search.html?q=new+york") is None


@pytest.mark.parametrize(
    "start, after, task, text",
    [
        (
            "127.0.0.1:8080/search.html",
            "127.0.0.1:8080/search.html?q=boston",
            "search this site for new york",
            "new york",
        ),
        (
            "127.0.0.1:8080/search.html?q=new+york",
            "127.0.0.1:8080/search.html?q=new+york",
            "search this site for new york",
            "new york",
        ),
        (
            "127.0.0.1:8080/search.html",
            "https://www.google.com/search?q=new+york",
            "search this site for new york",
            "new york",
        ),
        (
            "127.0.0.1:8080/search.html",
            "127.0.0.1:8080/search.html?q=new+york",
            "search this site for new york",
            "boston",
        ),
        (
            "127.0.0.1:8080/search.html",
            "127.0.0.1:8080/search.html?q=new+york",
            "Type new york and press Return",
            "new york",
        ),
    ],
)
def test_the_early_done_refusal_stays_otherwise(start, after, task, text):
    assert _early(start, after, task, text) == "the last line was Return: the page may still load"
