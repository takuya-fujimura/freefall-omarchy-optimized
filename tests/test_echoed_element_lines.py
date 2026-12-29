"""An element line with the history's own words after it.

The planner's history named the element each line acted on (`press #11 on
searchfield "Search" (ok)`), and planners copied that into their replies.
The parser refused the line ("press #N takes no options") and six runs spent
their turns on it. The words are dropped when they name #N as this turn's
table has it; when they name another element, nothing is pressed. The rows
below are the recorded ones. No model, no screen, no input."""

import asyncio

import brain_host
import pytest
from test_named_press import W, el, make, table

from freefall.brain.loop import Brain
from freefall.commands import Command, LineParser, Rejected, parse_line
from freefall.typed_text import scrub


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


def parse(line, *rows):
    return parse_line(line, width=W, height=831, elements=table(*rows))


SEARCH = el(11, "Search", role="AXSearchField")
MUSIC = el(1, "Apple Music", role="AXSearchField", value="lofi")
FILE = el(17, "", role="AXTextField", value="setup-notes.txt", ancestor="list view")
FOLDER = el(12, "", role="AXStaticText", value="Documents", ancestor="sidebar")
ALL_DAY = el(12, "", role="AXStaticText", value="All Day:")


@pytest.mark.parametrize(
    "line, row",
    [
        ('press #11 on searchfield "Search"', SEARCH),  # real-026, two runs
        ('press #1 on searchfield "Apple Music" (ok)', MUSIC),  # real-404
        ('press #1 on searchfield "Apple Music"', MUSIC),
        ('press #17 on textfield in "list view"', FILE),  # finder-004: a row with no name of its own
        ('press #17 on textfield in "list view" (ok, the file is selected now)', FILE),
        ('press #12 on statictext in "sidebar"', FOLDER),
        ("press #12 on statictext (ok)", ALL_DAY),
        ('click #11 on searchfield "Search" (error: stale_target)', SEARCH),
    ],
)
def test_the_historys_words_after_a_press_are_dropped(line, row):
    n = line.split()[1]
    cmd = parse(line, row)
    assert isinstance(cmd, Command) and cmd == parse(f"press {n}", row)
    assert cmd.raw == cmd.as_written == f"press {n}"  # the copy never reaches the history or the client


def test_words_that_name_another_element_are_refused_with_both():
    # calendar-002: the planner wrote the Starts button, #12 was the text "All Day:".
    p = parse('press #12 on button "Starts"', ALL_DAY)
    assert isinstance(p, Rejected)
    assert 'button "Starts"' in p.reason and "#12 is statictext now" in p.reason
    for line in (
        'press #11 on button "Search"',
        'press #11 on searchfield "Searches" (ok)',
        "press #11 on searchfield",
    ):
        p = parse(line, SEARCH)
        assert isinstance(p, Rejected) and 'searchfield "Search"' in p.reason, line
    assert isinstance(parse('press #17 on textfield "list view"', FILE), Rejected)  # inside it, not called it


@pytest.mark.parametrize(
    "line",
    [
        'press #11 "Search" (ok)',
        'press #11 "Search" now',
        'press #11 "Search" "Go"',
        "press #11 Search",
        'rightclick #11 "Search"',
        "press #11 twice",
        "press #11 cmd",
        "press #11 (ok)",
        'press #11 on searchfield "Search" twice',
        'press #11 on searchfield "Search" was already run; the field is empty (ok)',
        'press #11 on searchfield "Search" = "x"',
        'rightclick #11 on searchfield "Search"',
    ],
)
def test_nothing_else_after_a_press_is_taken(line):
    p = parse(line, SEARCH)
    assert isinstance(p, Rejected) and "takes no options" in p.reason


PLAY = el(19, "Play")


@pytest.mark.parametrize("line", ['press #19 "Play"', 'click #19 "Play"', "press #19 'Play'"])
def test_a_quoted_name_alone_is_dropped_when_it_is_the_elements(line):
    cmd = parse(line, PLAY)  # real-202, four runs
    assert isinstance(cmd, Command) and cmd == parse("press #19", PLAY) and cmd.as_written == "press #19"


@pytest.mark.parametrize("name", ["Pause", "Pla", "Play video", "play", "Play ", ""])
def test_another_quoted_name_is_refused_with_both(name):
    p = parse(f'press #19 "{name}"', PLAY)
    assert isinstance(p, Rejected) and f'"{name}"' in p.reason and '#19 is button "Play" now' in p.reason


def test_a_quoted_name_never_presses_an_element_without_that_name():
    p = parse('press #11 "new york"', SEARCH)  # real-026: the text it meant to type
    assert isinstance(p, Rejected) and '"new york"' in p.reason and 'searchfield "Search"' in p.reason
    for row, line in ((FILE, 'press #17 "setup-notes.txt"'), (FILE, 'press #17 "list view"'), (FILE, 'press #17 ""')):
        assert isinstance(parse(line, row), Rejected)  # its value or its list, not its name
    assert isinstance(parse('focus #19 "Play"', PLAY), Rejected)  # press and click only


def test_focus_and_type_take_the_same_words():
    assert parse('focus #11 on searchfield "Search" (ok)', SEARCH) == parse("focus #11", SEARCH)
    assert parse('type #11 "new york" on searchfield "Search" (ok)', SEARCH) == parse('type #11 "new york"', SEARCH)
    for line in ('focus #11 on button "Go"', 'type #11 "new york" on button "Go"'):
        p = parse(line, SEARCH)
        assert isinstance(p, Rejected) and 'button "Go"' in p.reason and 'searchfield "Search"' in p.reason
    assert "takes no options" in parse("focus #11 now", SEARCH).reason
    # Text that only looks like it stays text.
    assert parse('type #11 "press it on button \\"Go\\""', SEARCH).args["text"] == 'press it on button "Go"'


def test_a_disabled_missing_or_unlisted_element_is_refused_as_before():
    off = {**SEARCH, "enabled": False}
    assert "disabled" in parse('press #11 on searchfield "Search"', off).reason
    assert parse('press #9 on searchfield "Search"', SEARCH).reason == parse("press #9 x", SEARCH).reason
    assert isinstance(parse_line('press #11 on searchfield "Search"'), Rejected)


def test_a_name_with_quotes_matches_as_the_history_writes_it():
    row = el(3, "Replace “a.txt” (ok)")
    assert isinstance(parse('press #3 on button "Replace “a.txt” (ok)" (ok)', row), Command)
    row = el(3, 'All "x" Clear')
    assert isinstance(parse('press #3 on button "All \\"x\\" Clear"', row), Command)


def history(line, row, status):
    from types import SimpleNamespace

    b = SimpleNamespace(confirmed=[], _confirmed_named={})
    Brain._note_element(b, parse(line, row), status)
    return Brain._planner_history(b)[0]


def test_the_history_reports_a_press_and_does_not_read_as_a_line():
    starts = el(12, "Starts")
    assert history("press #12", starts, "ok") == '#12 button "Starts" was pressed (ok)'
    assert history("press #12", starts, "denied: x") == '#12 button "Starts" was not pressed (denied: x)'
    assert (
        history("press #12", starts, "error: stale_target") == '#12 button "Starts" press failed (error: stale_target)'
    )
    assert history("press #12", starts, "sent, no acknowledgement: it may have run").startswith(
        '#12 button "Starts" press sent ('
    )
    assert history("focus #11", SEARCH, "ok") == '#11 searchfield "Search" was focused (ok)'
    for status in ("ok", "skipped: x", "error: x"):  # copied back, it runs nothing
        assert not isinstance(parse(history("press #12", starts, status), starts), Command)


def test_a_typed_value_stays_hidden_in_the_logged_history():
    line = history('type #11 "73"', SEARCH, "ok")  # short: found only by the shape of a type line
    assert line == 'type #11 "73" on searchfield "Search" (ok)'
    assert "73" not in scrub(line)


@pytest.mark.parametrize("named, sent", [("Search", [("el_press", 11, "t1")]), ("Starts", [])])
def test_the_gate_judges_the_echoed_line_as_press_n(named, sent):
    brain, provider, sink = make([f'press #11 on searchfield "{named}" (ok)\n'], table(SEARCH), max_turns=1)
    judged, real = [], brain.gate.assess

    async def assess(cmd, *args, **kw):
        judged.append(cmd.raw)
        return await real(cmd, *args, **kw)

    brain.gate.assess = assess
    asyncio.run(brain.run("search"))
    assert judged == ["press #11"] * len(sent) and sink.sent == sent


def test_a_streamed_reply_drops_the_words_too():
    lp = LineParser(width=W, height=831, elements=table(SEARCH), named=True)
    got = [c for part in ("press #11 on search", 'field "Sea', 'rch" (ok)\n') for c in lp.feed(part)]
    assert [c.raw for c in got] == ["press #11"]
