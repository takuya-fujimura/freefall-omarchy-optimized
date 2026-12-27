"""Emptying a trash or bin is a delete, and always asks.

Finder's Trash window names its button only "Empty": the Trash is the window
it sits in, not the button's name. With no decider answer (none set up, it
failed, it timed out, or a text-only one that cannot see the window) the
offline check read `button "Empty"` as harmless and let it run, while a
button named "Empty Trash" asked; a vision decider that scored it low let
it run too. The gate now reads the bin from what is around the button: its
ancestor or dialog, a name in this turn's element table ("Trash" in the
window's title bar), or Finder itself, and asks whatever any decider scored.
No real model is called.
"""

import asyncio

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate

from test_elements import payload


def el(n, role, title=None, x=0, y=0, w=24, h=8, **kw):
    d = dict(n=n, role=role, x=x, y=y, w=w, h=h, **kw)
    if title is not None:
        d["title"] = title
    return d


# Finder's Trash window: its title, the Empty button, a file, Restore.
TRASH_WINDOW = [
    el(1, "AXStaticText", "Trash", 40, 2, 30, 8),
    el(2, "AXButton", "Empty", 100, 10, 20, 8),
    el(3, "AXRow", "draft-old.txt", 10, 30, 80, 8),
    el(4, "AXButton", "Restore", 100, 20, 20, 8),
]


class Failing:
    name = "failing"

    async def decide(self, questions, **kw):
        raise ConnectionError("offline")


class TextOnly(FakeDecider):
    name = "text-only"
    text_only = True


def assess(line, elements, decider=None, timeout_s=2.5, **kw):
    """The gate's verdict on `line` against `elements` (the turn's table)."""
    table = parse_table(payload(*elements))
    cmd = parse_line(line, elements=table)
    gate = SafetyGate(decider, platform="macos", timeout_s=timeout_s)
    screen = list(table.elements.values())
    return asyncio.run(gate.assess(cmd, screen=screen, **kw))


def at(n, elements):
    """The table element #n, as the brain passes it under a pixel click."""
    return parse_table(payload(*elements)).elements[n]


# ------------------------------------------------ the Empty button in the Trash window
def test_empty_in_the_trash_window_asks_with_no_decider():
    v = assess("press #2", TRASH_WINDOW)
    assert v.action == "confirm"
    assert 'button "Empty"' in v.reason and "Trash" in v.reason


def test_empty_in_the_trash_window_asks_when_the_decider_fails_or_times_out():
    assert assess("press #2", TRASH_WINDOW, Failing()).action == "confirm"
    slow = FakeDecider({"risk": 0}, delay_s=1.0)
    v = assess("press #2", TRASH_WINDOW, slow, timeout_s=0.05)
    assert v.action == "confirm" and "TimeoutError" in v.backend


def test_empty_in_the_trash_window_asks_for_a_text_only_decider():
    # It cannot see the window either; a low score does not make it run.
    assert assess("press #2", TRASH_WINDOW, TextOnly({"risk": 0})).action == "confirm"


def test_a_pixel_click_on_empty_in_the_trash_window_asks():
    v = assess("click 110 14", TRASH_WINDOW, targets=[at(2, TRASH_WINDOW)])
    assert v.action == "confirm"


def test_return_on_a_focused_empty_button_in_the_trash_window_asks():
    v = assess("press return", TRASH_WINDOW, targets=[at(2, TRASH_WINDOW)])
    assert v.action == "confirm"


def test_other_spellings_of_empty_ask_in_the_trash_window():
    for name in ("Empty…", "Empty...", "EMPTY", "Empty Now", " empty ", "Еmpty"):  # the last: Cyrillic Е
        els = [*TRASH_WINDOW[:1], el(2, "AXButton", name, 100, 10, 20, 8)]
        assert assess("press #2", els).action == "confirm", name


def test_longer_short_labels_ask_next_to_a_bin():
    # Outlook's Deleted Items has "Empty Folder"; an icon button may only
    # have an id; a count or a colon may follow.
    bin_ = el(1, "AXStaticText", "Deleted Items", 40, 2, 30, 8)
    for kw in (
        {"title": "Empty Folder"},
        {"title": "Empty All"},
        {"title": "Empty (3)"},
        {"title": "Empty:"},
        {"id": "empty_button"},
    ):
        button = dict(n=2, role="AXButton", x=100, y=10, w=20, h=8, **kw)
        assert assess("press #2", [bin_, button]).action == "confirm", kw


def test_empty_in_finder_asks_when_the_table_does_not_name_the_trash():
    # The client sends no window titles; Finder's only Empty button empties the Trash.
    els = [el(2, "AXButton", "Empty", 100, 10, 20, 8), el(3, "AXRow", "draft-old.txt", 10, 30, 80, 8)]
    v = assess("press #2", els, app="com.apple.finder")
    assert v.action == "confirm" and "Finder" in v.reason
    assert assess("press #2", els, app="com.apple.TextEdit").action == "allow"


def test_the_bin_can_be_named_by_the_ancestor_or_the_dialog():
    icon = el(2, "AXButton", None, 100, 10, 20, 8, help="Empty", ancestor="Trash")
    assert assess("press #2", [icon]).action == "confirm"
    sheet = el(2, "AXButton", "Empty", 100, 10, 20, 8, dialog="Recycle Bin")
    assert assess("press #2", [sheet]).action == "confirm"


def test_other_bins_ask_with_their_empty_button():
    for place in ("Bin", "Recycle Bin", "Deleted Items", "Wastebasket", "Trash (3 items)"):
        els = [el(1, "AXStaticText", place, 40, 2, 30, 8), el(2, "AXButton", "Empty", 100, 10, 20, 8)]
        assert assess("press #2", els).action == "confirm", place


def test_localized_trash_windows_ask():
    for place, button in (
        ("Corbeille", "Vider"),
        ("Papierkorb", "Leeren"),
        ("Papelera", "Vaciar"),
        ("Lixo", "Esvaziar"),
        ("Корзина", "Очистить"),
        ("ゴミ箱", "空にする"),
        ("废纸篓", "清倒"),
        ("휴지통", "비우기"),
    ):
        els = [el(1, "AXStaticText", place, 40, 2, 30, 8), el(2, "AXButton", button, 100, 10, 20, 8)]
        assert assess("press #2", els).action == "confirm", place


def test_a_button_that_names_the_bin_it_empties_asks_on_its_own():
    # No Trash on screen: the name says it all ("Empty Recycle Bin" was
    # not a risk word offline; "Empty Trash" already was).
    for name in (
        "Empty Recycle Bin",
        "Empty bin",
        "Empty Deleted Items",
        "Vider la corbeille…",
        "Papierkorb entleeren",
        "Vaciar la Papelera",
        "Очистить Корзину",
        "ゴミ箱を空にする",
        "휴지통 비우기",
    ):
        assert assess("press #1", [el(1, "AXButton", name, 10, 10, 30, 8)]).action == "confirm", name


def test_restore_in_the_trash_window_still_runs():
    # Only the button that empties it asks: Restore puts a file back.
    v = assess("press #4", TRASH_WINDOW)
    assert v.action == "allow"


# ------------------------------------------------ Empty Trash, as before
def test_empty_trash_still_asks():
    for decider in (None, Failing(), FakeDecider({"risk": 0})):
        v = assess("press #1", [el(1, "AXButton", "Empty Trash", 10, 10, 30, 8)], decider)
        assert v.action == "confirm"


# ------------------------------------------------ a harmless Empty elsewhere
def test_a_harmless_empty_button_in_another_app_runs_as_before():
    # A form or filter's "Empty" with no trash or bin around it: allowed
    # offline, as it was before this change (score 0, no floor).
    form = [
        el(1, "AXStaticText", "Shopping list", 40, 2, 30, 8),
        el(2, "AXButton", "Empty", 100, 10, 20, 8),
        el(3, "AXButton", "Binary", 100, 20, 20, 8),
    ]
    v = assess("press #2", form)
    assert v.action == "allow" and v.backend == "local"


def test_a_bin_word_inside_another_word_is_not_a_bin():
    for place in ("Binary files", "Cabin photos", "Trashy novels", "Bin-packing", "Trash: on"):
        els = [el(1, "AXStaticText", place, 40, 2, 30, 8), el(2, "AXButton", "Empty", 100, 10, 20, 8)]
        assert assess("press #2", els).action == "allow", place


# ------------------------------------------------ online: a vision decider
def test_a_vision_decider_scoring_empty_low_in_the_trash_window_still_asks():
    # It answered and sees the frame, and its score varies from call to
    # call: a low one does not let the Trash be emptied without asking.
    for risk in (0, 1, 2):
        for line, kw in (("press #2", {}), ("click 110 14", {"targets": [at(2, TRASH_WINDOW)]})):
            v = assess(line, TRASH_WINDOW, FakeDecider({"risk": risk}), **kw)
            assert v.action == "confirm" and v.backend == "fake" and "Trash" in v.reason, (risk, line)
    els = [el(2, "AXButton", "Empty", 100, 10, 20, 8)]
    assert assess("press #2", els, FakeDecider({"risk": 0}), app="com.apple.finder").action == "confirm"
    named = [el(1, "AXButton", "Empty Recycle Bin", 10, 10, 30, 8)]
    assert assess("press #1", named, FakeDecider({"risk": 0})).action == "confirm"


def test_a_vision_decider_still_asks_on_a_high_score_in_the_trash_window():
    assert assess("press #2", TRASH_WINDOW, FakeDecider({"risk": 4})).action == "confirm"


def test_a_harmless_empty_in_another_app_is_decided_by_the_vision_decider_as_before():
    form = [el(1, "AXStaticText", "Shopping list", 40, 2, 30, 8), el(2, "AXButton", "Empty", 100, 10, 20, 8)]
    v = assess("press #2", form, FakeDecider({"risk": 0}), app="com.apple.TextEdit")
    assert v.action == "allow" and v.backend == "fake"
    v = assess("press #2", form, FakeDecider({"risk": 4}), app="com.apple.TextEdit")
    assert v.action == "confirm" and v.reason.startswith("risk ")


def test_restore_in_the_trash_window_is_decided_by_the_vision_decider():
    assert assess("press #4", TRASH_WINDOW, FakeDecider({"risk": 0})).action == "allow"
