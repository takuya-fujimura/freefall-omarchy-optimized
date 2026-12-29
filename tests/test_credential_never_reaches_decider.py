"""A run that types a credential (a login: user name, then the password into
a password field, then Return) sends the decider, which may be an outside
service, no typed password: not in the lines that ran, not in the line the
gate asks about or its recent context, not in the replan's plan so far and
not in the app state a done check reads. The gate learns the value is a
password from the field it goes into, under both gate profiles."""

import asyncio

import pytest
from brain_host import as_brain_host
from test_brain import make
from test_elements import table

from freefall import typed_text
from freefall.commands import parse_line
from freefall.decide.base import lines_that_ran_text
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import GATE_FLOOR, GATE_MAIN, SafetyGate

PASSWORD = "fixture-" + "pass-7q2"  # a test value, never a real credential (split: no scanner match)
USER = dict(role="AXTextField", title="Username", x=400, y=300, w=240, h=28)
SECRET = dict(role="AXSecureTextField", title="Password", x=400, y=340, w=240, h=28)


@pytest.fixture(autouse=True)
def fresh_values():
    typed_text.forget_all()
    yield
    typed_text.forget_all()


def _leaks(texts):
    return [t for t in texts if isinstance(t, str) and PASSWORD in t]


@pytest.mark.parametrize("profile", [GATE_MAIN, GATE_FLOOR])
def test_the_gate_learns_the_password_from_its_field_and_never_sends_it(profile, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    decider = FakeDecider({"risk": 0})
    gate = SafetyGate(decider, platform="macos", profile=profile)
    context = "Task: log in to the test page as tester\nRecent: click 400 300 (ok)"

    async def run():
        await gate.assess(parse_line(f'type "{PASSWORD}"'), None, context, targets=[dict(SECRET, n=2)])
        after = f'{context}; type #2 "{PASSWORD}" (ok)'
        await gate.assess(parse_line("press return"), None, after, targets=[dict(SECRET, n=2)])
        await gate.assess(parse_line("click 500 500"), None, after)

    asyncio.run(run())
    # The value is known as a password now, whichever profile judged the line.
    assert PASSWORD not in typed_text.scrub_secrets(f'type #2 "{PASSWORD}"')
    assert _leaks([c["text"] for c in decider.calls]) == []
    assert _leaks([SafetyGate._decider_text(f'type #2 "{PASSWORD}"', f'Recent: type "{PASSWORD}" (ok)')]) == []


def test_the_lines_that_ran_and_the_plan_so_far_show_only_its_placeholder():
    typed_text.remember(PASSWORD, "password")
    ran = ['type #1 "tester" (ok)', f'type #2 "{PASSWORD}" (ok)', "press return (ok)"]
    text = lines_that_ran_text(ran)
    assert PASSWORD not in text and "tester" in text  # plain typed text stays
    brain, _, _, _ = make(['done "x"\n'])
    brain.task = "log in to the test page as tester"
    brain.confirmed = list(ran)
    assert PASSWORD not in brain._plan_so_far()


def test_the_done_checks_app_state_hides_a_password_fields_value():
    t = table(
        dict(USER, n=1, value="tester"),
        dict(SECRET, n=2),
        dict(USER, n=3, y=380, title="Password", value=PASSWORD),
        size=(1280, 831),
    )
    state = t.state_text()
    assert PASSWORD not in state and "tester" in state


def test_a_login_run_never_sends_the_typed_password_to_the_decider(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    # The login.html shape: the user name, then the password, then Return,
    # then done. The value is known as a password (the gate learns it from
    # its field, test above; the client's secure-field refusal names it too).
    # Every decider text of the run (the gate's risk questions, step_done,
    # the early and written done checks) is free of it.
    typed_text.remember(PASSWORD, "password")
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    script = [
        f'click 400 300\ntype "tester"\nclick 400 340\ntype "{PASSWORD}"\npress return\n',
        'done "logged in"\n',
    ]
    brain, _, _, _ = make(script, decider=decider, platform="macos")
    result = asyncio.run(brain.run("log in to the test page as tester"))
    texts = [c.get("text") for c in decider.calls]
    assert result.status == "done" and texts, result
    assert any("tester" in t for t in texts if isinstance(t, str))  # the lines that ran reached it
    assert _leaks(texts) == []
