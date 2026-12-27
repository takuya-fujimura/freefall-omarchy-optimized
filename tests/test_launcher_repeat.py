"""The same app-search launch every turn is a repeat, even though the screen moves (public #2997).

On Windows a planner wrote `press win`, typed the app name and pressed Return
in every turn. Each copy opened the Start menu and one more Calculator window,
so the screen always changed and the repeat guard never counted the turn as a
repeat: the run asked "press return (the focused element is unknown)" on every
turn until max_turns or Esc. The launcher's own window is not progress, so an
identical launcher batch now counts as a repeat: it is warned after the second
copy and the third copy is skipped, and the run stops as stuck. Nothing is
loosened: the Return still asks every time it runs.
"""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.decide.fake import FakeDecider
from test_brain import _live, _screen_moves_after_each_action

# The local decider's step_done has no opinion: a fixed 0.5 (as in the report).
NO_OPINION = FakeDecider({"risk": 0})

LAUNCH = {
    "windows": 'press win\nwait 10\ntype "Calculator"\nwait 10\npress return\nwait 10\n',
    "macos": 'press cmd+space\nwait 10\ntype "Calculator"\nwait 10\npress return\nwait 10\n',
}


def _run(monkeypatch, platform, script, max_turns=8, task="open Calculator and work out 100+300"):
    as_brain_host(monkeypatch, platform)
    brain, provider, backend, _ = _live(script, decider=NO_OPINION, max_turns=max_turns, platform=platform)
    _screen_moves_after_each_action(brain)  # each copy opens the launcher and a new window
    asked = []

    async def confirm(cmd, verdict):  # every confirmation is answered yes
        asked.append((brain._turn_no, f"{cmd.raw} ({verdict.reason})"))
        return True

    brain.gate.live, brain.gate.confirm = True, confirm
    result = asyncio.run(brain.run(task))
    returns = [e for e in backend.posted if e.kind == "key_down" and "return" in str(e)]
    _run.typed = [e.text for e in backend.posted if e.kind == "unicode"]
    return result, provider, asked, returns


@pytest.mark.parametrize("platform", ["windows", "macos"])
def test_the_same_launch_every_turn_stops_as_stuck_on_turn_three(monkeypatch, platform):
    result, provider, asked, returns = _run(monkeypatch, platform, LAUNCH[platform])
    assert result.status == "stuck" and result.turns == 3, result
    assert len(provider.calls) == 3
    # The Return asked each time it ran, and the third copy never ran or asked.
    unknown_return = "press return (the focused element is unknown)"
    assert [turn for turn, why in asked if why == unknown_return] == [1, 2]
    assert all(turn <= 2 for turn, _ in asked)
    assert len(returns) == 2
    assert "third attempt" in result.error
    assert "exactly the same actions" in provider.calls[2]["messages"][1].content


def test_a_skipped_launch_skips_the_rest_of_its_turn(monkeypatch):
    """Found in review: after two identical launches the third turn launches
    another app. Its `press win` is a repeat and is skipped; the typing and
    the Return after it were meant for the app search, so they never run
    into the window in front."""
    other = 'press win\nwait 10\ntype "Notepad"\nwait 10\npress return\nwait 10\n'
    result, provider, asked, returns = _run(monkeypatch, "windows", [LAUNCH["windows"]] * 2 + [other])
    assert result.status == "stuck" and result.turns == 3, result
    assert len(returns) == 2 and all(turn <= 2 for turn, _ in asked)
    assert _run.typed == ["Calculator", "Calculator"]  # "Notepad" never went into the window in front


def test_linux_without_a_launcher_judges_the_turn_as_before(monkeypatch):
    """On i3 and the like Super opens nothing, so it is no launch: a turn that
    keeps changing the screen keeps running, as on main."""
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "i3")
    result, provider, asked, returns = _run(monkeypatch, "linux", LAUNCH["windows"], max_turns=4)
    assert result.status == "max_turns" and result.turns == 4, result


def test_launching_a_different_app_each_turn_keeps_running(monkeypatch):
    script = [LAUNCH["windows"].replace("Calculator", name) for name in ("Calculator", "Notepad", "Paint", "Mail")]
    result, provider, asked, returns = _run(monkeypatch, "windows", script, max_turns=4, task="open four apps")
    assert result.status == "max_turns" and result.turns == 4, result
    assert len(returns) == 4 and [turn for turn, _ in asked] == [1, 2, 3, 4]


def test_the_same_next_click_that_changes_the_screen_still_keeps_running(monkeypatch):
    """Not a launcher batch: a wizard's Next that moves the screen is progress, as before."""
    result, provider, asked, returns = _run(
        monkeypatch, "windows", "click 900 700\n", max_turns=5, task="finish the setup wizard"
    )
    assert result.status == "max_turns" and result.turns == 5, result
