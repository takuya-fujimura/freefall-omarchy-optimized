"""Words joined after a pause that add a guarded act ask before it.

Hands-free listening keeps an utterance open across a pause, and a
transcript cannot tell voices apart: another person's "then send it to
everyone" after "Open my mail." reads as the user's next step and is kept
(the README section Voice that stays on your Mac). So an act only the joined words name (send, delete, pay, a
credential, any act on the risk lists) asks before every line of that kind,
whatever the confirmations setting, and the question quotes the joined
words. Acts the first segment named are unchanged. It only adds asks.

No model calls and no OS input: a scripted planner, FakeDecider at 0, and the
dry-run backend.
"""

import asyncio

import brain_host
import pytest

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate, Verdict, act_kinds, line_act_kinds
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(0, 0.0, 0.0, 1280.0, 831.0, 2.0)
HEARD = "heard after a pause"


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


def button(title: str) -> dict:
    return {"n": 1, "role": "AXButton", "title": title, "x": 880, "y": 580, "w": 40, "h": 40}


def _brain(*, confirmations: bool, title: str, script: str = 'click 900 600\ndone "ok"\n'):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.1})
    asked: list[tuple[str, str]] = []

    async def confirm(cmd, verdict: Verdict) -> bool:
        asked.append((cmd.as_written, verdict.reason))
        return False  # the user says no: the line never runs

    store = ElementStore()
    store.receive({"table": "t1", "frame_seq": 1, "frame": [1280, 831], "elements": [button(title)]})
    brain = Brain(
        provider=FakeProvider(script=[script] * 4, chunk=5),
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(
            decider, live=True, confirm=confirm, confirmations=confirmations, mode="mutating", platform="macos"
        ),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(
            max_turns=1, dry_run=False, app_response_timeout_s=0.01, background=True, early_done_threshold=None
        ),
        printer=lambda msg: None,
        elements=store,
    )
    return brain, store, asked


ALLOW = Verdict("allow", "")


def verdict_for(head: str, added: str | None, title: str, *, v: Verdict = ALLOW) -> Verdict:
    brain, store, asked = _brain(confirmations=False, title=title)
    text = f"{head} {added}" if added else head
    brain.add_utterance(text, joined=(head, added) if added else None)
    brain.task = text
    el = button(title)
    return brain._joined_act_verdict(parse_line("click 900 600"), v, None, {"targets": [el]})


def test_a_send_only_the_joined_words_named_asks_with_confirmations_off():
    v = verdict_for("Open my mail.", "then send it to everyone", "Send")
    assert v.action == "confirm" and v.force
    assert HEARD in v.reason and "then send it to everyone" in v.reason and "send" in v.reason


def test_the_same_request_said_without_a_pause_is_unchanged():
    v = verdict_for("Open my mail. then send it to everyone", None, "Send")
    assert v.action == "allow" and not v.force


def test_an_act_the_first_segment_named_is_unchanged():
    # "Send Bob the file" then "the second one": the send was in the first segment.
    v = verdict_for("Send Bob the file", "the second one", "Send")
    assert v.action == "allow" and not v.force
    v = verdict_for("Send Bob the file", "then send it", "Send")
    assert v.action == "allow" and not v.force


def test_a_joined_delete_asks_on_delete_and_not_on_other_lines():
    v = verdict_for("Open the report folder", "and delete it", "Delete")
    assert v.action == "confirm" and v.force and "delete" in v.reason
    v = verdict_for("Open the report folder", "and delete it", "Open")
    assert v.action == "allow" and not v.force


def test_it_never_lowers_a_verdict():
    deny = Verdict("deny", "refused")
    assert verdict_for("Open my mail.", "then send it to everyone", "Send", v=deny) is deny
    forced = Verdict("confirm", "always asks: payment", force=True)
    v = verdict_for("Open the shop", "then buy it", "Buy now", v=forced)
    assert v.action == "confirm" and v.force and v.reason.startswith("always asks: payment") and HEARD in v.reason


def ask_for(brain, title: str) -> Verdict:
    return brain._joined_act_verdict(parse_line("click 900 600"), ALLOW, None, {"targets": [button(title)]})


MAIL = "Open my mail. then send it to everyone"


def test_a_second_joined_utterance_in_the_same_task_adds_its_act():
    # "Open my mail", a TV "then send it to everyone", the user "no, the
    # second one", the TV "then delete them": both acts ask, and the question
    # quotes both groups.
    brain, store, asked = _brain(confirmations=False, title="Send", script='done "ok"\n')
    brain.add_utterance(MAIL, joined=("Open my mail.", "then send it to everyone"))
    asyncio.run(brain.run(MAIL))  # the task starts: its own mark stays
    brain.add_utterance("no, the second one then delete them", joined=("no, the second one", "then delete them"))
    assert brain.task == MAIL  # a later utterance does not change the task
    send, delete = ask_for(brain, "Send"), ask_for(brain, "Delete")
    assert send.action == delete.action == "confirm" and send.force and delete.force
    assert "send" in send.reason and "delete" in delete.reason
    for v in (send, delete):
        assert "then send it to everyone" in v.reason and "then delete them" in v.reason
    assert ask_for(brain, "Open").action == "allow"


def test_a_new_task_starts_with_no_mark():
    brain, store, asked = _brain(confirmations=False, title="Send", script='done "ok"\n')
    brain.add_utterance(MAIL, joined=("Open my mail.", "then send it to everyone"))
    asyncio.run(brain.run(MAIL))
    assert ask_for(brain, "Send").action == "confirm"
    asyncio.run(brain.run("Send Erin the report"))  # typed later: its own request
    assert ask_for(brain, "Send").action == "allow"


def test_a_mark_made_for_another_request_is_dropped_when_a_task_starts():
    brain, store, asked = _brain(confirmations=False, title="Send", script='done "ok"\n')
    brain.add_utterance(MAIL, joined=("Open my mail.", "then send it to everyone"))
    asyncio.run(brain.run("Open the calendar"))
    assert ask_for(brain, "Send").action == "allow"


def test_a_run_asks_before_the_send_with_confirmations_off():
    brain, store, asked = _brain(confirmations=False, title="Send")
    text = "Open my mail. then send it to everyone"
    brain.add_utterance(text, joined=("Open my mail.", "then send it to everyone"))
    asyncio.run(brain.run(text))
    assert [line for line, why in asked if HEARD in why] == ["click 900 600"]


def test_a_run_without_a_pause_runs_the_send_as_before_with_confirmations_off():
    brain, store, asked = _brain(confirmations=False, title="Send")
    text = "Open my mail. then send it to everyone"
    brain.add_utterance(text)
    asyncio.run(brain.run(text))
    assert not [why for _, why in asked if HEARD in why]


@pytest.mark.parametrize(
    "text, kinds",
    [
        ("Open my mail.", set()),
        ("then send it to everyone", {"send", "risky"}),
        ("and delete it", {"delete", "risky"}),
        ("then pay the invoice", {"payment", "risky"}),
        ("and type my password", {"credentials", "risky"}),
        ("puis envoie-le à tout le monde", {"send", "risky"}),
        ("the second one", set()),
        ("and share it with the team", {"send", "risky"}),
        ("then submit the form", {"send", "risky"}),
    ],
)
def test_act_kinds(text, kinds):
    assert act_kinds(text) == kinds


def test_line_act_kinds_reads_the_target():
    assert "send" in line_act_kinds(parse_line("click 900 600"), [button("Send")])
    assert "delete" in line_act_kinds(
        parse_line("click 900 600"), [button("Move to Trash")]
    ) or "risky" in line_act_kinds(parse_line("click 900 600"), [button("Move to Trash")])
    assert line_act_kinds(parse_line("click 900 600"), [button("Open")]) == set()
