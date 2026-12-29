"""Drive mode verifies keyboard focus before typing (app InputFocus.swift).

The client reports the text input it verified in the ack's observed
(focus_role, focus_name, focus_editable). The brain uses that only to drop
the "focused element is unknown" floor; risk scores, the name floor and
password fields still ask as before.
"""

import asyncio
import json

import pytest

from freefall.brain.loop import verified_focus
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import UNKNOWN_FOCUS, SafetyGate, Verdict
from freefall.brain.loop import STEPPED_FOCUS, without_text_field_advice
from freefall.server.dispatch import STEPPED_FOCUS_HINT, recoverable

from brain_host import as_brain_host

SEARCH = {"focus_role": "AXTextField", "focus_name": "Search", "focus_editable": "true", "focus_verified": "true"}


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def gate(risk=0):
    return SafetyGate(FakeDecider({"risk": risk}), platform="macos")


# The front app these checks run in: one that runs no shell line, where a
# Return with unknown focus asks by the confirmations setting and a verified
# field can lift that ask. With no known front app, or a terminal or an IDE in
# front, it always asks (test_a_forced_unseen_submit_ask_is_returned_unchanged).
BROWSER = "com.apple.Safari"


def assess(g, line, app=BROWSER):
    return asyncio.run(g.assess(parse_line(line), None, "Task: search YouTube for Geo News", app=app))


def verify(g, cmd, v, focus, **plan):
    """with_verified_focus with the first assessment's keywords (held, app;
    app is BROWSER unless named)."""
    plan.setdefault("app", BROWSER)
    return asyncio.run(g.with_verified_focus(cmd, v, focus, None, "Task: search YouTube for Geo News", **plan))


def test_verified_focus_reads_only_editable_non_secure_inputs():
    assert verified_focus(SEARCH) == {"role": "AXTextField", "title": "Search"}
    assert verified_focus({**SEARCH, "focus_editable": "false"}) is None
    assert verified_focus({**SEARCH, "focus_secure": "true"}) is None
    assert verified_focus({"via": "hid-events"}) is None
    assert verified_focus(None) is None
    assert verified_focus({**SEARCH, "focus_role": "x" * 65}) is None
    assert verified_focus({**SEARCH, "focus_name": "n" * 200})["title"] == "n" * 80


def test_unknown_focus_still_asks_without_a_verified_field():
    for line in ("press return", 'type "Geo News"'):
        v = assess(gate(), line)
        assert v.action == "confirm" and v.reason == UNKNOWN_FOCUS


def test_verified_search_field_drops_only_the_unknown_floor():
    g = gate()
    search = verified_focus({**SEARCH, "focus_role": "AXSearchField"})
    for line in ("press return", 'type "Geo News"'):
        cmd = parse_line(line)
        v = verify(g, cmd, assess(g, line), search)
        assert v.action == "allow" and v.reason.startswith("focus verified")
    # Typing into a plain text field: no Return, so the field's kind does not matter.
    v = verify(g, parse_line('type "Geo News"'), assess(g, 'type "Geo News"'), verified_focus(SEARCH))
    assert v.action == "allow"


def test_return_into_a_verified_field_where_it_may_send_still_asks():
    # Found in review: a verified chat composer is no reason
    # to let Return run. It asks as a known focus does in assess().
    g = gate()
    message = verified_focus({**SEARCH, "focus_role": "AXTextArea", "focus_name": "Message"})
    for line in ("press return", "press cmd+return", "press shift+return", "hold return"):
        cmd = parse_line(line)
        v = verify(g, cmd, assess(g, line), message)
        assert v.action == "confirm", (line, v.reason)
    v = verify(g, parse_line("press return"), assess(g, "press return"), message)
    assert v.reason == 'the focused element is textarea "Message", where Return may send'
    # Held Cmd from an earlier line makes it Cmd+Return: still asks.
    v = verify(g, parse_line("press return"), assess(g, "press return"), message, held={"cmd"})
    assert v.action == "confirm"
    # A plain text field (a form field named "Search" is not a search field) asks too.
    v = verify(g, parse_line("press return"), assess(g, "press return"), verified_focus(SEARCH))
    assert v.action == "confirm" and v.reason.endswith("where Return may send")
    # A text area in a document app the client named starts a new line.
    note = verified_focus({**SEARCH, "focus_role": "AXTextArea", "focus_name": "Note body"})
    v = verify(g, parse_line("press return"), assess(g, "press return"), note, app="com.apple.Notes")
    assert v.action == "allow"
    # ... but not in an app that is no editor, nor with Cmd+Return.
    assert verify(g, parse_line("press return"), assess(g, "press return"), note).action == "confirm"
    v = verify(g, parse_line("press cmd+return"), assess(g, "press cmd+return"), note, app="com.apple.Notes")
    assert v.action == "confirm"


def test_control_m_j_and_o_into_a_verified_field_where_return_may_send_still_ask():
    # Control+M, J and O submit like Return: with the focus unknown they ask
    # (UNKNOWN_FOCUS), and a verified chat composer keeps them asking, also
    # with Control held from an earlier line and in an editor app's text area
    # (a chord is never a plain Return).
    g = gate()
    message = verified_focus({**SEARCH, "focus_role": "AXTextArea", "focus_name": "Message"})
    note = verified_focus({**SEARCH, "focus_role": "AXTextArea", "focus_name": "Note body"})
    for line in ("press control+m", "press control+j", "press control+o"):
        first = assess(g, line)
        assert first.action == "confirm" and first.reason == UNKNOWN_FOCUS, (line, first.reason)
        v = verify(g, parse_line(line), first, message)
        assert v.action == "confirm" and v.reason.endswith("where Return may send"), (line, v.reason)
        v = verify(g, parse_line(line), first, note, app="com.apple.Notes")
        assert v.action == "confirm", (line, v.reason)
    cmd = parse_line("press m")
    first = asyncio.run(g.assess(cmd, None, "Task: search YouTube for Geo News", held={"control"}, app=BROWSER))
    assert first.action == "confirm" and first.reason == UNKNOWN_FOCUS, first.reason
    v = verify(g, cmd, first, message, held={"control"})
    assert v.action == "confirm" and v.reason.endswith("where Return may send"), v.reason
    # A single-line search field only searches on Return, and so on Control+M.
    search = verified_focus({**SEARCH, "focus_role": "AXSearchField"})
    v = verify(g, parse_line("press control+m"), assess(g, "press control+m"), search)
    assert v.action == "allow", v.reason


def test_a_forced_unseen_submit_ask_is_returned_unchanged():
    # A Return (or Control+M) with nothing naming the focus, in no known
    # front app or one that may run a shell line, asks whatever the
    # confirmations setting (SafetyGate._submits_unseen, force). A verified
    # field does not lift it: the same verdict comes back, same reason text.
    g = gate()
    search = verified_focus({**SEARCH, "focus_role": "AXSearchField"})
    for app in (None, "com.apple.Terminal", "com.microsoft.VSCode"):
        for line in ("press return", "press control+m"):
            cmd = parse_line(line)
            first = asyncio.run(g.assess(cmd, None, "Task: search YouTube for Geo News", app=app))
            assert first.action == "confirm" and first.force, (app, line, first)
            assert first.reason == UNKNOWN_FOCUS, (app, line, first.reason)
            assert verify(g, cmd, first, search, app=app) is first, (app, line)
    # In a known front app that runs no shell line the ask is not forced, and
    # the verified search field lifts it as before.
    cmd = parse_line("press return")
    first = asyncio.run(g.assess(cmd, None, "Task: search YouTube for Geo News", app="com.apple.Safari"))
    assert first.action == "confirm" and not first.force and first.reason == UNKNOWN_FOCUS, first
    assert verify(g, cmd, first, search, app="com.apple.Safari").action == "allow"


def test_risky_field_name_still_asks():
    g = gate()
    send = verified_focus({**SEARCH, "focus_name": "Send message"})
    v = verify(g, parse_line("press return"), assess(g, "press return"), send)
    assert v.action == "confirm" and v.reason.startswith("target is")


def test_high_risk_still_asks_with_a_verified_field():
    g = gate(risk=4)
    v0 = assess(g, "press return")
    assert v0.action == "confirm" and v0.reason != UNKNOWN_FOCUS
    assert verify(g, parse_line("press return"), v0, verified_focus(SEARCH)) is v0


def test_other_verdicts_are_unchanged():
    g = gate()
    focus = verified_focus(SEARCH)
    for v in (Verdict("deny", "rule"), Verdict("allow"), Verdict("confirm", "no usable risk score: x")):
        assert verify(g, parse_line("press return"), v, focus) is v
    unknown = Verdict("confirm", UNKNOWN_FOCUS, 0.0, 0.0, "fake")
    assert verify(g, parse_line("press return"), unknown, None) is unknown
    # Tab then a space presses whatever took focus after the Tab: still asks.
    tab = parse_line('type "a\tb c"')
    assert verify(g, tab, unknown, focus) is unknown
    # A forced ask (#915: a submit the brain did not see) keeps its force.
    forced = Verdict("confirm", UNKNOWN_FOCUS, 0.0, 0.0, "fake", force=True)
    assert verify(g, parse_line("press return"), forced, focus) is forced


# -------------------------------------- a verified field is a known focus
# Found in review: the verified field is assessed as a known focus, so
# the always-ask fields (card, sign-in), the focused-button floor and the
# higher risk still apply, as on main with the field known.

CARD = {"role": "AXTextField", "title": "Card number"}
EMAIL = {"role": "AXTextField", "title": "Username or email"}  # a sign-in field by its own name
SIGN_IN = [EMAIL, {"role": "AXSecureTextField", "title": "Password"}, {"role": "AXButton", "title": "Sign in"}]


def test_a_verified_card_number_field_still_asks():
    g = gate()  # confirmations on
    for line in ('type "4111 1111 1111 1111"', "press return"):
        first = assess(g, line)
        assert first.action == "confirm" and first.reason == UNKNOWN_FOCUS, line
        v = verify(g, parse_line(line), first, CARD)
        assert v.action == "confirm" and v.reason.startswith("always asks: payment") and v.force, (line, v)


def test_a_verified_sign_in_email_field_still_asks():
    g = gate()
    for line in ("press return", "hold return"):
        first = assess(g, line)
        assert first.action == "confirm" and first.reason == UNKNOWN_FOCUS, line
        v = verify(g, parse_line(line), first, EMAIL, screen=SIGN_IN)
        assert v.action == "confirm" and v.reason.startswith("always asks: credentials") and v.force, (line, v)


def test_the_check_with_the_field_known_gets_the_same_keywords_and_keeps_the_higher_risk():
    g = gate()
    focus = verified_focus(SEARCH)
    seen = []

    async def known(cmd, frame, context, **kw):
        seen.append((context, kw))
        return Verdict("allow", "", 0.3, 0.0, "fake")

    g.assess = known
    first = Verdict("confirm", UNKNOWN_FOCUS, 0.1, 0.0, "fake")
    v = verify(g, parse_line('type "Geo News"'), first, focus, held={"shift"}, app="com.apple.Safari")
    assert v.action == "allow" and v.risk == 0.3
    context, kw = seen[0]
    assert context == "Task: search YouTube for Geo News"
    assert kw["targets"] == [focus] and kw["held"] == {"shift"} and kw["app"] == "com.apple.Safari"


def test_input_not_focused_is_recoverable_in_drive_only_that_one():
    assert recoverable("input_not_focused: nothing has keyboard focus", "drive")
    assert recoverable("typed_text_not_seen: x", "drive") is None  # keys went out: stop
    assert recoverable("no_target_app", "drive") is None
    assert recoverable("no_target_app", "background")


# ------------------------------------------- the text must land (public #1368)
# When the text does not land, the line stops and the model is told;
# nothing is ever typed into whatever field happens to have focus. The client side (Swift
# InputFocusTests) never posts a key without a verified text field. These
# tests are the brain side, in Drive mode (unit tests only: Drive is never run
# against a real app here).

from freefall.server.dispatch import refusal_reason  # noqa: E402
from test_background_recovery import planner  # noqa: E402
from test_server import client, send, until  # noqa: E402

NOT_FOCUSED = (
    'input_not_focused: keyboard focus is in textfield "Address and search bar", not the text field at the point '
    "clicked, even after clicking it again; nothing was typed. Click inside the text field itself (or use type #N), "
    "then type again"
)


async def safari_in_front(ws, after=None, focus=None):
    """The client's report: Safari in front, read before the task (its page
    focused) or after the line `after` ran (the field in `focus`, an ack's
    observed keys). Without one the front app is unknown and a Return always
    asks; once the client reports, keys after a click wait for its next one."""
    ax = dict(role="AXWebArea", title="YouTube")
    if after is not None:
        ax = dict(role=focus["focus_role"], title=focus["focus_name"], after_cmd=after["cmd_id"])
    await send(ws, "client.state", held=[], frontmost_app="Safari", frontmost_bundle=BROWSER, ax_focus=ax)


@pytest.fixture
def app_stays_in_front(monkeypatch):
    """For a test about the verified field, not about a line moving keys to
    another app: every planned line keeps the app the turn began in. In Drive
    with the whole screen shared a click on no table element or a shortcut
    may bring another app forward, and then a Return later in the turn always
    asks (test_return_after_a_click_in_the_same_turn_asks_with_the_app_unknown)."""
    monkeypatch.setattr("freefall.brain.loop.keeps_app", lambda *a, **k: True)


async def result(ws, c, ok=True, error="", observed=None):
    await send(
        ws,
        "computer.command.results",
        results=[dict(cmd_id=c["cmd_id"], at=1, ok=ok, error=error, observed=observed or {})],
    )


def run_drive(monkeypatch, turns, script, before=None, cfg=None):
    """A Drive session; `script(ws, s)` answers the client side, after
    `before(ws)` (a report sent before the task) if given."""
    seen = []
    planner(monkeypatch, turns, seen)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)

    async def go():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            for k, v in (cfg or {}).items():
                setattr(s.cfg, k, v)
            if before is not None:
                await before(ws)
            await send(ws, "input.text.append", text="search YouTube for Geo News")
            return await script(ws, s)

    return asyncio.run(go()), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_text_that_was_not_typed_stops_the_line_and_the_model_is_told(monkeypatch):
    sent = []

    async def script(ws, s):
        click = (await until(ws, "computer.commands"))["cmds"][0]
        sent.append(click["line"])
        await result(ws, click, observed=SEARCH)  # the click focused a search field
        typed = (await until(ws, "computer.commands"))["cmds"][0]
        sent.append(typed["line"])
        await result(ws, typed, ok=False, error=NOT_FOCUSED)  # nothing was typed
        nxt = (await until(ws, "computer.commands"))["cmds"][0]  # the next turn, not the Return
        sent.append(nxt["line"])
        return nxt

    nxt, seen = run_drive(
        monkeypatch,
        [["click 50 40", 'type "Geo News"', "press return"], ["click 60 40"]],
        script,
    )
    assert sent == ["click 50 40", 'type "Geo News"', "click 60 40"]  # the Return after it never went out
    assert len(seen) == 2
    feedback = seen[1][1]
    assert 'type "Geo News" did not run (input_not_focused)' in feedback
    assert "the text was not typed" in feedback and 'textfield "Address and search bar"' in feedback
    assert STEPPED_FOCUS_HINT not in feedback  # a text field: no slider keys


# Clock's timer duration, once focused, is three sliders: every typed digit
# was refused with these words, and the planner never pressed a key.
SLIDER = (
    "input_not_focused: keyboard focus is on slider, which is not a text field; the point clicked is slider, not a "
    "text field, so it was not clicked again; nothing was typed. Click inside the text field itself (or use type "
    "#N), then type again"
)


@pytest.mark.parametrize(
    "error, told",
    [
        (SLIDER, True),
        ("input_not_focused: keyboard focus is on slider, which is not a text field; nothing was typed", True),
        ('input_not_focused: keyboard focus is on incrementor "Hours", which is not a text field', True),
        ('input_not_focused: keyboard focus is in stepper "Size", not the text field at the point clicked', True),
        (NOT_FOCUSED, False),
        ('input_not_focused: keyboard focus is on textfield "Password", which is a secure text field', False),
        ("input_not_focused: keyboard focus is on group, which is not a text field; nothing was typed", False),
        ("input_not_focused: nothing has keyboard focus", False),
    ],
)
def test_a_slider_or_stepper_focus_gets_the_key_hint(error, told):
    assert bool(STEPPED_FOCUS.match(error.split(":", 1)[1].strip())) is told
    cut = without_text_field_advice(error)
    if told:
        assert "Click inside" not in cut and "type #N" not in cut and cut.startswith("input_not_focused: ")
    else:
        assert cut == error  # a text field keeps the client's advice


def test_the_slider_refusal_is_cut_after_its_facts():
    assert without_text_field_advice(SLIDER) == (
        "input_not_focused: keyboard focus is on slider, which is not a text field; the point clicked is slider, "
        "not a text field, so it was not clicked again; nothing was typed."
    )
    assert without_text_field_advice(None) is None
    assert without_text_field_advice("stale_target") == "stale_target"


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize(
    "error",
    [
        SLIDER,
        # real-403 p3, the other refusal the same run got.
        "input_not_focused: keyboard focus is on slider, which is not a text field; nothing was typed. Click inside "
        "the text field itself (or use type #N), then type again",
    ],
)
def test_text_refused_on_a_slider_tells_the_model_to_press_keys(monkeypatch, error):
    async def script(ws, s):
        click = (await until(ws, "computer.commands"))["cmds"][0]
        await result(ws, click, observed=SEARCH)
        typed = (await until(ws, "computer.commands"))["cmds"][0]
        await result(ws, typed, ok=False, error=error)
        return (await until(ws, "computer.commands"))["cmds"][0]

    _, seen = run_drive(monkeypatch, [["click 50 40", 'type "5"'], ["click 60 40"]], script)
    feedback = seen[1][1]
    assert 'type "5" did not run (input_not_focused)' in feedback
    assert STEPPED_FOCUS_HINT in feedback
    assert "The app said: keyboard focus is on slider, which is not a text field" in feedback
    # The text-field advice sent real-403 p3 to the timer's label field: never
    # next to the slider hint, from the hint or from the app's words.
    assert "click inside" not in feedback.casefold()
    assert "type #n" not in feedback.casefold() and "then type again" not in feedback
    # Up and down for any slider; digits only in a native app: on a web
    # player's progress bar (a slider too) a digit key seeks the video.
    assert "press up or down to step it by one" in STEPPED_FOCUS_HINT
    assert "; in a native app, press one digit key" in STEPPED_FOCUS_HINT


@pytest.mark.usefixtures("unnamed_points_run")
def test_text_that_did_not_show_in_the_field_stops_the_task(monkeypatch):
    sent = []

    async def script(ws, s):
        click = (await until(ws, "computer.commands"))["cmds"][0]
        sent.append(click["line"])
        await result(ws, click, observed=SEARCH)
        typed = (await until(ws, "computer.commands"))["cmds"][0]
        sent.append(typed["line"])
        await result(
            ws,
            typed,
            ok=False,
            error='typed_text_not_seen: the keys were sent but textfield "Search" does not show the text',
            observed=SEARCH,
        )
        failed = await until(ws, "error")
        await until(ws, "task.updated", state="stopped")
        return failed

    failed, seen = run_drive(monkeypatch, [["click 50 40", 'type "Geo News"', "press return"], ['done "x"']], script)
    assert sent == ["click 50 40", 'type "Geo News"'] and len(seen) == 1  # fail closed: no Return, no retry
    assert "type [redacted] failed: typed_text_not_seen" in failed["message"]
    assert "Geo News" not in failed["message"]


def test_refusal_reasons_for_text_that_did_not_land():
    t = parse_line('type "Geo News"')
    assert refusal_reason(t, NOT_FOCUSED) == "type [redacted] did not run: input_not_focused"
    assert refusal_reason(t, "typed_text_not_seen: x") == "type [redacted] failed: typed_text_not_seen"
    assert recoverable(NOT_FOCUSED, "drive") and recoverable(NOT_FOCUSED, "background")


@pytest.mark.usefixtures("unnamed_points_run", "app_stays_in_front")
def test_a_typed_line_break_ends_the_verified_focus(monkeypatch):
    # Found in review: a line break pressed Return in the
    # field, which may have sent it and moved focus; the next Return asks.
    search = {**SEARCH, "focus_role": "AXSearchField"}
    asked = []

    async def script(ws, s):
        click = (await until(ws, "computer.commands"))["cmds"][0]
        await safari_in_front(ws, click, search)
        await result(ws, click, observed=search)
        q = await until(ws, "confirm.request")  # multiline text asks by rule
        asked.append(q)
        await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
        typed = (await until(ws, "computer.commands"))["cmds"][0]
        await safari_in_front(ws, typed, search)
        await result(ws, typed, observed=search)  # even if the ack names the field again
        q = await until(ws, "confirm.request")
        asked.append(q)
        await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
        return q

    turns = [["click 50 40", 'type "Geo News\\n"', "press return"]]
    q, _ = run_drive(monkeypatch, turns, script, before=safari_in_front)
    assert len(asked) == 2
    assert "press return" in json.dumps(asked[1])
    assert "the focused element is unknown" in json.dumps(asked[1])


@pytest.mark.usefixtures("unnamed_points_run", "app_stays_in_front")
def test_return_after_a_verified_search_field_runs_without_asking(monkeypatch):
    # The counterpart: with no line break, the verified search field stands.
    search = {**SEARCH, "focus_role": "AXSearchField"}
    sent = []

    async def script(ws, s):
        for _ in range(3):
            c = (await until(ws, "computer.commands"))["cmds"][0]
            sent.append(c["line"])
            await safari_in_front(ws, c, search)
            await result(ws, c, observed=search)
        return sent

    turns = [["click 50 40", 'type "Geo News"', "press return"], ['done "x"']]
    run_drive(monkeypatch, turns, script, before=safari_in_front)
    assert sent == ["click 50 40", 'type "Geo News"', "press return"]


@pytest.mark.usefixtures("unnamed_points_run")
def test_return_after_a_click_in_the_same_turn_asks_with_the_app_unknown(monkeypatch):
    # The click may have brought another app forward (Drive, whole screen),
    # so the app keys go to is unknown for the rest of the turn: a Return
    # with nothing naming the focus always asks there (SafetyGate.
    # _submits_unseen), and a verified field does not lift that ask.
    search = {**SEARCH, "focus_role": "AXSearchField"}
    sent = []

    async def script(ws, s):
        for _ in range(2):
            c = (await until(ws, "computer.commands"))["cmds"][0]
            sent.append(c["line"])
            await safari_in_front(ws, c, search)
            await result(ws, c, observed=search)
        q = await until(ws, "confirm.request")
        await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
        return q

    # Read-back off: its bounded focus wait after the type lets the settled
    # report in, and the gate then decides on that real focus (Safari's
    # search field), not on an unknown one. This test pins the no-report case.
    q, _ = run_drive(
        monkeypatch,
        [["click 50 40", 'type "Geo News"', "press return"]],
        script,
        before=safari_in_front,
        cfg={"read_back": False},
    )
    assert sent == ["click 50 40", 'type "Geo News"']
    assert "press return" in json.dumps(q) and "the focused element is unknown" in json.dumps(q)


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize("where", ["search field", "chat composer"])
def test_with_read_back_on_a_return_after_a_click_is_judged_on_the_focus_it_waited_for(monkeypatch, where):
    # Read-back on: its bounded focus wait after the type lets the client's
    # settled report in, so the gate judges the Return on that known focus
    # (docs/per-step-verify.md). A search field runs it; a chat composer,
    # where Return may send, still asks.
    if where == "search field":
        focus = {**SEARCH, "focus_role": "AXSearchField"}
    else:
        focus = {**SEARCH, "focus_role": "AXTextArea", "focus_name": "Message"}
    sent, asked = [], []

    async def script(ws, s):
        for _ in range(2):
            c = (await until(ws, "computer.commands"))["cmds"][0]
            sent.append(c["line"])
            await safari_in_front(ws, c, focus)
            await result(ws, c, observed=focus)
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), 10))
            if event["type"] == "computer.commands":
                c = event["data"]["cmds"][0]
                sent.append(c["line"])
                await result(ws, c, observed=focus)
                return
            if event["type"] == "confirm.request":
                asked.append(event["data"])
                await send(ws, "confirm.reply", confirm_id=event["data"]["confirm_id"], approved=False)
                return

    turns = [["click 50 40", 'type "Geo News"', "press return"], ['done "x"']]
    run_drive(monkeypatch, turns, script, before=safari_in_front, cfg={"read_back": True})
    if where == "search field":
        assert sent == ["click 50 40", 'type "Geo News"', "press return"] and asked == []
    else:
        assert sent == ["click 50 40", 'type "Geo News"']
        assert len(asked) == 1 and "where Return may send" in json.dumps(asked[0]), asked


COMPOSERS = {
    "mail body": ("Mail", "com.apple.mail", {"focus_role": "AXTextArea", "focus_name": "Message Body"}),
    "chat composer": ("Slack", "com.tinyspeck.slackmacgap", {"focus_role": "AXTextArea", "focus_name": "Message"}),
}


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize("key", ["return", "cmd+return"])
@pytest.mark.parametrize("where", sorted(COMPOSERS))
def test_with_read_back_on_a_late_focus_report_on_a_composer_still_asks(monkeypatch, where, key):
    # The client's focus report on the Mail message body or a chat composer
    # comes late, after the type's result, inside the read-back's focus
    # wait. The gate then knows the field, and Return or Cmd+Return there
    # may send: it asks, and nothing after the type runs.
    name, bundle, field = COMPOSERS[where]
    focus = {**SEARCH, **field}
    sent, asked = [], []

    async def in_front(ws, after=None):
        ax = dict(role="AXTextArea", title=field["focus_name"])
        if after is not None:
            ax["after_cmd"] = after["cmd_id"]
        await send(ws, "client.state", held=[], frontmost_app=name, frontmost_bundle=bundle, ax_focus=ax)

    async def script(ws, s):
        for _ in range(2):
            c = (await until(ws, "computer.commands"))["cmds"][0]
            sent.append(c["line"])
            await result(ws, c, observed=focus)
            await asyncio.sleep(0.3)  # the report comes after the result
            await in_front(ws, c)
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), 10))
            if event["type"] == "computer.commands":
                c = event["data"]["cmds"][0]
                sent.append(c["line"])
                await result(ws, c, observed=focus)
                return
            if event["type"] == "confirm.request":
                asked.append(event["data"])
                await send(ws, "confirm.reply", confirm_id=event["data"]["confirm_id"], approved=False)
                return

    turns = [["click 50 40", 'type "See you at 5"', f"press {key}"], ['done "x"']]
    run_drive(monkeypatch, turns, script, before=in_front, cfg={"read_back": True})
    assert sent == ["click 50 40", 'type "See you at 5"'], sent
    assert len(asked) == 1 and f"press {key}" in json.dumps(asked[0]), asked
    # Return: asked because the field is known to be one where Return may
    # send. Cmd+Return asks as a send whatever the field.
    why = "where Return may send" if key == "return" else "sends: cmd+return"
    assert why in json.dumps(asked[0]), asked


@pytest.mark.usefixtures("unnamed_points_run", "app_stays_in_front")
def test_a_stale_focus_report_after_tab_keeps_the_unknown_focus_ask(monkeypatch):
    # Found in review: right after Tab the client can still read the
    # field the Tab left. A press ack verifies focus only when the client
    # saw focus move (focus_changed); else Return after it asks, as on main.
    search = {**SEARCH, "focus_role": "AXSearchField"}
    asked = []

    async def script(ws, s):
        click = (await until(ws, "computer.commands"))["cmds"][0]
        await safari_in_front(ws, click, search)
        await result(ws, click, observed=search)
        tab = (await until(ws, "computer.commands"))["cmds"][0]
        assert tab["line"] == "press tab"
        await safari_in_front(ws, tab, search)
        await result(ws, tab, observed=search)  # the field it left, read too early
        q = await until(ws, "confirm.request")
        asked.append(q)
        await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
        return q

    run_drive(monkeypatch, [["click 50 40", "press tab", "press return"]], script, before=safari_in_front)
    assert "press return" in json.dumps(asked[0]) and "the focused element is unknown" in json.dumps(asked[0])


@pytest.mark.usefixtures("unnamed_points_run", "app_stays_in_front")
def test_a_press_report_that_saw_focus_move_still_verifies(monkeypatch):
    # Cmd+L into the address bar: the client read focus move to the field.
    search = {**SEARCH, "focus_role": "AXSearchField"}
    sent = []

    async def script(ws, s):
        for observed in (search, {**search, "focus_changed": "true"}, search):
            c = (await until(ws, "computer.commands"))["cmds"][0]
            sent.append(c["line"])
            await safari_in_front(ws, c, search)
            await result(ws, c, observed=observed)
        return sent

    turns = [["click 50 40", "press cmd+l", "press return"], ['done "x"']]
    run_drive(monkeypatch, turns, script, before=safari_in_front)
    assert sent == ["click 50 40", "press cmd+l", "press return"]
