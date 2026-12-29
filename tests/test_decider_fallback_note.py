"""When the online risk decider fails, Freefall says so, once per session.

A key with no credit left, a refused key or no network used to switch every
line to the local safety check without a word: the user silently got
another product. Now the first failure in a session writes one plain line,
naming the cause class only (never the key, the provider or its raw error);
a recovery says nothing, and a later failure of another class adds no
second line. The fallback itself and the gate's verdicts do not change. The
run log and the timing record carry `decider_fallback` with the class.

No model, network or OS input: the deciders raise the errors real providers
give (OpenAI's HTTP 429 insufficient_quota, a 401, a connection error).
"""

from __future__ import annotations

import asyncio
import types

import httpx
import pytest

from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide import failure
from freefall.decide.base import Answer, MalformedDecision, http_refusal
from freefall.decide.fake import FakeDecider
from freefall.providers.base import ProviderError
from freefall.server.dispatch import WireGate
from freefall.server.session import Session

from brain_host import as_brain_host
from test_brain import make

KEY = "sk-proj-abcdefghijklmnopqrstuvwxyz0123456789"
CREDIT = ProviderError(
    'HTTP 429 from api.openai.com: {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}',
    status=429,
)
AUTH = ProviderError(f"HTTP 401 from api.openai.com: Incorrect API key provided: {KEY}", status=401)
NETWORK = httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known")


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


class Decider:
    """Raises each of `results` in turn (None answers risk 0); the last repeats."""

    name = "openai:gpt-6-luna"

    def __init__(self, *results):
        self.results = list(results)

    async def decide(self, questions, **kw):
        r = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if r is None:
            return [Answer(name="risk", kind="score", score=0)]
        raise r


class FakeSession(types.SimpleNamespace):
    decider_unavailable = Session.decider_unavailable
    decider_refused = Session.decider_refused


def session():
    said = []

    async def emit(kind, **data):
        said.append((kind, data))

    s = FakeSession(
        cfg=Config(),
        mode="background",
        held=set(),
        typed_line=lambda: None,
        decider_fallback_said=None,
        decider_refused_said=None,
        emit=emit,
    )
    return s, said


def score_lines(gate, n):
    async def go():
        return [await gate.risk(parse_line("click 500 300"), None, "Task: open the weather app") for _ in range(n)]

    return asyncio.run(go())


@pytest.mark.parametrize(
    "error, cls, words",
    [(CREDIT, "credit", "no credit left"), (AUTH, "sign-in", "sign-in was refused"), (NETWORK, "network", "reached")],
    ids=["credit-429-insufficient-quota", "auth-401", "network-connect-error"],
)
def test_the_first_failure_writes_one_line_and_two_in_a_row_still_one(error, cls, words):
    s, said = session()
    gate = WireGate(s, Decider(error))
    results = score_lines(gate, 2)
    # The fallback is unchanged: the local check scored both lines.
    assert all(backend.startswith("local (decider failed: ") for _, _, backend in results)
    assert said == [("say", {"text": failure.notice(cls)})]
    text = said[0][1]["text"]
    assert "online safety check is unavailable" in text and "local safety check" in text and words in text
    # The cause class only: no key, no provider, no raw error.
    assert KEY not in text and "openai" not in text.lower() and "429" not in text and "quota" not in text
    assert gate.decider_fallbacks == [cls, cls]


def test_a_recovery_says_nothing_and_a_new_class_adds_no_second_line():
    s, said = session()
    gate = WireGate(s, Decider(CREDIT, None, NETWORK))
    results = score_lines(gate, 3)
    assert [b.startswith("local (decider failed") for _, _, b in results] == [True, False, True]
    assert len(said) == 1 and "no credit left" in said[0][1]["text"]
    assert gate.decider_fallbacks == ["credit", "network"]


def test_a_new_gate_in_the_same_session_writes_no_second_line():
    # Each task gets its own brain and gate; the line is per session.
    s, said = session()
    score_lines(WireGate(s, Decider(CREDIT)), 1)
    score_lines(WireGate(s, Decider(AUTH)), 1)
    assert len(said) == 1


@pytest.mark.parametrize(
    "error, cls",
    [
        (ProviderError("HTTP 402 from openrouter.ai: Payment Required", status=402), "credit"),
        (ProviderError("HTTP 429 from api.openai.com: Rate limit reached", status=429), "service"),
        (ProviderError("HTTP 503 from api.openai.com: busy", status=503), "service"),
        (ProviderError("openai:gpt-6-luna needs OPENAI_API_KEY"), "sign-in"),
        (TimeoutError(), "timeout"),
        (RuntimeError("down"), "other"),
    ],
)
def test_the_cause_classes(error, cls):
    assert failure.failure_class(error) == cls


class RiskFails(FakeDecider):
    """Answers step_done, raises on the risk question."""

    def __init__(self, error):
        super().__init__({"step_done": 0.0})
        self.error = error

    async def decide(self, questions, **kw):
        if any(q.name == "risk" for q in questions):
            raise self.error
        return await super().decide(questions, **kw)


def test_the_run_log_and_timing_record_say_decider_fallback_and_the_terminal_prints_once():
    brain, provider, backend, _ = make(["click 10 10\nclick 20 20\n", 'done "x"\n'], decider=RiskFails(CREDIT))
    brain.cfg.dry_run = False
    printed, events = [], []
    brain.print = printed.append
    brain.telemetry = types.SimpleNamespace(event=lambda kind, **f: events.append((kind, f)))
    asyncio.run(brain.run("open the weather app"))
    flagged = [t.extra for t in brain.timings if t.extra.get("decider_fallback")]
    assert flagged and all(x["decider_fallback_class"] == "credit" for x in flagged)
    logged = [f for kind, f in events if kind == "decider_fallback"]
    assert logged and all(f["decider_fallback"] is True and f["cause"] == "credit" for f in logged)
    assert printed.count(failure.notice("credit")) == 1


def test_a_real_quota_reply_through_raise_for_status_is_credit():
    # The OpenAI and Jev deciders call raise_for_status: the exception's
    # message has no body, only the reply does.
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    reply = httpx.Response(
        429,
        json={"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}},
        request=request,
    )
    with pytest.raises(httpx.HTTPStatusError) as caught:
        reply.raise_for_status()
    assert failure.failure_class(caught.value) == "credit"
    rate = httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}, request=request)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        rate.raise_for_status()
    assert failure.failure_class(caught.value) == "service"


def test_a_closed_socket_when_telling_the_user_does_not_change_the_verdict():
    s, _ = session()

    async def closed(kind, **data):
        raise ConnectionError("the client went away")

    s.emit = closed
    ((score, _, backend),) = score_lines(WireGate(s, Decider(CREDIT)), 1)
    assert backend.startswith("local (decider failed: ") and score is not None


def test_the_line_reaches_the_app_while_a_task_runs_quiet(monkeypatch):
    """A task that acts holds the planner's narration (WireSink.quiet), but
    the decider notice is the session's own line: it reaches the app at
    once, over real WebSocket frames to a dry-run session."""
    from test_quiet_say import replies, run_task, says
    from test_say_stream import client

    replies(monkeypatch, 'say "Clicking it."\nclick 4 6\ndone "ok"\n')
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_a, **_k: Decider(CREDIT))

    async def go():
        async with client() as (ws, _s):
            seen = await run_task(ws, "Open the news page")
            assert says(seen) == [failure.notice("credit")]

    asyncio.run(go())


# ------------------------------------------------------------------ a refused request: the gate asks


def refusal(status, code=None):
    """The error a decider raises for this HTTP reply (decide/base.py http_refusal)."""
    body = {"error": {"code": code, "type": code, "message": "refused"}} if code else {"error": {"message": "refused"}}
    return http_refusal("OpenAI Decisions", httpx.Response(status, json=body))


ASKS = "so Freefall asks before each action"


@pytest.mark.parametrize(
    "status, code, cls, words",
    [
        (401, None, "sign-in", "refused its key"),
        (403, None, "sign-in", "refused its key"),
        (402, None, "credit", "no credit left"),
        (429, "insufficient_quota", "credit", "no credit left"),
        (403, "insufficient_quota", "credit", "no credit left"),
        (400, None, "other", "refused the request"),
    ],
    ids=["401", "403", "402", "429-insufficient-quota", "403-insufficient-quota", "400"],
)
def test_a_refused_request_asks_and_says_why_once(status, code, cls, words):
    s, said = session()
    error = refusal(status, code)
    assert isinstance(error, MalformedDecision) and error.status == status
    gate = WireGate(s, Decider(error))
    results = score_lines(gate, 2)
    # The gate asks, as on main: no local check, no score.
    assert all(score is None and "(malformed reply)" in backend for score, _, backend in results)
    assert said == [("say", {"text": failure.ask_notice(cls)})]
    text = said[0][1]["text"]
    assert words in text and ASKS in text and "local safety check" not in text
    assert str(status) not in text and "openai" not in text.lower() and "quota" not in text
    assert gate.decider_refusals == [cls, cls] and gate.decider_fallbacks == []


def test_the_ask_lines_read_as_asked():
    assert failure.ask_notice("sign-in") == (
        "The online safety check refused its key, so Freefall asks before each action."
    )
    assert failure.ask_notice("credit") == (
        "The online safety check's account has no credit left, so Freefall asks before each action."
    )


def test_a_reply_that_could_not_be_read_still_asks_without_a_line():
    s, said = session()
    gate = WireGate(s, Decider(MalformedDecision("Decisions reply is not JSON")))
    results = score_lines(gate, 1)
    assert results[0][0] is None and "(malformed reply)" in results[0][2]
    assert said == [] and gate.decider_refusals == []


def test_a_busy_429_still_falls_back_with_the_fallback_line():
    s, said = session()
    error = refusal(429)
    assert not isinstance(error, MalformedDecision)
    results = score_lines(WireGate(s, Decider(error)), 1)
    assert results[0][2].startswith("local (decider failed")
    assert said == [("say", {"text": failure.notice("service")})]


def test_a_fallback_and_a_refusal_in_one_session_each_say_once():
    # Different products for the user (the local check, then asks): both are said.
    s, said = session()
    score_lines(WireGate(s, Decider(NETWORK)), 2)
    score_lines(WireGate(s, Decider(refusal(401))), 2)
    assert [d["text"] for _, d in said] == [failure.notice("network"), failure.ask_notice("sign-in")]


def test_a_closed_socket_when_telling_a_refusal_does_not_change_the_verdict():
    s, _ = session()

    async def closed(kind, **data):
        raise ConnectionError("socket closed")

    s.emit = closed
    results = score_lines(WireGate(s, Decider(refusal(401))), 1)
    assert results[0][0] is None and "(malformed reply)" in results[0][2]


def test_an_exception_whose_text_fails_still_gets_a_class():
    class Odd(RuntimeError):
        def __str__(self):
            raise ValueError("no text")

    assert failure.failure_class(Odd()) == "other"
    odd = MalformedDecision(status=401)
    odd.__class__ = type("OddRefusal", (MalformedDecision,), {"__str__": lambda self: 1 / 0})
    assert failure.refusal_class(odd) == "sign-in"
