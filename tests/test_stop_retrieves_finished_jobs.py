"""A job that finished failing before stop() runs is still collected.

A push-to-talk failure is reported to the app with an `error` event, so when
the client closes the socket while the recognizer is working, the send itself
fails: listen() ends with that exception, and stop() used to skip a job that
was already done. Nothing ever asked for the result, so the event loop wrote
"Task exception was never retrieved" into brain.log on top of the real reason
that had just been logged.
"""

import asyncio
import gc
import json


from freefall.config import Config
from freefall.server import session as session_mod
from freefall.server.session import HEADER, Session

VOICED = b"\x00\x10\x00\xf0" * 8000  # speech-like PCM16 at 24 kHz


class Gone:
    """A socket that closed while the brain was still working."""

    async def send(self, raw):
        raise ConnectionError("socket gone")


class FailingSTT:
    name = "fake:failing"

    async def transcribe(self, pcm, rate):
        raise RuntimeError("STT HTTP 500")


def unretrieved(loop) -> list:
    seen = []
    loop.set_exception_handler(lambda _l, ctx: seen.append(ctx.get("message")))
    return seen


def test_a_speech_failure_as_the_client_goes_away_is_retrieved(monkeypatch):
    monkeypatch.setattr(session_mod, "make_stt", lambda *_a, **_k: FailingSTT())

    async def run():
        seen = unretrieved(asyncio.get_running_loop())
        s = Session(Config(provider="fake", decider="fake", stt="fake:failing"), Gone())
        await s.receive(HEADER.pack(2, 0.1, 1) + VOICED)
        await s.receive(json.dumps({"type": "input.audio.end", "data": {}}))
        await asyncio.sleep(0.05)  # the recognizer failed; reporting it failed too
        assert s.transcription.done() and not s.transcription.cancelled()
        # The real reason is in brain.log already; the send that could not land
        # must not come back as a second, unretrieved failure.
        assert "STT HTTP 500" in s.last_error
        await s.close()
        task, s = s.transcription, None
        del task
        gc.collect()
        await asyncio.sleep(0)
        return seen

    assert asyncio.run(run()) == []


def test_a_planner_failure_as_the_client_goes_away_is_retrieved():
    async def run():
        seen = unretrieved(asyncio.get_running_loop())

        async def fail():
            raise RuntimeError("planner exploded")

        s = Session(Config(provider="fake", decider="fake", stt="fake"))
        s.job = asyncio.create_task(fail())
        await asyncio.sleep(0.05)
        assert s.job.done()
        await s.close()
        job, s = s.job, None
        del job
        gc.collect()
        await asyncio.sleep(0)
        return seen

    assert asyncio.run(run()) == []


def test_stop_still_cancels_a_running_job():
    async def run():
        started = asyncio.Event()

        async def long():
            started.set()
            await asyncio.Future()

        s = Session(Config(provider="fake", decider="fake", stt="fake"))
        s.job = asyncio.create_task(long())
        await started.wait()
        await s.stop()
        assert s.job.cancelled()
        await s.close()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_stop_from_inside_the_speech_job_with_a_finished_failure_stops_at_once():
    # Spoken "stop" runs Session.stop inside the transcription task: it must
    # not wait on itself, a planner job that already failed must not hold it
    # (its failure is collected), and no key stays marked as held.
    async def run():
        seen = unretrieved(asyncio.get_running_loop())

        async def fail():
            raise RuntimeError("planner exploded")

        s = Session(Config(provider="fake", decider="fake", stt="fake"))
        s.job = asyncio.create_task(fail())
        await asyncio.sleep(0.01)
        assert s.job.done()
        s.held.update({"shift", "mouse"})
        loop = asyncio.get_running_loop()

        async def heard_stop():
            s.transcription = asyncio.current_task()
            t0 = loop.time()
            await s.stop()
            return loop.time() - t0

        took = await asyncio.wait_for(asyncio.create_task(heard_stop()), 1.0)
        assert took < 0.5
        assert s.held == set()
        assert s.status == "Paused"
        assert s.stopping is False
        await s.close()
        s = None
        gc.collect()
        await asyncio.sleep(0)
        return seen

    assert asyncio.run(run()) == []


def test_the_stop_call_cancels_a_running_job_and_lets_go_of_held_keys():
    # Esc twice and the MCP/Live stop all go through call("stop").
    async def run():
        started = asyncio.Event()

        async def long():
            started.set()
            await asyncio.Future()

        s = Session(Config(provider="fake", decider="fake", stt="fake"))
        s.job = asyncio.create_task(long())
        await started.wait()
        s.held.update({"cmd", "mouse"})
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        assert await s.call("stop") == {"stopped": True}
        assert loop.time() - t0 < 0.5
        assert s.job.cancelled()
        assert s.held == set()
        assert s.stopping is False
        await s.close()

    asyncio.run(asyncio.wait_for(run(), 3))
