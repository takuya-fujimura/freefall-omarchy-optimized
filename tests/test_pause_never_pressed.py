"""A done on a pause task is sent back while no line of the run could have
paused (done_proof.pause_never_pressed).

Found on "pause the YouTube video that's playing in the other window": the
run pressed cmd+1 and then the YouTube tab, and step_done took an early done
at 0.98 while the video played on. The table listed only YouTube's large
"Play" button, which stays in the page while the video plays.

No model, screen or input.
"""

from freefall.brain import done_proof as dp
from freefall.brain.table_proof import Ran

TASK = "pause the YouTube video that's playing in the other window"
TAB = {
    "role": "AXRadioButton",
    "label": "Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster) - YouTube - Memory usage - 147 MB",
}
PLAY = {"role": "AXButton", "label": "Play", "x": 400, "y": 370, "w": 50, "h": 25}


def ran(verb, element=None, keys=(), ok=True):
    return Ran(turn=1, verb=verb, ok=ok, asked=False, element=element, keys=keys)


TAB_ONLY = [ran("press", keys=("cmd", "1")), ran("el_press", TAB)]


def test_a_pause_task_that_only_switched_tabs_is_sent_back():
    assert dp.pause_never_pressed(TASK, TAB_ONLY) == dp.NOT_PAUSED
    # Through the written-done check, read as before an early done too.
    assert dp.written_done_check(TASK, TAB_ONLY, [TAB, PLAY], [TAB, PLAY]) == dp.NOT_PAUSED
    assert dp.written_done_check(TASK, TAB_ONLY, [TAB, PLAY], [TAB, PLAY], early=True) == dp.NOT_PAUSED


def test_a_line_that_could_pause_stands():
    for line in (
        ran("press", keys=("k",)),
        ran("press", keys=("space",)),
        ran("click"),  # on the video
        ran("double"),
        ran("el_press", {"role": "AXButton", "label": "Pause (k)"}),
        ran("el_press", PLAY),
    ):
        assert dp.pause_never_pressed(TASK, [*TAB_ONLY, line]) is None, line


def test_a_line_that_did_not_run_does_not_count():
    assert dp.pause_never_pressed(TASK, [*TAB_ONLY, ran("press", keys=("k",), ok=False)]) == dp.NOT_PAUSED


def test_a_resume_task_or_another_task_is_not_judged():
    for task in ("resume the video", "unpause the music", "un-pause it", "play the first video"):
        assert dp.pause_never_pressed(task, TAB_ONLY) is None, task
