"""A drag whose release point lies on a slider, after which the slider reads
another value, tells the next turn the old and new values and that the
slider takes the release point as its value, with its ends (set f real-046
p1: three drags from the Output volume slider's centre, each read as a nudge,
ended at 36% after passing 58%). Once per slider per task. Feedback only.

Fake planner and executor results: no model, screen or input."""

import asyncio

from freefall.brain import loop
from freefall.elements import ElementStore, ElementTable
from brain_host import as_brain_host
from test_brain import _live

SLIDER = {"role": "AXSlider", "title": "Output volume", "x": 747, "y": 528, "w": 150, "h": 20, "value": "0.1"}
BUTTON = {"role": "AXButton", "title": "Decrease volume", "x": 713, "y": 529, "w": 20, "h": 20}


def run(monkeypatch, script, *, values=("0.585143",), rows=None, task="set the volume to 50%"):
    """Run `script`; after each drag that ran, the table reads the next value
    of `values` for the slider. Returns the planner calls' texts."""
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script, platform="macos")
    brain.elements = ElementStore()
    els = rows if rows is not None else {49: dict(SLIDER), 15: dict(BUTTON)}
    brain.elements.put(ElementTable("t1", 0, 1280, 831, els, app="System Settings"))
    original = brain.executor.execute
    left = list(values)

    async def execute(cmd, frame):
        res = await original(cmd, frame)
        if cmd.verb == "drag" and left:
            now = {n: dict(el) for n, el in brain.elements.latest.elements.items()}
            for el in now.values():
                if el.get("role") == "AXSlider":
                    el["value"] = left.pop(0)
                    break
            brain.elements.put(ElementTable("t2", 0, 1280, 831, now, app="System Settings"))
        return res

    brain.executor.execute = execute
    asyncio.run(brain.run(task))
    return ["\n".join(str(m.content) for m in c["messages"]) for c in provider.calls]


def note(old="0.1", new="0.585143", line="drag 822 538 835 538"):
    return loop.SLIDER_DRAG_NOTE.format(line=line, n=49, name="Output volume", old=old, new=new, left=747, right=897)


def test_a_drag_onto_a_slider_names_the_values_and_the_ends(monkeypatch):
    calls = run(monkeypatch, ["drag 822 538 835 538\n", 'done "set"\n'])
    assert note() in calls[1]
    assert "takes the point you release on as its value" in calls[1]


def test_once_per_slider_per_task(monkeypatch):
    script = ["drag 822 538 835 538\n", "drag 822 538 800 538\n", 'done "set"\n']
    calls = run(monkeypatch, script, values=("0.585143", "0.3605713"))
    assert note() in calls[1]
    assert "This slider takes the point" not in calls[2]


def test_no_note_when_the_value_did_not_change(monkeypatch):
    calls = run(monkeypatch, ["drag 822 538 835 538\n", 'done "set"\n'], values=("0.1",))
    assert "This slider takes the point" not in calls[1]


def test_no_note_for_a_drag_that_ends_off_the_slider(monkeypatch):
    calls = run(monkeypatch, ["drag 822 538 822 700\n", 'done "set"\n'])
    assert "This slider takes the point" not in calls[1]


def test_no_note_for_a_slider_without_a_name_or_a_value(monkeypatch):
    unnamed = {**SLIDER, "title": ""}
    calls = run(monkeypatch, ["drag 822 538 835 538\n", 'done "set"\n'], rows={49: unnamed})
    assert "This slider takes the point" not in calls[1]
    novalue = {k: v for k, v in SLIDER.items() if k != "value"}
    calls = run(monkeypatch, ["drag 822 538 835 538\n", 'done "set"\n'], rows={49: novalue})
    assert "This slider takes the point" not in calls[1]


def test_a_click_on_the_slider_gets_no_note(monkeypatch):
    calls = run(monkeypatch, ["click 835 538\n", 'done "set"\n'])
    assert "This slider takes the point" not in calls[1]


def test_a_task_percentage_gives_the_release_point_and_says_stop_when_near(monkeypatch):
    # real-046 (a test run): 0.44 after one drag for "50%",
    # then three fine-tuning drags walked it off to 0.26 by the last turn.
    calls = run(monkeypatch, ["drag 822 538 835 538\n", 'done "set"\n'])
    target = loop.SLIDER_TARGET_NOTE.format(pct=50, x=822)
    assert note() + " " + target in calls[1]
    assert "never drag it again to fine-tune" in target


def test_no_release_point_without_a_percentage(monkeypatch):
    calls = run(monkeypatch, ["drag 822 538 835 538\n", 'done "set"\n'], task="turn the volume up")
    assert note() in calls[1] and "release at x=" not in calls[1]
