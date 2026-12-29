"""Element numbers after a layout change: never pressed blindly.

A public review (Freefall on a local model): opening an adjustments panel
renumbered the app's elements, and the model kept writing the number the
Exposure slider had before (now the histogram), 68 commands, exposure still 0.

What stops that on main, end to end with the fake planner:
- A `#N` resolves only in the table shown with the screenshot the model
  planned on. The line carries that table's id, and the client re-reads the
  element and refuses with `stale_target` if its role, name or frame changed
  (docs/PROTOCOL.md). So a number from an older table is refused, not
  pressed on whatever holds that number now.
- A number written after the layout change acts on the element the turn's
  table lists with that number, and the next turn's history names what it
  pressed (`_note_element`), next to the new table with Exposure's new
  number.
- A reply or a run that keeps pressing the same number stops: the in-reply
  same-line cap and the turn repeat guard.
"""

import asyncio

from freefall.brain.loop import SAME_LINE_LIMIT
from freefall.providers.fake import FakeProvider

from test_elements import H, W, client, payload
from test_server import frame, send, until

EDIT = dict(n=1, role="AXButton", title="Adjust", id="adjust", x=4, y=4, w=30, h=12)
EXPOSURE = dict(n=2, role="AXSlider", title="Exposure", id="exposure", x=4, y=40, w=80, h=10)
# After the panel opens: #2 is the histogram, Exposure moved down and is #5.
HISTOGRAM = dict(n=2, role="AXGroup", title="Histogram", id="histogram", x=4, y=20, w=80, h=16)
EXPOSURE_NOW = dict(EXPOSURE, n=5, y=60)


async def ack(ws, c, ok=True, error=None):
    r = dict(cmd_id=c["cmd_id"], at=1, ok=ok)
    if error:
        r["error"] = error
    await send(ws, "computer.command.results", results=[r])


async def open_panel(ws):
    """The screen and the table after the panel opened (frame 18, table t2)."""
    await ws.send(frame(18, "red"))
    await send(ws, "media.frame.meta", seq=18, display=7)
    await send(ws, "ax.elements", **payload(EDIT, HISTOGRAM, EXPOSURE_NOW, table="t2", seq=18))
    await asyncio.sleep(0.05)


def test_a_number_written_after_the_layout_change_acts_on_this_turns_element(monkeypatch):
    planner = FakeProvider(script=["press #1\n", "press #2\n", 'done "stopped"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(EDIT, EXPOSURE))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="raise the exposure")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press #1" and c["element"] == dict(table="t1", n=1)
            await open_panel(ws)
            await ack(ws, c)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            # The old number: it goes out against the table this turn showed
            # (t2, where #2 is the histogram), never t1's Exposure slider.
            assert c["line"] == "press #2" and c["element"] == dict(table="t2", n=2)
            await ws.send(frame(19, "blue"))
            await ack(ws, c)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            text = planner.calls[2]["messages"][1].content
            # The model sees what its number pressed, and where Exposure is now.
            assert '#2 group "Histogram" was pressed (ok)' in text
            assert '#5 slider "Exposure"' in text and '#2 group "Histogram"' in text

    asyncio.run(run())


def test_a_number_planned_before_the_layout_change_keeps_its_table_and_replans(monkeypatch):
    """`press #1` opens the panel, then `press #2` from the same reply: it
    still names t1's #2 (Exposure), so the client re-reads that slider and
    refuses if it moved. The brain replans on the new frame and table."""
    planner = FakeProvider(script=["press #1\npress #2\n", 'done "replanned"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(EDIT, EXPOSURE))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="raise the exposure")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await open_panel(ws)
            await ack(ws, c)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press #2" and c["element"] == dict(table="t1", n=2)
            await ack(ws, c, ok=False, error="stale_target")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'done "replanned"' and c["seq"] >= 18
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            text = planner.calls[1]["messages"][1].content
            assert "stale_target" in text and '#5 slider "Exposure"' in text

    asyncio.run(run())


def test_one_reply_pressing_the_same_number_stops_at_the_cap(monkeypatch):
    planner = FakeProvider(script=["press #2\n" * 30, 'done "stopped"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(EDIT, HISTOGRAM))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="raise the exposure")
            pressed = 0
            while True:
                c = (await until(ws, "computer.commands"))["cmds"][0]
                if c["line"] != "press #2":
                    break
                pressed += 1
                await asyncio.sleep(0.15)  # nothing on screen changes
                await ack(ws, c)
            assert pressed == SAME_LINE_LIMIT < 30  # the rest of the reply never ran
            await ack(ws, c)

    asyncio.run(run())


def test_a_turn_whose_table_read_is_late_still_names_the_older_table(monkeypatch):
    """The panel opened but the client's table for the new frame is late:
    the turn plans on the older table (t1). Its number still goes out
    against t1, so the client re-reads t1's #2 (Exposure, which moved) and
    refuses it; nothing is resolved against a table the model never saw."""
    planner = FakeProvider(script=["press #1\n", "press #2\n", 'done "replanned"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(EDIT, EXPOSURE))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="raise the exposure")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ws.send(frame(18, "red"))  # the panel opened; no table for it yet
            await send(ws, "media.frame.meta", seq=18, display=7)
            await ack(ws, c)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press #2" and c["element"] == dict(table="t1", n=2)
            await send(ws, "ax.elements", **payload(EDIT, HISTOGRAM, EXPOSURE_NOW, table="t2", seq=18))
            await ack(ws, c, ok=False, error="stale_target")
            await ws.send(frame(19, "blue"))  # stale_target replans on a newer frame
            await send(ws, "media.frame.meta", seq=19, display=7)
            await send(ws, "ax.elements", table="t2", frame_seq=19, frame=[W, H], unchanged=True)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'done "replanned"'
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            assert '#5 slider "Exposure"' in planner.calls[2]["messages"][1].content

    asyncio.run(run())
