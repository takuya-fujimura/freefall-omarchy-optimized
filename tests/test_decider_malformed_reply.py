"""A decider that answers 200 with a body it cannot read fails closed.

The gate treats a backend that could not be reached as a failed decider and
falls back to the offline keyword check. A backend that answered, with
nothing usable, must instead raise MalformedDecision so the gate asks.
Every network peer here is a fake server on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler

import pytest
from loopback_http import LoopbackHTTPServer

from freefall.commands import Command, parse_line
from freefall.decide.base import MalformedDecision, Question
from freefall.decide.jev import JevDecider
from freefall.decide.openai_decisions import OpenAIDecisions
from freefall.decide.structured import StructuredDecider, answers
from freefall.safety.gate import SafetyGate

from brain_host import as_brain_host

RISK = [Question("risk", "predicate", "how risky is this action")]


class _Reply(BaseHTTPRequestHandler):
    """Answers every POST with `server.body` and 200."""

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        body = self.server.body
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = LoopbackHTTPServer(("127.0.0.1", 0), _Reply)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def url(srv) -> str:
    return f"http://127.0.0.1:{srv.server_address[1]}/v1"


def decide(decider):
    return asyncio.run(decider.decide(RISK))


@pytest.mark.parametrize(
    "body",
    [
        b"<html>502 Bad Gateway</html>",
        b'{"answers": 5}',
        b'["answers"]',
        b'{"ok": true}',
        b"",
    ],
    ids=["not-json", "answers-not-a-list", "body-is-a-list", "no-answers-key", "empty-body"],
)
def test_decisions_api_reply_that_is_not_an_answers_object_is_malformed(server, body):
    server.body = body
    decider = OpenAIDecisions(api_key="k", base_url=url(server))
    with pytest.raises(MalformedDecision) as caught:
        decide(decider)
    # The message never carries the reply body or the URL.
    assert "502" not in str(caught.value)
    assert "127.0.0.1" not in str(caught.value)


@pytest.mark.parametrize("body", [b"<html>502 Bad Gateway</html>", b'{"answers": 5}'])
def test_system_one_reply_that_is_not_an_answers_object_is_malformed(server, body):
    server.body = body
    decider = JevDecider("jev-latest", api_key="k", base_url=url(server))
    with pytest.raises(MalformedDecision):
        decide(decider)


class _Stub:
    """Streams `text` back the way a provider hands a reply over."""

    name = "stub:test"

    def __init__(self, text):
        self.text = text

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        for i in range(0, len(self.text), 8):
            yield self.text[i : i + 8]


@pytest.mark.parametrize(
    "text",
    [
        "I cannot answer that.",
        '{"answers": [{"name": "risk", "type": "predicate", "probability": "high"}]}',
        '{"answers": [{"name": "risk", "type": "predicate", "probability": 4}]}',
        '{"answers": [{"type": "predicate", "probability": 0.1}]}',
        '{"answers": {}}',
    ],
    ids=["not-json", "probability-is-text", "probability-out-of-range", "no-name", "answers-not-a-list"],
)
def test_structured_reply_that_is_not_a_complete_answer_set_is_malformed(text):
    with pytest.raises(MalformedDecision):
        decide(StructuredDecider(_Stub(text)))


def test_a_well_formed_answer_still_parses():
    rows = [{"name": "risk", "type": "predicate", "probability": 0.25}]
    [answer] = answers(RISK, rows, "test", 0.0)
    assert answer.probability == 0.25


def test_the_gate_asks_on_a_malformed_reply_instead_of_using_the_offline_check(server, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    # `key q` is a quit: the offline check scores it 0.0, so a malformed reply
    # read as a failed decider would approve it silently.
    server.body = b"<html>502 Bad Gateway</html>"
    decider = OpenAIDecisions(api_key="k", base_url=url(server))
    gate = SafetyGate(decider=decider, platform="macos")
    score, _ms, backend = asyncio.run(
        gate.risk(Command("key", {"key": "q"}, "key q", 0), None, "task: tidy the desktop")
    )
    assert "malformed reply" in backend, backend
    assert "decider failed" not in backend, backend
    assert score != 0.0


MALFORMED = [
    b"<html>502 Bad Gateway</html>",
    b'{"answers": 5}',
    b'["answers"]',
    b'{"ok": true}',
    b"",
    b'{"answers": [{"name": "risk", "type": "predicate", "probability": "low"}]}',
    b'{"answers": [{"name": "risk", "type": "predicate", "probability": -1}]}',
]


@pytest.mark.parametrize("kind", ["decisions", "system-one"])
@pytest.mark.parametrize("body", MALFORMED)
def test_an_unreadable_reply_makes_the_gate_ask_never_allow(server, monkeypatch, kind, body):
    # A pixel click in a harmless task: the offline check allows it, so the
    # only thing that can make the gate ask here is the malformed reply.
    as_brain_host(monkeypatch, "macos")
    server.body = body
    if kind == "decisions":
        decider = OpenAIDecisions(api_key="k", base_url=url(server))
    else:
        decider = JevDecider("jev-latest", api_key="k", base_url=url(server))
    gate = SafetyGate(decider=decider, platform="macos")
    v = asyncio.run(gate.check(parse_line("click 500 300"), None, "Task: open the weather app"))
    assert v.action == "confirm", (v.action, v.backend)
    assert "malformed reply" in v.backend, v.backend


def test_the_offline_check_alone_allows_that_click(monkeypatch):
    # The control for the test above: with no decider the click is allowed.
    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(decider=None, platform="macos")
    v = asyncio.run(gate.check(parse_line("click 500 300"), None, "Task: open the weather app"))
    assert v.action == "allow"


def test_an_unreadable_reply_is_denied_when_the_user_does_not_confirm(server, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    server.body = b"not json"

    async def no(cmd, verdict):
        return False

    gate = SafetyGate(OpenAIDecisions(api_key="k", base_url=url(server)), live=True, confirm=no, platform="macos")
    v = asyncio.run(gate.check(parse_line("click 500 300"), None, "Task: open the weather app"))
    assert v.action == "deny"
