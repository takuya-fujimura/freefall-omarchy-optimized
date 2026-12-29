"""Public #3420 / #3421: each message of a model reply now ends a line, so a
command at the start of a message runs. A model that writes the same send in
two messages of one reply therefore sends twice where the joined copy used to
be dropped. The second send must still ask the user first, even with
confirmations off (the duplicate-send check, public #95).

Offline: the real `openai:` and `chatgpt:` adapters over fake transports, a
live Brain on a dry-run backend. No model, no network, no API key.
"""

import asyncio
import json
import os

import brain_host
import httpx
import pytest
from test_chatgpt_provider import MemoryTransport, fake_codex, note

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers import _http, chatgpt
from freefall.providers.openai_responses import OpenAIResponses
from freefall.safety.gate import SafetyGate, Verdict
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(0, 0.0, 0.0, 1280.0, 831.0, 2.0)
TASK = "send hello to Sam on WhatsApp"
# One reply, three messages: a commentary, then the same send written twice.
MESSAGES = ["Sending it.", 'type "hello"\npress return', 'type "hello"\npress return']
# WhatsApp's message field has keyboard focus, as when the model clicked it
# in an earlier turn. With nothing naming the focus and no known front app, a
# Return asks whatever the confirmations setting (it may run a shell line),
# and the first send would ask too; this test is about the second one.
MESSAGE_FIELD = {"role": "AXTextField", "name": "Type a message"}


@pytest.fixture(autouse=True)
def _mac_brain_no_keys(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    for name in list(os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name)


def run_brain(provider, answer: bool):
    """One planner turn with confirmations off: only the resend check asks."""
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.1})
    asked: list[tuple[str, str]] = []

    async def confirm(cmd, verdict: Verdict) -> bool:
        asked.append((cmd.as_written, verdict.reason))
        return answer

    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider, live=True, confirm=confirm, confirmations=False, mode="mutating", platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=1, dry_run=False, app_response_timeout_s=0.01),
        printer=lambda msg: None,
    )
    brain._focus = dict(MESSAGE_FIELD)  # planned keyboard focus (Brain._focused)
    return brain, backend, asked


def returns(backend) -> int:
    return sum(e.kind == "key_down" and e.key == "return" for e in backend.posted)


def responses_provider(monkeypatch):
    events = [
        {"type": "response.output_text.delta", "item_id": f"msg_{n}", "output_index": n, "content_index": 0, "delta": t}
        for n, t in enumerate(MESSAGES)
    ]
    events.append({"type": "response.completed", "response": {}})
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        )
    )
    monkeypatch.setattr(_http, "client", lambda base_url: client)
    return OpenAIResponses(api_key="fake-test-key")


async def chatgpt_turn(t):
    for n, text in enumerate(MESSAGES):
        await t.from_codex.put(note("item/agentMessage/delta", itemId=f"a{n}", delta=text))
    await t.from_codex.put(note("turn/completed", turn={"id": "U", "status": "completed"}))


def run_with(adapter: str, monkeypatch, answer: bool):
    async def go():
        if adapter == "openai":
            brain, backend, asked = run_brain(responses_provider(monkeypatch), answer)
            await brain.run(TASK)
            return backend, asked
        t = MemoryTransport()
        peer = asyncio.create_task(fake_codex(t, chatgpt_turn))
        provider = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        brain, backend, asked = run_brain(provider, answer)
        try:
            await brain.run(TASK)
            return backend, asked
        finally:
            peer.cancel()
            await chatgpt.close_all()

    return asyncio.run(go())


@pytest.mark.parametrize("adapter", ["openai", "chatgpt"])
def test_a_send_repeated_in_a_second_message_asks_and_a_no_stops_it(adapter, monkeypatch):
    backend, asked = run_with(adapter, monkeypatch, answer=False)
    assert [line for line, _ in asked] == ["press return"]
    assert "sends again" in asked[0][1] and "same message" in asked[0][1]
    assert returns(backend) == 1  # the first send only: the second waited for a yes and got a no


@pytest.mark.parametrize("adapter", ["openai", "chatgpt"])
def test_a_send_repeated_in_a_second_message_runs_only_after_a_yes(adapter, monkeypatch):
    backend, asked = run_with(adapter, monkeypatch, answer=True)
    assert [line for line, _ in asked] == ["press return"]
    assert returns(backend) == 2
