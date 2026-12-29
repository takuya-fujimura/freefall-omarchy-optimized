"""After a written done is sent back because an ad is playing in the player
(done_proof.AD_PLAYING), a play/pause press is not run while this turn's
table still shows the ad's mark beside the player (set g real-202 p1: the
player's Pause, then Play, was pressed on the ad while Skip was listed, until
the run ran out of turns). Refuse-only: the lines after
it run, and nothing runs that did not run before.

Fake planner and executor results: no model, screen or input."""

import asyncio

from freefall.act.executor import ExecResult
from freefall.brain import done_proof, loop
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_brain import _live, _screen_moves_after_each_action

PAUSE = {"role": "AXButton", "title": "Pause (k)", "x": 78, "y": 576, "w": 40, "h": 30}
MARK = {"role": "AXStaticText", "value": "Sponsored", "x": 96, "y": 525, "w": 60, "h": 14}
PLAY = {"role": "AXButton", "title": "Play (k)", "x": 78, "y": 576, "w": 40, "h": 30}
SKIP = {"role": "AXButton", "title": "Skip", "x": 700, "y": 560, "w": 60, "h": 30}
VIDEO = {"role": "AXLink", "title": "Lo-fi beats to study to", "x": 300, "y": 300, "w": 300, "h": 20}
TASK = "play the first video in the results"


def run(monkeypatch, script, *, why=done_proof.AD_PLAYING, rows=None, task=TASK, first=False):
    """Run `script`; the first written done is sent back with `why`. Returns
    the lines sent and the planner calls after the first."""
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script, platform="macos")
    brain.elements = ElementStore()
    els = rows if rows is not None else {1: dict(PAUSE), 2: dict(MARK), 3: dict(SKIP), 7: dict(VIDEO)}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app="Safari"))
    reasons = [why]

    async def written_done_check(answer="", play_only=False, *, early=False):
        if play_only:
            return None  # the send-back's play-state read, not a check of its own
        return reasons.pop(0) if reasons else None

    brain._written_done_check = written_done_check
    sent = []
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb != "done":
            sent.append(cmd.raw)
        if cmd.verb == "el_press":
            return ExecResult(cmd)  # the plain test executor has no element table
        return await original(cmd, frame)

    brain.executor.execute = execute
    _screen_moves_after_each_action(brain)  # else the done is judged as changing nothing
    asyncio.run(brain.run(task))
    told = "\n".join(str(m.content) for c in provider.calls[0 if first else 1 :] for m in c["messages"])
    return sent, told


AFTER = ['press #7\ndone "playing"\n', "press #1\npress k\npress #3\n", 'done "playing"\n']


def test_play_and_pause_presses_on_the_ad_are_not_run_after_the_send_back(monkeypatch):
    sent, told = run(monkeypatch, AFTER)
    assert "press #7" in sent
    assert "press #1" not in sent and "press k" not in sent
    assert "press #3" in sent  # Skip, after the refused lines, runs
    assert loop.AD_PLAYER_PRESS.format(line="press #1") in told
    assert loop.AD_PLAYER_PRESS.format(line="press k") in told


def test_pausing_the_ad_is_refused_before_any_send_back_too(monkeypatch):
    # real-302: 'press "Pause (k)"' on the ad before the first done; its
    # timer then stood at 0:02 until the run ended.
    sent, told = run(monkeypatch, ["press #1\npress k\npress #3\n", 'done "playing"\n'], why=None)
    assert "press #1" not in sent and "press k" not in sent and "press #3" in sent
    assert loop.AD_PLAYER_PRESS.format(line="press #1") in told


def test_a_press_while_the_button_reads_play_runs(monkeypatch):
    # The ad is paused or has not started: pressing Play lets it go on.
    rows = {1: dict(PLAY), 2: dict(MARK), 3: dict(SKIP), 7: dict(VIDEO)}
    sent, told = run(monkeypatch, AFTER, rows=rows)
    assert "press #1" in sent and "press k" in sent
    assert "pausing it only holds it" not in told


def test_another_send_back_reason_still_refuses_only_the_pause(monkeypatch):
    sent, _ = run(monkeypatch, AFTER, why="no line of this run saved")
    assert "press #1" not in sent and "press #3" in sent


def test_a_video_task_with_no_ad_mark_pauses_freely(monkeypatch):
    sent, _ = run(monkeypatch, ["press #1\npress k\n", 'done "x"\n'], why=None, rows={1: dict(PAUSE), 7: dict(VIDEO)})
    assert "press #1" in sent and "press k" in sent


def test_after_the_send_back_a_listed_skip_button_is_named_once(monkeypatch):
    sent, told = run(monkeypatch, ['press #7\ndone "playing"\n', "wait 100\n", "wait 100\n", 'done "x"\n'], first=True)
    note = loop.AD_SKIP_LISTED.format(n=3, name="Skip")
    assert note in told
    assert told.count(note) == 1


def test_a_listed_skip_button_is_named_once_before_any_send_back(monkeypatch):
    # real-202: Skip listed beside "Sponsored" from turn 5, only an
    # early done refused for the ad, no written one: the note never came.
    _, told = run(monkeypatch, ["wait 100\n", "wait 100\n", "wait 100\n", 'done "x"\n'], why=None, first=True)
    note = loop.AD_SKIP_LISTED.format(n=3, name="Skip")
    assert note in told
    assert told.count(note) == 1
    assert "escape" not in note.casefold()


def test_a_disabled_skip_button_is_not_named(monkeypatch):
    # Tables mark a disabled row "enabled": false (the Skip button shows,
    # greyed, before the ad lets it work).
    rows = {1: dict(PAUSE), 2: dict(MARK), 3: {**SKIP, "enabled": False}, 7: dict(VIDEO)}
    _, told = run(monkeypatch, ['press #7\ndone "playing"\n', "wait 100\n", 'done "x"\n'], rows=rows, first=True)
    assert loop.AD_SKIP_LISTED.format(n=3, name="Skip") not in told


def test_once_the_ad_mark_is_gone_the_presses_run(monkeypatch):
    sent, _ = run(monkeypatch, AFTER, rows={1: dict(PAUSE), 3: dict(SKIP), 7: dict(VIDEO)})
    assert "press #1" in sent and "press k" in sent


def test_other_keys_and_buttons_run(monkeypatch):
    script = ['press #7\ndone "playing"\n', "press space\npress #3\npress shift+n\n", 'done "playing"\n']
    sent, told = run(monkeypatch, script)
    assert {"press space", "press #3", "press shift+n"} <= set(sent)
    assert "pausing it only holds it" not in told
