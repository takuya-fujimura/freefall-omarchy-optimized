"""A done written in the same turn as its last input is judged on a frame
captured after that input (loop._written_done_check).

Set g notes-003 p1: the planner wrote "press #12, cmd+down, type milk,
done" in one turn. The done came 6 ms after the type went out and the app
answered 200 ms later, so the newest frame, and its element table, still
showed the note before the word: no autocorrection bubble to find, and the
done passed while Notes never stored "milk".

Fake provider; no screen, model or input.
"""

import asyncio

from freefall.brain import done_proof, table_proof
from freefall.brain.table_proof import Ran
from freefall.capture.ring import Frame
from freefall.elements import ElementStore

from test_brain import DISPLAY, make
from test_elements import table

TEXT_AREA = {"role": "AXTextArea", "x": 664, "y": 224, "w": 392, "h": 458, "value": "Shopping list\neggs"}
BUBBLE = {"role": "AXStaticText", "x": 659, "y": 280, "w": 31, "h": 22, "value": "Milk", "enabled": False}
CLOSE = {"role": "AXButton", "x": 696, "y": 287, "w": 9, "h": 9, "label": "close"}


def _brain():
    brain, _, _, _ = make([])
    brain.task = "Add milk to my shopping list note"
    before = brain.ring.newest()
    brain.elements = ElementStore()
    brain.elements.put(table(dict(TEXT_AREA, n=1), seq=before.seq, size=(before.width, before.height)))
    rec = table_proof.record_for(brain)
    rec.lines.append(Ran(turn=3, verb="el_press", ok=True, asked=False, element=TEXT_AREA))
    rec.lines.append(Ran(turn=3, verb="type", ok=True, asked=False, text="\nmilk"))
    # The type went out after the newest frame: that frame does not show it.
    brain._turn_mutated = True
    brain._seq_at_mutation = before.seq
    brain._last_posted_client_t = None
    return brain, before


def test_the_check_waits_for_a_frame_after_the_input():
    brain, before = _brain()

    async def go():
        async def later():
            await asyncio.sleep(0.2)
            f = brain.ring.push(Frame(b"typed", before.width, before.height, brain.clock.now(), display=DISPLAY))
            rows = [dict(TEXT_AREA, n=1, value="Shopping list\neggs\nmilk"), dict(BUBBLE, n=2), dict(CLOSE, n=3)]
            brain.elements.put(table(*rows, seq=f.seq, size=(f.width, f.height)))

        task = asyncio.create_task(later())
        why = await brain._written_done_check()
        await task
        return why

    why = asyncio.run(go())
    assert why and why.startswith("the word typed last is still under the system's autocorrection suggestion"), why


def test_no_frame_after_the_input_judges_the_newest_as_before():
    brain, _ = _brain()
    done_proof.WRITTEN_DONE_FRAME_S, saved = 0.05, done_proof.WRITTEN_DONE_FRAME_S
    try:
        assert asyncio.run(brain._written_done_check()) is None
    finally:
        done_proof.WRITTEN_DONE_FRAME_S = saved
    # A turn that ran no input does not wait at all.
    brain._turn_mutated = False
    assert asyncio.run(brain._written_done_check()) is None


WHY = "the word typed last is still under the system's autocorrection suggestion"
BUBBLE_ROWS = [dict(TEXT_AREA, n=1, value="Shopping list\neggs\nmilk"), dict(BUBBLE, n=2), dict(CLOSE, n=3)]


def _brain_with_old_bubble():
    """The frame before the input already shows the bubble (the old path sends the done back)."""
    brain, before = _brain()
    brain.elements.put(table(*BUBBLE_ROWS, seq=before.seq, size=(before.width, before.height)))
    return brain, before


def test_a_late_table_for_the_later_frame_is_waited_for():
    # The later frame comes at once; its table only after 0.6 s (past the
    # 0.3 s a plain wait_for gives): it is still read, and judged.
    brain, before = _brain_with_old_bubble()

    async def go():
        async def later():
            await asyncio.sleep(0.05)  # comes while the check waits for it
            f = brain.ring.push(Frame(b"typed", before.width, before.height, brain.clock.now(), display=DISPLAY))
            await asyncio.sleep(0.6)
            brain.elements.put(table(*BUBBLE_ROWS, seq=f.seq, size=(f.width, f.height)))
            return f

        task = asyncio.create_task(later())
        why = await brain._written_done_check()
        return why, await task

    why, f = asyncio.run(go())
    assert why and why.startswith(WHY), why
    assert brain.elements.latest.frame_seq == f.seq


def test_no_table_for_the_later_frame_judges_the_frame_before():
    # The later frame comes, its table never does: the frame before is judged
    # on its own table, as before this check, never with no table at all.
    brain, before = _brain_with_old_bubble()
    done_proof.WRITTEN_DONE_FRAME_S, saved = 0.4, done_proof.WRITTEN_DONE_FRAME_S

    async def go():
        async def later():
            await asyncio.sleep(0.05)  # comes while the check waits for it
            brain.ring.push(Frame(b"typed", before.width, before.height, brain.clock.now(), display=DISPLAY))

        task = asyncio.create_task(later())
        why = await brain._written_done_check()
        await task
        return why

    try:
        why = asyncio.run(go())
    finally:
        done_proof.WRITTEN_DONE_FRAME_S = saved
    assert why and why.startswith(WHY), why
