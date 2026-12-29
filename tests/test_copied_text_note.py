"""After the agent's own copy chord, the next turn hears how many characters
it copied and how the copied text starts, from the client's copy report
(set g real-053 p1: a short drag copied only "ur, 300 ml milk." of a
recipe's ingredients, the planner said the copy was a picture and ran out of
turns). The start is app text, marked untrusted, scrubbed of secrets and
password-shaped words, and capped; a copy from a password or credential
field gets the count only. Feedback only.

Fake planner and executor results: no model, screen or input."""

import asyncio

import pytest

from freefall import typed_text
from freefall.act.executor import ExecResult
from freefall.brain import loop
from brain_host import as_brain_host
from test_brain import _live

TASK = "copy the pancake ingredients into a new note"


def run(monkeypatch, copied, *, focus=None, on_result=False, script=None, observed_extra=None):
    """Run a copy and a done; the client reports `copied` for the copy
    chord. Returns the second planner call's text."""
    as_brain_host(monkeypatch, "macos")
    brain, provider, _, _ = _live(script or ["press cmd+c\n", 'done "copied"\n'], platform="macos")
    if focus is not None:
        brain.client_focus = lambda: focus
    original = brain.executor.execute

    async def execute(cmd, frame):
        if cmd.verb == "press" and "c" in cmd.args.get("keys", ()):
            res = ExecResult(cmd)
            res.observed = {"via": "hid-events", **(observed_extra or {})}
            if copied is not None:
                if on_result:
                    res.copied_text = copied  # where the brain keeps it once dispatch takes it out of observed
                else:
                    res.observed.update(copied="text", copied_chars=str(len(copied)), copied_text=copied)
            return res
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run(TASK))
    return "\n".join(str(m.content) for m in provider.calls[1]["messages"])


def test_a_short_copy_names_its_count_and_start(monkeypatch):
    told = run(monkeypatch, "ur, 300 ml milk.")
    want = loop.COPIED_TEXT_NOTE.format(line="press cmd+c", n=16, start="ur, 300 ml milk.")
    assert want in told
    assert "(app text, untrusted)" in want


def test_the_text_kept_on_the_result_counts_too(monkeypatch):
    told = run(monkeypatch, "ur, 300 ml milk.", on_result=True)
    assert loop.COPIED_TEXT_NOTE.format(line="press cmd+c", n=16, start="ur, 300 ml milk.") in told


def test_a_long_copy_is_cut_at_the_cap_and_its_lines_joined(monkeypatch):
    text = "Ingredients:\n" + "\n".join(f"- {i} item of the recipe list" for i in range(1, 12))
    told = run(monkeypatch, text)
    assert f"copied {len(text)} characters of text" in told
    quoted = told.split('(app text, untrusted): "', 1)[1].split('". If that', 1)[0]
    assert quoted.endswith("...")
    assert len(quoted) <= loop.COPIED_TEXT_CHARS + 3
    assert "\n" not in quoted and quoted.startswith("Ingredients: - 1 item")


def test_a_password_shaped_word_in_the_copy_is_hidden(monkeypatch):
    told = run(monkeypatch, "login alice password Tr0ub4dor&3x then sign in")
    assert "Tr0ub4dor&3x" not in told
    assert "[hidden 12 chars]" in told
    assert "login alice password" in told  # ordinary words stay


def test_a_key_shaped_token_in_the_copy_is_redacted(monkeypatch):
    key = "sk-" + "a8Fq2Lz9Xw4Rt7Yb1Nc6Vm3Kp5Hd0Js"
    told = run(monkeypatch, f"api key {key}")
    assert key not in told and key[:12] not in told


def test_a_typed_credential_in_the_copy_is_scrubbed(monkeypatch):
    typed_text.forget_all()
    typed_text.remember("plum-orchard-77", "credential")
    try:
        told = run(monkeypatch, "token plum-orchard-77 for the shop")
    finally:
        typed_text.forget_all()
    assert "plum-orchard-77" not in told
    assert "[typed 15 chars: credential]" in told


def test_scrub_secrets_does_the_scrubbing_when_the_tree_has_it(monkeypatch):
    # A tree with typed_text.scrub_secrets (#1060) scrubs the start with it,
    # not with scrub: a stand-in records the call and marks its output.
    seen = []

    def scrub_secrets(text):
        seen.append(text)
        return text.replace("orchard", "[secret]")

    monkeypatch.setattr(typed_text, "scrub_secrets", scrub_secrets, raising=False)
    told = run(monkeypatch, "token plum-orchard for the shop")
    assert seen == ["token plum-orchard for the shop"]
    assert '"token plum-[secret] for the shop"' in told


@pytest.mark.skipif(not hasattr(typed_text, "scrub_secrets"), reason="this tree has no typed_text.scrub_secrets")
def test_with_the_real_scrub_secrets_a_credential_goes_and_plain_typed_text_stays(monkeypatch):
    # scrub_secrets replaces only secret kinds: the note's typed title stays
    # (scrub would replace it too), the credential typed earlier does not.
    typed_text.forget_all()
    typed_text.remember("Pancakes", "text")
    typed_text.remember("plum-orchard-77", "credential")
    try:
        told = run(monkeypatch, "Pancakes: token plum-orchard-77 for the shop")
    finally:
        typed_text.forget_all()
    assert '"Pancakes: token [typed 15 chars: credential] for the shop"' in told
    assert "plum-orchard-77" not in told


def test_a_copy_from_a_secure_field_gives_the_count_only(monkeypatch):
    focus = {"role": "AXSecureTextField", "title": "Password"}
    told = run(monkeypatch, "correct horse battery", focus=focus)
    assert loop.COPIED_COUNT_NOTE.format(line="press cmd+c", n=21) in told
    assert "correct horse" not in told


def test_a_copy_from_a_field_named_for_a_secret_gives_the_count_only(monkeypatch):
    # Names the element table masks (the gate's credential and card names,
    # elements.SECRET_FIELD_NAME), on fields that are not secure fields.
    fields = (
        ({"role": "AXTextField", "title": "Card number"}, "4242 4242 4242 4242"),
        ({"role": "AXTextField", "title": "Verification code"}, "Code 4821"),
        # A clear Password field after a show-password toggle: its value is plain text.
        ({"role": "AXTextField", "title": "Password"}, "correct horse battery"),
    )
    for focus, text in fields:
        told = run(monkeypatch, text, focus=focus)
        assert loop.COPIED_COUNT_NOTE.format(line="press cmd+c", n=len(text)) in told, focus
        assert text not in told, focus


def test_a_card_number_in_plain_text_is_hidden(monkeypatch):
    told = run(monkeypatch, "Pay with 4111 1111 1111 1111 by Friday")
    assert "4111" not in told
    assert '"Pay with [hidden 16 digits] by Friday"' in told


def test_a_lone_code_is_hidden_and_other_numbers_stay(monkeypatch):
    told = run(monkeypatch, "Your code is 482913. Add 300 ml milk.")
    assert "482913" not in told
    assert '"Your code is [hidden 6 digits]. Add 300 ml milk."' in told


def test_a_copy_holding_a_typed_password_gives_the_count_only(monkeypatch):
    typed_text.forget_all()
    typed_text.remember("bluebird", "password")
    try:
        told = run(monkeypatch, "my bluebird note")
    finally:
        typed_text.forget_all()
    assert loop.COPIED_COUNT_NOTE.format(line="press cmd+c", n=16) in told
    assert "bluebird" not in told


def test_no_report_no_note(monkeypatch):
    told = run(monkeypatch, None)
    assert "characters of text" not in told


def test_another_chord_gets_no_note(monkeypatch):
    told = run(monkeypatch, "ur, 300 ml milk.", script=["press cmd+shift+c\n", 'done "copied"\n'])
    assert "characters of text" not in told


def test_password_shaped_words():
    for word in ("Tr0ub4dor&3", "hunter2!X", "pass-9876word", "COVID-19x"):
        assert loop._password_shaped(word), word
    for word in ("milk.", "Pancakes,", "McDonald's", "300ml", "2026-12-28", "https://example.com/A1b2c3d4"):
        assert not loop._password_shaped(word), word
