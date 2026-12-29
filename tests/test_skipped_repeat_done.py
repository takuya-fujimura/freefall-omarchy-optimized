"""Public #1297 / #936: when the repeat guard skips every action of a turn,
the `done` in that turn must not report success.

The third copy of the same actions never runs (the repeat guard skips it),
so nothing in the turn was done and nothing could change the screen. A
step_done score that would pass, or no verifier at all, must not turn that
into `done`.
"""

import asyncio

import pytest

from freefall.decide.fake import FakeDecider
from test_brain import _clicks, _live


@pytest.mark.parametrize("verify_done", [True, False])
def test_click_wait_done_after_the_repeat_guard_skips_the_click(verify_done):
    """click, click, then (the third click is skipped) wait and done."""
    click = "click 102 390 left\n"
    brain, _, backend, _ = _live(
        [click, click, click + 'wait 1000\ndone "Opened the Wi-Fi pane."\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.99}),
        early_done_threshold=None,
        verify_done=verify_done,
    )
    result = asyncio.run(brain.run("show the Wi-Fi pane"))
    assert _clicks(backend) == 2  # the third click never ran
    assert result.status != "done", result
    assert result.status in ("stuck", "no_effect"), result
    assert "click 102 390 left" in result.error


@pytest.mark.parametrize("verify_done", [True, False])
def test_done_after_a_skipped_third_keypress_is_not_done(verify_done):
    """Public #936's case: a key press is outside the click/Return no-change
    check, so only the repeat guard knows the third press never ran."""
    press = "press right\n"
    brain, _, backend, _ = _live(
        [press, press, press + 'done "Pressed Right three times"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.7}),  # passes final verification, not early completion
        verify_done=verify_done,
    )
    result = asyncio.run(brain.run("Press Right exactly three times"))
    assert [e.key for e in backend.posted if e.kind == "key_down"] == ["right", "right"]
    assert result.status != "done", result
    assert result.status == "stuck" and "press right" in result.error, result
