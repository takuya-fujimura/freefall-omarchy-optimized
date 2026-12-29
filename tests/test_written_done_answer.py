"""A written done whose answer the element table does not back goes back to
the planner once (done_proof.answer_unbacked, part of written_done_check).

settings-006 (12 written false dones over 5 recorded sets): "Is this Mac in
light or dark mode?" answered "dark mode" from Finder's dark menu bar,
without opening the setting; the Mac was in Light mode.

Fake planner and decider, dry-run backend: no model, screen or input.
"""

import asyncio

from freefall.brain import done_proof as dp
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from test_brain import make
from test_elements import table

TASK = "Is this Mac in light or dark mode?"
FINDER = [
    dict(role="AXStaticText", value="Downloads"),
    dict(role="AXButton", title="Back"),
    dict(role="AXRow", title="Documents"),
]
PANE = [
    dict(role="AXButton", title="Auto"),
    dict(role="AXButton", title="Light"),
    dict(role="AXButton", title="Dark"),
]


def test_an_answer_from_the_screenshot_with_nothing_on_screen_naming_it_goes_back():
    why = dp.answer_unbacked(TASK, "This Mac is in Dark Mode.", FINDER)
    assert why == (
        'the answer says "dark", and nothing on screen shows "dark": open the place that shows it and read it there'
    )
    assert dp.written_done_check(TASK, [], FINDER, None, "This Mac is in Dark Mode.") == why


def test_an_answer_the_open_setting_shows_stands():
    assert dp.answer_unbacked(TASK, "This Mac is in Light mode.", PANE) is None
    assert dp.answer_unbacked(TASK, "Dark", PANE) is None  # named, no selection state to read


def test_an_option_that_reads_unselected_goes_back():
    radios = [
        dict(role="AXRadioButton", title="Light", value="1"),
        dict(role="AXRadioButton", title="Dark", value="0"),
    ]
    why = dp.answer_unbacked(TASK, "The Mac is in dark mode.", radios)
    assert why == 'the answer says "dark", but "dark" reads unselected on screen and "light" selected'
    assert dp.answer_unbacked(TASK, "The Mac is in light mode.", radios) is None


def test_answers_naming_both_options_or_neither_are_left_alone():
    assert dp.answer_unbacked(TASK, "Light mode, not dark mode.", FINDER) is None
    assert dp.answer_unbacked(TASK, "I could not tell.", FINDER) is None
    assert dp.answer_unbacked(TASK, "", FINDER) is None


def test_only_either_or_questions_with_named_options_are_judged():
    assert dp.answer_unbacked("Is Wi-Fi on or off?", "Wi-Fi is on.", FINDER) is None  # states, not names
    assert dp.answer_unbacked("Switch to dark mode", "Dark mode is on", FINDER) is None  # not a question
    assert dp.answer_unbacked("What is the first headline?", "News", FINDER) is None  # no options
    rows = [dict(role="AXStaticText", value="From: Alice")]
    assert dp.answer_unbacked("Is the first email from Bob or Alice?", "It is from Alice.", rows) is None
    assert dp.answer_unbacked("Is the first email from Bob or Alice?", "It is from Bob.", rows) is not None


def test_no_table_leaves_the_answer_alone():
    assert dp.written_done_check(TASK, [], None, None, "This Mac is in Dark Mode.") is None


def test_a_run_with_no_lines_gets_only_the_answer_check():
    # The other checks need the run's lines (the loop never ran them on a
    # lineless done): a save task answered with no lines is not judged here.
    assert dp.written_done_check("save the draft", [], FINDER, None, "Saved.") is None


def run(rows, script):
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, provider, _, _ = make(script, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    brain.elements = ElementStore()
    frame = brain.ring.newest()
    brain.elements.put(
        table(
            *[dict(r, n=i, x=10, y=10 + 20 * i, w=50, h=16) for i, r in enumerate(rows, 1)],
            seq=frame.seq,
            size=(frame.width, frame.height),
        )
    )
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    result = asyncio.run(brain.run(TASK))
    return result, provider, [f for k, f in events if k == "done_sent_back"]


def test_a_lineless_answer_from_the_screenshot_goes_back_once_then_is_judged():
    script = ['done "This Mac is in Dark Mode."\n', 'done "This Mac is in Dark Mode."\n']
    result, provider, sent = run(FINDER, script)
    assert len(sent) == 1 and 'nothing on screen shows "dark"' in sent[0]["reason"]
    assert 'nothing on screen shows "dark"' in provider.calls[-1]["messages"][1].content
    assert result.status == "done" and len(provider.calls) == 2, result  # the second done is judged as always


def test_an_answer_the_table_backs_is_not_sent_back():
    result, provider, sent = run(PANE, ['done "This Mac is in Light mode."\n'])
    assert not sent and result.status == "done" and len(provider.calls) == 1, result
