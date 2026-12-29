"""Esc twice during a step_done check ends the run as stopped, never as done.

The early step_done check overlaps the next planner turn: the turn's lines
wait for its answer. A stop that landed while that check ran was not looked
at afterwards, so a high answer ended the run as "done" (CLI exit 0) after
the user had stopped it. The same held for the check after the model wrote
done. Now both check the kill switch when the answer comes back, and the
early check also checks the time limit, before anything else of the turn
runs. No model is called, no OS input is sent and no real screen is read.
"""

import asyncio
import time

import pytest

from freefall.decide.fake import FakeDecider

from test_brain import _screen_moves_after_each_action, clicks, make


class SlowStepDone(FakeDecider):
    """step_done takes `delay_s`; the gate's questions answer at once."""

    async def decide(self, questions, **kwargs):
        if "step_done" in [q.name for q in questions]:
            return await super().decide(questions, **kwargs)
        return await FakeDecider(self.answers).decide(questions, **kwargs)


class StopDuringStepDone(FakeDecider):
    """Esc twice lands while step_done is being answered."""

    def __init__(self, brain_ref, p, delay_s=0.05):
        super().__init__({"risk": 0, "step_done": p}, delay_s=delay_s)
        self.brain_ref = brain_ref
        self.stopped_at_call = None

    async def decide(self, questions, **kwargs):
        if "step_done" in [q.name for q in questions] and self.stopped_at_call is None:
            self.stopped_at_call = len(self.calls) + 1
            self.brain_ref[0].killswitch.trigger("Esc pressed twice")
        return await super().decide(questions, **kwargs)


def _run(scripts, p, **cfg):
    ref = []
    decider = StopDuringStepDone(ref, p)
    brain, provider, backend, _ = make(scripts, decider=decider, app_response_timeout_s=0.05, **cfg)
    ref.append(brain)
    _screen_moves_after_each_action(brain)  # the clicks worked (public #1297: done needs a change)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("t"))
    return result, provider, backend, decider


@pytest.mark.parametrize("p", [0.9, 0.3])
def test_esc_twice_during_the_early_step_done_stops_the_run(p):
    # Turn 1 clicks; turn 2 streams while the early step_done judges the
    # frame, and Esc twice lands during that check.
    result, provider, backend, decider = _run(["click 10 10\n", 'click 20 20\ndone "x"\n'], p)

    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert result.verified_p is None
    assert len(clicks(backend)) == 1  # turn 2's held click never ran
    assert len(provider.calls) == 2  # turn 2 had already started (overlap); no turn 3
    assert len(decider.calls) == decider.stopped_at_call  # no step_done after the stop
    assert result.turns == 1


@pytest.mark.parametrize("p", [0.9, 0.3])
def test_esc_twice_during_the_done_check_stops_the_run(p):
    # The model writes done; Esc twice lands while step_done checks it.
    result, provider, backend, decider = _run(['done "x"\n', 'done "again"\n'], p, early_done_threshold=None)

    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert result.verified_p is None
    assert len(provider.calls) == 1  # no further planner turn
    assert len(decider.calls) == decider.stopped_at_call


def test_the_time_limit_passed_during_the_early_step_done_ends_the_run():
    # A low answer that comes back after the time limit: turn 2's held click
    # does not run, and no further turn starts.
    decider = SlowStepDone({"risk": 0, "step_done": 0.3}, delay_s=0.5)
    brain, provider, backend, _ = make(
        ["click 10 10\n", 'click 20 20\ndone "x"\n'], decider=decider, app_response_timeout_s=0.05, max_seconds=0.3
    )
    _screen_moves_after_each_action(brain)
    brain.cfg.dry_run = False
    t0 = time.monotonic()
    result = asyncio.run(brain.run("t"))

    assert result.status == "timeout"
    assert len(clicks(backend)) == 1
    assert len(provider.calls) == 2
    assert time.monotonic() - t0 < 2.0


def test_without_a_stop_the_early_step_done_still_ends_the_run_as_done():
    decider = FakeDecider({"risk": 0, "step_done": 0.9}, delay_s=0.05)
    brain, provider, backend, _ = make(
        ["click 10 10\n", 'click 20 20\ndone "x"\n'], decider=decider, app_response_timeout_s=0.05
    )
    _screen_moves_after_each_action(brain)
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("t"))

    assert result.status == "done" and result.verified_p == 0.9 and result.turns == 1
