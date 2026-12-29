"""Focus read on demand (capability ax.focus).

Right after a click, Cmd+L or Cmd+T the client's passive focus report does
not count yet (FOCUS_REPORT_LAG_S), so a `type` or `press return` that
follows asked "the focused element is unknown". A client with `ax.focus`
now answers an `ax.query` with `focus` and `after_cmd`: the focused element
of the app keys go to, read after that command finished. The gate judges
the line on that focus and app, as if a fresh report had named it.

Fail closed both ways: an old client (no capability) is never asked and asks
as before; no answer, an answer for another command, one read in another
app, a password field, a terminal or a focused Send button all still ask.
The client side is ClientSessionFocusReadTests.swift.
"""

import asyncio
import json

import pytest

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import BREAK_UNREAD, REPORTED_FOCUS, UNKNOWN_FOCUS, SafetyGate, Verdict
from freefall.server.dispatch import _focus_read_refused

from brain_host import as_brain_host
from test_background_recovery import planner
from test_protocol_spec import errors
from test_server import client, send

SAFARI = "com.apple.Safari"
ADDRESS = dict(role="AXTextField", title="Address and search bar")
NO_ANSWER = object()  # the client never answers the read


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def answer(q, focus=ADDRESS, bundle=SAFARI, keys=SAFARI, after=None, **extra):
    return dict(focus, after_cmd=after or q["after_cmd"], bundle=bundle, keys_bundle=keys, **extra)


async def mac_client(ws, read, queries):
    """Answer like the Mac client until the brain sends a line or asks:
    `read(query)` is the `focus` answer to an ax.query with `focus` (None:
    an answer without one, NO_ANSWER: no answer at all)."""
    async with asyncio.timeout(5):
        while True:
            event = json.loads(await ws.recv())
            kind, d = event["type"], event["data"]
            if kind == "ax.query" and d.get("focus"):
                queries.append(d)
                got = read(d) if read else None
                if got is NO_ANSWER:
                    continue
                reply = dict(query_id=d["query_id"], app=None, elements=[])
                if got is not None:
                    reply["focus"] = got
                env = {"type": "ax.result", "id": "evt_x", "session": event["session"], "ts": 0.1, "data": reply}
                assert not errors(env), errors(env)
                await send(ws, "ax.result", **reply)
            elif kind in ("computer.commands", "confirm.request"):
                return kind, d


def run(monkeypatch, read, caps=("ax.query", "focus.bundle", "ax.focus"), lines=None, items=None):
    """A Drive session on a Mac client with `caps`; the planner writes
    `lines` (click, type, Return). Returns (lines sent, asks, focus queries)."""
    lines = lines or ["click 50 40", 'type "Geo News"', "press return"]
    planner(monkeypatch, [lines, ['done "x"']], [])
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)
    monkeypatch.setattr("freefall.brain.loop.Brain._unnamed_point", lambda self, cmd: "")
    sent, asked, queries = [], [], []

    async def go():
        async with client("drive", platform="macos", drive_consent=True, capabilities=list(caps)) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            web = dict(role="AXWebArea", title="YouTube")
            await send(
                ws,
                "client.state",
                held=[],
                frontmost_app="Safari",
                frontmost_bundle=SAFARI,
                keys_bundle=SAFARI,
                ax_focus=dict(web, bundle=SAFARI),
            )
            await send(ws, "input.text.append", text="search YouTube for Geo News")
            while len(sent) < len(lines):
                kind, d = await mac_client(ws, read, queries)
                if kind == "confirm.request":
                    asked.append(d)
                    await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=False)
                    return
                c = d["cmds"][0]
                sent.append(c["line"])
                if items is not None:
                    items.append(c)
                await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                # The passive report that follows a command, as the Mac client
                # sends it: read right after the command, so it counts only
                # FOCUS_REPORT_LAG_S later and the next line reads on demand.
                await send(
                    ws,
                    "client.state",
                    held=[],
                    frontmost_app="Safari",
                    frontmost_bundle=SAFARI,
                    keys_bundle=SAFARI,
                    ax_focus=dict(web, bundle=SAFARI, after_cmd=c["cmd_id"]),
                )

    asyncio.run(go())
    return sent, asked, queries


def test_a_read_text_field_lets_typing_and_return_after_a_click_run(monkeypatch):
    sent, asked, queries = run(monkeypatch, answer)
    assert sent == ["click 50 40", 'type "Geo News"', "press return"] and not asked
    # Each read names the line that ran just before it.
    assert [q["after_cmd"] for q in queries] == ["c_000000000001", "c_000000000002"]


def test_an_old_client_is_never_asked_and_still_asks(monkeypatch):
    sent, asked, queries = run(monkeypatch, answer, caps=("ax.query", "focus.bundle"))
    assert not queries and sent == ["click 50 40"]
    assert UNKNOWN_FOCUS in json.dumps(asked)


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(lambda q: None, id="no-focus-in-answer"),
        pytest.param(lambda q: NO_ANSWER, id="timeout"),
        pytest.param(lambda q: answer(q, after="c_000000000000"), id="older-command"),
        pytest.param(lambda q: answer(q, after="c_999999999999"), id="unsent-command"),
        pytest.param(lambda q: answer(q, bundle="com.apple.Notes"), id="read-in-another-app"),
        pytest.param(lambda q: answer(q, keys="com.tinyspeck.slackmacgap"), id="keys-go-elsewhere"),
        pytest.param(lambda q: {**answer(q), "bundle": ""}, id="no-bundle"),
        pytest.param(lambda q: answer(q, focus=dict(role="", title="x")), id="no-role"),
    ],
)
def test_a_read_that_does_not_count_keeps_the_ask(monkeypatch, read):
    sent, asked, queries = run(monkeypatch, read)
    assert sent == ["click 50 40"] and queries
    assert UNKNOWN_FOCUS in json.dumps(asked)


def test_a_read_with_no_answer_is_asked_once_more(monkeypatch):
    """real-116: right after text was typed into Safari's Find banner, the
    client's read had no answer at 0.45 s and the Return asked. The brain now
    asks once more about the same line, and a read that answers then counts;
    a late answer or an empty one the first time costs no ask."""
    for first in (NO_ANSWER, None):
        calls = []

        def read(q, first=first, calls=calls):
            calls.append(q["after_cmd"])
            return first if len(calls) % 2 == 1 else answer(q)

        sent, asked, queries = run(monkeypatch, read)
        assert sent == ["click 50 40", 'type "Geo News"', "press return"] and not asked, (first, asked)
        # Two asks per line, both about the line that ran just before it.
        assert [q["after_cmd"] for q in queries] == ["c_000000000001"] * 2 + ["c_000000000002"] * 2


def test_no_answer_to_either_read_still_asks_within_the_limit(monkeypatch):
    import time

    from freefall.server.dispatch import FOCUS_READ_LIMIT_S

    t0 = time.monotonic()
    sent, asked, queries = run(monkeypatch, lambda q: NO_ANSWER)
    took = time.monotonic() - t0
    assert sent == ["click 50 40"] and UNKNOWN_FOCUS in json.dumps(asked)
    assert [q["after_cmd"] for q in queries] == ["c_000000000001"] * 2  # one more ask, never a third
    assert took < FOCUS_READ_LIMIT_S + 3.0  # bounded (the session around it takes the rest)


def test_a_password_field_still_asks(monkeypatch):
    pw = dict(role="AXSecureTextField", title="Password")
    sent, asked, _ = run(monkeypatch, lambda q: answer(q, focus=pw, secure=True))
    assert sent == ["click 50 40"] and asked
    assert UNKNOWN_FOCUS not in json.dumps(asked)  # asked for the password field itself


def test_a_secure_flag_wins_over_the_role_the_client_named(monkeypatch):
    sent, asked, _ = run(monkeypatch, lambda q: answer(q, secure=True))
    assert sent == ["click 50 40"] and asked


def test_return_into_a_terminal_still_asks(monkeypatch):
    term = dict(role="AXTextArea", title="shell")
    lines = ["click 50 40", "press return"]
    read = lambda q: answer(q, focus=term, bundle="com.apple.Terminal", keys="com.apple.Terminal")  # noqa: E731
    sent, asked, _ = run(monkeypatch, read, lines=lines)
    assert sent == ["click 50 40"] and asked and UNKNOWN_FOCUS not in json.dumps(asked)


def test_return_on_a_focused_send_button_still_asks(monkeypatch):
    lines = ["click 50 40", "press return"]
    sent, asked, _ = run(monkeypatch, lambda q: answer(q, focus=dict(role="AXButton", title="Send")), lines=lines)
    assert sent == ["click 50 40"] and asked


def test_return_in_a_chat_composer_still_asks(monkeypatch):
    lines = ["click 50 40", "press return"]
    composer = dict(role="AXTextArea", title="Message")
    read = lambda q: answer(q, focus=composer, bundle="com.apple.MobileSMS", keys="com.apple.MobileSMS")  # noqa: E731
    sent, asked, _ = run(monkeypatch, read, lines=lines)
    assert sent == ["click 50 40"] and "may send" in json.dumps(asked)


def test_a_dialog_around_the_focus_is_judged(monkeypatch):
    lines = ["click 50 40", "press return"]
    delete = dict(role="AXButton", title="Delete", context="Delete “Report 12”? This cannot be undone.")
    sent, asked, _ = run(monkeypatch, lambda q: answer(q, focus=delete), lines=lines)
    assert sent == ["click 50 40"] and asked


# ------------------------------------------------------------------ gate unit
def gate(risk=0.0):
    return SafetyGate(FakeDecider({"risk": risk}), platform="macos")


def recheck(g, line, v, read, app=SAFARI, **plan):
    return asyncio.run(g.with_read_focus(parse_line(line), v, read, app, None, "Task: search", **plan))


UNKNOWN = Verdict("confirm", UNKNOWN_FOCUS, 0.0)
FORCED = Verdict("confirm", f"always asks: {UNKNOWN_FOCUS}", 0.0, force=True)


def test_only_unknown_focus_asks_are_rechecked():
    g = gate()
    for v in (Verdict("confirm", "risk 0.90 >= 0.6", 0.9), Verdict("deny", "x"), Verdict("allow")):
        assert recheck(g, "press return", v, ADDRESS) is v
    assert recheck(g, "press return", UNKNOWN, None) is UNKNOWN
    assert recheck(g, "press return", FORCED, ADDRESS).action == "allow"


def test_an_allow_without_a_score_stands_as_the_gate_gave_it(monkeypatch):
    # The floor profile (and the fast path) allow with no decider score: the
    # recheck takes that allow, as a fresh report would get it (found on
    # a test Mac, 28 Dec: Finder rename asked on the floor branch because the
    # recheck wanted a score). A deny or confirm from the gate still stands.
    g = gate()
    for again in (Verdict("allow", "floor profile: not a send", None), Verdict("allow", "fast path: x", fast=True)):

        async def assess(*a, again=again, **kw):
            return again

        monkeypatch.setattr(g, "assess", assess)
        out = recheck(g, "press return", FORCED, ADDRESS)
        assert out.action == "allow" and out.reason == again.reason
    for again in (Verdict("confirm", "always asks: credentials", force=True), Verdict("deny", "x")):

        async def assess(*a, again=again, **kw):
            return again

        monkeypatch.setattr(g, "assess", assess)
        assert recheck(g, "press return", UNKNOWN, ADDRESS).action == again.action


def test_which_asks_count_as_unknown_focus():
    asks = SafetyGate.asks_for_unknown_focus
    assert asks(UNKNOWN) and asks(FORCED)
    assert asks(Verdict("confirm", f'{UNKNOWN_FOCUS}, and button "Send" on the screen may have it'))
    assert asks(Verdict("confirm", f'always asks: {UNKNOWN_FOCUS}, and button "Pay" on the screen may have it'))
    # Not focus asks: a task that sends, deletes, buys, pays or signs in
    # keeps its ask for a line nobody can name; credentials; any allow.
    for v in (
        Verdict(
            "confirm", "nothing names what this line lands on, and the task sends, deletes, buys, pays or signs in"
        ),
        Verdict("confirm", "always asks: credentials (password field)"),
        Verdict("confirm", f"{UNKNOWN_FOCUS} in a terminal"),
        Verdict("allow", UNKNOWN_FOCUS),
        Verdict("deny", UNKNOWN_FOCUS),
    ):
        assert not asks(v), v


@pytest.mark.parametrize("line", ["press return", "press space", 'type "Geo News"', 'type "Geo News\\n"'])
@pytest.mark.parametrize("risk", [0.0, 0.95])
@pytest.mark.parametrize(
    "focus",
    [
        ADDRESS,
        dict(role="AXButton", title="Send"),
        dict(role="AXTextArea", title="Message"),
        dict(role="AXButton", title="OK"),
    ],
)
def test_the_recheck_never_asks_less_than_a_fresh_report(line, risk, focus):
    # The on-demand read stands in for a report that counted: the gate's
    # own verdict with that focus as target and focus is the floor.
    g = gate(risk)
    fresh = asyncio.run(g.assess(parse_line(line), None, "Task: search", targets=[focus], focus=[focus], app=SAFARI))
    v = recheck(g, line, UNKNOWN, focus, focus=[])
    order = {"allow": 0, "confirm": 1, "deny": 2}
    assert order[v.action] >= order[fresh.action]


def test_tab_then_space_is_not_rechecked():
    assert recheck(gate(), 'type "a\tb c"', UNKNOWN, ADDRESS) is UNKNOWN


def test_a_card_field_read_on_demand_still_asks():
    card = dict(role="AXTextField", title="Card number")
    assert recheck(gate(), 'type "4111 1111"', UNKNOWN, card).action == "confirm"


def test_refusal_reasons():
    sent = "c_000000000003"
    ok = dict(ADDRESS, after_cmd=sent, bundle=SAFARI, keys_bundle=SAFARI)
    assert _focus_read_refused(ok, sent) == ""
    assert _focus_read_refused(None, sent) == "no answer"
    assert _focus_read_refused({**ok, "after_cmd": "c_000000000002"}, sent) == "another command"
    assert _focus_read_refused({**ok, "keys_bundle": "com.apple.Notes"}, sent) == "read in another app"
    assert _focus_read_refused({**ok, "keys_bundle": None}, sent) == "read in another app"


# ------------------------------------------------- the key-post focus check
def test_a_line_judged_on_a_read_carries_the_read_focus_for_the_key_post_check(monkeypatch):
    items = []
    sent, asked, _ = run(monkeypatch, answer, items=items)
    assert sent == ["click 50 40", 'type "Geo News"', "press return"] and not asked
    assert "expect_focus" not in items[0]  # the click was judged on its own target
    for it in items[1:]:
        assert it["expect_focus"] == {"role": "AXTextField", "title": "Address and search bar"}, it


def test_no_read_means_no_expected_focus(monkeypatch):
    # An old client asks as before and its lines carry nothing new.
    items = []
    lines = ["click 50 40", "wait 10"]
    run(monkeypatch, answer, caps=("ax.query", "focus.bundle"), lines=lines, items=items)
    assert items and all("expect_focus" not in it for it in items)


# ------------------------------------------------------- line break + more
# Case real-235: `type` of a line with a line break and more after cmd+n in
# Notes asked BREAK_UNREAD ("the text presses Enter in a single-line or
# unknown field ..."), and the focus read was not used for it. It is now, but
# only for a native text area in a document app: Enter sends in web chat and
# comment boxes and in messaging apps, so those keep asking whatever the read.
BREAK = Verdict("confirm", f"always asks: {BREAK_UNREAD}", 0.0, force=True)
NOTES = "com.apple.Notes"
NOTE_BODY = dict(role="AXTextArea", title="")
# As the loop passes a read for a text line (_with_read_focus marks it a fresh report).
NOTE_READ = {**NOTE_BODY, REPORTED_FOCUS: True}
GROCERIES = 'type "Groceries\\nmilk\\nbread"'


def test_a_line_break_into_a_notes_text_area_is_answered_by_the_read():
    out = recheck(gate(), GROCERIES, BREAK, NOTE_READ, NOTES)
    assert out.action == "allow", out.reason
    assert SafetyGate.asks_for_unknown_focus(BREAK)


def test_a_line_break_keeps_asking_in_web_chat_and_single_line_fields():
    g = gate()
    for read, app in (
        (NOTE_BODY, "com.google.Chrome"),  # a web page's textarea (comment or chat box)
        (NOTE_BODY, SAFARI),
        (NOTE_BODY, "com.apple.MobileSMS"),  # Messages: Enter sends
        (NOTE_BODY, "com.tinyspeck.slackmacgap"),
        (NOTE_BODY, "com.apple.mail"),
        (dict(role="AXTextField", title="Title"), NOTES),  # single-line
        (dict(role="AXComboBox", title="Search"), NOTES),
        (dict(role="AXSearchField", title="Search"), NOTES),
        (dict(role="AXWebArea", title="message body"), NOTES),
        (dict(role="AXSecureTextField", title=""), NOTES),
        (dict(role="AXTextArea", title="Message", dialog="Chat"), NOTES),  # chat-like around it
    ):
        assert recheck(g, GROCERIES, BREAK, {**read, REPORTED_FOCUS: True}, app) is BREAK, (read, app)
    assert recheck(g, GROCERIES, BREAK, None, NOTES) is BREAK  # no read
    assert recheck(g, GROCERIES, BREAK, {"role": ""}, NOTES) is BREAK  # unreadable
