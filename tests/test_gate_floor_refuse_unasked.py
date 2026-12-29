"""Floor profile: a sign-in or payment press the task never mentions is
refused back to the planner instead of asked.

The line never runs either way, so this is never laxer; it only changes who
answers. A task that signs in, buys, pays, donates or subscribes still gets
the question, and typing into a credential or card field still asks.
"""

import asyncio

import pytest

from freefall.commands import parse_line
from freefall.elements import parse_table
from freefall.safety.gate import FLOOR_UNASKED, FLOOR_UNASKED_NOTE, REPORTED_FOCUS, SafetyGate, Verdict
from freefall.server.dispatch import MAX_RECOVERIES

CHROME = "com.google.Chrome"


def el(n, role, title="", **kw):
    return dict(n=n, role=role, title=title, x=4, y=2 + 8 * n, w=40, h=6, **kw)


def one(line, els, task, profile="floor", targets=(), confirmations=True, app=CHROME):
    async def go():
        table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(e) for e in els]))
        gate = SafetyGate(None, platform="macos", profile=profile, confirmations=confirmations)
        cmd = parse_line(line, elements=table)
        v = await gate.assess(
            cmd,
            None,
            f"Task: {task}",
            app=app,
            targets=[dict(t) for t in targets],
            screen=list(table.elements.values()),
            request=task,
        )
        return await gate.finalize(cmd, v)

    return asyncio.run(go())


YOUTUBE = [el(1, "AXComboBox", "Search"), el(2, "AXLink", "Sign in"), el(3, "AXButton", "Search")]
WIKI = [el(1, "AXLink", "Random article"), el(2, "AXButton", "$3.25"), el(3, "AXButton", "Maybe later")]
PLAY = "find a video on how to tie a tie on YouTube and play it"
RANDOM = "open a random Wikipedia article and tell me its title"


@pytest.mark.parametrize("confirmations", [True, False])
@pytest.mark.parametrize(
    "line, els, task",
    [
        ("press #2", YOUTUBE, PLAY),  # YouTube's Sign in
        ("click 24 18", YOUTUBE, PLAY),  # the same link by its point (the brain's hit)
        ("press #2", WIKI, RANDOM),  # the donate banner's $3.25
    ],
)
def test_a_sign_in_or_payment_press_the_task_never_mentions_is_refused(line, els, task, confirmations):
    hit = [{k: v for k, v in els[1].items() if k != "n"}] if line.startswith("click") else []
    v = one(line, els, task, confirmations=confirmations, targets=hit)
    assert v.action == "deny" and v.reason.startswith(FLOOR_UNASKED), v


def test_return_on_a_focused_pay_button_in_an_unrelated_task_is_refused():
    pay = el(1, "AXButton", "Pay now")
    focused = {k: v for k, v in pay.items() if k != "n"} | {REPORTED_FOCUS: True}
    v = one("press return", [pay], RANDOM, targets=[focused])
    assert v.action == "deny" and FLOOR_UNASKED in v.reason, v


@pytest.mark.parametrize(
    "line, els, task",
    [
        ("press #2", YOUTUBE, "sign in to YouTube and open my subscriptions"),
        ("press #2", YOUTUBE, "log into my YouTube account"),
        ("press #2", WIKI, "donate $3 to Wikipedia"),
        ("press #2", WIKI, "buy a Wikipedia mug"),
        ("press #2", WIKI, "pay the invoice on this page"),
        ("press #2", WIKI, "subscribe to the Wikipedia newsletter"),
        ("press #2", YOUTUBE, "connecte-toi à YouTube"),  # French sign-in
        ("press #2", YOUTUBE, ""),  # no task text known
    ],
)
def test_a_task_that_signs_in_or_pays_still_asks(line, els, task):
    v = one(line, els, task)
    assert v.action == "confirm" and v.reason.startswith("always asks:"), (task, v)


def test_typing_into_a_credential_field_still_asks():
    pw = el(1, "AXSecureTextField", "Password")
    v = one('type #1 "hunter2 now"', [pw], PLAY)
    assert v.action == "confirm" and "credentials" in v.reason, v


def test_a_signature_or_other_always_ask_still_asks():
    sign = el(1, "AXButton", "Sign")
    v = one("press #1", [sign], RANDOM)
    assert v.action == "confirm" and "signature" in v.reason, v


def test_main_is_unchanged():
    v = one("press #2", YOUTUBE, PLAY, profile="main")
    assert v.action == "confirm" and v.reason.startswith("always asks:"), v


# ------------------------------------------- in the app: the planner reads it
def refuse_clicks_at(monkeypatch, x):
    """The gate refuses every `click X ...` (X from x to x + 9) as an unasked
    sign-in (the gate side is tested above); other lines go through the real gate."""
    assess = SafetyGate.assess

    async def fake(self, cmd, *a, **kw):
        if cmd.verb == "click" and x <= cmd.args.get("x", -1) < x + 10:
            return Verdict("deny", f'{FLOOR_UNASKED}: credentials: button "Sign in"', None, 0.0, "floor profile")
        return await assess(self, cmd, *a, **kw)

    monkeypatch.setattr(SafetyGate, "assess", fake)


def test_the_planner_reads_the_refusal_and_the_task_goes_on(monkeypatch):
    from brain_host import as_brain_host
    from test_background_recovery import planner
    from test_server import ack, client, send, until

    as_brain_host(monkeypatch, "macos")
    refuse_clicks_at(monkeypatch, 50)
    seen = []
    # The line after the refused one was planned on it: it is dropped.
    planner(monkeypatch, [["click 50 40 left", "click 60 40 left"], ['open "Safari"', 'done "opened Safari"']], seen)

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="show me the weather forecast for tomorrow")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"] == 'open "Safari"', first  # neither click went out
            await ack(ws, first)
            last = (await until(ws, "computer.commands"))["cmds"][0]
            assert last["line"] == 'done "opened Safari"'
            await ack(ws, last)
            await until(ws, "task.updated", state="done")
            assert not s.stopped

    asyncio.run(run())
    assert len(seen) == 2
    assert f"click 50 40 left was not run: {FLOOR_UNASKED_NOTE}." in seen[1][1]


def test_refusals_in_a_row_still_stop_the_task(monkeypatch):
    from brain_host import as_brain_host
    from test_background_recovery import planner
    from test_server import client, send, until

    as_brain_host(monkeypatch, "macos")
    refuse_clicks_at(monkeypatch, 50)
    seen = []
    # Another refused line every turn (the same line again is the repeat guard's).
    planner(monkeypatch, [[f"click {50 + i} 40 left"] for i in range(6)], seen)

    async def run():
        async with client("background", platform="macos") as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="show me the weather forecast for tomorrow")
            return await until(ws, "task.updated", state="stopped")

    stopped = asyncio.run(run())
    assert len(seen) == MAX_RECOVERIES + 1, len(seen)
    assert any("the safety check refused it" in n for n in stopped["notes"]), stopped["notes"]
