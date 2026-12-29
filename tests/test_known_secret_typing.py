"""Typing a secret the brain knows anywhere but a password field asks.

The Mac client no longer treats Mail's compose body as a possible password
field (MailComposeBody.swift), so typing there is not refused. The gate keeps
the credentials line: a type line whose text holds a secret the brain knows
(a configured key, in any case, a proxy password, or a value typed into a
password field) asks whatever the confirmations setting, on both gate
profiles, unless every element it can land on is a password field.

Every key here is synthetic. No model calls, no OS input.
"""

import asyncio

import pytest

from freefall import typed_text
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import GATE_FLOOR, KNOWN_SECRET, SafetyGate, holds_known_secret, types_known_secret

from brain_host import as_brain_host

KEY = "zz9plural-z-alpha-" + "synthetic-777"  # no known shape: only caught as a configured value
BODY = dict(role="AXTextArea", title="message body", x=100, y=300, w=600, h=300)
NOTE = dict(role="AXTextArea", title="Note body", x=100, y=300, w=600, h=300)
PASSWORD = dict(role="AXTextField", subrole="AXSecureTextField", title="Password", x=100, y=200, w=200, h=24)
FORCED = f"always asks: {KNOWN_SECRET}"


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", KEY)
    monkeypatch.setattr("freefall.redact.proxy_passwords", lambda: [])
    typed_text.forget_all()
    yield
    typed_text.forget_all()


def gate(**kw):
    return SafetyGate(FakeDecider({"risk": 0.0}), platform="macos", confirmations=False, **kw)


def judge(g, line, **plan):
    cmd = parse_line(line)
    v = asyncio.run(g.assess(cmd, None, "Task: email the team", app="com.apple.mail", **plan))
    return g.ordered_verdict(cmd, v)


@pytest.mark.parametrize("profile", ["main", GATE_FLOOR])
def test_a_configured_key_typed_into_the_compose_body_asks_with_confirmations_off(profile):
    g = gate(profile=profile)
    for line in (f'type "here is the key {KEY}"', f'type "{KEY.upper()}"'):
        v = judge(g, line, focus=[BODY])
        assert (v.action, v.reason, v.force) == ("confirm", FORCED, True)
    v = judge(g, f'type "{KEY}"', targets=[NOTE])
    assert (v.action, v.reason) == ("confirm", FORCED)


@pytest.mark.parametrize("profile", ["main", GATE_FLOOR])
def test_a_value_typed_into_a_password_field_asks_elsewhere(profile):
    g = gate(profile=profile)
    typed_text.remember("hunter2" + "!x", "password")
    v = judge(g, 'type "my password is hunter2!x"', focus=[BODY])
    assert (v.action, v.reason) == ("confirm", FORCED)
    typed_text.remember("pin42", "password")  # short: only as a whole word
    assert judge(g, 'type "pin42"', focus=[NOTE]).reason == FORCED
    assert judge(g, 'type "spin420"', focus=[NOTE]).reason != FORCED
    typed_text.remember("plain words", "text")  # typed text that is no password
    assert judge(g, 'type "plain words"', focus=[NOTE]).reason != FORCED


def test_nothing_known_about_the_target_asks():
    assert judge(gate(), f'type "{KEY}"').reason == FORCED


def test_a_password_field_on_its_own_is_left_to_the_credentials_rule():
    g = gate()
    v = judge(g, f'type "{KEY}"', focus=[PASSWORD])
    assert v.reason != FORCED
    # A password field among the targets, but focus is in the body: asks,
    # forced (the credentials rule names the password field first).
    v = judge(g, f'type "{KEY}"', targets=[PASSWORD], focus=[BODY])
    assert (v.action, v.force) == ("confirm", True)
    assert types_known_secret(parse_line(f'type "{KEY}"'), [PASSWORD], [BODY]) == KNOWN_SECRET
    assert types_known_secret(parse_line(f'type "{KEY}"'), [PASSWORD], [PASSWORD]) == ""


def test_text_without_a_known_secret_runs_as_before():
    g = gate()
    v = judge(g, 'type "Lunch on Friday?"', focus=[BODY])
    assert v.reason != FORCED
    assert not holds_known_secret("zz9plural-z-alpha")  # a part shorter than the key


def test_a_proxy_password_counts(monkeypatch):
    monkeypatch.setattr("freefall.redact.proxy_passwords", lambda: ["corral-" + "battery-9"])
    assert holds_known_secret("the proxy password is corral-battery-9")
    monkeypatch.setattr("freefall.redact.proxy_passwords", lambda: ["short"])
    assert not holds_known_secret("a short note")  # shorter than a key: ignored as redact does
