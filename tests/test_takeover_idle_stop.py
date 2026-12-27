"""Esc twice while the CLI waits for a busy user ends the run there.

After a takeover the CLI releases held input and waits until the user has
been idle for 1.5 s. That wait ended on Esc twice, but the loop then started
another turn anyway: the screen went to the model, and the overlapped
step_done check sent it to the decider too, which could end the run as done
(CLI exit 0) after the user had stopped it. Otherwise the stop was only seen
when the model's first chunk arrived. Now the loop checks again from the top
after the wait. The Windows CLI is the host here; no model is called, no OS
input is sent and no real screen is read.
"""

import asyncio
import time

import pytest

from freefall.decide.fake import FakeDecider

import test_brain
from brain_host import as_brain_host

# When the planner's first chunk of a later turn arrives: a model thinking.
FIRST_CHUNK_S = 3.0
# The stop is seen within this: the busy-user wait checks every 0.1 s.
QUICK_S = 1.0


def _takeover_run(monkeypatch, *, step_done=0.9, stop=True, busy_s=None, slow=True, max_turns=4, **cfg):
    """Turn 1 holds shift and clicks; the user takes over at the click and
    stays busy (for `busy_s`, or until the end). With `stop`, Esc twice lands
    0.15 s into the wait for the user to be idle. `slow`: a later turn's
    first chunk takes FIRST_CHUNK_S."""
    as_brain_host(monkeypatch, "windows")
    decider = FakeDecider({"risk": 0, "step_done": step_done})
    brain, provider, backend, _ = test_brain.make(
        "hold shift\nclick 10 10\n",
        decider=decider,
        dry_run=False,
        platform="windows",
        max_turns=max_turns,
        app_response_timeout_s=0.3,
        **cfg,
    )
    t0 = time.monotonic()
    seen = {"model": [], "posts": [], "stop": None, "decisions_at_stop": None, "waited": None}
    real_stream = provider.stream

    async def stream(messages, images=(), **kw):
        seen["model"].append(time.monotonic() - t0)
        if slow and len(seen["model"]) > 1:
            await asyncio.sleep(FIRST_CHUNK_S)
        async for chunk in real_stream(messages, images=images, **kw):
            yield chunk

    provider.stream = stream
    real_post = backend.post

    def post(event):
        seen["posts"].append((time.monotonic() - t0, event.kind, event.key))
        real_post(event)
        if event.kind == "mouse_up" and not brain.takeovers:
            asyncio.get_running_loop().call_soon(brain.interrupt, "user mouse_down")

    backend.post = post

    def esc_twice():
        seen["stop"] = time.monotonic() - t0
        seen["decisions_at_stop"] = len(decider.calls)
        brain.killswitch.trigger("Esc pressed twice")

    def user_idle():
        now = time.monotonic() - t0
        if seen["waited"] is None:
            seen["waited"] = now
            if stop:
                asyncio.get_running_loop().call_later(0.15, esc_twice)
        if busy_s is not None and now - seen["waited"] >= busy_s:
            return 2.0
        return 0.0

    brain.user_idle = user_idle
    result = asyncio.run(brain.run("search for Jev"))
    seen["end"] = time.monotonic() - t0
    return result, seen, decider


@pytest.mark.parametrize("step_done", [0.9, 0.3])
def test_esc_twice_while_waiting_for_a_busy_user_stops_without_another_turn(monkeypatch, step_done):
    # 0.9: the early step_done after the stop ended the run as done (exit 0).
    # 0.3: the planner's request went out and the run waited for its first chunk.
    result, seen, decider = _takeover_run(monkeypatch, step_done=step_done)

    assert seen["waited"] is not None and seen["stop"] is not None
    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert len(seen["model"]) == 1, seen["model"]  # turn 1 only: no screen goes to the model after the stop
    assert len(decider.calls) == seen["decisions_at_stop"], decider.calls  # nor to the step_done check
    assert seen["end"] - seen["stop"] < QUICK_S, seen
    # Held input was already released when the wait began, as before.
    up = [t for t, kind, key in seen["posts"] if kind == "key_up" and key == "shift"]
    assert up and up[0] <= seen["waited"]


def test_once_the_user_is_idle_the_next_turn_plans_as_before(monkeypatch):
    result, seen, decider = _takeover_run(monkeypatch, step_done=0.3, stop=False, busy_s=0.3, slow=False, max_turns=2)

    assert len(seen["model"]) == 2, seen["model"]
    assert seen["model"][1] >= seen["waited"] + 0.3  # not before the user was idle
    assert result.status != "stopped"


def test_the_time_limit_reached_while_the_user_was_busy_ends_the_run(monkeypatch):
    result, seen, decider = _takeover_run(
        monkeypatch, step_done=0.3, stop=False, busy_s=1.0, slow=False, max_seconds=0.8
    )

    # The wait for the user ends at the run's deadline, as a takeover
    # (test_takeover_recovery.py), and no further turn is planned.
    assert (result.status, result.summary) == ("stopped", "the user took over")
    assert "time limit" in (result.error or "")
    assert len(seen["model"]) == 1, seen["model"]
