"""A pixel click at the screen's top-left corner is never run: planners write
"click 0 0" with no target, and on a Mac it opens the Apple menu, which then
takes the keys typed next (a settings search went into it)."""

import pytest
from test_open_in_front_and_reload import run


@pytest.mark.parametrize("line", ["click 0 0", "click 0 0 left", "click 1 1", "click 2 0", "double 0 0"])
def test_a_corner_click_is_refused_with_a_note(monkeypatch, line):
    result, lines, seen = run(monkeypatch, [[line, "press #3"], ['done "x"']], app="System Settings")
    assert all(not ln.startswith(("click", "double")) for ln in lines)
    assert "press #3" in lines  # the rest of the reply runs
    assert "the top-left corner of the screen is not a target" in seen[1][1]


@pytest.mark.parametrize("line", ["click 3 0", "click 0 3", "click 640 400"])
def test_other_clicks_are_not_refused_as_a_corner(monkeypatch, line):
    # (A click no element names is asked about by the safety check, as before.)
    _, _, seen = run(monkeypatch, [[line], ['done "x"']], app="System Settings")
    assert all("is not a target" not in s[1] for s in seen)
