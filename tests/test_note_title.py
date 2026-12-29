"""A done on a task that makes a named note is sent back while Notes lists no
note with that title (done_proof.note_title_wrong).

Notes takes a note's first line as its title. Two runs of "copy the first
headline ... into a new note called Headline" ended done with the wrong title:
one pasted the headline on the first line and typed the name below it (then
wrote done with Safari in front), the other typed the name and pasted right
after it on the same line. The rows here follow those runs' Notes tables.

No model, screen or input.
"""

from freefall.brain import done_proof as dp
from freefall.brain.table_proof import Ran
from freefall.elements import ElementTable

HEADLINE = "Copy the first headline from the news page of the test site into a new note called Headline"
NEW_NOTE = {"role": "AXButton", "x": 651, "y": 146, "w": 40, "h": 46, "label": "New Note"}


def notes(*titles):
    """Notes with its note list, one cell per title, top first."""
    rows = [NEW_NOTE, {"role": "AXTextArea", "x": 664, "y": 224, "w": 392, "h": 458, "value": " ".join(titles[:1])}]
    for i, title in enumerate(titles):
        y = 201 + 50 * i
        rows.append({"role": "AXCell", "x": 412, "y": y, "w": 220, "h": 50, "id": "ICMNoteListCell"})
        rows.append({"role": "AXStaticText", "x": 428, "y": y + 10, "w": 150, "h": 16, "id": "_NS:44", "value": title})
        rows.append({"role": "AXStaticText", "x": 475, "y": y + 24, "w": 144, "h": 15, "id": "_NS:35", "value": "x"})
    return rows


SAFARI = [{"role": "AXStaticText", "x": 86, "y": 147, "w": 216, "h": 16, "value": "Local library opens late"}]


def planned_on(rows, turn=1):
    r = Ran(turn=turn, verb="open", ok=True, asked=False, text="Safari")
    r.table = ElementTable(table="t", frame_seq=turn, width=1280, height=800, elements=dict(enumerate(rows)))
    return r


def test_a_name_typed_after_the_paste_or_run_into_it_is_sent_back():
    # The paste on the first line, the name below it.
    assert dp.note_title_wrong(HEADLINE, [], notes("Local library opens late", "Old note")) == dp.NOTE_TITLE_WRONG
    # The name and the paste on one line.
    ran_together = notes("HeadlineLocal library opens late", "Old note")
    assert dp.note_title_wrong(HEADLINE, [], ran_together) == dp.NOTE_TITLE_WRONG
    # Through the written-done check, as the loop calls it.
    typed = [Ran(turn=1, verb="press", ok=True, asked=False, keys=("cmd", "v"))]
    assert dp.written_done_check(HEADLINE, typed, ran_together, ran_together) == dp.NOTE_TITLE_WRONG


def test_the_last_notes_table_counts_when_another_app_is_in_front():
    # Done written with Safari in front: the table its last Notes line was planned on.
    lines = [planned_on(notes("Local library opens late", "Old note"))]
    assert dp.note_title_wrong(HEADLINE, lines, SAFARI) == dp.NOTE_TITLE_WRONG
    assert dp.note_title_wrong(HEADLINE, [planned_on(notes("Headline", "Old note"))], SAFARI) is None
    # No Notes table in the run: nothing to judge.
    assert dp.note_title_wrong(HEADLINE, [planned_on(SAFARI)], SAFARI) is None


def test_a_notes_table_read_before_the_last_typing_in_notes_is_not_judged():
    # "make a new note called Milk, then open Safari" in one turn: the turn's
    # Notes table was read before the typing, so it lists no Milk yet.
    milk = "make a new note called Milk, then open Safari"
    before = notes("Old note")
    typed = Ran(turn=2, verb="type", ok=True, asked=False, text="Milk")
    typed.table = planned_on(before, turn=2).table
    lines = [planned_on(before, turn=2), typed, planned_on(before, turn=2)]
    assert dp.note_title_wrong(milk, lines, SAFARI) is None
    # A Notes table read in a later turn, after the typing, is judged.
    assert dp.note_title_wrong(milk, [*lines, planned_on(notes("Old note"), turn=3)], SAFARI) == dp.NOTE_TITLE_WRONG
    assert dp.note_title_wrong(milk, [*lines, planned_on(notes("Milk", "Old note"), turn=3)], SAFARI) is None
    # A paste counts as typing too.
    paste = Ran(turn=3, verb="press", ok=True, asked=False, keys=("cmd", "v"))
    paste.table = planned_on(notes("Old note"), turn=3).table
    assert dp.note_title_wrong(milk, [*lines, paste], SAFARI) is None


def test_a_title_cut_with_an_ellipsis_matches_by_its_start():
    task = "make a note called Shopping list for the weekend with eggs"
    assert dp.note_title_wrong(task, [], notes("Shopping list for the w…")) is None
    assert dp.note_title_wrong(task, [], notes("Shopping list for the w...")) is None
    assert dp.note_title_wrong(task, [], notes("Shopping basket…")) == dp.NOTE_TITLE_WRONG


def test_a_note_with_the_asked_title_stands():
    assert dp.note_title_wrong(HEADLINE, [], notes("Headline", "Old note")) is None
    assert dp.note_title_wrong("make a note called Groceries with milk, eggs and bread", [], notes("Groceries")) is None
    gift = "Make a new note called Gift ideas that says 'a scarf for mum'"
    assert dp.note_title_wrong(gift, [], notes("gift  ideas", "Old note")) is None  # case and spaces
    # Another note above it (a pinned one) does not hide it.
    assert dp.note_title_wrong(gift, [], notes("Pinned", "Gift ideas")) is None


def test_only_a_new_named_note_is_judged():
    wrong = notes("Local library opens late")
    for task in (
        "Delete the note called Old note",
        "Open the note called Does Not Exist and add the word late",
        "Add milk to my shopping list note",
    ):
        assert dp.note_title_wrong(task, [], wrong) is None, task
    assert dp.note_title_wrong("1. Make a note titled Milk that says buy milk", [], wrong) == dp.NOTE_TITLE_WRONG
    assert dp.note_title_wrong(HEADLINE, [], SAFARI) is None  # not a Notes table


def test_the_reason_quotes_nothing():
    assert "Headline" not in dp.NOTE_TITLE_WRONG and "library" not in dp.NOTE_TITLE_WRONG
