"""The privacy guard's inputs come from a client's AX answer and from callers,
and three of them were compared or unpacked before they were checked: a window
rect with a string or a null size was a TypeError, a rect of three values was an
unpack ValueError, an empty element list was "min() iterable argument is empty",
and an inverted box was Pillow's "x1 must be greater than or equal to x0".
None of those names the input, and each turns a malformed mask into a crash
instead of a frame the guard can refuse."""

import io

import pytest
from PIL import Image

from freefall.privacy import FrameGuard, box_around, check, lit_outside, lit_outside_rects


def jpeg(size=(40, 30), lit=(0, 0, 40, 30)) -> bytes:
    im = Image.new("L", size, 0)
    for x in range(lit[0], min(lit[2], size[0])):
        for y in range(lit[1], min(lit[3], size[1])):
            im.putpixel((x, y), 255)
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


# ----------------------------------------------------------------- rects
def test_a_rect_with_a_string_size_is_dropped_not_a_type_error():
    guard = FrameGuard([["0", "0", "10", "10"], [0, 0, 10, 10]])
    assert guard.by_size == {}
    assert guard.any_size == [[0, 0, 10, 10]]


def test_a_rect_with_a_null_size_is_dropped():
    guard = FrameGuard([[0, 0, None, 10]])
    assert guard.any_size == []


def test_a_rect_of_three_values_is_dropped_by_the_frame_check():
    assert lit_outside_rects(jpeg(), [[0, 0, 10]]) == 1.0


def test_a_bool_size_is_dropped():
    assert FrameGuard([[0, 0, True, 10]]).any_size == []


def test_a_good_rect_is_still_learned():
    guard = FrameGuard([[10, 10, 20, 20]])
    assert guard.any_size == [[10, 10, 20, 20]]


def test_a_learned_rect_still_passes_a_frame_inside_it():
    frame = jpeg((40, 30), (10, 10, 30, 30))
    guard = FrameGuard([[10, 10, 20, 20]], size=(40, 30))
    assert guard(frame)


# ------------------------------------------------------------------ boxes
def test_an_empty_element_list_is_refused_by_name():
    with pytest.raises(ValueError, match="at least one rect"):
        box_around([])


def test_an_inverted_box_is_refused_by_name():
    with pytest.raises(ValueError, match="x0 <= x1"):
        lit_outside(jpeg(), (30, 10, 10, 20))


def test_a_box_that_is_not_four_numbers_is_refused_by_name():
    with pytest.raises(ValueError, match="four numbers"):
        lit_outside(jpeg(), (0, 0, "10", 10))
    with pytest.raises(ValueError, match="four numbers"):
        lit_outside(jpeg(), (0, 0, 10))


def test_a_box_past_the_frame_edge_is_still_measured():
    # Clipping is unchanged: only an inverted or non-numeric box is refused.
    assert lit_outside(jpeg((40, 30), (0, 0, 0, 0)), (0, 0, 400, 300)) == 0.0


def test_check_refuses_an_inverted_box_by_name():
    with pytest.raises(ValueError, match="x0 <= x1"):
        check(jpeg(), (30, 10, 10, 20))


# ------------------------------------------------- never looser than before
def test_an_answer_of_only_malformed_rects_lets_no_frame_through():
    # Dropping every rect leaves the guard with none: frames are held, never passed.
    guard = FrameGuard()
    guard.learn([40, 30], [["0", "0", "40", "30"], [0, 0, None, 30]])
    assert not guard(jpeg((40, 30), (0, 0, 40, 30)))
    assert guard.unknown == (40, 30) and guard.passed == 0


def test_a_dropped_rect_does_not_widen_what_may_be_lit():
    # One good rect on the left, one malformed rect on the right: a frame lit
    # on the right is outside what the guard knows, so it is refused.
    guard = FrameGuard()
    guard.learn([40, 30], [[0, 0, 10, 30], [25, 0, "15", 30]])
    assert not guard(jpeg((40, 30), (25, 0, 40, 30)))
    assert guard.tripped
