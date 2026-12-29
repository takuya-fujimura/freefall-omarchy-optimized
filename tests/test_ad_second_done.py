"""A second done after the written done went back because an ad plays in the
player (done_proof.AD_PLAYING), while the newest table still shows the ad's
mark, is held with the way through instead of ending the run: press the
ad's Skip control when the table lists one, else wait in steps for the time
the player shows (up to 30 s) and look again. At most AD_HOLDS_MAX times per
run; then the same-reason end applies as before (set g web real-302 C p2
and D p1, app real-202 B p2: done again after one short wait with the ad on,
ended unverified). Nothing is accepted that was refused before.

Fake provider and decider; no screen, model or input."""

import asyncio

from freefall.brain import done_proof, loop
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, ElementTable

from test_brain import _screen_moves_after_each_action, make

PAUSE = {"role": "AXButton", "title": "Pause (k)", "x": 78, "y": 576, "w": 40, "h": 30}
MARK = {"role": "AXStaticText", "value": "Sponsored", "x": 96, "y": 525, "w": 60, "h": 14}
SKIP = {"role": "AXButton", "title": "Skip", "x": 700, "y": 560, "w": 60, "h": 30}
SKIPNAV = {"role": "AXButton", "title": "Skip navigation", "x": 20, "y": 20, "w": 60, "h": 20}
CLOCK = {
    "role": "AXButton",
    "title": "0 Minutes 2 Seconds of 0 Minutes 6 Seconds",
    "x": 193,
    "y": 576,
    "w": 90,
    "h": 20,
}
TASK = "play the first video in the results"


def run(scripts, ad_turns, rows=None, max_turns=8):
    """`ad_turns`: how many dones after the send-back still find the ad (the
    play-state check returns AD_PLAYING for them, then None)."""
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, provider, _, _ = make(scripts, decider=decider, app_response_timeout_s=0.05, max_turns=max_turns)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    brain.elements = ElementStore()
    els = rows if rows is not None else {1: dict(PAUSE), 2: dict(MARK), 9: dict(SKIPNAV)}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app="Safari"))
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    left = [ad_turns]

    async def check(answer="", play_only=False, *, early=False):
        if not play_only:
            return done_proof.AD_PLAYING if not any(k == "done_sent_back" for k, _ in events) else None
        if left[0] > 0:
            left[0] -= 1
            return done_proof.AD_PLAYING
        return None

    brain._written_done_check = check
    result = asyncio.run(brain.run(TASK))
    told = "\n".join(str(m.content) for c in provider.calls for m in c["messages"])
    return result, events, told


DONE = 'done "playing"\n'


def test_a_second_done_with_the_ad_on_is_held_with_the_wait_note_then_taken_once_it_is_gone():
    result, events, told = run(["click 10 10\n" + DONE, "wait 100\n" + DONE, "wait 100\n" + DONE], ad_turns=1)
    assert [f["holds"] for k, f in events if k == "done_held"] == [1]
    assert loop.AD_HOLD_WAIT.format(left="", total=30) in told
    assert result.status == "done", result


def test_the_note_names_a_listed_skip_control_and_never_skip_navigation():
    rows = {1: dict(PAUSE), 2: dict(MARK), 9: dict(SKIPNAV), 37: dict(SKIP)}
    result, events, told = run(["click 10 10\n" + DONE, DONE, DONE], ad_turns=1, rows=rows)
    assert loop.AD_HOLD_SKIP.format(n=37, name="Skip") in told
    assert "Skip navigation" not in told.split("You wrote done again", 1)[1].split("\n", 1)[0]


def test_the_wait_note_gives_the_time_the_player_shows():
    rows = {1: dict(PAUSE), 2: dict(MARK), 32: dict(CLOCK)}
    _, _, told = run(["click 10 10\n" + DONE, DONE, DONE], ad_turns=1, rows=rows)
    assert loop.AD_HOLD_WAIT.format(left=" (it shows 0:02 of 0:06)", total=5) in told


def test_a_paused_ad_gets_the_press_play_note():
    # real-302: the ad was paused before the first done; waiting never ends it.
    play = dict(PAUSE, title="Play keyboard shortcut k")
    rows = {31: play, 2: dict(MARK), 32: dict(CLOCK)}
    _, _, told = run(["click 10 10\n" + DONE, DONE, DONE], ad_turns=1, rows=rows)
    assert loop.AD_HOLD_PAUSED.format(n=31, name="Play keyboard shortcut k") in told


def test_past_the_cap_the_same_reason_end_applies():
    scripts = ["click 10 10\n" + DONE] + ["wait 100\n" + DONE] * 5
    result, events, _ = run(scripts, ad_turns=10)
    assert len([k for k, _ in events if k == "done_held"]) == loop.AD_HOLDS_MAX
    assert result.status == "unverified"
    assert result.error == f"model said done again after it was sent back, but {done_proof.AD_PLAYING}"


def test_another_play_state_reason_is_not_held():
    # Only the ad: a Play button still shown (NOT_STARTED) ends as before.
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, _, _, _ = make(["click 10 10\n" + DONE, DONE], decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    sent = []

    async def check(answer="", play_only=False, *, early=False):
        if not play_only and not sent:
            sent.append(1)
            return done_proof.NOT_STARTED
        return done_proof.NOT_STARTED if play_only else None

    brain._written_done_check = check
    result = asyncio.run(brain.run(TASK))
    assert result.status == "unverified" and done_proof.NOT_STARTED in result.error


def test_time_left_reads_both_forms():
    assert loop._ad_time_left([{"role": "AXStaticText", "value": "0:01 / 0:15"}]) == ("0:01 of 0:15", 14)
    assert loop._ad_time_left([dict(CLOCK)]) == ("0:02 of 0:06", 4)
    assert loop._ad_time_left([{"role": "AXStaticText", "value": "Sponsored"}]) is None
