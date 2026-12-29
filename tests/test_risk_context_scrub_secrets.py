"""The risk question's text reaches the decider, which may be an outside
service, with every typed secret as its placeholder (typed_text.scrub_secrets):
a password the brain typed, a card number, in the line being judged and in
the "Recent:" lines of its context. Only the decider's copy is scrubbed: the
gate's rules, its offline check and the prefetch key read the context as it
was, so no verdict changes (the whole gate replay set gets the same answers
with every typed value remembered as a credential)."""

import asyncio
import contextlib
import re

import pytest
from brain_host import as_brain_host
from test_brain import make

import gate_replay_cases as cases
from freefall import typed_text
from freefall.commands import parse_line, quote
from freefall.elements import parse_table
from freefall.decide.fake import FakeDecider
from freefall.safety import gate as gate_mod
from freefall.safety.gate import SafetyGate

PASSWORD = "pa55word-xyz"
CARD = "4111 1111 1111 1111"  # a card number by its shape, never remembered as one


@pytest.fixture(autouse=True)
def fresh_values():
    typed_text.forget_all()
    yield
    typed_text.forget_all()


def _leaks(texts):
    return [t for t in texts if PASSWORD in t or "4111" in t]


def test_the_risk_question_never_carries_a_typed_secret(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    typed_text.remember(PASSWORD, "password")
    decider = FakeDecider({"risk": 0})
    gate = SafetyGate(decider, platform="macos")
    context = f'Task: pay the bill\nRecent: type "{PASSWORD}" (ok); type "{CARD}" (ok); press tab (ok)'

    async def run():
        for line in ("click 20 30", f'type "{PASSWORD}"', "press return"):
            await gate.assess(parse_line(line), None, context)
        gate.prefetch_risk(parse_line("click 40 50"), None, context)  # a line asked ahead
        for _, task in list(gate._early.values()):
            await task
        await gate.assess(parse_line("press return"), None, 'Task: x\nRecent: type "Neon Nights" (ok)')

    asyncio.run(run())
    texts = [c["text"] for c in decider.calls]
    # The password line itself asks by rule (KNOWN_SECRET), with no decider call.
    assert len(texts) >= 4 and _leaks(texts) == []
    assert all("[typed 12 chars: password]" in t and "[typed 19 chars: card number]" in t for t in texts[:-1])
    # Plain typed text stays: the decider still reads what was typed.
    assert 'type "Neon Nights" (ok)' in texts[-1]


def test_no_decider_text_of_a_run_carries_a_typed_password_or_card_number():
    typed_text.remember(PASSWORD, "password")
    brain, _, _, decider = make(
        [f'type "{PASSWORD}"\n', f'type "{CARD}"\n', "click 10 10\n", 'done "paid"\n'], max_turns=6
    )
    result = asyncio.run(brain.run("pay the bill"))
    assert result.status == "done"
    texts = [c["text"] for c in decider.calls]
    assert any("Recent:" in t for t in texts), "the risk check read the lines that ran"
    assert _leaks(texts) == []


def _host():
    @contextlib.contextmanager
    def host(platform):
        with pytest.MonkeyPatch.context() as mp:
            as_brain_host(mp, platform)
            yield

    return host


def _remember_replay_values():
    # Every typed value and every context word of the replay set as a
    # credential: each decider text is scrubbed. Not a password: a typed
    # password outside a password field asks by rule (KNOWN_SECRET).
    for _, _, spec in cases.replay_cases():
        for word in spec.get("kw", {}).get("context", "").split():
            typed_text.remember(word, "credential")
        cmd = parse_line(spec["text"]) if "text" in spec else None
        if isinstance(getattr(cmd, "args", None), dict) and isinstance(cmd.args.get("text"), str):
            typed_text.remember(cmd.args["text"], "credential")


def test_gate_verdicts_on_the_replay_set_do_not_change():
    plain = cases.run_replay(_host())
    typed_text.forget_all()  # each run starts from the same memory
    _remember_replay_values()
    scrubbed = cases.run_replay(_host())
    assert scrubbed.keys() == plain.keys()
    assert [k for k in plain if scrubbed[k] != plain[k]] == []


def test_gate_verdicts_match_the_gate_without_any_redaction(monkeypatch):
    # The gate as before this change (no scrub, no secret marking) against
    # this one, every value remembered as a credential. The only verdicts
    # that move: the grid's two values that a line typed toward a password
    # field or one named Password ("hunter2" with a secure target, "x y" into
    # its "Password" field) ask when typed anywhere else (KNOWN_SECRET), as a
    # password typed into a clear password field must. Never one that asked
    # before is let through.
    _remember_replay_values()
    head = cases.run_replay(_host())
    typed_text.forget_all()  # each run starts from the same memory
    _remember_replay_values()
    monkeypatch.setattr(gate_mod, "scrub_secrets", lambda text: text)
    monkeypatch.setattr(SafetyGate, "_mark_secret_typing", staticmethod(lambda cmd, targets: None))
    before = cases.run_replay(_host())
    moved = [k for k in head if head[k] != before[k]]
    assert [k for k in moved if not re.match(r'grid/type (#\d+ )?"(hunter2|x y)"/', k)] == []
    assert {(before[k], head[k]) for k in moved} <= {("allow", "confirm")}


def _risk_texts(monkeypatch, lines, context, targets=()):
    as_brain_host(monkeypatch, "macos")
    decider = FakeDecider({"risk": 0})
    gate = SafetyGate(decider, platform="macos")

    async def run():
        for line in lines:
            await gate.assess(parse_line(line), None, context, targets=list(targets))

    asyncio.run(run())
    return [c["text"] for c in decider.calls]


def test_a_password_with_an_escaped_quote_or_backslash_never_leaks(monkeypatch):
    secret = 'ab"cd\\ef-9'
    typed_text.remember(secret, "password")
    context = f"Task: sign in\nRecent: type {quote(secret)} (ok); press tab (ok)"
    texts = _risk_texts(monkeypatch, ["press return"], context)
    assert texts and all("cd" not in t and "ef-9" not in t for t in texts), texts
    assert "[typed 10 chars: password]" in texts[0]


def test_a_short_cvv_is_scrubbed_as_typed_but_a_click_keeps_its_point(monkeypatch):
    typed_text.remember("737", "payment")
    context = 'Task: pay the bill\nRecent: type "737" (ok); type 737 (ok); click 737 412 (ok)'
    texts = _risk_texts(monkeypatch, ["press return"], context)
    assert "type [typed 3 chars: payment] (ok); type [typed 3 chars: payment] (ok); click 737 412 (ok)" in texts[0]


@pytest.mark.parametrize(
    "line, targets, kind",
    [
        ('type "fresh-Secret-1"', [{"role": "AXSecureTextField"}], "password"),
        ('type "fresh-Secret-1"', [{"role": "AXTextField", "title": "Password"}], "password"),
        ('type "4111 1111 1111 1111"', [{"role": "AXTextField", "title": "Card number"}], "card number"),
        ('type "737"', [{"role": "AXTextField", "title": "CVV"}], "payment"),
        ('type "4821"', [{"role": "AXTextField", "title": "PIN"}], "credential"),
    ],
)
def test_a_value_typed_into_a_password_or_card_field_is_a_secret_on_its_own_line(monkeypatch, line, targets, kind):
    # Never typed before, so nothing marked it: the field it goes into does.
    # The line itself asks by rule (no decider call), and from then on its
    # value shows as a placeholder in every decider text and log.
    value = parse_line(line).args["text"]
    texts = _risk_texts(monkeypatch, [line], "Task: sign in and pay", targets)
    assert all(value not in t for t in texts), texts
    assert (
        typed_text.scrub_secrets(f"Recent: {line} (ok)") == f"Recent: type {typed_text.placeholder(value, kind)} (ok)"
    )


def test_a_plain_field_keeps_its_typed_text(monkeypatch):
    _risk_texts(monkeypatch, ['type "Neon Nights"'], "Task: add a film", [{"role": "AXTextField", "title": "Title"}])
    assert typed_text.scrub_secrets('type "Neon Nights" (ok)') == 'type "Neon Nights" (ok)'


def test_needs_replan_plan_so_far_carries_no_typed_secret():
    typed_text.remember(PASSWORD, "password")
    brain, _, _, _ = make([])
    brain.task = "sign in"
    brain.confirmed = [f'type "{PASSWORD}" (ok)', "press return (ok)"]
    plan = brain._plan_so_far()
    assert PASSWORD not in plan and "[typed 12 chars: password]" in plan
    brain.confirmed = []
    assert brain._plan_so_far() == "sign in"


def test_the_app_state_masks_password_card_and_code_field_values():
    els = [
        dict(n=1, role="AXTextField", title="Card number", value="4111 1111 1111 1111", x=1, y=1, w=40, h=8),
        dict(n=2, role="AXTextField", title="CVV", value="737", x=1, y=11, w=40, h=8),
        dict(n=3, role="AXTextField", title="Event title", value="Kickoff", x=1, y=21, w=40, h=8),
        dict(n=4, role="AXTextField", title="Verification code", value="991122", x=1, y=31, w=40, h=8),
    ]
    text = parse_table(dict(table="t1", frame_seq=17, frame=[128, 96], elements=els)).state_text()
    assert "4111" not in text and "737" not in text and "991122" not in text
    assert 'textfield "Card number" = [hidden]' in text and '= "Kickoff"' in text
    titled = [dict(n=1, role="AXTextField", title="Card title", value="Birthday", x=1, y=1, w=40, h=8)]
    assert '= "Birthday"' in parse_table(dict(table="t2", frame_seq=17, frame=[128, 96], elements=titled)).state_text()


@pytest.mark.parametrize("profile", [gate_mod.GATE_MAIN, gate_mod.GATE_FLOOR])
@pytest.mark.parametrize("confirmations", [True, False])
@pytest.mark.parametrize("title", ["Password", "Passwort", "Mot de passe", "Contraseña", "Senha", "Wachtwoord"])
def test_a_password_typed_into_a_clear_password_field_asks_when_typed_elsewhere(
    monkeypatch, profile, confirmations, title
):
    # A clear text field named for a password (after a show-password toggle,
    # or one a page draws) holds a real password: typed again into a page's
    # search field, it asks by rule (KNOWN_SECRET), whatever the setting.
    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(FakeDecider({"risk": 0}), confirmations=confirmations, platform="macos", profile=profile)
    first, again = parse_line('type "hunter2-x"'), parse_line('type "hunter2-x"')
    search = [{"role": "AXSearchField", "title": "Search", "context": "web page"}]

    async def run():
        await gate.assess(first, None, "Task: sign in", targets=[{"role": "AXTextField", "title": title}])
        return await gate.assess(again, None, "Task: sign in", targets=search)

    v = gate.ordered_verdict(again, asyncio.run(run()))
    assert v.action == "confirm" and gate_mod.KNOWN_SECRET in (v.reason or ""), v


def test_a_username_or_code_typed_again_elsewhere_moves_no_verdict(monkeypatch):
    # A username, email, verification code or PIN is a credential: scrubbed
    # from the decider's copy, never a reason to ask on its own.
    as_brain_host(monkeypatch, "macos")
    for title in ("Username", "Email or username", "Verification code", "PIN"):
        typed_text.forget_all()
        gate = SafetyGate(FakeDecider({"risk": 0}), confirmations=False, platform="macos")
        first, again = parse_line('type "tester-42"'), parse_line('type "tester-42"')

        async def run(gate=gate, first=first, again=again, title=title):
            await gate.assess(first, None, "Task: sign in", targets=[{"role": "AXTextField", "title": title}])
            return await gate.assess(again, None, "Task: x", targets=[{"role": "AXTextArea", "title": "Message"}])

        v = gate.ordered_verdict(again, asyncio.run(run()))
        assert gate_mod.KNOWN_SECRET not in (v.reason or ""), (title, v)
        assert typed_text.scrub_secrets('type "tester-42"') != 'type "tester-42"'
