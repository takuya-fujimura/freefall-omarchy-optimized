"""A guard box is checked as a box when it is configured.

`pointer_guard_box` is the region the pointer lane insists the target app
fills. `guard_for` split it into four integers and handed them to the privacy
check, so a reversed or empty box was accepted at configuration time and then
failed on the first frame: a reversed box raised PIL's "x1 must be greater
than or equal to x0", and an empty or negative one tripped the guard with
"frame shows content outside the target app", which reads as a privacy leak
caused by the user's screen rather than by the setting they typed.
"""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from freefall.config import Config
from freefall.point import PointerError, guard_for

BOX = "100,80,300,220"


def frame(outside: bool = False) -> bytes:
    im = Image.new("RGB", (400, 300), "black")
    im.paste((200, 200, 200), (100, 80, 300, 220))
    if outside:
        im.paste((255, 255, 255), (0, 0, 60, 60))
    buf = BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def test_no_box_means_no_guard():
    assert guard_for(Config(pointer_guard_box="")) is None


def test_a_box_guards_the_frames_it_should():
    guard = guard_for(Config(pointer_guard_box=BOX))
    guard(frame())  # content inside the app: fine
    with pytest.raises(RuntimeError, match="outside the target app"):
        guard(frame(outside=True))


@pytest.mark.parametrize(
    "box",
    ["300,220,100,80", "100,220,300,80", "100,80,100,220", "100,80,300,80", "-5,0,100,100", "0,0,0,0"],
)
def test_a_box_that_cannot_be_a_box_is_refused_when_it_is_set(box):
    with pytest.raises(PointerError) as caught:
        guard_for(Config(pointer_guard_box=box))
    message = str(caught.value)
    assert box in message and "x0,y0,x1,y1" in message


@pytest.mark.parametrize("box", ["a,b,c,d", "1,2,3", "1,2,3,4,5", ""])
def test_a_box_that_is_not_four_numbers_is_refused(box):
    if not box:
        assert guard_for(Config(pointer_guard_box=box)) is None
        return
    with pytest.raises(PointerError, match="x0,y0,x1,y1"):
        guard_for(Config(pointer_guard_box=box))
