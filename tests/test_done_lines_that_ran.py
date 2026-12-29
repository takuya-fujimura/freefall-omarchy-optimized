"""Every done check's text carries the lines that ran (decide/base
lines_that_ran_text), so each decider judges the planner's claim knowing what
was done, and the Liquid decider reads them back into its state."""

import asyncio

import pytest
from test_brain import make

from freefall import typed_text

from freefall.decide.base import LINES_THAT_RAN_LAST, lines_that_ran, lines_that_ran_text
from freefall.decide.liquid import done_state


def test_the_lines_round_trip_through_the_text():
    lines = ['type "a; b \\"c\\""', "press return (ok)", "line with\na break"]
    text = "Task: t\nExpected effect: e" + lines_that_ran_text(lines) + "\nApp state from accessibility: x"
    assert lines_that_ran(text) == lines
    assert lines_that_ran_text([]) == "" and lines_that_ran("Task: t\nExpected effect: e") == []
    many = [f"click {i} {i} (ok)" for i in range(30)]
    assert lines_that_ran(lines_that_ran_text(many)) == many[-LINES_THAT_RAN_LAST:]


def test_the_written_done_check_names_the_lines_that_ran():
    brain, _, _, decider = make(["click 10 10\n", 'done "clicked it"\n'])
    result = asyncio.run(brain.run("click the button"))
    assert result.status == "done"
    asked = [c["text"] for c in decider.calls if "step_done" in c["questions"]]
    assert asked, "the done check was asked"
    ran = lines_that_ran(asked[-1])
    assert ran == ["click 10 10 (ok, simulated)"]  # the done line is the claim, not a line that ran
    assert asked[-1].startswith("Task: click the button\nExpected effect: clicked it\n")


def test_liquid_reads_the_lines_and_keeps_them_out_of_the_claim():
    text = "Task: save\nExpected effect: saved" + lines_that_ran_text(["press cmd+s (ok)"])
    s = done_state(text + "\nApp state from accessibility: Saved")
    assert s == {"task": "save", "done_claim": "saved", "actions_run": ["press cmd+s (ok)"]}
    # Lines given by the caller win over the text's.
    assert done_state(text, actions=["x"])["actions_run"] == ["x"]


@pytest.fixture
def fresh_values():
    typed_text.forget_all()
    yield
    typed_text.forget_all()


def test_a_typed_secret_never_reaches_the_done_check_text(fresh_values):
    typed_text.remember("hunter2-very-secret", "password")
    typed_text.remember("Neon Nights", "text")
    lines = [
        'type "hunter2-very-secret" (ok)',
        "type hunter2-very-secret (ok)",
        'type #4 "4111 1111 1111 1111" (ok)',  # a card number by its shape, never remembered as one
        'type "Neon Nights" (ok)',
        "press return (ok)",
    ]
    text = lines_that_ran_text(lines)
    assert "hunter2" not in text and "4111" not in text
    assert lines_that_ran(text) == [
        "type [typed 19 chars: password] (ok)",
        "type [typed 19 chars: password] (ok)",
        "type #4 [typed 19 chars: card number] (ok)",
        'type "Neon Nights" (ok)',  # plain text stays: the done check reads what was typed
        "press return (ok)",
    ]


def test_a_password_the_run_typed_is_not_in_the_written_done_check(fresh_values):
    # The gate named it a password (typed_kind) or the client refused a
    # password field: the value is remembered as one before the done check.
    typed_text.remember("pa55word-xyz", "password")
    brain, _, _, decider = make(['type "pa55word-xyz"\n', 'done "signed in"\n'])
    result = asyncio.run(brain.run("sign in"))
    assert result.status == "done"
    asked = [c["text"] for c in decider.calls if "step_done" in c["questions"]]
    assert asked and all("pa55word" not in t for t in asked)
    assert lines_that_ran(asked[-1])[-1].startswith("type [typed 12 chars: password]")
