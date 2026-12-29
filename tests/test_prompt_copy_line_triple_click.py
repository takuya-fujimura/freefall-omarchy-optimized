"""multi-005 (test runs): asked to copy a headline into a note,
the planner selected it with drags whose end it guessed (86 to 262, 275,
300) and copied "Local library opens" and "Local library opens l" before the
whole 24 characters. The Mac app prompt now says a whole line or paragraph
is selected with three clicks, which never cuts a word off."""

from freefall.brain.prompt import system_prompt


def test_the_app_prompt_selects_a_whole_line_with_three_clicks():
    p = system_prompt(platform="macos", app_client=True)
    assert "three clicks on it, click X Y left x3" in p
    assert "part of a line by a drag from its first to its last character" in p
    assert "never copy a region" in p, "the picture copy warning stays"


def test_the_terminal_prompt_and_other_platforms_are_unchanged():
    for kw in ({}, {"platform": "windows", "app_client": True}, {"platform": "linux"}):
        assert "click X Y left x3, which never cuts" not in system_prompt(**kw)
