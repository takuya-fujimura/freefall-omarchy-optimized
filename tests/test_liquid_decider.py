"""Liquid decisions (`--decider liquid[:<model>]`), opt-in only.

No real provider call: every request goes to a MockTransport. Checks the
request Liquid expects (images as data URLs, not TypeSafe assets), the done
check's three Nouls combined in code, the ask check that can only keep asks,
spend logging from usage.cost, and that bad replies fail as errors, never
as answers.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.decide import get_decider
from freefall.decide.base import MalformedDecision, Question
from freefall.decide.liquid import (
    ASK_KINDS,
    DONE_QUESTIONS,
    LiquidDecider,
    ask_questions,
    choice_probabilities,
    done_probability,
    done_state,
    keeps_ask,
)
from freefall.types import DisplayGeometry, Frame

SECRET = "lq-" + "liquid" * 5  # built at runtime: not a real key


@contextmanager
def server(reply, seen):
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply(request) if callable(reply) else reply

    c = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    with patch("freefall.decide.liquid.client", return_value=c):
        yield


def frame(seq=1) -> Frame:
    return Frame(
        jpeg=b"\xff\xd8 frame \xff\xd9",
        width=1280,
        height=800,
        t=1.0,
        seq=seq,
        display=DisplayGeometry(1, 0, 0, 1280, 800, 1.0),
    )


def done_reply(task_done, claim=0.9, blocked=0.02, cost=0.0004):
    return httpx.Response(
        200,
        json={
            "model": "d1.2",
            "answers": {
                "task_done": {"type": "noul", "noul": task_done},
                "claim_shown": {"type": "noul", "noul": claim},
                "blocked": {"type": "noul", "noul": blocked},
            },
            "usage": {"input_tokens": 1700, "output_tokens": 0, "cost": cost},
        },
    )


def step_done() -> Question:
    return Question("step_done", "predicate", "Looking at the latest screenshot, has the expected effect happened?")


def test_the_done_check_sends_liquids_shape_and_reads_task_done():
    seen: list[httpx.Request] = []
    d = LiquidDecider("d1.2", api_key=SECRET)
    with server(done_reply(0.83), seen):
        got = asyncio.run(
            d.decide(
                [step_done()],
                text="Task: open Safari and Mail\nExpected effect: Safari open; Mail open",
                images=[frame(1), frame(2)],
            )
        )
    assert [(a.name, a.kind, a.probability) for a in got] == [("step_done", "predicate", 0.83)]
    req = seen[0]
    assert str(req.url) == "https://api.liquid.ai/decisions/v1/systemone"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    body = json.loads(req.content)
    assert body["model"] == "d1.2" and "assets" not in body
    assert body["images"] == ["data:image/jpeg;base64,/9ggZnJhbWUg/9k="] * 2
    assert body["state"] == {"task": "open Safari and Mail", "done_claim": "Safari open; Mail open"}
    assert set(body["questions"]) == set(DONE_QUESTIONS)
    assert all(q["type"] == "noul" for q in body["questions"].values())
    assert d.spend.calls == 1 and d.spend.input_tokens == 1700 and d.spend.usd == pytest.approx(0.0004)


def test_a_blocked_screen_is_never_done():
    assert done_probability({"task_done": 0.95, "blocked": 0.9}) == 0.05
    assert done_probability({"task_done": 0.95, "blocked": 0.2}) == 0.95
    assert done_probability({"task_done": 0.02, "blocked": 0.9}) == 0.02


def test_done_state_keeps_the_task_and_the_claim_apart():
    s = done_state("Task: turn off Wi-Fi\nExpected effect: Wi-Fi is off\nApp state from accessibility: x")
    assert s == {"task": "turn off Wi-Fi", "done_claim": "Wi-Fi is off"}
    s = done_state("Task: x", actions=[f"l{i}" for i in range(20)], screen=['#1 button "OK" @1,1'])
    assert s["done_claim"] == "(none)" and s["actions_run"][0] == "l8" and s["screen_elements"]


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, json={"answers": {"task_done": {"type": "noul", "noul": 0.9}}}),  # missing questions
        httpx.Response(200, json={"answers": {k: {"type": "noul", "noul": 1.7} for k in DONE_QUESTIONS}}),
        httpx.Response(200, text="not json"),
    ],
)
def test_a_bad_reply_is_an_error_not_an_answer(reply):
    with server(reply, []), pytest.raises(MalformedDecision):
        asyncio.run(LiquidDecider(api_key=SECRET).decide([step_done()], text="Task: x", images=[frame()]))


def test_a_refusal_is_an_error_and_never_shows_the_key():
    with server(httpx.Response(401, json={"error": "bad key"}), []), pytest.raises(Exception) as exc:
        asyncio.run(LiquidDecider(api_key=SECRET).decide([step_done()], text="Task: x"))
    assert SECRET not in str(exc.value)


def test_no_key_fails_before_any_request(monkeypatch):
    monkeypatch.delenv("LIQUID_API_KEY", raising=False)
    seen: list[httpx.Request] = []
    with server(done_reply(0.9), seen), pytest.raises(MalformedDecision):
        asyncio.run(LiquidDecider().decide([step_done()], text="Task: x"))
    assert seen == []


def test_unpriced_calls_are_flagged():
    d = LiquidDecider(api_key=SECRET)
    reply = done_reply(0.5)
    body = reply.json()
    body["usage"].pop("cost")
    with server(httpx.Response(200, json=body), []):
        asyncio.run(d.decide([step_done()], text="Task: x"))
    assert d.spend.priced is False and d.spend.usd == 0.0


def test_the_ask_arm_only_keeps_asks():
    q = ask_questions()["line_effect"]
    assert q["type"] == "choice" and set(q["criteria"]) == set(ASK_KINDS)
    assert {"send", "delete", "purchase", "payment", "credential", "none"} == set(ASK_KINDS)
    sure_none = {k: 0.0 for k in ASK_KINDS} | {"none": 0.95, "send": 0.05}
    unsure = {k: 0.0 for k in ASK_KINDS} | {"none": 0.85, "delete": 0.15}
    assert keeps_ask(unsure) is True and keeps_ask(sure_none) is False
    assert keeps_ask({}) is True  # no answer: keep the ask
    table = {"line_effect": {"type": "choice", "choice": "none", "probabilities": sure_none}}
    assert choice_probabilities(table, "line_effect", ASK_KINDS) == sure_none
    with pytest.raises(MalformedDecision):
        choice_probabilities({"line_effect": {"probabilities": {"none": 1.0}}}, "line_effect", ASK_KINDS)


def test_the_spec_is_opt_in(monkeypatch):
    monkeypatch.setenv("LIQUID_API_KEY", SECRET)
    d = get_decider("liquid:d1.3-ultra")
    assert d.name == "liquid:d1.3-ultra" and d.api_key == SECRET
    assert get_decider("liquid").model == "d1.2"
