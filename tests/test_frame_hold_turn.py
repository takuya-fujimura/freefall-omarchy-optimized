"""A frame hold because the client could not check a page's focused field (it
fails closed on a login page with nothing focused) used to end the run after
frames_held_max_s with no planner turn at all. Now the planner gets one turn,
on the last picture sent before the hold, told why, to click into a field the
client can check. The hold itself stays; other holds, and done checks, still
only wait."""

import asyncio

import pytest
from test_brain import make

from freefall.brain import loop

UNCHECKED = "frame held: the focused field in a web page could not be checked"
MAYBE_PASSWORD = "frame held: the focused element may be a password field and could not be checked"
NO_ACCESS = "frame held: Accessibility is off, so password fields cannot be hidden"


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(loop, "HOLD_TURN_AFTER_S", 0.05)


def held_brain(script, reason, **cfg):
    brain, provider, backend, _ = make(script, max_turns=4, **cfg)
    brain.cfg.frames_held_max_s = 0.6
    brain.frames_held = lambda: (reason, 1.0)
    return brain, provider, backend


def told(provider, call: int) -> str:
    return "\n".join(str(m.content) for m in provider.calls[call]["messages"])


@pytest.mark.parametrize("reason", [UNCHECKED, MAYBE_PASSWORD])
def test_an_unchecked_focus_hold_gets_one_turn_told_why(reason):
    brain, provider, _ = held_brain(["click 400 300\n", 'done "logged in"\n'], reason)
    result = asyncio.run(brain.run("Log in with the username tester"))
    assert len(provider.calls) == 1  # one turn for the hold, then it waits again
    assert "holding new screen pictures" in told(provider, 0) and "never a password field" in told(provider, 0)
    assert result.status == "error" and "stopped sending the screen" in result.error


def test_another_hold_still_only_waits():
    brain, provider, _ = held_brain(["click 400 300\n", 'done "x"\n'], NO_ACCESS)
    result = asyncio.run(brain.run("Log in with the username tester"))
    assert provider.calls == [] and result.status == "error"


def test_a_done_check_never_takes_the_hold_turn():
    brain, _, _ = held_brain([], UNCHECKED)
    assert asyncio.run(brain._wait_frames()) == UNCHECKED
    assert brain.feedback == []


def test_a_hold_turn_that_writes_click_then_type_sends_only_the_click():
    brain, provider, backend = held_brain(['click 215 153\ntype "tester"\n', 'done "x"\n'], UNCHECKED)
    asyncio.run(brain.run("Log in with the username tester"))
    kinds = [e.kind for e in backend.posted]
    assert kinds.count("mouse_down") == 1 and not [k for k in kinds if not k.startswith("mouse")]  # no unicode, no keys
    assert any("refused: a new picture comes once the app can check the field" in c for c in brain.confirmed)


@pytest.mark.parametrize(
    "line, text",
    [
        ('type "x"', True),
        ("press a", True),
        ("press shift+a", True),
        ("press space", True),
        ("press cmd+v", True),
        ("press return", False),
        ("press tab", False),
        ("press cmd+a", False),
        ("click 10 10", False),
    ],
)
def test_what_writes_text(line, text):
    from freefall.commands import parse_line

    assert loop.produces_text(parse_line(line)) is text
