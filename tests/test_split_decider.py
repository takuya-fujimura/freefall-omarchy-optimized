"""split:<done spec>|<other spec>: the done check to one decider, the rest to another."""

from __future__ import annotations

import asyncio

import pytest

from freefall.config import ConfigError
from freefall.decide import get_decider
from freefall.decide.base import Answer, Question
from freefall.decide.split import SplitDecider


class Recorder:
    def __init__(self, name, p):
        self.name, self.p, self.asked = name, p, []

    async def decide(self, questions, *, text="", images=(), state=None):
        self.asked.append(([q.name for q in questions], text, list(images)))
        return [Answer(q.name, "predicate", probability=self.p, backend=self.name) for q in questions]


QS = [
    Question("page_loading", "predicate", "Loading?"),
    Question("step_done", "predicate", "Done?"),
    Question("sheet_opening", "predicate", "Opening?"),
]


def test_step_done_goes_to_the_done_decider_and_the_rest_elsewhere_in_order():
    done, rest = Recorder("done", 0.9), Recorder("rest", 0.1)
    got = asyncio.run(SplitDecider(done, rest).decide(QS, text="Task: x", images=["frame"]))
    assert [(a.name, a.backend) for a in got] == [
        ("page_loading", "rest"),
        ("step_done", "done"),
        ("sheet_opening", "rest"),
    ]
    assert done.asked == [(["step_done"], "Task: x", ["frame"])]
    assert rest.asked == [(["page_loading", "sheet_opening"], "Task: x", ["frame"])]


def test_a_call_without_step_done_never_reaches_the_done_decider():
    done, rest = Recorder("done", 0.9), Recorder("rest", 0.1)
    asyncio.run(SplitDecider(done, rest).decide([QS[0]]))
    assert done.asked == [] and len(rest.asked) == 1
    assert asyncio.run(SplitDecider(done, rest).decide([])) == []


def test_a_failing_half_fails_the_call():
    class Broken(Recorder):
        async def decide(self, questions, **kw):
            raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        asyncio.run(SplitDecider(Broken("done", 0), Recorder("rest", 0.1)).decide(QS))


def test_the_spec(monkeypatch):
    monkeypatch.setenv("LIQUID_API_KEY", "lq-" + "x" * 20)
    d = get_decider("split:liquid:d1.3-ultra|local")
    assert d.name == "split:liquid:d1.3-ultra|local"
    for bad in ("split:liquid:d1.1", "split:|local", "split:split:local|local|local"):
        with pytest.raises(ConfigError):
            get_decider(bad)
