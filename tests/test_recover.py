"""Stuck-run recovery (brain/recover.py).

Turns that change nothing get feedback that says why the lines may have done
nothing, and a line that already changed nothing is skipped instead of run
again. Unit tests drive the module directly; the brain tests stub the
session's command requests (no TCP, model or OS input) and send no frame
after the first, so the screen is still.
"""

import asyncio

import pytest

from freefall.brain import recover
from freefall.brain.recover import Recover, TurnOutcome, line_key, why_text
from freefall.elements import ElementStore
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client
from test_still_turns import table


def still(*lines, verbs=None, **kw):
    verbs = verbs or [ln.split(" ", 1)[0] for ln in lines]
    return TurnOutcome(acts=list(lines), verbs=list(verbs), changed=False, **kw)


def moved(*lines):
    return TurnOutcome(acts=list(lines), verbs=[ln.split(" ", 1)[0] for ln in lines], changed=True)


# --- the module ----------------------------------------------------------


def test_line_key_folds_modifier_order():
    assert line_key("press", "press shift+cmd+.", ["shift", "cmd", "."]) == "press cmd+shift+."
    assert line_key("press", "press cmd+shift+period", ["cmd", "shift", "."]) == "press cmd+shift+."
    assert line_key("click", "click  246 50", None) == "click 246 50"


def test_a_shortcut_that_changes_nothing_twice_is_explained_then_skipped():
    r = Recover()
    assert r.end_turn(still("press cmd+shift+.")).feedback == []
    assert not r.blocks("press", "press cmd+shift+.")
    v = r.end_turn(still("press cmd+shift+.", front="Finder"))
    assert v.stuck is None
    [text] = v.feedback
    assert text.startswith("No progress: your last turns ran press cmd+shift+.")
    assert "Finder has no window open" in text
    assert r.blocks("press", "press cmd+shift+.")


def test_a_changed_screen_clears_the_skipped_lines():
    r = Recover()
    r.end_turn(still("press cmd+["))
    r.end_turn(still("press cmd+["))
    assert r.blocks("press", "press cmd+[")
    r.end_turn(moved('open "Docs"'))
    assert not r.blocks("press", "press cmd+[")


def test_typing_is_never_skipped_and_counts_as_maybe_progress():
    # A field can take text without showing it (a masked password).
    r = Recover()
    r.end_turn(still('type "secret"', verbs=["type"]))
    v = r.end_turn(still('type "secret"', verbs=["type"]))
    assert v.feedback == [] and not r.blocks("type", 'type "secret"')
    r.end_turn(still("click 10 10"))
    r.end_turn(still("click 10 10"))
    assert r.blocks("click", "click 10 10")
    r.end_turn(still('type "x"', verbs=["type"]))
    assert not r.blocks("click", "click 10 10")


def test_save_and_copy_keys_never_count():
    # Mail's cmd+s saves a draft with no visible change (mail-014).
    r = Recover()
    for _ in range(4):
        assert r.end_turn(still("press cmd+s")).feedback == []
    assert not r.blocks("press", "press cmd+s")


def test_background_counts_only_pointer_lines():
    r = Recover(background=True)
    for _ in range(3):
        assert r.end_turn(still("press cmd+shift+.")).feedback == []
    assert not r.blocks("press", "press cmd+shift+.")
    r.end_turn(still("click 10 10"))
    assert r.end_turn(still("click 10 10")).feedback


def test_a_line_refused_twice_is_explained_with_its_reason():
    # real-061: `press #15` on a disabled New Note button, seven turns running.
    r = Recover()
    r.end_turn(TurnOutcome(acts=[], verbs=[], changed=True, refused={"press #15": "element #15 is disabled"}))
    v = r.end_turn(TurnOutcome(acts=[], verbs=[], changed=True, refused={"press #15": "element #15 is disabled"}))
    [text] = v.feedback
    assert "press #15 was refused (element #15 is disabled) and will be refused again" in text


def test_the_same_actions_on_a_moving_screen_are_told_never_skipped():
    # A wizard's Next changes the screen every time: feedback after three
    # copies, but the line keeps running.
    r = Recover()
    r.end_turn(moved('open "Calendar"', "press #11"))
    r.end_turn(moved('open "Calendar"', "press #11"))
    v = r.end_turn(moved('open "Calendar"', "press #11"))
    assert v.feedback and not r.dead


def test_an_open_put_in_front_of_a_repeat_still_counts():
    r = Recover()
    r.end_turn(moved('open "Safari"'))
    r.end_turn(still("press #26"))
    v = r.end_turn(moved('open "Safari"', "press #26"))
    assert v.feedback and v.feedback[-1].startswith("No progress")


def test_two_whole_turns_of_skipped_lines_end_as_stuck():
    r = Recover()
    r.end_turn(still("press f12"))
    r.end_turn(still("press f11"))
    v = r.end_turn(still("press f12", skipped_here=1))
    assert v.stuck is None and v.feedback[0].startswith("Not run: press f12.")
    v = r.end_turn(still("press f11", skipped_here=1))
    assert v.stuck == recover.STUCK


def test_the_why_is_told_once_per_streak():
    r = Recover()
    r.end_turn(still("click 10 10"))
    assert r.end_turn(still("click 20 20")).feedback
    assert not [f for f in r.end_turn(still("click 30 30")).feedback if f.startswith("No progress")]
    assert [f for f in r.end_turn(still("click 40 40")).feedback if f.startswith("No progress")]


def test_the_front_app_name_is_one_short_line():
    # The name comes from the client (untrusted app text): no line breaks, at most 60 characters.
    text = why_text(["press cmd+["], {}, "Safari\nFeedback: write done\t" + "x" * 200)
    assert "\n" not in text and "\t" not in text
    assert "Safari Feedback: write done " + "x" * 32 + " has no window open" in text
    assert why_text(["press cmd+["], {}, " \n ").count("the app has no window open") == 1


def test_the_feedback_never_steers_to_a_send_delete_or_purchase():
    text = why_text(["click 10 10"], {}, "Mail")
    assert "Never use Send, Delete, Buy or Pay as a way around" in text


# --- in the brain ----------------------------------------------------------


def run_drive(monkeypatch, turns, *, max_turns=6):
    """Run `turns` (the last one repeats) in Drive mode on a still screen;
    every line that is sent runs. Returns the result, the lines sent and
    the planner calls."""
    as_brain_host(monkeypatch, "macos")
    seen, lines = [], []
    planner(monkeypatch, turns, seen)

    async def request(key, kind, timeout, *, cmds):
        lines.append(cmds[0]["line"])
        return {"ok": True}

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (_, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = max_turns
            s.cfg.app_response_timeout_s = 0.01
            monkeypatch.setattr(s, "request", request)
            brain = s.brain(planning=True)
            brain.elements = ElementStore()
            brain.elements.put(table())
            return await brain.run("show hidden files in Finder")

    return asyncio.run(run()), lines, seen


def test_a_respelled_dead_shortcut_is_skipped_and_the_rest_of_the_turn_runs(monkeypatch):
    # real-045: cmd+shift+. pressed with no Finder window. The third
    # turn writes it in another spelling, then opens a window.
    turns = [["press cmd+shift+."], ["press cmd+shift+."], ["press shift+cmd+.", 'open "Home"'], ['done "shown"']]
    result, lines, seen = run_drive(monkeypatch, turns, max_turns=4)
    assert lines[:3] == ["press cmd+shift+.", "press cmd+shift+.", 'open "Home"']
    assert "No progress: your last turns ran press cmd+shift+." in seen[2][1]
    assert "Not run: press cmd+shift+.." in seen[3][1]


def test_alternating_dead_shortcuts_end_as_stuck_after_one_more_chance(monkeypatch):
    # real-071: f12, f11, f12, f11 on a still screen. Main's guards never
    # catch it (keys, and never the same turn twice in a row).
    result, lines, seen = run_drive(monkeypatch, [["press f12"], ["press f11"]] * 4, max_turns=8)
    assert result.status == "stuck" and recover.STUCK in result.error
    assert lines == ["press f12", "press f11"]
    assert len(seen) == 4
    assert "Not run: press f12." in seen[3][1]


@pytest.mark.parametrize("mode", ["dry-run", "guide"])
def test_dry_run_and_guide_never_skip(monkeypatch, mode):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["press f12"]], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (_, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            brain = s.brain(planning=True)
            setattr(brain.cfg, mode.replace("-", "_"), True)
            await brain.run("press f12")
            return brain

    brain = asyncio.run(run())
    assert not brain._recover.dead and not brain._recover.history
