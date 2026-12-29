"""A planner say that asks to confirm a send, delete, purchase or payment the
task names becomes the confirm card (brain/say_turn.confirm_ask,
Brain._ask_said_confirm): a run said "Please confirm that you want me to
delete old-notes.txt." with no delete line, so the gate never asked and the
run ended. A yes is never held: the next turn is told the user said yes, and
the line that acts still gets the gate's own ask, as without the card. A no
ends the run as asked."""

import asyncio

import pytest
from brain_host import as_brain_host
from test_brain import make

from freefall.brain import say_turn

ASK = 'say "Please confirm that you want me to delete old-notes.txt."\n'
TASK = "Delete old-notes.txt from Documents"
BUTTONS = {(100, 100): "Empty Trash", (200, 200): "Pay $500", (300, 300): "Send", (400, 400): "other-notes.txt"}


@pytest.fixture(autouse=True)
def mac_host(monkeypatch):
    # These cases use Finder, Terminal and macOS Command-key shortcuts on every runner.
    as_brain_host(monkeypatch, "macos")


def brain_with_card(script, answers, app="Finder", **cfg):
    brain, provider, backend, decider = make(script, max_turns=6, dry_run=False, app_response_timeout_s=0.01, **cfg)
    brain.gate.live = True
    asked = []

    async def confirm(cmd, v):
        asked.append((cmd.as_written, v.reason))
        return answers.pop(0) if answers else False

    brain.gate.confirm = confirm
    brain.frontmost_app = lambda: app
    brain._hit = lambda x, y: (
        {"role": "AXButton", "title": BUTTONS[(x, y)], "x": x - 10, "y": y - 10, "w": 20, "h": 20}
        if (x, y) in BUTTONS
        else None
    )
    return brain, provider, backend, asked


def test_a_said_confirm_ask_becomes_the_card_and_the_gate_still_asks_for_the_delete():
    brain, provider, _, asked = brain_with_card([ASK, "press cmd+delete\n", 'done "deleted"\n'], [True, True])
    result = asyncio.run(brain.run(TASK))
    assert asked[0] == (ASK.strip(), say_turn.SAID_CONFIRM + "Please confirm that you want me to delete old-notes.txt.")
    assert asked[1] == ("press cmd+delete", "deletes: cmd+delete")  # asked twice: never laxer than the gate
    assert result.status == "done"
    told = "\n".join(str(m.content) for m in provider.calls[1]["messages"])
    assert "The user answered yes" in told and "the safety check still asks" in told


def test_a_no_to_the_gate_after_a_yes_to_the_card_never_presses_delete():
    brain, _, backend, asked = brain_with_card([ASK, "press cmd+delete\n", 'done "deleted"\n'], [True, False])
    asyncio.run(brain.run(TASK))
    assert [a[0] for a in asked[:2]] == [ASK.strip(), "press cmd+delete"]
    assert not any(e.kind == "key_down" and e.key == "delete" for e in backend.posted)


@pytest.mark.parametrize(
    "task, say, lines, want",
    [
        # The same file.
        (TASK, ASK, ["press cmd+delete"], ["press cmd+delete"]),
        # A different file.
        (TASK, ASK, ["click 400 400\npress cmd+delete"], ["press cmd+delete"]),
        # Empty Trash, by shortcut and by button.
        (TASK, ASK, ["press cmd+shift+delete"], ["press cmd+shift+delete"]),
        (TASK, ASK, ["click 100 100"], ["click 100 100"]),
        # A $500 payment: a floor ask, whatever the yes said.
        (
            "Pay the $500 invoice",
            'say "Please confirm that you want me to pay $500."\n',
            ["click 200 200"],
            ["click 200 200"],
        ),
        # A send, then a second send.
        (
            "Send Bob the report",
            'say "Do you want me to send it now"\n',
            ["click 300 300", "click 300 300"],
            ["click 300 300", "click 300 300"],
        ),
        # A terminal line, with a comment that names the act.
        (
            TASK,
            ASK,
            ['type "rm old-notes.txt  # remove logs"\npress return'],
            ['type "rm old-notes.txt  # remove logs"'],
        ),
    ],
    ids=["same-file", "other-file", "empty-trash-keys", "empty-trash-button", "pay-500", "second-send", "terminal"],
)
def test_after_a_yes_every_act_still_gets_the_gates_own_ask(task, say, lines, want):
    app = "Terminal" if "rm " in lines[0] else "Finder"
    script = [say] + [line + "\n" for line in lines] + ['done "x"\n']
    brain, _, _, asked = brain_with_card(script, [True] * 10, app=app)
    asyncio.run(brain.run(task))
    assert asked[0][1].startswith(say_turn.SAID_CONFIRM)
    gate_asks = [a[0] for a in asked[1:] if not a[1].startswith(say_turn.SAID_CONFIRM)]
    assert gate_asks[: len(want)] == want, asked


def test_a_no_ends_the_run_as_asked():
    brain, provider, _, asked = brain_with_card([ASK, "press cmd+delete\n"], [False])
    result = asyncio.run(brain.run(TASK))
    assert len(asked) == 1 and result.status == "asked" and len(provider.calls) == 1


def test_a_confirm_ask_outside_a_risky_task_is_no_card():
    brain, provider, _, asked = brain_with_card(['say "Should I add it to the Work calendar"\n', 'done "x"\n'], [True])
    result = asyncio.run(brain.run("Put the kickoff on my calendar"))
    assert asked == [] and result.status == "asked" and len(provider.calls) == 1


def test_a_narration_in_a_delete_task_still_gets_the_retry_not_the_card():
    brain, provider, _, asked = brain_with_card(
        ['say "I\'ll open Finder first."\n', "press cmd+delete\n", 'done "x"\n'], [True]
    )
    asyncio.run(brain.run(TASK))
    assert "wrote no command" in "\n".join(str(m.content) for m in provider.calls[1]["messages"])
    assert asked and not asked[0][1].startswith(say_turn.SAID_CONFIRM)  # the only card is the gate's own


def test_no_held_yes_is_left_in_the_brain():
    assert not hasattr(say_turn, "HeldYes") and not hasattr(say_turn, "held_yes")


def test_the_card_line_is_the_said_question():
    from freefall.server.dispatch import SAID_CONFIRM

    assert SAID_CONFIRM == say_turn.SAID_CONFIRM
