"""A written done whose newest frame has no element table yet reads the
play-state reasons (an ad, a player not started) on the latest table taken
after the last action (loop._written_done_check), and a second done reads
them whatever the first send-back reason was (loop._still_sent_back).

Set g real-202 p1 and p3 (play the first result): a playing video changes
every frame, so the newest frame outran its table (tables came 0.6-0.9 s
late, the check waits 0.3 s). The check judged no table, every reason was
skipped, and the done passed while an ad played ("Sponsored" beside the
player button, 0:02 of 0:59). In p3 the first done went back for the
play/pause presses; the second passed over the same ad.

Only to send back: a stale table never keeps a done. Fake provider; no
screen, model or input.
"""

import asyncio
import time

from freefall.brain import done_proof, table_proof
from freefall.brain.table_proof import Ran
from freefall.capture.ring import Frame
from freefall.elements import ElementStore

from test_brain import DISPLAY, make
from test_elements import table

TASK = "play the first video in these results"
LINK = {"role": "AXLink", "title": "lofi hip hop radio", "x": 400, "y": 300, "w": 300, "h": 20}
PAUSE = {"role": "AXButton", "title": "Pause (k)", "x": 120, "y": 538, "w": 40, "h": 30}
MARK = {"role": "AXStaticText", "value": "Sponsored", "x": 139, "y": 537, "w": 60, "h": 14}


def _brain(*rows, after_action=True):
    """The run pressed the first result; the latest table (`rows`) is of
    the frame after that press, and a newer frame has no table."""
    brain, _, _, _ = make([])
    brain.task = TASK
    brain.elements = ElementStore()
    rec = table_proof.record_for(brain)
    rec.lines.append(Ran(turn=1, verb="el_press", ok=True, asked=False, element=LINK))
    before = brain.ring.newest()
    brain._seq_at_mutation = before.seq if after_action else before.seq + 5
    brain._last_posted_client_t = None
    seen = brain.ring.push(Frame(b"after press", before.width, before.height, brain.clock.now(), display=DISPLAY))
    brain.elements.put(
        table(*[dict(r, n=i) for i, r in enumerate(rows, 1)], seq=seen.seq, size=(seen.width, seen.height))
    )
    # The video plays on: a newer frame, whose table has not come.
    brain.ring.push(Frame(b"video moved", before.width, before.height, brain.clock.now(), display=DISPLAY))
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    return brain, events


def test_an_ad_on_the_latest_table_sends_the_done_back():
    brain, events = _brain(PAUSE, MARK)
    assert asyncio.run(brain._written_done_check()) == done_proof.AD_PLAYING
    assert [k for k, _ in events] == ["done_check_stale_table"]
    brain, _ = _brain(PAUSE, MARK)
    assert asyncio.run(brain._written_done_check(play_only=True)) == done_proof.AD_PLAYING


def test_the_video_playing_on_the_latest_table_is_judged_as_before():
    brain, events = _brain(PAUSE)
    assert asyncio.run(brain._written_done_check()) is None
    assert not [k for k, _ in events if k == "done_check_stale_table"]


def test_a_table_from_before_the_last_action_is_not_read():
    brain, _ = _brain(PAUSE, MARK, after_action=False)
    assert asyncio.run(brain._written_done_check()) is None


def test_a_table_older_than_the_limit_is_not_read():
    brain, _ = _brain(PAUSE, MARK)
    brain.elements.latest.t = time.monotonic() - done_proof.STALE_TABLE_S - 1
    assert asyncio.run(brain._written_done_check()) is None


def test_an_early_done_does_not_read_it():
    brain, _ = _brain(PAUSE, MARK)
    assert asyncio.run(brain._written_done_check(early=True)) is None


TOGGLE = "the play/pause button was pressed 1 time(s) on a video that was playing: it is paused"


def test_a_second_done_reads_the_play_state_whatever_came_first():
    # real-202 p3: sent back for the presses, not for the ad.
    brain, _ = _brain(PAUSE, MARK)
    brain._sent_back_why, brain._play_state_at_send_back = TOGGLE, False
    assert asyncio.run(brain._still_sent_back()) == done_proof.AD_PLAYING


def test_a_second_done_with_no_ad_is_judged_as_before():
    brain, _ = _brain(PAUSE)
    brain._sent_back_why, brain._play_state_at_send_back = TOGGLE, False
    assert asyncio.run(brain._still_sent_back()) is None


# The pack's own rows of the ad (raw rects, as the client sends them).
PACK_PAUSE = {"role": "AXButton", "x": 103, "y": 520, "w": 35, "h": 37, "title": "Pause (k)", "label": "Pause (k)"}
PACK_TIME = {
    "role": "AXButton",
    "x": 206,
    "y": 520,
    "w": 59,
    "h": 37,
    "title": "0 Minutes 2 Seconds of 0 Minutes 6 Seconds",
}
PACK_MARK = {"role": "AXStaticText", "x": 112, "y": 530, "w": 55, "h": 14, "value": "Sponsored"}
PACK_COUNT = {"role": "AXStaticText", "x": 192, "y": 530, "w": 28, "h": 14, "value": "1 of 3"}


def _confirmed(brain):
    """The table came over the limit ago; the client then read the same
    rows for the next frame and said so (an unchanged update), and a newer
    frame still has no table (real-202 p3: rows held for frames 48 to 55)."""
    t = brain.elements.latest
    t.t = time.monotonic() - done_proof.STALE_TABLE_S - 1
    moved = brain.ring.newest()
    brain.elements.receive(dict(table=t.table, frame_seq=moved.seq, frame=[t.width, t.height], unchanged=True))
    brain.ring.push(Frame(b"video moved on", moved.width, moved.height, brain.clock.now(), display=DISPLAY))
    return t


def test_an_unchanged_update_keeps_an_old_table_read_for_the_ad():
    brain, events = _brain(PACK_PAUSE, PACK_TIME, PACK_MARK, PACK_COUNT)
    t = _confirmed(brain)
    assert asyncio.run(brain._written_done_check()) == done_proof.AD_PLAYING
    assert [k for k, _ in events] == ["done_check_stale_table"]
    # The table's own time is left as it came: only this read counts the confirmation.
    assert time.monotonic() - t.t > done_proof.STALE_TABLE_S


def test_an_old_confirmation_is_not_read():
    brain, _ = _brain(PACK_PAUSE, PACK_TIME, PACK_MARK, PACK_COUNT)
    t = _confirmed(brain)
    t.confirmed_t = time.monotonic() - done_proof.STALE_TABLE_S - 1
    assert asyncio.run(brain._written_done_check()) is None


def test_a_confirmed_table_with_the_video_playing_is_judged_as_before():
    brain, events = _brain(PACK_PAUSE, PACK_TIME)
    _confirmed(brain)
    assert asyncio.run(brain._written_done_check()) is None
    assert not [k for k, _ in events if k == "done_check_stale_table"]


def test_a_confirmed_table_never_reads_for_an_early_done():
    brain, _ = _brain(PACK_PAUSE, PACK_TIME, PACK_MARK, PACK_COUNT)
    _confirmed(brain)
    assert asyncio.run(brain._written_done_check(early=True)) is None
