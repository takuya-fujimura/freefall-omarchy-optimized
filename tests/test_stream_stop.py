"""An interrupt or the kill switch ends the wait for the model at once.

The turn only looked at the stop flags when the next chunk arrived. A model
that was silent (reading the screenshot, a slow local server) held the run for
as long as it stayed silent, and a local server kept generating a reply nobody
would read while the next turn's request queued behind it.

Offline: scripted planners, a mock HTTP stream, synthetic frames, dry-run backend.
"""

import asyncio
import json
import threading
import time

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.fake import FakeProvider
from freefall.providers.openai_compatible import OpenAICompatibleProvider
from test_takeover_recovery import make

SILENT_S = 30.0  # far longer than any of these tests may take


class Silent(FakeProvider):
    """Streams `before` on its first call, then nothing until it is closed.
    Later calls stream the script."""

    def __init__(self, before="", **kwargs):
        super().__init__(chunk=1024, **kwargs)
        self.before = before
        self.waiting = asyncio.Event()
        self.closed = 0

    async def stream(self, messages, **kwargs):
        if self.calls:
            async for chunk in super().stream(messages, **kwargs):
                yield chunk
            return
        self.calls.append({"messages": messages, "images": 0})
        try:
            if self.before:
                yield self.before
            self.waiting.set()
            await asyncio.sleep(SILENT_S)
            yield "click 99 99\n"
        finally:
            self.closed += 1


def run_with(provider, act, **cfg):
    """One run; `act(brain)` is called while the first turn waits for the model."""
    brain, _, printed = make("", **cfg)
    brain.provider = provider

    async def go():
        async def when_waiting():
            await provider.waiting.wait()
            await asyncio.sleep(0)
            act(brain)

        actor = asyncio.create_task(when_waiting())
        async with asyncio.timeout(10):
            result = await brain.run("open the window")
        await actor
        return result

    t0 = time.monotonic()
    result = asyncio.run(go())
    return brain, result, time.monotonic() - t0


@pytest.mark.parametrize("before", ["", "click 10 10\n", "click 10 10\ncli"])
def test_an_interrupt_closes_a_silent_stream_and_plans_again(before):
    provider = Silent(before, script=["", 'say "again"\n'])
    brain, result, took = run_with(provider, lambda b: b.interrupt("command rejected"))
    assert took < 5 and provider.closed == 1
    assert result.turns == 2 and len(provider.calls) == 2
    assert result.commands == (2 if before else 1)  # nothing of the reply after the interrupt ran
    assert "no valid command lines" not in provider.calls[1]["messages"][1].content


def test_the_kill_switch_from_another_thread_ends_a_silent_stream():
    provider = Silent()

    def esc_twice(brain):
        threading.Thread(target=brain.killswitch.trigger, args=("Esc pressed twice",)).start()

    _, result, took = run_with(provider, esc_twice)
    assert took < 5 and provider.closed == 1
    assert (result.status, result.summary) == ("stopped", "Esc pressed twice")
    assert len(provider.calls) == 1


def test_a_cancelled_run_closes_a_silent_stream():
    provider = Silent()
    brain, _, _ = make("")
    brain.provider = provider

    async def go():
        task = asyncio.create_task(brain.run("open the window"))
        await provider.waiting.wait()
        task.cancel()
        async with asyncio.timeout(5):
            await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and provider.closed == 1
        await asyncio.sleep(0)
        left = asyncio.all_tasks()
        assert not [t for t in left if "_stop_watch" in repr(t)]

    asyncio.run(go())


def test_an_interrupt_closes_the_http_request_of_a_local_server(monkeypatch):
    """The bytes stop too: the server sees the client go and stops generating."""
    waiting, closed = asyncio.Event(), []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            line = {"choices": [{"delta": {"content": "click 10 10\n"}}]}
            yield f"data: {json.dumps(line)}\n\n".encode()
            waiting.set()
            await asyncio.sleep(SILENT_S)

        async def aclose(self):
            closed.append(True)

    def answer(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Body())

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(_http, "client", lambda base_url="": http)
    provider = OpenAICompatibleProvider("m", None, "http://127.0.0.1:1/v1")
    provider.waiting = waiting
    _, result, took = run_with(provider, lambda b: b.interrupt("user key_down"), max_turns=1)
    assert took < 5 and closed == [True]
    assert (result.status, result.commands) == ("stopped", 1)


class Late(FakeProvider):
    """Silent for `late_s`, then sends a click. Cancelled while silent, it sends
    the click anyway: a chunk already on its way that arrives after the stop."""

    def __init__(self, late_s):
        super().__init__(chunk=1024, script=[""])
        self.late_s = late_s
        self.waiting = asyncio.Event()
        self.closed = 0
        self.cut = False

    async def stream(self, messages, **kwargs):
        self.calls.append({"messages": messages, "images": 0})
        try:
            self.waiting.set()
            try:
                await asyncio.sleep(self.late_s)
            except asyncio.CancelledError:
                self.cut = True
            yield "click 99 99\n"
            await asyncio.sleep(SILENT_S)
        finally:
            self.closed += 1


@pytest.mark.parametrize("stop", ["kill switch", "takeover"])
def test_a_stop_while_a_chunk_is_pending_returns_at_once_and_a_late_chunk_runs_nothing(stop):
    late_s = 3.0
    provider = Late(late_s)
    brain, _, _ = make("", max_turns=1)
    brain.provider = provider
    stopped_at = []

    def act():
        stopped_at.append(time.monotonic())
        if stop == "kill switch":
            threading.Thread(target=brain.killswitch.trigger, args=("Esc pressed twice",)).start()
        else:
            brain.interrupt("user key_down")

    async def go():
        async def when_waiting():
            await provider.waiting.wait()
            await asyncio.sleep(0)
            act()

        actor = asyncio.create_task(when_waiting())
        async with asyncio.timeout(10):
            result = await brain.run("open the window")
        returned_at = time.monotonic()
        await actor
        return result, returned_at

    result, returned_at = asyncio.run(go())
    assert returned_at - stopped_at[0] < 1.0  # not the model's 3 s silence
    assert provider.cut and provider.closed == 1  # the wait was cancelled and the request closed
    # The click came in after the stop: it was read and dropped, never sent.
    assert result.commands == 0 and result.status == "stopped"
    assert brain.executor.backend.posted == []
