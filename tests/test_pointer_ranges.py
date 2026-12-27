"""The pointer lane bounds what the server sends before it acts on it.

`wire.decode` is documented as strict, "so a bad or hostile server cannot
inject odd values", but it took any finite number. The protocol says a row is
(x, y) in 0..1 of the capture with button and scroll levels, and the server's
play settings are levels and a gain. A row at x = 5 was accepted and clamped
to the frame edge by `to_px`, so it became a click in the corner instead of a
refusal, and a scroll gain of 1e9 turned one step into a wheel event of a
billion lines, which the macOS client converts with `Int32(e.dy)`.
"""

from __future__ import annotations

import msgpack
import pytest

from freefall.point.gestures import Lane, classify
from freefall.point.wire import Rect, WireError, decode

MAX_TICKS = 500  # one step's scroll, in wheel lines: the bound the lane documents

CONFIG = dict(
    protocol_version=106,
    control_hz=30,
    image_schedule=dict(request_stride=4, images_per_request=1, image_stride=1, image_on_every_capture=True),
    play=dict(button_threshold=0.5, cursor_deadzone=0.0, scroll_threshold=0.5, scroll_gain=1.0),
    combine=dict(name="play_steps", numbers={}),
    model="dexter-1-0.8b",
)
ACTIONS = dict(session_id="s1", first_frame_id=3, read_frame_id=1, inference_ms=9.0)


def pack(kind, **fields):
    return msgpack.packb({"type": kind, **fields}, use_bin_type=True)


def row(x=0.5, y=0.5, left=0.0, right=0.0, scroll=0.0):
    return [x, y, left, right, scroll]


def actions(*rows):
    return pack("actions", rows=list(rows), **ACTIONS)


def refused(message: bytes) -> str:
    with pytest.raises(WireError) as caught:
        decode(message)
    return str(caught.value)


def test_a_good_config_and_a_good_step_still_decode():
    kind, cfg = decode(pack("server_config", **CONFIG))
    assert kind == "server_config" and cfg.scroll_gain == 1.0
    rows = decode(actions(row(), row(0.7, 0.2, left=1.0)))[1].rows
    assert rows[0][:2] == (0.5, 0.5) and rows[1][2] == 1.0


@pytest.mark.parametrize(
    "bad, field",
    [
        (row(x=5.0), "x"),
        (row(x=-0.1), "x"),
        (row(y=1.5), "y"),
        (row(left=2.0), "left"),
        (row(right=-1.0), "right"),
        (row(scroll=3.0), "scroll"),
        (row(scroll=-1.5), "scroll"),
    ],
)
def test_a_row_outside_the_capture_is_refused_by_name(bad, field):
    message = refused(actions(bad))
    assert field in message and "..1" in message


def test_a_scroll_down_row_still_decodes():
    # The scroll level is signed: + up, - down (Gesture.ticks). Only x, y and
    # the button levels are 0..1.
    rows = decode(actions(row(scroll=-1.0), row(scroll=-0.6)))[1].rows
    assert [r[4] for r in rows] == [-1.0, -0.6]


@pytest.mark.parametrize(
    "play, field",
    [
        (dict(button_threshold=2.0), "button_threshold"),
        (dict(button_threshold=-0.5), "button_threshold"),
        (dict(scroll_threshold=5.0), "scroll_threshold"),
        (dict(cursor_deadzone=-1.0), "cursor_deadzone"),
        (dict(scroll_gain=1e9), "scroll_gain"),
        (dict(scroll_gain=-2.0), "scroll_gain"),
    ],
)
def test_a_play_setting_outside_its_range_is_refused_by_name(play, field):
    message = refused(pack("server_config", **{**CONFIG, "play": {**CONFIG["play"], **play}}))
    assert field in message


def test_a_gain_of_zero_is_allowed_because_it_turns_scrolling_off():
    _, cfg = decode(pack("server_config", **{**CONFIG, "play": {**CONFIG["play"], "scroll_gain": 0.0}}))
    assert cfg.scroll_gain == 0.0


def test_one_step_cannot_scroll_the_whole_page():
    rows = [row(scroll=1.0) for _ in range(64)]
    gesture = classify(rows, held=False, scroll_threshold=0.5, scroll_gain=100.0)
    assert gesture.kind == "scroll"
    assert abs(gesture.ticks) <= MAX_TICKS


def test_the_lane_emits_a_scroll_the_client_can_post():
    lane = Lane(Rect(0, 0, 1280, 800))
    rows = [row(scroll=1.0) for _ in range(64)]
    gesture = classify(rows, held=False, scroll_threshold=0.5, scroll_gain=100.0)
    (line,) = lane.lines(gesture)
    dy = int(line.split()[4])
    assert abs(dy) <= MAX_TICKS * 40
