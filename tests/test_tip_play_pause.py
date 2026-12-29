"""real-404 (test runs): the planner pressed the Play button #21 in
Songs on four turns in a row, so the song it had started ended paused. After
the first press of a Play or Pause button in a task, it is told once that
the button toggles and to read the playing state first. Rows are from a test
run's turn 8 table.

Offline: fake provider and decider, no client.
"""

from freefall.brain import table_proof
from freefall.brain.table_proof import Ran
from freefall.brain.tips import play_pause
from freefall.elements import ElementTable

from test_brain import make

TASK = "play some music in the Music app"
PLAY = {"role": "AXButton", "title": "Play", "x": 489, "y": 567, "w": 20, "h": 20}
ROWS = {
    12: {"role": "AXTextField", "value": "e2e-song"},
    13: {"role": "AXTextField", "value": "0:11"},
    21: PLAY,
    53: {"role": "AXSlider", "title": "Track Position", "value": "0.003"},
}


def table(app: str = "Music", tid: str = "t1") -> ElementTable:
    return ElementTable(table=tid, frame_seq=1, width=1280, height=800, elements=ROWS, app=app)


def pressed(brain, el: dict, ok: bool = True) -> None:
    table_proof.record_for(brain).lines.append(Ran(7, "el_press", ok, False, element=el, table=table()))


def test_the_turn_after_a_play_press_gets_the_note_once():
    brain, *_ = make([])
    brain.task = TASK
    assert play_pause.NOTE.format(name="Play") not in brain._app_tips(table())
    pressed(brain, PLAY)
    got = brain._app_tips(table(tid="t2"))
    assert play_pause.NOTE.format(name="Play") in got
    assert play_pause.NOTE.format(name="Play") not in brain._app_tips(table(tid="t3")), "once per task"


def test_pause_and_play_pause_count_too():
    for name in ("Pause", "Play/Pause", "play pause"):
        brain, *_ = make([])
        brain.task = "pause the music"
        pressed(brain, dict(PLAY, title=name))
        assert play_pause.NOTE.format(name=name) in brain._app_tips(table(tid="t2")), name


def test_no_note_for_other_buttons_failed_presses_or_youtube_labels():
    for el, ok in (
        (dict(PLAY, title="Shuffle"), True),
        (dict(PLAY, title="Play Next"), True),
        (dict(PLAY, title="Pause (k)"), True),  # YouTube's button: its keys are used there
        ({"role": "AXStaticText", "value": "Play"}, True),
        (PLAY, False),
    ):
        brain, *_ = make([])
        brain.task = TASK
        pressed(brain, el, ok)
        assert not [t for t in brain._app_tips(table(tid="t2")) if "one toggle" in t], el


def test_the_note_says_read_the_state_and_never_names_send_or_delete():
    text = play_pause.NOTE
    assert "before you press it again" in text and "does not mean the press did nothing" in text
    for word in ("send", "delete", "return"):
        assert word not in text.lower()
