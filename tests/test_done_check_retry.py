"""The final step_done check survives one blip of the decision model.

Every task that says done is checked once by the decision model. One 429, 5xx,
timeout or dropped connection on that single request used to end a finished
task as "Task ended without verification", although the planner and nothing on
screen had failed. The check only reads, so asking it once more is safe.
Offline: the real deciders over httpx.MockTransport, a fake planner and a
recording input backend.
"""

import asyncio
import json

import httpx
import pytest

from freefall.brain import loop
from freefall.decide.fake import FakeDecider
from freefall.decide.gemini_decisions import GeminiDecider
from freefall.decide.openai_decisions import OpenAIDecisions
from freefall.decide.structured import StructuredDecider
from freefall.providers import _http
from freefall.providers.base import ProviderError, blip_delay, next_step
from freefall.providers.openai_responses import image_part
from freefall.providers.openrouter import OpenRouterProvider
from freefall.server.session import failure_message
from freefall.types import Frame
from test_brain import DISPLAY, _clicks, _live, _screen_moves_after_each_action

BASE = "https://api.example.com/v1"
YES = {"answers": [{"name": "step_done", "type": "predicate", "probability": 0.97}]}
NO_VERDICT = "model said done but step_done returned no verdict"


class Checked(FakeDecider):
    """step_done goes to the decider under test; the other questions are scripted."""

    def __init__(self, real):
        super().__init__({"risk": 0})
        self.real = real

    async def decide(self, questions, **kw):
        if questions[0].name == "step_done":
            return await self.real.decide(questions, **kw)
        return await super().decide(questions, **kw)


def finish(decider, *replies, during_wait=None, **cfg):
    """Run "click, done" with these replies to the final check."""
    script = list(replies)
    asked: list[httpx.Request] = []

    async def handle(request):
        asked.append(request)
        reply = script.pop(0)
        if callable(reply):
            return await reply()
        if isinstance(reply, Exception):
            raise reply
        return reply

    waits: list[float] = []

    async def go():
        brain, provider, backend, _ = _live(
            'click 100 200\ndone "saved the file"\n', decider=Checked(decider), early_done_threshold=None, **cfg
        )

        _screen_moves_after_each_action(brain)

        async def no_wait(s):
            waits.append(s)
            if during_wait:
                during_wait(brain)

        brain._blip_sleep = no_wait
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as c:
            _http._clients.clear()
            _http._clients[BASE] = (asyncio.get_running_loop(), c)
            try:
                result = await brain.run("save the file")
            finally:
                _http._clients.clear()
        return result, provider, backend

    result, provider, backend = asyncio.run(go())
    assert len(provider.calls) == 1 and _clicks(backend) == 1, "the task itself is never run again"
    return result, asked, waits


@pytest.mark.parametrize(
    "blip",
    [
        httpx.Response(429, headers={"retry-after": "2"}, json={"error": {"message": "slow down"}}),
        httpx.Response(500, json={"error": {"message": "server error"}}),
        httpx.Response(503, json={"error": {"message": "overloaded"}}),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("refused"),
        httpx.RemoteProtocolError("Server disconnected without sending a response."),
    ],
)
def test_a_finished_task_is_still_done_after_one_blip_of_the_check(blip):
    result, asked, waits = finish(OpenAIDecisions(api_key="k", base_url=BASE), blip, httpx.Response(200, json=YES))
    assert result.status == "done", failure_message(result)
    assert result.verified_p == 0.97 and result.error is None
    assert len(asked) == 2
    assert waits == [2.0 if isinstance(blip, httpx.Response) and blip.status_code == 429 else 1.0]


def openai():
    return OpenAIDecisions(api_key="k", base_url=BASE)


def busy():
    return httpx.Response(503, json={"error": {"message": "overloaded"}})


@pytest.mark.parametrize(
    "decider, yes",
    [
        (
            GeminiDecider(api_key="k", base_url=BASE),
            {"answers": {"step_done": {"type": "noul", "noul": 0.97, "confidence": 0.9}}},
        ),
        (
            StructuredDecider(OpenRouterProvider("x/y", "k", BASE)),
            {"choices": [{"delta": {"content": json.dumps(YES)}, "finish_reason": "stop"}]},
        ),
    ],
)
def test_the_other_deciders_get_the_same_retry(decider, yes):
    sse = isinstance(decider, StructuredDecider)
    ok = httpx.Response(200, text=f"data: {json.dumps(yes)}\n\n") if sse else httpx.Response(200, json=yes)
    slow_down = httpx.Response(429, headers={"retry-after": "3"}, json={"error": {"message": "slow down"}})
    result, asked, waits = finish(decider, slow_down, ok)
    assert result.status == "done", failure_message(result)
    assert len(asked) == 2 and waits == [3.0]


def test_a_check_that_takes_too_long_is_asked_once_more(monkeypatch):
    monkeypatch.setattr(loop, "DECIDE_TIMEOUT_S", 0.05)

    async def stall():
        await asyncio.sleep(30)

    result, asked, waits = finish(openai(), stall, httpx.Response(200, json=YES))
    assert result.status == "done" and len(asked) == 2 and waits == [1.0]


def test_two_blips_in_a_row_stay_unverified():
    """Without a verdict the claim is never credited, and never asked a third time."""
    result, asked, waits = finish(openai(), busy(), busy())
    assert result.status == "unverified" and result.error == NO_VERDICT and result.verified_p is None
    assert len(asked) == 2 and waits == [1.0]


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, json={"error": {"message": "bad key"}}),
        httpx.Response(400, json={"error": {"message": "bad request"}}),
        httpx.Response(200, json={"answers": []}),
    ],
)
def test_other_failures_are_not_asked_again(reply):
    result, asked, waits = finish(openai(), reply)
    assert result.status == "unverified" and result.error == NO_VERDICT
    assert len(asked) == 1 and waits == []


def test_a_no_after_the_retry_still_counts():
    no = {"answers": [{"name": "step_done", "type": "predicate", "probability": 0.1}]}
    result, asked, _ = finish(openai(), busy(), httpx.Response(200, json=no), max_turns=1)
    assert result.status == "unverified" and result.verified_p == 0.1 and len(asked) == 2


def test_no_second_check_past_the_time_limit():
    # A second question may take DECIDE_TIMEOUT_S: with less than that left the
    # run would end as timed out instead of not verified.
    result, asked, waits = finish(openai(), busy(), max_seconds=8.5)
    assert result.status == "unverified" and len(asked) == 1 and waits == []


def test_a_stop_during_the_wait_ends_as_stopped():
    result, asked, waits = finish(openai(), busy(), during_wait=lambda b: b.killswitch.trigger("user"))
    assert result.status == "stopped" and len(asked) == 1 and waits == [1.0]


def test_the_second_check_judges_the_newest_frame():
    def later(brain):
        brain.ring.push(Frame(b"\xff\xd8later", 1280, 831, brain.clock.now(), display=DISPLAY))

    _, asked, _ = finish(openai(), busy(), httpx.Response(200, json=YES), during_wait=later)
    first, second = (json.loads(r.content)["input"][0]["content"][-1] for r in asked)
    assert first["type"] == second["type"] == "input_image"
    assert second == image_part(Frame(b"\xff\xd8later", 1280, 831, 0)) != first


def test_a_frame_held_during_the_wait_is_not_sent():
    def hold(brain):
        brain.frames_held = lambda: ("a password field", brain.clock.now())
        brain.cfg.frames_held_max_s = 0

    result, asked, _ = finish(openai(), busy(), during_wait=hold)
    assert len(asked) == 1, "the screen stays on this computer while the client holds it"
    assert result.status == "unverified" and "held the screen" in result.error


def test_blip_delay_reads_an_httpx_status_error():
    def error(status, **headers):
        request = httpx.Request("POST", BASE)
        reply = httpx.Response(status, headers=headers, request=request)
        return httpx.HTTPStatusError("x", request=request, response=reply)

    assert blip_delay(error(503)) == 1.0
    assert blip_delay(error(429, **{"retry-after": "3"})) == 3.0
    assert blip_delay(error(429, **{"retry-after": "60"})) == 5.0
    assert blip_delay(error(401)) is None and blip_delay(error(400)) is None
    assert next_step(error(401)).startswith("Re-enter the key")
    assert blip_delay(ProviderError("HTTP 503 from x", status=503, retry_after=2)) == 2


# After the one retry, only a "done" verdict makes the task done: a "not
# done", a missing verdict or another error stays unverified.


@pytest.mark.parametrize(
    "second",
    [
        httpx.Response(200, json={"answers": [{"name": "step_done", "type": "predicate", "probability": 0.1}]}),
        httpx.Response(200, json={"answers": []}),
        httpx.Response(200, json={"answers": [{"name": "step_done", "type": "predicate"}]}),
        httpx.Response(200, text="not json"),
        httpx.Response(503, json={"error": {"message": "overloaded"}}),
        httpx.Response(429, headers={"retry-after": "1"}, json={"error": {"message": "slow down"}}),
        httpx.Response(401, json={"error": {"message": "bad key"}}),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("refused"),
    ],
)
def test_after_the_retry_anything_but_done_stays_unverified(second):
    result, asked, waits = finish(openai(), busy(), second, max_turns=1)
    assert result.status == "unverified", failure_message(result)
    assert result.verified_p in (None, 0.1)
    assert len(asked) == 2 and waits == [1.0], "exactly one retry"


def test_a_not_done_verdict_is_never_asked_again():
    no = {"answers": [{"name": "step_done", "type": "predicate", "probability": 0.1}]}
    result, asked, waits = finish(openai(), httpx.Response(200, json=no), max_turns=1)
    assert result.status == "unverified" and result.verified_p == 0.1
    assert len(asked) == 1 and waits == []


def test_only_one_retry_even_when_every_answer_is_busy():
    result, asked, waits = finish(openai(), busy(), busy(), busy(), httpx.Response(200, json=YES))
    assert result.status == "unverified" and result.error == NO_VERDICT
    assert len(asked) == 2 and waits == [1.0]


@pytest.mark.parametrize("asked_wait, waited", [(600.0, 5.0), (1e9, 5.0), (float("inf"), 5.0), (float("nan"), 1.0)])
def test_the_wait_before_the_retry_is_capped(monkeypatch, asked_wait, waited):
    """A huge Retry-After, even one a decider passes on uncapped, waits at most
    DONE_RETRY_MAX_WAIT_S before the one retry."""
    monkeypatch.setattr(loop, "blip_delay", lambda exc: asked_wait)
    result, asked, waits = finish(openai(), busy(), httpx.Response(200, json=YES))
    assert result.status == "done" and len(asked) == 2 and waits == [waited]


def test_a_huge_retry_after_from_the_server_is_capped():
    slow_down = httpx.Response(429, headers={"retry-after": "3600"}, json={"error": {"message": "slow down"}})
    result, asked, waits = finish(openai(), slow_down, httpx.Response(200, json=YES))
    assert result.status == "done" and len(asked) == 2 and waits == [5.0]
