"""A done on a new-document task is sent back while the text sits in an older
document and the new one in front is empty (done_proof.text_in_older_document).

real-341, a test run: "copy how tall Mount Everest is from this page
into a new TextEdit document". open "TextEdit" opened Untitled, cmd+n made
Untitled 2 in front, and the model typed into Untitled's text view behind it
(type #29). Untitled 2 stayed empty and the done passed. Two passing runs of
the same case (arms B and D) had both documents open too, with the text in
the new one. The rows follow those runs' final tables.

No model, screen or input.
"""

from freefall.brain import done_proof as dp
from freefall.brain import table_proof
from freefall.brain.table_proof import Ran
from freefall.commands import Command
from freefall.elements import ElementTable

TASK = "copy how tall Mount Everest is from this page into a new TextEdit document"
ZOOM = "this button also has an action to zoom the window"


def two_documents(old="", new="", extra=()):
    return [
        {"role": "AXButton", "x": 180, "y": 71, "label": ZOOM},
        {"role": "AXButton", "x": 206, "y": 96, "label": ZOOM},
        {"role": "AXTextArea", "x": 385, "y": 315, "title": "First Text View", "value": old},
        {"role": "AXTextArea", "x": 411, "y": 341, "title": "First Text View", "value": new},
        {"role": "AXMenuButton", "x": 252, "y": 71, "title": "document actions", "enabled": False},
        {"role": "AXStaticText", "x": 223, "y": 71, "value": "Untitled"},
        {"role": "AXStaticText", "x": 254, "y": 96, "value": "Untitled 2"},
        *extra,
    ]


def lines(cmd_n=True):
    out = [
        Ran(turn=7, verb="press", ok=True, asked=False, keys=("cmd", "c")),
        Ran(turn=7, verb="open", ok=True, asked=False, text="TextEdit"),
    ]
    if cmd_n:
        out.append(Ran(turn=7, verb="press", ok=True, asked=False, keys=("cmd", "n")))
    out.append(Ran(turn=9, verb="el_type", ok=True, asked=False, text="Mount Everest height: 8,848.86 m"))
    return out


def test_text_in_the_older_document_with_the_new_one_empty_goes_back():
    rows = two_documents(old="Mount Everest height: 8,848.86 m (29,031.7 ft)")
    assert dp.text_in_older_document(TASK, lines(), rows) == dp.TEXT_IN_OLDER_DOCUMENT
    # Through the written-done check, and before an early done.
    assert dp.written_done_check(TASK, lines(), rows, rows) == dp.TEXT_IN_OLDER_DOCUMENT
    assert dp.written_done_check(TASK, lines(), rows, rows, early=True) == dp.TEXT_IN_OLDER_DOCUMENT
    assert "Everest" not in dp.TEXT_IN_OLDER_DOCUMENT and "escape" not in dp.TEXT_IN_OLDER_DOCUMENT.casefold()


def test_the_text_in_the_new_document_stands():
    # Arm D's pass: the text in Untitled 2, Untitled empty; Untitled 2 lost its
    # document actions button and shows a disabled "—" on its title line.
    dash = ({"role": "AXStaticText", "x": 291, "y": 96, "value": "—", "enabled": False},)
    rows = two_documents(new="8,848.86 m (29,031.7 ft)", extra=dash)
    assert dp.text_in_older_document(TASK, lines(), rows) is None
    # Both hold text, or both are empty: not judged.
    assert dp.text_in_older_document(TASK, lines(), two_documents(old="a", new="b")) is None
    assert dp.text_in_older_document(TASK, lines(), two_documents()) is None


def test_not_judged_when_the_pairing_is_unsure_or_the_task_differs():
    rows = two_documents(old="8,848.86 m")
    # One title missing (another app in front, or a title not read): no pairing.
    assert dp.text_in_older_document(TASK, lines(), [r for r in rows if r.get("value") != "Untitled 2"]) is None
    # A text view not at its window's offset (not cascaded windows): no pairing.
    moved = [dict(r, x=900) if r.get("y") == 341 else r for r in rows]
    assert dp.text_in_older_document(TASK, lines(), moved) is None
    # No cmd+n in the run, or a task that asks for no new document.
    assert dp.text_in_older_document(TASK, lines(cmd_n=False), rows) is None
    assert dp.text_in_older_document("copy the height into TextEdit", lines(), rows) is None
    assert dp.text_in_older_document(TASK, lines(), None) is None
    # One document only.
    one = [r for r in rows if r.get("y") not in (96, 341)]
    assert dp.text_in_older_document(TASK, lines(), one) is None


def _brain(rows, cmd_n=True):
    from test_brain import make

    brain, _, _, _ = make([])
    brain.task = TASK
    numbered = {i: dict(r) for i, r in enumerate(rows, 28)}  # the views get #30 and #31
    brain.table = ElementTable(table="t", frame_seq=1, width=1280, height=800, elements=numbered)
    if cmd_n:
        table_proof.record_for(brain).lines.append(Ran(turn=7, verb="press", ok=True, asked=False, keys=("cmd", "n")))
    return brain, numbered


def _type(n, el):
    return Command("el_type", {"el": n, "element": dict(el), "table": "t", "text": "8,848.86 m"}, f"type #{n}")


def test_a_type_into_the_older_document_is_refused_before_it_runs():
    brain, rows = _brain(two_documents())
    old = next(n for n, r in rows.items() if r.get("y") == 315)
    new = next(n for n, r in rows.items() if r.get("y") == 341)
    why = brain._type_behind(_type(old, rows[old]))
    assert why and f"(#{new})" in why and "older document behind the new one" in why
    assert brain.refuses(_type(old, rows[old]))
    focus = Command("el_focus", {"el": old, "element": dict(rows[old]), "table": "t"}, f"focus #{old}")
    assert brain._type_behind(focus)
    # The new document's own view is the right target.
    assert brain._type_behind(_type(new, rows[new])) is None
    assert not brain.refuses(_type(new, rows[new]))


def test_no_refusal_without_cmd_n_a_sure_pairing_or_a_new_document_task():
    brain, rows = _brain(two_documents(), cmd_n=False)
    old = next(n for n, r in rows.items() if r.get("y") == 315)
    assert brain._type_behind(_type(old, rows[old])) is None
    brain, rows = _brain([r for r in two_documents() if r.get("value") != "Untitled 2"])
    old = next(n for n, r in rows.items() if r.get("y") == 315)
    assert brain._type_behind(_type(old, rows[old])) is None
    brain, rows = _brain(two_documents())
    brain.task = "type the height into TextEdit"
    assert brain._type_behind(_type(old, rows[old])) is None
