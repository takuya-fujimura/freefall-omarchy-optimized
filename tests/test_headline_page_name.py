"""A done that names the page's own name as its headline is sent back once,
then not taken (done_proof.headline_is_page_name).

Found on "What's the first headline on this page?" at /news.html: two runs
answered "Local library opens late", a third, on the same table, answered
"News", the page heading above the first headline, and step_done took it.
The run said its answer and wrote done in one turn with no action, so
written_done_check had nothing to read. The rows follow that page's table.

Fake planner and decider; no model, screen or input.
"""

import asyncio

from freefall.brain import done_proof as dp
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from test_brain import _live
from test_elements import table

TASK = "What's the first headline on this page?"
ADDRESS = dict(
    role="AXTextField", title="smart search field", value="127.0.0.1:8080/news.html", x=400, y=45, w=470, h=22
)
PAGE = [
    ADDRESS,
    dict(role="AXStaticText", value="News", x=90, y=100, w=55, h=17),
    dict(role="AXStaticText", value="Local library opens late", x=90, y=147, w=206, h=17),
    dict(role="AXStaticText", value="From Monday until nine.", x=90, y=185, w=133, h=17),
    dict(role="AXStaticText", value="New bike lanes downtown", x=90, y=224, w=226, h=17),
]
WRONG = 'The first headline on this page is "News".'
RIGHT = 'The first headline on this page is "Local library opens late".'


def test_the_page_heading_named_as_the_headline_goes_back():
    assert dp.headline_is_page_name(TASK, WRONG, PAGE) == dp.HEADLINE_IS_PAGE_NAME
    assert "News" not in dp.HEADLINE_IS_PAGE_NAME  # it quotes nothing


def test_the_first_headline_stands():
    assert dp.headline_is_page_name(TASK, RIGHT, PAGE) is None
    # A headline that shares a word with the page name.
    news_page = [*PAGE, dict(role="AXStaticText", value="News of the week", x=90, y=262, w=150, h=17)]
    assert dp.headline_is_page_name(TASK, 'The first headline is "News of the week".', news_page) is None
    # No quote: nothing to compare.
    assert dp.headline_is_page_name(TASK, "The first headline is News.", PAGE) is None


def test_a_page_that_is_only_its_name_is_not_judged():
    assert dp.headline_is_page_name(TASK, WRONG, PAGE[:2]) is None


def test_the_tab_title_counts_with_its_site_suffix_stripped():
    tab = dict(role="AXRadioButton", title="Today - Example News", value="1", x=200, y=10, w=200, h=24)
    rows = [tab, *PAGE[1:]]  # no address field
    assert dp.headline_is_page_name(TASK, 'The top story is "Today".', rows) == dp.HEADLINE_IS_PAGE_NAME
    assert dp.headline_is_page_name(TASK, 'The top story is "Today - Example News".', rows) is not None
    unselected = [dict(tab, value="0"), *PAGE[1:]]
    assert dp.headline_is_page_name(TASK, 'The top story is "Today".', unselected) is None


def test_only_a_headline_question_is_judged():
    assert dp.headline_is_page_name("What does this page say about bikes?", WRONG, PAGE) is None
    assert dp.headline_is_page_name("open the news page", WRONG, PAGE) is None


# The top story opened: its tab is selected and its title is the page's name.
ARTICLE = [
    dict(role="AXRadioButton", title="Local library opens late - Example News", value="1", x=200, y=10, w=260, h=24),
    dict(role="AXTextField", title="smart search field", value="127.0.0.1:8080/library.html", x=400, y=45, w=470, h=22),
    dict(role="AXStaticText", value="Local library opens late", x=90, y=100, w=206, h=17),
    dict(role="AXStaticText", value="From Monday the library stays open until nine.", x=90, y=147, w=330, h=17),
]
OPEN_TASK = "Open the top story on the news page"
OPENED = "Opened the top story, 'Local library opens late'."


def test_an_open_the_top_story_done_naming_its_tab_title_stands():
    assert dp.headline_is_page_name(OPEN_TASK, 'Opened the top story, "Local library opens late".', ARTICLE) is None
    assert dp.headline_is_page_name("Click the first article", 'Opened "Local library opens late".', ARTICLE) is None
    # The same answer to a question about the page's headline is judged.
    assert dp.headline_is_page_name(TASK, '"Local library opens late"', ARTICLE) == dp.HEADLINE_IS_PAGE_NAME


def run(answers, task=TASK, page=PAGE, script=None):
    """Say then done with no action, one turn per answer (or the script given)."""
    if script is None:
        script = [f'say "{a}"\ndone "{a}"\n'.replace('"News"', "'News'") for a in answers]
    brain, _, _, _ = _live(script, decider=FakeDecider({"risk": 0, "step_done": 0.95}), early_done_threshold=None)
    f = brain.ring.newest()
    brain.elements = ElementStore()
    rows = [dict(r, n=i) for i, r in enumerate(page, 1)]
    brain.elements.put(table(*rows, seq=f.seq, size=(f.width, f.height)))
    events = []
    log = brain._log
    brain._log = lambda kind, **kw: (events.append((kind, kw)), log(kind, **kw))
    return asyncio.run(brain.run(task)), events


def judged(events, result):
    """The headline check sent the done back or ended the run on it."""
    return dp.HEADLINE_IS_PAGE_NAME in [
        kw.get("reason") for k, kw in events if k in ("done_sent_back", "done_check")
    ] or (dp.HEADLINE_IS_PAGE_NAME in (result.error or ""))


def test_in_the_loop_an_open_the_top_story_done_is_taken():
    # Done a turn after the open, quoting the opened article's tab title.
    result, events = run([OPENED], task=OPEN_TASK, page=ARTICLE)
    assert result.status == "done" and not judged(events, result), result


def test_a_done_in_a_turn_that_acted_is_not_judged_and_the_planned_table_is_read():
    brain, _, _, _ = _live([], decider=FakeDecider({"risk": 0}), early_done_threshold=None)
    f = brain.ring.newest()
    brain.task, brain._turn_said_from = TASK, len(brain.said)
    planned = table(*[dict(r, n=i) for i, r in enumerate(PAGE, 1)], seq=f.seq, size=(f.width, f.height))
    brain.table, brain._turn_mutated = planned, False
    assert brain._headline_check(WRONG) == dp.HEADLINE_IS_PAGE_NAME
    # An acting line ran this turn (it may have opened the story the done
    # names): not judged.
    brain._turn_mutated = True
    assert brain._headline_check(WRONG) is None
    # The table this turn was planned on, not a newer one: none planned, none read.
    brain._turn_mutated = False
    brain.elements = ElementStore()
    brain.elements.put(planned)
    brain.table = None
    assert brain._headline_check(WRONG) is None


def test_in_the_loop_a_say_then_done_naming_the_page_goes_back_once_then_ends():
    result, events = run(["The first headline on this page is 'News'."] * 3)
    assert [kw["reason"] for k, kw in events if k == "done_sent_back"] == [dp.HEADLINE_IS_PAGE_NAME]
    assert result.status == "unverified", result
    result, events = run(["The first headline on this page is 'Local library opens late'."])
    assert result.status == "done" and not [k for k, _ in events if k == "done_sent_back"], result
