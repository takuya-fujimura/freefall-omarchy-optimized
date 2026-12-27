"""Unit tests for capture.gate.fit_size dimension validation."""

import pytest

from freefall.capture.gate import fit_size


@pytest.mark.parametrize(
    "args",
    [
        (0, 100, 1280),
        (100, -5, 1280),
        (100, 100, 0),
        (100, 100, -10),
    ],
)
def test_fit_size_rejects_non_positive_inputs(args):
    with pytest.raises(ValueError):
        fit_size(*args)
