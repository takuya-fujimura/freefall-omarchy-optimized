"""A `focus #N` or `type #N` whose field is in a window of the app behind
another of its windows is refused before it runs, and a done whose last typed
text went into such a field is sent back (Brain._covered_by_front).

real-341 (copy how tall Mount Everest is into a new TextEdit document), a
run: open "TextEdit" opened Untitled, cmd+n opened Untitled 2 in
front. The turn's table listed both text views, #29 in Untitled behind and
#30 in Untitled 2 in front; the planner wrote focus #29, type #29, the client
put the text in through accessibility without raising Untitled, and the done
said it was in the new document while the window in front was empty.

The client's hit test at #29's centre names #30 (the window in front there):
that is what tells the brain the field is behind. No model, screen or input.
"""

import asyncio

from freefall.brain import loop, table_proof
from freefall.brain.table_proof import Ran
from freefall.commands import Command
from freefall.elements import ElementTable

from test_brain import make

TASK = "copy how tall Mount Everest is from this page into a new TextEdit document"
ZOOM = "this button also has an action to zoom the window"
# The real-341 table: Untitled 2 cascades 26 px right and 25 px down.
BACK = {"role": "AXTextArea", "title": "First Text View", "x": 200, "y": 150, "w": 370, "h": 330}
FRONT = {"role": "AXTextArea", "title": "First Text View", "x": 226, "y": 176, "w": 370, "h": 330}
ROWS = {
    1: {"role": "AXButton", "label": ZOOM, "x": 174, "y": 65, "w": 12, "h": 12},
    6: {"role": "AXButton", "label": ZOOM, "x": 200, "y": 90, "w": 12, "h": 12},
    29: BACK,
    30: FRONT,
    33: {"role": "AXStaticText", "value": "Untitled", "x": 200, "y": 64, "w": 46, "h": 14},
    34: {"role": "AXStaticText", "value": "Untitled 2", "x": 226, "y": 89, "w": 56, "h": 14},
}


def _brain(hit):
    """A brain whose client hit test answers `hit` (a row, or None), counting the asks."""
    brain, _, _, _ = make([])
    brain.task = TASK
    brain.table = ElementTable(
        table="t", frame_seq=1, width=1280, height=831, elements={n: dict(r) for n, r in ROWS.items()}
    )
    asks = []

    async def hit_test(x, y, frame):
        asks.append((x, y))
        return dict(hit) if hit is not None else None

    brain.hit_test = hit_test
    return brain, asks


def _line(verb, n):
    args = {"el": n, "element": dict(ROWS[n]), "table": "t"}
    if verb == "el_type":
        args["text"] = "Mount Everest: 8,848.86 m"
    return Command(verb, args, f"{'type' if verb == 'el_type' else 'focus'} #{n}")


def _probe(brain, cmd):
    asyncio.run(brain._probe_back_window(cmd, brain.ring.newest()))


def test_a_type_into_the_field_behind_is_refused_before_it_runs():
    brain, asks = _brain(hit=FRONT)
    for verb in ("el_focus", "el_type"):
        cmd = _line(verb, 29)
        _probe(brain, cmd)
        assert brain.refuses(cmd)
        why = brain._back_window(cmd)
        assert why == loop.BACK_WINDOW_FIELD.format(line=cmd.as_written)
        assert "window behind the one in front" in why and "escape" not in why.casefold()
    # Asked at #29's centre, where Untitled 2 is in front.
    assert asks and asks[0] == (385, 315)


def test_the_field_in_front_runs_and_another_line_is_not_judged():
    brain, _ = _brain(hit=FRONT)
    cmd = _line("el_type", 30)
    _probe(brain, cmd)
    assert not brain.refuses(cmd)
    # The verdict is for its own line only.
    back = _line("el_type", 29)
    _probe(brain, back)
    assert brain.refuses(back) and not brain.refuses(_line("el_type", 29))


def test_unknown_never_refuses():
    # The hit test names the field itself, nothing, or the client has none.
    for hit in (BACK, None):
        brain, _ = _brain(hit=hit)
        cmd = _line("el_type", 29)
        _probe(brain, cmd)
        assert not brain.refuses(cmd)
    brain, _ = _brain(hit=FRONT)
    brain.hit_test = None
    cmd = _line("el_type", 29)
    _probe(brain, cmd)
    assert not brain.refuses(cmd)


def test_a_field_nested_in_another_is_not_judged():
    # A combo box whose own text field fills it: the hit names the inner field.
    inner = {"role": "AXTextField", "x": 204, "y": 154, "w": 360, "h": 320}
    brain, asks = _brain(hit=inner)
    brain.table.elements = {29: dict(BACK), 40: dict(inner)}
    cmd = _line("el_type", 29)
    _probe(brain, cmd)
    assert not brain.refuses(cmd) and asks == []


def test_one_window_asks_no_hit_test():
    brain, asks = _brain(hit=FRONT)
    del brain.table.elements[30]
    cmd = _line("el_type", 29)
    _probe(brain, cmd)
    assert not brain.refuses(cmd) and asks == []


def test_a_done_after_text_typed_behind_is_sent_back():
    brain, _ = _brain(hit=FRONT)
    table_proof.record_for(brain).lines.append(
        Ran(turn=6, verb="el_type", ok=True, asked=False, element=dict(BACK), text="Mount Everest: 8,848.86 m")
    )
    assert asyncio.run(brain._typed_behind_at_done()) == loop.TYPED_BEHIND
    assert "escape" not in loop.TYPED_BEHIND.casefold()
    # Typed into the window in front: the done is judged as always.
    brain, _ = _brain(hit=FRONT)
    table_proof.record_for(brain).lines.append(
        Ran(turn=6, verb="el_type", ok=True, asked=False, element=dict(FRONT), text="Mount Everest: 8,848.86 m")
    )
    assert asyncio.run(brain._typed_behind_at_done()) is None
