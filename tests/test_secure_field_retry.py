"""Retries after `secure_field` (and `ax_focus_failed` -> `secure_field`)
allocate a fresh `cmd_id`, keep `gate.typed_line` consistent, withdraw unused
retry previews, and record the `password` kind before printing the refusal.

All tests are offline: fake provider, fake decider, synthetic frames, loopback
WebSocket via `socket_dir`, no real input or network.
"""

import asyncio
import io
import json
from contextlib import asynccontextmanager

import pytest

from freefall import typed_text
from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain.loop import Brain, BrainConfig, Printer
from freefall.capture.ring import FrameRing
from freefall.clock import ActionTiming, SessionClock
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server import Hub
from freefall.telemetry import Telemetry
from freefall.types import Frame

from brain_host import as_brain_host
from test_server import ack, frame, send, until
from ws_test_server import socket_dir, ws_connection

PLATFORMS = ("macos", "windows", "linux")

_runner: asyncio.Runner | None = None


@pytest.fixture(autouse=True)
def _one_loop_per_test():
    """Share one event loop per test to avoid loopback port exhaustion on Windows."""
    global _runner
    with asyncio.Runner() as _runner:
        yield
    _runner = None


def run(coro):
    return _runner.run(coro)


@asynccontextmanager
async def _client(platform: str, monkeypatch):
    as_brain_host(monkeypatch, platform)
    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search", confirmations=False))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode="background",
                modes=["dry-run", "background", "drive"],
                target_app="FixtureApp",
                platform=platform,
                confirmations=False,
            )
            await until(ws, "session.created")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def _recv_until(ws, target_type: str, seen: list[dict]) -> dict:
    async with asyncio.timeout(5):
        while True:
            event = json.loads(await ws.recv())
            seen.append(event)
            if event["type"] == target_type:
                return event["data"]


@pytest.mark.parametrize("platform", PLATFORMS)
def test_secure_field_retry_allocates_fresh_cmd_id_and_works_with_seen_commands(monkeypatch, platform):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client(platform, monkeypatch) as (ws, s):
            seen_events: list[dict] = []
            seen_ids: set[str] = set()
            work = asyncio.create_task(s.call("act", lines=['type "hunter2"']))

            c1 = (await _recv_until(ws, "computer.commands", seen_events))["cmds"][0]
            assert c1["line"] == 'type "hunter2"' and "confirmed" not in c1
            seen_ids.add(c1["cmd_id"])
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c1["cmd_id"], at=1, ok=False, error="secure_field")],
            )

            q = await _recv_until(ws, "confirm.request", seen_events)
            assert "always asks: credentials" in q["summary"]
            assert q["cmd_id"] != c1["cmd_id"]
            started = [e["data"]["cmd_id"] for e in seen_events if e["type"] == "computer.safety.started"]
            assert started[-1] == q["cmd_id"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)

            c2 = (await _recv_until(ws, "computer.commands", seen_events))["cmds"][0]
            assert c2["cmd_id"] != c1["cmd_id"] and c2["cmd_id"] not in seen_ids
            assert c2["cmd_id"] == q["cmd_id"]
            assert c2["line"] == 'type "hunter2"' and c2.get("confirmed") is True
            await ack(ws, c2)

            assert (await work) == ['type "hunter2" (ok)']
            assert s.typed_line.text == "hunter2"

    run(go())


def test_secure_field_decline_restores_typed_line_and_withdraws_retry_preview(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        # (a) Plain type declined after secure_field restores previous typed_line.
        async with _client("macos", monkeypatch) as (ws, s):
            s.typed_line.text = "prev"
            work = asyncio.create_task(s.call("act", lines=['type "hunter2"']))
            c1 = (await until(ws, "computer.commands"))["cmds"][0]
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c1["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            q = await until(ws, "confirm.request")
            assert q["cmd_id"] != c1["cmd_id"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            out = await work
            assert "denied" in out[0]
            assert s.typed_line.text == "prev"

        # (b) Element type (with target preview) declined after secure_field
        # withdraws the retry's fresh cmd_id preview and restores typed_line.
        # (a) left "hunter2" known as a password: typed into the "Notes"
        # field it would ask before it is sent (gate.types_known_secret).
        # (b) is about the client's refusal, so it starts from none known.
        typed_text.forget_all()
        async with _client("macos", monkeypatch) as (ws, s):
            s.typed_line.text = "prev"
            await send(
                ws,
                "ax.elements",
                table="t1",
                frame_seq=17,
                frame=[128, 96],
                elements=[dict(n=1, role="AXTextField", title="Notes", x=4, y=10, w=80, h=16)],
            )
            await asyncio.sleep(0.05)
            seen_events: list[dict] = []
            work = asyncio.create_task(s.call("act", lines=['type #1 "hunter2"']))
            c1 = (await _recv_until(ws, "computer.commands", seen_events))["cmds"][0]
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c1["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            q = await _recv_until(ws, "confirm.request", seen_events)
            retry_id = q["cmd_id"]
            assert retry_id != c1["cmd_id"]
            retry_started = [
                e["data"]
                for e in seen_events
                if e["type"] == "computer.safety.started" and e["data"]["cmd_id"] == retry_id
            ]
            assert retry_started and "target" in retry_started[0]

            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            out = await work
            assert "denied" in out[0]
            assert s.typed_line.text == "prev"

            # Drain any trailing events emitted during unwind.
            await asyncio.sleep(0.05)
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), 0.05)
                except TimeoutError:
                    break
                seen_events.append(json.loads(raw))

            sent_ids = [c["cmd_id"] for e in seen_events if e["type"] == "computer.commands" for c in e["data"]["cmds"]]
            assert retry_id not in sent_ids
            withdrawn_ids = [
                e["data"]["cmd_id"]
                for e in seen_events
                if e["type"] == "computer.safety.finished" and e["data"].get("withdrawn")
            ]
            assert retry_id in withdrawn_ids

    run(go())


def test_fast_path_ax_focus_failed_then_secure_field_asks_and_succeeds(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')
    secret = "Tr0ub4dor&3-horse"

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            await send(
                ws,
                "ax.elements",
                table="t1",
                frame_seq=17,
                frame=[128, 96],
                elements=[dict(n=1, role="AXTextField", title="Search", x=4, y=10, w=80, h=16)],
            )
            await asyncio.sleep(0.05)
            work = asyncio.create_task(s.call("act", lines=[f'type #1 "{secret}"', "press return"]))

            c1 = (await until(ws, "computer.commands"))["cmds"][0]
            assert c1.get("ax_only") is True and "confirmed" not in c1
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c1["cmd_id"], at=1, ok=False, error="ax_focus_failed")],
            )

            c2 = (await until(ws, "computer.commands"))["cmds"][0]
            assert c2["cmd_id"] != c1["cmd_id"]
            assert "ax_only" not in c2 and "confirmed" not in c2
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c2["cmd_id"], at=1, ok=False, error="secure_field")],
            )

            q = await until(ws, "confirm.request")
            assert "always asks: credentials" in q["summary"]
            assert q["cmd_id"] not in {c1["cmd_id"], c2["cmd_id"]}
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)

            c3 = (await until(ws, "computer.commands"))["cmds"][0]
            assert c3["cmd_id"] not in {c1["cmd_id"], c2["cmd_id"]}
            assert c3["cmd_id"] == q["cmd_id"]
            assert c3.get("confirmed") is True and "ax_only" not in c3
            await ack(ws, c3)

            # _secure_focus was set, so the following Return also asks even with confirmations off.
            q_ret = await until(ws, "confirm.request")
            assert "always asks: credentials" in q_ret["summary"] and "password field" in q_ret["summary"]
            await send(ws, "confirm.reply", confirm_id=q_ret["confirm_id"], approved=False)

            out = await work
            assert out[0] == f'type #1 "{secret}" (ok)'
            assert "denied" in out[1]
            assert s.typed_line.text == secret

    run(go())


def test_secure_field_refusal_prints_password_kind_in_log(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    typed_text.forget_all()
    secret = "P@ssw0rd-secret99"
    buf = io.StringIO()
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 128, 96, clock.now(), display=0))
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 1.0})

    async def approve(_cmd, _verdict):
        return True

    class SecureOnceExecutor(Executor):
        def __init__(self):
            super().__init__(DryRunBackend(), clock)
            self.calls = 0

        async def execute(self, cmd, frame):
            self.calls += 1
            if self.calls == 1:
                return ExecResult(cmd, error="secure_field")
            return ExecResult(cmd, posted_t=clock.now())

    gate = SafetyGate(decider, platform="macos", live=True, confirm=approve, confirmations=False)
    executor = SecureOnceExecutor()
    brain = Brain(
        provider=FakeProvider(script='done "x"\n'),
        decider=decider,
        ring=ring,
        executor=executor,
        gate=gate,
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=1, platform="macos", dry_run=False),
        printer=Printer(clock, buf),
    )
    brain.task = "fill the form"
    cmd = parse_line(f'type "{secret}"')
    frame_now = ring.newest()
    timing = ActionTiming(1, 1, cmd.raw, frame_now.t, frame_now.t, frame_now.t, frame_now.t, frame_now.t)
    run(brain._dispatch(cmd, timing, frame_now))

    output = buf.getvalue()
    assert executor.calls == 2
    assert secret not in output
    refusal_line = next(line for line in output.splitlines() if "password field, asking first" in line)
    assert f"[typed {len(secret)} chars: password]" in refusal_line


# The three checks the dev port is held to: a retry asks again under its own
# command id, the restored typed line and every log keep no secret, and a
# failed focus that lands on a password field types nothing until the user
# says yes and the client checks the field again.


async def _quiet(ws, seen: list[dict], wait: float = 0.15) -> None:
    """Collect what the server sends until it is quiet for `wait` seconds."""
    while True:
        try:
            raw = await asyncio.wait_for(ws.recv(), wait)
        except TimeoutError:
            return
        seen.append(json.loads(raw))


def _sent_cmds(seen: list[dict]) -> list[dict]:
    return [c for e in seen if e["type"] == "computer.commands" for c in e["data"]["cmds"]]


def test_secure_field_retry_ignores_stale_approvals_and_asks_again(monkeypatch):
    """A yes sent under the refused command's id, or under the retry's own
    command id, is not an answer: only the retry's fresh confirm id is, and
    while it is open nothing goes to the client."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            seen: list[dict] = []
            work = asyncio.create_task(s.call("act", lines=['type "hunter2"']))
            c1 = (await _recv_until(ws, "computer.commands", seen))["cmds"][0]
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c1["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            q = await _recv_until(ws, "confirm.request", seen)
            assert q["confirm_id"] not in {c1["cmd_id"], q["cmd_id"]}
            for stale in (c1["cmd_id"], q["cmd_id"]):
                await send(ws, "confirm.reply", confirm_id=stale, approved=True)
            after: list[dict] = []
            await _quiet(ws, after)
            assert not work.done()
            assert not _sent_cmds(after)  # still waiting for the real answer
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            out = await work
            await _quiet(ws, after)
            assert "denied" in out[0]
            assert not _sent_cmds(after)

    run(go())


def test_each_secure_field_retry_asks_its_own_question(monkeypatch):
    """A yes for one password line is not kept for the next one."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            work = asyncio.create_task(s.call("act", lines=['type "hunter2"', 'type "hunter3"']))
            ids: list[str] = []
            confirms: list[str] = []
            for answer in (True, False):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                assert "confirmed" not in c
                ids.append(c["cmd_id"])
                await send(
                    ws,
                    "computer.command.results",
                    results=[dict(cmd_id=c["cmd_id"], at=1, ok=False, error="secure_field")],
                )
                q = await until(ws, "confirm.request")
                assert "always asks: credentials" in q["summary"]
                ids.append(q["cmd_id"])
                confirms.append(q["confirm_id"])
                await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=answer)
                if answer:
                    c2 = (await until(ws, "computer.commands"))["cmds"][0]
                    assert c2["cmd_id"] == q["cmd_id"] and c2.get("confirmed") is True
                    await ack(ws, c2)
            out = await work
            assert out[0] == 'type "hunter2" (ok)'
            assert "denied" in out[1]
            assert len(set(ids)) == 4 and len(set(confirms)) == 2

    run(go())


def test_ax_focus_failed_into_password_field_types_nothing_on_decline(monkeypatch):
    """The fast path's focus fails, the normal retry finds a password field:
    the user is asked, and on a no nothing more is sent and the typed line is
    the one from before."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')
    secret = "Tr0ub4dor&3-horse"

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            s.typed_line.text = "prev"
            await send(
                ws,
                "ax.elements",
                table="t1",
                frame_seq=17,
                frame=[128, 96],
                elements=[dict(n=1, role="AXTextField", title="Search", x=4, y=10, w=80, h=16)],
            )
            await asyncio.sleep(0.05)
            work = asyncio.create_task(s.call("act", lines=[f'type #1 "{secret}"']))
            c1 = (await until(ws, "computer.commands"))["cmds"][0]
            assert c1.get("ax_only") is True
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c1["cmd_id"], at=1, ok=False, error="ax_focus_failed")],
            )
            c2 = (await until(ws, "computer.commands"))["cmds"][0]
            assert "confirmed" not in c2  # the client checks the field and refuses
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c2["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            q = await until(ws, "confirm.request")
            assert "password field" in q["summary"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            out = await work
            after: list[dict] = []
            await _quiet(ws, after)
            assert "denied" in out[0]
            assert not _sent_cmds(after)
            assert s.typed_line.text == "prev" and secret not in s.typed_line.text

    run(go())


@pytest.mark.parametrize("answer", ["yes", "no", "stop"])
def test_secure_field_keeps_secret_out_of_typed_line_and_logs(monkeypatch, tmp_path, answer):
    """Approved, declined or stopped while asking: the brain's console log and
    the run log name the value only as `[typed N chars: password]`, and a line
    that did not run leaves the typed line as it was."""
    as_brain_host(monkeypatch, "macos")
    typed_text.forget_all()
    secret = "P@ssw0rd-secret99"
    buf = io.StringIO()
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 128, 96, clock.now(), display=0))
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 1.0})
    asked: list[str] = []

    async def confirm(_cmd, verdict):
        asked.append(verdict.reason)
        if answer == "stop":
            ks.trigger("test")
        return answer != "no"

    class SecureOnceExecutor(Executor):
        def __init__(self):
            super().__init__(DryRunBackend(), clock)
            self.sent: list[dict] = []

        async def execute(self, cmd, frame):
            self.sent.append(dict(cmd.args))
            if len(self.sent) == 1:
                return ExecResult(cmd, error="secure_field")
            return ExecResult(cmd, posted_t=clock.now())

    telemetry = Telemetry(tmp_path, clock, session_id="t")
    gate = SafetyGate(decider, platform="macos", live=True, confirm=confirm, confirmations=False)
    gate.typed_line = "prev"
    executor = SecureOnceExecutor()
    brain = Brain(
        provider=FakeProvider(script='done "x"\n'),
        decider=decider,
        ring=ring,
        executor=executor,
        gate=gate,
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=1, platform="macos", dry_run=False),
        printer=Printer(clock, buf),
        telemetry=telemetry,
    )
    brain.task = "fill the form"
    cmd = parse_line(f'type "{secret}"')
    frame_now = ring.newest()
    timing = ActionTiming(1, 1, cmd.raw, frame_now.t, frame_now.t, frame_now.t, frame_now.t, frame_now.t)
    run(brain._dispatch(cmd, timing, frame_now))
    telemetry.close()

    assert len(asked) == 1 and "password field" in asked[0]
    assert "confirmed" not in executor.sent[0]
    if answer == "yes":
        assert len(executor.sent) == 2 and executor.sent[1].get("confirmed") is True
    else:
        assert len(executor.sent) == 1  # nothing typed after the refusal
        assert gate.typed_line == "prev" and not gate.typed_overflow
    console = buf.getvalue()
    run_log = (tmp_path / "t.jsonl").read_text()
    assert secret not in console and secret not in run_log
    assert f"[typed {len(secret)} chars: password]" in console
    assert "secure_field_ask" in run_log
