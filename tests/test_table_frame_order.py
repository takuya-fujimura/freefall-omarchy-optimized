"""A turn's screenshot is never older than its element table after a line
that may change the view.

The client reads a frame's element table after it sends the frame, so the
app can move on in between: after a folder opened, the screenshot still
showed the folder before while the table listed the one inside. The client
now stamps each table with the time its read finished (`read_t`, client
clock, as a frame's `captured`). After a line that may change the view, a
turn waits for a frame captured at or after that time, at most
TABLE_FRAME_WAIT_S, then plans as before and logs it.

Fake planner, the test client. No model, no OS input."""

import asyncio
import time
from io import BytesIO

from PIL import Image

from freefall.brain import loop
from freefall.elements import parse_table
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER

from test_elements import FIELD, SEARCH, W, H, client, payload
from test_server import send, until


def shot(seq, ts, color):
    buf = BytesIO()
    Image.new("RGB", (W, H), color).save(buf, "JPEG")
    return HEADER.pack(1, ts, seq) + buf.getvalue()


async def frame_at(ws, seq, captured, color, **table):
    """A frame captured at `captured` (client clock), then its table: a full
    one (`elements`, `read_t`) or an unchanged note (`unchanged`)."""
    await ws.send(shot(seq, captured + 0.05, color))
    await send(ws, "media.frame.meta", seq=seq, display=7, captured=captured)
    if table:
        await send(ws, "ax.elements", frame_seq=seq, frame=[W, H], **table)


def timed_planner(monkeypatch, turns):
    """Writes turns[i] on its i-th turn; returns the times it was asked."""
    asked = []

    class Planner(FakeProvider):
        async def stream(self, messages, *a, **kw):
            asked.append(time.monotonic())
            for line in turns[min(len(asked), len(turns)) - 1]:
                yield line + "\n"

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
    return asked


def click_then_frame(monkeypatch, second_read_t, later=None, wait_s=1.0, second_table="t2"):
    """Turn 1 clicks; the frame after it comes with a table read at
    `second_read_t` (None: not stamped). `later`: seconds after which a newer
    frame (captured then) arrives with the table unchanged. `second_table`:
    the id of the table after the click ("t1": the one before it). Returns the delay
    from that frame to turn 2, and from the later frame when one came."""
    monkeypatch.setattr(loop, "TABLE_FRAME_WAIT_S", wait_s)
    asked = timed_planner(monkeypatch, [["click 10 10"], ['done "ok"']])

    async def run():
        async with client() as (ws, s):
            s.cfg.provider = "fake"
            await frame_at(ws, 20, 1.0, "white", table="t1", elements=payload(FIELD)["elements"], read_t=1.05)
            await send(ws, "input.text.append", text="look through the files")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 10 10", c
            await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
            stamp = {} if second_read_t is None else dict(read_t=second_read_t)
            t_first = time.monotonic()
            await frame_at(ws, 21, 2.0, "gray", table=second_table, elements=payload(SEARCH)["elements"], **stamp)
            t_later = None
            if later is not None:
                await asyncio.sleep(later)
                t_later = time.monotonic()
                await frame_at(ws, 22, 2.0 + later, "gray", table=second_table, unchanged=True)
            async with asyncio.timeout(10):
                while len(asked) < 2:
                    await asyncio.sleep(0.01)
            return asked[1] - t_first, (asked[1] - t_later if t_later is not None else None)

    return asyncio.run(run())


def test_the_turn_after_a_click_plans_on_a_frame_captured_after_its_tables_read(monkeypatch):
    # Frame 21 was captured at 2.0; its table was read at 2.3, after the app
    # moved on. The turn waits for frame 22 (captured at 2.6), then plans.
    _, after_later = click_then_frame(monkeypatch, 2.3, later=0.6, wait_s=3.0)
    assert after_later is not None and after_later >= 0, "planned before the frame captured after the read"


def test_with_no_such_frame_the_turn_plans_as_before_after_the_cap(monkeypatch):
    # A frozen screen sends no newer frame: the turn waits out the cap, then
    # plans on frame 21 with its table, as before.
    after_first, _ = click_then_frame(monkeypatch, 2.3, wait_s=1.0)
    assert 0.95 <= after_first < 3.0, after_first


def test_a_table_read_before_its_frame_was_captured_does_not_wait(monkeypatch):
    # A table whose contents were read before the frame (an unchanged table
    # keeps its first read's time) holds for the frame.
    after_first, _ = click_then_frame(monkeypatch, 1.95, wait_s=3.0)
    assert after_first < 1.5, after_first


def test_a_table_that_is_still_the_one_from_before_the_line_does_not_wait(monkeypatch):
    # The table the click left is the one it found (same id): nothing in it
    # changed, so the turn plans at once even with a later read time.
    after_first, _ = click_then_frame(monkeypatch, 2.3, wait_s=3.0, second_table="t1")
    assert after_first < 1.5, after_first


def test_a_client_that_does_not_stamp_its_tables_is_paired_as_before(monkeypatch):
    after_first, _ = click_then_frame(monkeypatch, None, wait_s=3.0)
    assert after_first < 1.5, after_first


def test_read_t_is_parsed_only_as_a_finite_time():
    base = payload(FIELD)
    assert parse_table(dict(base, read_t=2.5)).read_t == 2.5
    assert parse_table(dict(base, read_t=3)).read_t == 3.0
    for bad in (None, True, "2.5", -1, float("nan"), float("inf")):
        assert parse_table(dict(base, read_t=bad)).read_t is None, bad
    assert parse_table(base).read_t is None


def test_an_unchanged_note_keeps_the_first_reads_time():
    from freefall.elements import ElementStore

    store = ElementStore()
    store.receive(dict(payload(FIELD, seq=1), read_t=1.0))
    store.receive(dict(table="t1", frame_seq=2, frame=[W, H], unchanged=True, read_t=9.0))
    assert store.latest.frame_seq == 2 and store.latest.read_t == 1.0
