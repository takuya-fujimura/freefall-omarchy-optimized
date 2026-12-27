"""Unit tests for non-finite and boolean region/display bounds in instant.pointer_in_frame."""

import math
from types import SimpleNamespace

import pytest

from freefall.instant import pointer_in_frame


@pytest.mark.parametrize(
    "region",
    [
        [0, 0, math.inf, 100],
        [0, 0, 100, math.inf],
        [True, 0, 100, 100],
        [0, 0, True, 100],
    ],
)
def test_pointer_in_frame_rejects_non_finite_or_bool_region(region):
    frame = SimpleNamespace(width=100, height=100, meta={"region": region})
    assert pointer_in_frame(10.0, 10.0, frame, {}) is None


@pytest.mark.parametrize(
    "display",
    [
        {"origin": [0, 0], "width_pt": math.inf, "height_pt": 100},
        {"origin": [True, 0], "width_pt": 100, "height_pt": 100},
        {"origin": [0, 0], "width_pt": True, "height_pt": 100},
    ],
)
def test_pointer_in_frame_rejects_non_finite_or_bool_display(display):
    frame = SimpleNamespace(width=100, height=100, meta={"display": 1})
    assert pointer_in_frame(10.0, 10.0, frame, {1: display}) is None
