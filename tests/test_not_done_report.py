"""What the user reads at the end of a done a check contradicted, and the
feedback that leads there.

- real-401 "turn on Do Not Disturb": every done refused with
  checkbox "Focus" = 0, the run ended unverified, and the summary still said
  "Do Not Disturb is turned on." (loop.not_done_summary). The planner never
  pressed the listed #6 checkbox "Focus" (setting_value.row_hint).
- multi-005: a copy observed with copy_selection "none" copied
  nothing, and the paste after it was taken as the headline
  (loop.NOTHING_COPIED_NOTE).

Wording only: no status changes, nothing is accepted. Fake provider; no
screen, model or input.
"""

import asyncio
from types import SimpleNamespace

from freefall.brain import loop, setting_value
from freefall.decide.fake import FakeDecider

from test_brain import _screen_moves_after_each_action, make

FOCUS_WHY = 'checkbox "Focus" = 0 is not the state the task asks for'


def test_a_contradicted_done_ends_with_what_the_check_found():
    assert loop.not_done_summary("unverified", f"could not confirm the change: {FOCUS_WHY}") == (
        f"Not done: {FOCUS_WHY}"
    )
    why = (
        'no field after the paste holds the copied text "Local librar..." (24 characters): paste it where the task asks'
    )
    assert loop.not_done_summary("unverified", f"model said done again after it was sent back, but {why}") == (
        f"Not done: {why}"
    )
    assert loop.not_done_summary("unverified", "the app does not show the task done: the note is empty") == (
        "Not done: the note is empty"
    )


def test_other_ends_keep_their_summary():
    assert loop.not_done_summary("done", f"could not confirm the change: {FOCUS_WHY}") is None
    assert loop.not_done_summary("unverified", "model said done but only drew on the screen; the task asks") is None
    assert loop.not_done_summary("unverified", None) is None
    assert loop.not_done_summary("unverified", "could not confirm the change: ") is None
    # A setting check that could not read the control is no contradiction:
    # real-401, real-245 and settings-002 passed with these.
    for why in ("no control with a readable value is on screen", "the control the task names is not on screen"):
        assert loop.not_done_summary("unverified", f"could not confirm the change: {why}") is None


def test_the_run_end_says_not_done_and_logs_the_claim():
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    claim = 'done "Do Not Disturb is turned on."\n'
    brain, _, _, _ = make(["click 10 10\n" + claim, claim], decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))

    async def check(answer="", play_only=False, *, early=False):
        return None if play_only else FOCUS_WHY

    brain._written_done_check = check
    result = asyncio.run(brain.run("turn on Do Not Disturb"))
    assert result.status == "unverified", result
    assert result.summary == f"Not done: {FOCUS_WHY}"
    assert [f["claimed"] for k, f in events if k == "summary_not_done"] == ["Do Not Disturb is turned on."]


FOCUS = {"role": "AXCheckBox", "title": "Focus", "value": "0", "x": 1070, "y": 292}


def test_the_refusal_names_the_listed_row():
    table = {5: {"role": "AXCheckBox", "title": "Screen Mirroring", "value": "0"}, 6: dict(FOCUS)}
    assert setting_value.row_hint(FOCUS_WHY, table) == (
        ' It is listed: press #6 checkbox "Focus" = 0, then check it reads as the task asks.'
    )


def test_no_row_hint_when_unlisted_or_ambiguous_or_another_reason():
    assert setting_value.row_hint(FOCUS_WHY, {5: {"role": "AXCheckBox", "title": "Wi-Fi", "value": "0"}}) == ""
    assert setting_value.row_hint(FOCUS_WHY, {6: dict(FOCUS), 9: dict(FOCUS)}) == ""
    assert setting_value.row_hint("no control with a readable value is on screen", {6: dict(FOCUS)}) == ""
    assert setting_value.row_hint(FOCUS_WHY, None) == ""


def _copy(brain, observed, copied_text=None):
    mod = brain._shortcut_mod()
    cmd = SimpleNamespace(verb="press", args={"keys": (mod, "c")}, as_written=f"press {mod}+c")
    res = SimpleNamespace(error=None, observed=observed, copied_text=copied_text)
    verdict = SimpleNamespace(reason="floor profile")
    return brain._copy_note(cmd, res, verdict, None)


def test_a_copy_with_no_selection_is_told_it_copied_nothing():
    brain, _, _, _ = make([])
    note = _copy(brain, {"copy_selection": "none", "via": "hid-events"})
    assert note == loop.NOTHING_COPIED_NOTE.format(line=f"press {brain._shortcut_mod()}+c")


def test_a_copy_that_copied_text_is_told_as_before():
    brain, _, _, _ = make([])
    note = _copy(brain, {"copied": "text", "copied_text": "Local library opens late\n\n", "via": "hid-events"})
    assert note.startswith(f"press {brain._shortcut_mod()}+c copied 26 characters of text")
    assert _copy(brain, {"via": "hid-events"}) is None
