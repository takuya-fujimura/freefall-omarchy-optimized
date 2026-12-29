"""A written done while the word typed last is still under the system's
autocorrection suggestion is sent back once (done_proof.autocorrect_pending).

Two Drive runs of "Add milk to my shopping list note" focused the note's
text, typed "milk" at the end of a line and wrote done. Notes kept the
autocorrection bubble "Milk ×" open, so the word stayed uncommitted: the
text area's value showed it, the note never stored it. The tables here are
the ones read after the last input of those runs (tests/fixtures).

No model, screen or input.
"""

import json
from pathlib import Path

from freefall.brain import done_proof
from freefall.brain.table_proof import Ran

TABLES = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "autocorrect_bubble_tables.json").read_text(encoding="utf-8")
)
TASK = "Add milk to my shopping list note"
TEXT_AREA = {"role": "AXTextArea", "x": 664, "y": 224, "w": 392, "h": 458}


def typed(text="\nmilk\n"):
    return [
        Ran(turn=1, verb="el_focus", ok=True, asked=False, element=TEXT_AREA),
        Ran(turn=1, verb="press", ok=True, asked=False, keys=("cmd", "end")),
        Ran(turn=1, verb="type", ok=True, asked=False, text=text),
    ]


def test_both_recorded_tables_send_the_done_back():
    for name in ("end_of_note", "after_first_line"):
        rows = TABLES[name]
        why = done_proof.autocorrect_pending(typed(), rows)
        assert why and why.startswith("the word typed last is still under the system's autocorrection"), name
        # Through the written-done check, as the loop calls it.
        assert done_proof.written_done_check(TASK, typed(), rows, rows) == why, name


def test_the_reason_quotes_nothing_typed():
    why = done_proof.autocorrect_pending(typed(), TABLES["end_of_note"])
    assert "milk" not in why.casefold()
    assert why == (
        "the word typed last is still under the system's autocorrection suggestion, so the app has not taken it: "
        "press the small close button just right of the word (press #N on it) to keep the word as typed, then check"
    )
    # The close button first: a click after the text or a space takes the
    # capitalized suggestion instead of the word as typed.
    assert "close button" in why and "escape" not in why.casefold() and "click just after" not in why


def bubble(value="Milk", enabled=False):
    return {"role": "AXStaticText", "x": 659, "y": 280, "w": 31, "h": 22, "value": value, "enabled": enabled}


CLOSE = {"role": "AXButton", "x": 696, "y": 287, "w": 9, "h": 9, "label": "close"}


def test_a_bubble_for_another_word_or_without_its_close_button_is_left_alone():
    assert done_proof.autocorrect_pending(typed(), [bubble(), CLOSE])  # the shape the tables have
    assert done_proof.autocorrect_pending(typed(), [bubble("Mile"), CLOSE]) is None  # not the last word typed
    assert done_proof.autocorrect_pending(typed(), [bubble()]) is None  # no close button
    assert done_proof.autocorrect_pending(typed(), [bubble(enabled=True), CLOSE]) is None  # ordinary text
    far = dict(CLOSE, x=900)
    assert done_proof.autocorrect_pending(typed(), [bubble(), far]) is None  # a close button elsewhere
    big = dict(CLOSE, w=40, h=30)
    assert done_proof.autocorrect_pending(typed(), [bubble(), big]) is None  # a window's close button


def test_nothing_typed_or_a_failed_type_is_not_judged():
    assert done_proof.autocorrect_pending([], [bubble(), CLOSE]) is None
    failed = typed()
    failed[-1] = Ran(turn=1, verb="type", ok=False, asked=False, text="milk")
    assert done_proof.autocorrect_pending(failed, [bubble(), CLOSE]) is None
    assert done_proof.autocorrect_pending(typed("123\n"), [bubble("123"), CLOSE]) is None  # no word
