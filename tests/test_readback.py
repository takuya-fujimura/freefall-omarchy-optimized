"""Per-step verify (brain/readback.py): each line read back after it runs."""

import asyncio
import inspect
import time
from types import SimpleNamespace

from freefall.brain import BrainConfig
from freefall.brain import readback as rb

from test_brain import make


def cmd(verb, **args):
    return SimpleNamespace(verb=verb, args=args, as_written=f"{verb} line")


FIELD = {"role": "AXTextField", "title": "Subject", "x": 10, "y": 10}
SLIDER = {"role": "AXSlider", "title": "Output volume", "value": "25", "x": 50, "y": 50}


# ------------------------------------------------------------------ what gets read


def test_which_lines_get_a_read_back():
    assert rb.kind_of(cmd("type", text="hi")) == "text"
    assert rb.kind_of(cmd("el_type", text="hi")) == "text"
    assert rb.kind_of(cmd("click", x=1, y=2)) == "change"
    assert rb.kind_of(cmd("click", x=1, y=2, button="right")) is None
    assert rb.kind_of(cmd("el_press")) == "change"
    assert rb.kind_of(cmd("el_named")) == "change"
    assert rb.kind_of(cmd("press", keys=["cmd", "n"])) == "change"
    assert rb.kind_of(cmd("press", keys=["return"])) == "change"
    # Copy and select all show nothing; shift alone moves a caret.
    assert rb.kind_of(cmd("press", keys=["cmd", "c"])) is None
    assert rb.kind_of(cmd("press", keys=["cmd", "a"])) is None
    assert rb.kind_of(cmd("press", keys=["shift", "tab"])) is None
    assert rb.kind_of(cmd("press", keys=["cmd"])) is None
    # Arrows: a value read only on a slider or picker; a caret move elsewhere.
    assert rb.kind_of(cmd("press", keys=["right"]), {"role": "AXSlider"}) == "value"
    assert rb.kind_of(cmd("press", keys=["right"]), {"role": "AXTextField"}) is None
    assert rb.kind_of(cmd("press", keys=["right"])) is None
    # Space in a text field types a space.
    assert rb.kind_of(cmd("press", keys=["space"]), {"role": "AXTextField"}) is None
    for verb in ("open", "wait", "say", "done", "scroll", "move"):
        assert rb.kind_of(cmd(verb)) is None


# ------------------------------------------------------------------ typed text


def test_value_contains_the_typed_text():
    assert rb.holds_text("Re: Lunch on Friday", "lunch on friday") is True
    assert rb.holds_text("Lunch", "Dinner") is False
    assert rb.holds_text("", "Dinner") is False
    # Autocorrect may change one word in five.
    assert rb.holds_text("Buy milk, eggs, bread and cofee", "Buy milk eggs bread and coffee") is True
    assert rb.holds_text("anything", "\t") is None  # only keys: nothing to see
    ok = rb.judge_text(
        "type #3", "Lunch", {**FIELD, "value": "Lunch"}, secure=False, mail_body=False, client_checked=True
    )
    assert ok.status == rb.OK and not ok.failed and ok.note == ""  # M6: no note a done could read


def test_text_not_in_the_field_says_what_it_holds():
    out = rb.judge_text(
        "type #3",
        "Lunch",
        {**FIELD, "value": "Dinner plans"},
        secure=False,
        mail_body=False,
        client_checked=False,
        field_before={**FIELD, "value": "Dinner plans"},
    )
    assert out.failed and out.kind == "text"
    assert '"Dinner plans"' in out.feedback and 'textfield "Subject"' in out.feedback
    assert "The rest of this reply was not run" in out.feedback


def test_a_long_or_secret_value_is_capped_and_hidden():
    out = rb.judge_text(
        "type #3",
        "Lunch",
        {**FIELD, "value": "x" * 500},
        secure=False,
        mail_body=False,
        client_checked=False,
        field_before={**FIELD, "value": "x" * 500},
    )
    assert out.failed and len(out.feedback) < 400
    hidden = rb.judge_text(
        "type #3",
        "Lunch",
        {**FIELD, "value": "hunter2"},
        secure=False,
        mail_body=False,
        client_checked=False,
        field_before={**FIELD, "value": "hunter2"},
        redact=lambda s: "[hidden]",
    )
    assert "hunter2" not in hidden.feedback and "[hidden]" in hidden.feedback


def test_secure_fields_are_never_read():
    out = rb.judge_text(
        "type #2",
        "pw",
        {"role": "AXSecureTextField", "value": "pw"},
        secure=False,
        mail_body=False,
        client_checked=True,
    )
    assert out.status == rb.OK and out.note == rb.SECURE_NOT_READ
    reads = []

    async def read():
        reads.append(1)
        return [{"role": "AXSecureTextField"}]

    ctx = rb.Context(
        read=read, stopping=lambda: False, changes=lambda: 0, before=None, changes0=0, target=None, secure=True
    )
    out = asyncio.run(rb.read_back("text", "type", "pw", ctx))
    assert out.note == "typed into a secure field, not read back" and out.status == rb.OK
    assert reads == []  # not even read


def test_mail_body_is_read_back_by_the_clients_text_marker_check():
    # Mail's body shows no AXValue: the client's own read when it typed counts.
    ok = rb.judge_text("type", "Hi Sam", None, secure=False, mail_body=True, client_checked=True)
    assert ok.status == rb.OK
    unread = rb.judge_text("type", "Hi Sam", None, secure=False, mail_body=True, client_checked=False)
    assert unread.status == rb.UNREAD and not unread.failed
    reads = []

    async def read():
        reads.append(1)
        return [{"role": "AXWebArea", "value": ""}]

    ctx = rb.Context(
        read=read,
        stopping=lambda: False,
        changes=lambda: 0,
        before=None,
        changes0=0,
        target={"role": "AXWebArea"},
        mail_body=True,
        client_checked=True,
    )
    assert asyncio.run(rb.read_back("text", "type", "Hi Sam", ctx)).status == rb.OK
    assert reads == []


def test_return_or_tab_with_the_text_is_not_judged_by_the_value():
    async def read():
        return [{**FIELD, "value": "https://example.com/results"}]

    ctx = rb.Context(
        read=read, stopping=lambda: False, changes=lambda: 0, before=None, changes0=0, target=FIELD, wait_s=0.5
    )
    assert asyncio.run(rb.read_back("text", "type", "cats\n", ctx)).status == rb.UNREAD
    assert asyncio.run(rb.read_back("text", "type", "cats\t", ctx)).status == rb.UNREAD


def test_an_empty_value_after_a_checked_type_is_unread_not_failed():
    out = rb.judge_text("type", "x", {**FIELD, "value": ""}, secure=False, mail_body=False, client_checked=True)
    assert out.status == rb.UNREAD
    out = rb.judge_text("type", "Lunch", {**FIELD, "value": ""}, secure=False, mail_body=False, client_checked=False)
    assert out.failed


# ------------------------------------------------------------------ clicks and presses


def test_nothing_changed_is_did_nothing():
    app = [{"role": "AXButton", "title": "Save"}, {**FIELD, "value": "a"}]
    out = rb.judge_change("click 10 10", rb.signature(app), rb.signature([dict(e) for e in app]), moved=False)
    assert out.failed and out.note == "did nothing" and "click 10 10 did nothing" in out.feedback


def test_any_change_counts():
    app = [{"role": "AXButton", "title": "Save"}]
    opened = [{"role": "AXButton", "title": "OK", "layer": "sheet"}, *app]
    value = [{"role": "AXButton", "title": "Save", "enabled": False}]
    for after in (opened, value, []):
        assert rb.judge_change("press #1", rb.signature(app), rb.signature(after), moved=False).status == rb.OK
    # Focus moved or the screen changed: an effect the table may not show.
    assert rb.judge_change("press #1", rb.signature(app), rb.signature(app), moved=True).status == rb.OK
    assert rb.judge_change("press #1", None, rb.signature(app), moved=False).status == rb.UNREAD


# ------------------------------------------------------------------ sliders and pickers


def test_slider_moved_and_not_moved():
    moved = rb.judge_value("press right", SLIDER, {**SLIDER, "value": "31"})
    assert moved.status == rb.OK and moved.note == ""
    still = rb.judge_value("press right", SLIDER, dict(SLIDER))
    assert still.failed and 'slider "Output volume" still reads "25"' in still.feedback
    assert rb.judge_value("press right", None, SLIDER).status == rb.UNREAD


def test_read_back_finds_the_slider_again_by_role_and_name():
    async def read():
        return [{"role": "AXButton", "title": "Mute"}, {**SLIDER, "value": "25"}]

    ctx = rb.Context(
        read=read,
        stopping=lambda: False,
        changes=lambda: 0,
        before=[dict(SLIDER)],
        changes0=0,
        target={"role": "AXSlider", "title": "Output volume"},
        wait_s=0.4,
    )
    out = asyncio.run(rb.read_back("value", "press right", "", ctx))
    assert out.failed and out.kind == "value" and out.reads >= 2  # judged again before giving up


# ------------------------------------------------------------------ bounded and stoppable


def test_every_read_back_is_bounded():
    async def never():
        await asyncio.sleep(30)

    ctx = rb.Context(
        read=never, stopping=lambda: False, changes=lambda: 0, before=[], changes0=0, target=None, wait_s=0.4
    )
    t0 = time.monotonic()
    out = asyncio.run(rb.read_back("change", "click 1 1", "", ctx))
    assert time.monotonic() - t0 < 1.0
    assert out.status == rb.UNREAD and not out.failed


def test_a_stop_ends_a_read_back():
    stopped = {"now": False}
    reads = []

    async def read():
        reads.append(1)
        return []

    async def sleep(s):
        stopped["now"] = True  # Esc pressed during the wait
        await asyncio.sleep(0)

    ctx = rb.Context(
        read=read, stopping=lambda: stopped["now"], changes=lambda: 0, before=[], changes0=0, target=None, sleep=sleep
    )
    out = asyncio.run(rb.read_back("change", "click 1 1", "", ctx))
    assert out.status == rb.UNREAD and out.note == "stopped" and reads == []


def test_a_changed_frame_ends_a_change_read_back_without_a_read():
    reads = []

    async def read():
        reads.append(1)
        return []

    ctx = rb.Context(read=read, stopping=lambda: False, changes=lambda: 5, before=[], changes0=4, target=None)
    assert asyncio.run(rb.read_back("change", "click 1 1", "", ctx)).status == rb.OK
    assert reads == []


def test_read_back_imports_nothing_from_the_safety_gate():
    src = inspect.getsource(rb)
    assert "safety" not in src.split('"""', 2)[2].split("\n\n", 1)[0]  # the import block
    assert "import" in src and "gate" not in [m.split()[-1] for m in src.splitlines() if m.startswith("from")]


# ------------------------------------------------------------------ in the brain


APP = [{"role": "AXButton", "title": "Save", "x": 5, "y": 5, "w": 20, "h": 20}]


def _brain(script, **cfg):
    brain, provider, backend, decider = make(script, dry_run=False, verify_done=False, **cfg)
    reads = []

    async def read_controls():
        reads.append(1)
        return [dict(e) for e in APP]

    brain.read_controls = read_controls
    brain._fresh_frame_after = lambda t: True  # a frame came after each line
    return brain, provider, backend, reads


def test_a_brain_built_without_the_switch_reads_nothing():
    # BrainConfig stays off for library callers and unit tests; the app and
    # the CLI pass the Config value, which is on (see the test below).
    assert BrainConfig().read_back is False and BrainConfig().read_back_stop_on_change is False
    brain, provider, backend, reads = _brain(["click 10 10\npress return\n", 'done "ok"\n'])
    result = asyncio.run(brain.run("test"))
    assert reads == []
    assert [t.command for t in result.timings][:2] == ["click 10 10", "press return"]


def test_did_nothing_is_feedback_only_unless_its_flag_is_on(monkeypatch):
    # No sign of an effect but the read: a frame counted as changed under a
    # loaded run would make the click OK and leave the feedback out (flaky).
    monkeypatch.setattr(rb, "_moved", lambda ctx: False)
    brain, provider, backend, reads = _brain(["click 10 10\npress return\n", 'done "ok"\n'], read_back=True)
    result = asyncio.run(brain.run("test"))
    assert reads  # read before and after
    assert [t.command for t in result.timings][:2] == ["click 10 10", "press return"]  # the turn went on
    told = "\n".join(str(m.content) for m in provider.calls[1]["messages"])
    assert "click 10 10 did nothing" in told
    assert "(ok, did nothing)" in told


def test_with_its_flag_did_nothing_ends_the_turn_and_never_a_done():
    brain, provider, backend, reads = _brain(
        ['click 10 10\npress return\ndone "saved"\n', 'done "ok"\n'], read_back=True, read_back_stop_on_change=True
    )
    asyncio.run(brain.run("test"))
    assert brain.confirmed[:3] == [
        "click 10 10 (ok, did nothing)",
        "press return (skipped: an earlier line was refused)",
        'done "saved" (skipped: an earlier line was refused)',
    ]
    assert [e.kind for e in backend.posted if e.kind.startswith("key")] == []  # no Return went out
    assert len(provider.calls) >= 2  # planned again on the app as it is
    told = "\n".join(str(m.content) for m in provider.calls[1]["messages"])
    assert "click 10 10 did nothing" in told and "user interrupted" not in told.lower()


def test_the_gate_still_decides_every_line():
    brain, provider, backend, reads = _brain(["click 10 10\npress return\n", 'done "ok"\n'], read_back=True)
    seen = []
    assess = brain.gate.assess

    async def counted(c, *a, **k):
        seen.append(c.raw)
        return await assess(c, *a, **k)

    brain.gate.assess = counted
    result = asyncio.run(brain.run("test"))
    ran = [t.command for t in result.timings if t.extra.get("verdict") == "allow" and not t.command.startswith("done")]
    assert ran and all(line in seen for line in ran)


# ------------------------------------------------------------------ review must-fixes M1 to M6


def test_m1_text_with_a_line_break_is_never_failed():
    # type "hello\n" in Messages: the field sent and emptied. "Type again" would send twice.
    for text in ("hello\n", "hello\r", "hello\t"):
        out = rb.judge_text(
            "type",
            text,
            {**FIELD, "value": ""},
            secure=False,
            mail_body=False,
            client_checked=False,
            field_before={**FIELD, "value": ""},
        )
        assert out.status == rb.UNREAD and not out.feedback
    reads = []

    async def read():
        reads.append(1)
        return [{**FIELD, "value": ""}]

    ctx = rb.Context(
        read=read, stopping=lambda: False, changes=lambda: 0, before=[{**FIELD, "value": ""}], changes0=0, target=FIELD
    )
    assert asyncio.run(rb.read_back("text", "type", "hello\n", ctx)).status == rb.UNREAD
    assert reads == []


def test_m2_a_value_that_changed_into_something_else_is_unread():
    before = {**FIELD, "value": ""}
    for typed, shown in (("1000", "1,000.00"), ("5551234567", "(555) 123-4567"), ("I'm ok", "I’m ok")):
        out = rb.judge_text(
            "type",
            typed,
            {**FIELD, "value": shown},
            secure=False,
            mail_body=False,
            client_checked=True,
            field_before=before,
        )
        assert not out.failed, (typed, shown)
    # Failed only when the field is as it was before, or empty.
    same = rb.judge_text(
        "type",
        "Lunch",
        {**FIELD, "value": "Old"},
        secure=False,
        mail_body=False,
        client_checked=False,
        field_before={**FIELD, "value": "Old"},
    )
    assert same.failed
    empty = rb.judge_text(
        "type",
        "Lunch",
        {**FIELD, "value": ""},
        secure=False,
        mail_body=False,
        client_checked=False,
        field_before={**FIELD, "value": ""},
    )
    assert empty.failed
    unknown = rb.judge_text(
        "type",
        "Lunch",
        {**FIELD, "value": "Old"},
        secure=False,
        mail_body=False,
        client_checked=True,
        field_before=None,
    )
    assert not unknown.failed


def test_m3_no_read_back_on_a_line_the_gate_asked_about():
    from freefall.brain.loop import Brain
    from freefall.safety.gate import Verdict

    logged = []
    me = SimpleNamespace(_rb=None, _log=lambda *a, **k: logged.append(k), focus_due=lambda: False)
    c = SimpleNamespace(verb="click", args={"x": 1, "y": 1}, as_written="click 1 1")
    me._rb = (id(c), "change", [], 0, None)
    res = SimpleNamespace(error=None, unconfirmed=False, observed={}, posted_t=1.0)
    out = asyncio.run(Brain._read_back(me, c, res, Verdict("confirm", "sends")))
    assert out is None and logged and logged[-1]["status"] == "skipped" and me._rb is None


def test_m4_secrets_never_quoted_and_subrole_counts_as_secure():
    out = rb.judge_text(
        "type #3",
        "s3cretpass",
        {**FIELD, "value": "old"},
        secure=False,
        mail_body=False,
        client_checked=False,
        field_before={**FIELD, "value": "old"},
        quote_value=False,
    )
    assert out.failed and '"old"' not in out.feedback and "not shown" in out.feedback
    sub = {"role": "AXTextField", "subrole": "AXSecureTextField", "value": "x"}
    assert rb.is_secure(sub)
    assert (
        rb.judge_text("type", "pw", sub, secure=False, mail_body=False, client_checked=True).note == rb.SECURE_NOT_READ
    )


def test_m5_did_nothing_needs_a_frame_after_the_line():
    app = rb.signature([{"role": "AXButton", "title": "Save"}])
    assert rb.judge_change("click 1 1", app, app, moved=False, fresh=False).status == rb.UNREAD

    async def read():
        return [{"role": "AXButton", "title": "Save"}]

    ctx = rb.Context(
        read=read,
        stopping=lambda: False,
        changes=lambda: 0,
        before=[{"role": "AXButton", "title": "Save"}],
        changes0=0,
        target=None,
        fresh_frame=lambda: False,
        wait_s=0.4,
    )
    assert asyncio.run(rb.read_back("change", "click 1 1", "", ctx)).status == rb.UNREAD


def test_m6_an_ok_read_back_adds_no_status_note():
    for out in (
        rb.judge_text("t", "Lunch", {**FIELD, "value": "Lunch"}, secure=False, mail_body=False, client_checked=True),
        rb.judge_text("t", "Hi", None, secure=False, mail_body=True, client_checked=True),
        rb.judge_value("p", SLIDER, {**SLIDER, "value": "30"}),
        rb.judge_change("c", (1,), (2,), moved=False),
    ):
        assert out.status == rb.OK and out.note == ""


def test_m6_done_checks_never_see_a_read_back_note():
    brain, provider, backend, reads = _brain(["click 10 10\npress return\n", 'done "ok"\n'], read_back=True)
    asyncio.run(brain.run("test"))
    assert not any("read back" in c for c in brain.confirmed)


def test_a_switch_is_judged_by_its_own_value_and_never_told_to_try_another_way():
    box = {"role": "AXCheckBox", "title": "Dark", "value": "0"}
    still = rb.judge_toggle("press #4", box, dict(box))
    assert still.failed and still.kind == "change"
    assert "a second press turns it back" in still.feedback and "another way" not in still.feedback
    assert rb.judge_toggle("press #4", box, {**box, "value": "1"}).status == rb.OK
    # A changed frame alone does not pass a switch: its value decides.

    async def read():
        return [dict(box)]

    ctx = rb.Context(
        read=read, stopping=lambda: False, changes=lambda: 9, before=[dict(box)], changes0=0, target=box, wait_s=0.4
    )
    assert asyncio.run(rb.read_back("change", "press #4", "", ctx)).failed


def test_a_stop_ends_the_reply_like_a_refused_line():
    from freefall.brain.loop import Brain

    released = []

    async def release(timing, frame):
        released.append(1)

    fb = []
    c = SimpleNamespace(verb="type")
    me = SimpleNamespace(
        feedback=fb,
        cfg=BrainConfig(read_back=True),
        _refused_turn=False,
        _log=lambda *a, **k: None,
        _release_held_keys=release,
    )
    timing = SimpleNamespace(extra={})
    text = rb.Readback(rb.FAILED, "text", note="text not in the field", feedback="F")
    assert asyncio.run(Brain._readback_outcome(me, c, text, timing, None)) == ", text not in the field"
    assert fb == ["F"] and me._refused_turn is True and released == [1]
    assert timing.extra["read_back_stop"] == "text"
    me._refused_turn = False
    change = rb.Readback(rb.FAILED, "change", note="did nothing", feedback="G")
    assert asyncio.run(Brain._readback_outcome(me, c, change, SimpleNamespace(extra={}), None)) == ", did nothing"
    assert me._refused_turn is False  # feedback only without its flag
    me.cfg = BrainConfig(read_back=True, read_back_stop_on_change=True)
    asyncio.run(Brain._readback_outcome(me, c, change, SimpleNamespace(extra={}), None))
    assert me._refused_turn is True


# ------------------------------------------------------------------ second review F1 to F4


def _outcome_brain(**cfg):
    async def release(timing, frame):
        pass

    return SimpleNamespace(
        feedback=[],
        cfg=BrainConfig(read_back=True, **cfg),
        _refused_turn=False,
        _log=lambda *a, **k: None,
        _release_held_keys=release,
    )


def test_f1_feedback_never_says_lines_did_not_run_when_they_did():
    from freefall.brain.loop import Brain

    c = SimpleNamespace(verb="click")
    change = rb.judge_change("click 1 1", (1,), (1,), moved=False)
    assert rb.REST_NOT_RUN in change.feedback
    me = _outcome_brain()  # did nothing is feedback only: the reply went on
    asyncio.run(Brain._readback_outcome(me, c, change, SimpleNamespace(extra={}), None))
    assert me.feedback and rb.REST_NOT_RUN not in me.feedback[0] and "did nothing" in me.feedback[0]
    me = _outcome_brain(read_back_stop_on_change=True)
    asyncio.run(Brain._readback_outcome(me, c, change, SimpleNamespace(extra={}), None))
    assert rb.REST_NOT_RUN in me.feedback[0]
    toggle = rb.judge_toggle("press #4", {"role": "AXCheckBox", "value": "0"}, {"role": "AXCheckBox", "value": "0"})
    me = _outcome_brain()
    asyncio.run(Brain._readback_outcome(me, c, toggle, SimpleNamespace(extra={}), None))
    assert rb.REST_NOT_RUN not in me.feedback[0]


def test_f2_two_alike_fields_and_no_place_read_as_unread():
    areas = [
        {"role": "AXTextArea", "value": "a", "x": 1, "y": 1},
        {"role": "AXTextArea", "value": "b", "x": 1, "y": 99},
    ]
    assert rb.find(areas, {"role": "AXTextArea", "title": ""}) is None
    assert rb.find(areas, {"role": "AXTextArea", "x": 1, "y": 90})["value"] == "b"
    assert rb.find(areas[:1], {"role": "AXTextArea"})["value"] == "a"


def test_f2_never_failed_when_the_client_saw_the_text_land():
    for before in ({**FIELD, "value": "Old"}, None):
        out = rb.judge_text(
            "type",
            "Lunch",
            {**FIELD, "value": "Old"},
            secure=False,
            mail_body=False,
            client_checked=True,
            field_before=before,
        )
        assert out.status == rb.UNREAD and not out.feedback


def _focus_brain(monkeypatch, kind, due, reads, logged):
    from freefall.brain import loop
    from freefall.brain.loop import Brain

    monkeypatch.setattr(loop, "READBACK_FOCUS_WAIT_S", 0.2)

    async def read(limit):
        reads.append(1)
        return [{"role": "AXButton", "title": "Save"}]

    async def no_report():
        pass  # the report does not come within the bound

    me = SimpleNamespace(
        _rb="old",
        _readback_kind=lambda c: kind,
        focus_due=lambda: due["now"],
        await_focus=no_report,
        _readback_read=read,
        _stopping=lambda: False,
        _log=lambda t, **k: logged.append((t, k)),
        ring=SimpleNamespace(changes=3),
        client_focus=lambda: None,
    )
    me._readback_focus_settled = lambda c, k, w, status="skipped": Brain._readback_focus_settled(me, c, k, w, status)
    return me


def test_n2_a_press_with_a_focus_report_due_is_still_read(monkeypatch):
    # Lane N2 run: both el_press read-backs were skipped (focus_due_before), as
    # nearly every acting line leaves a focus report due for about 1.5 s. A
    # click or press read-back reads the table, never focus: it goes on.
    from freefall.brain.loop import Brain

    reads, logged = [], []
    me = _focus_brain(monkeypatch, "change", {"now": True}, reads, logged)
    c = cmd("el_press")
    asyncio.run(Brain._readback_before(me, c))
    assert reads == [1] and me._rb[0] == id(c) and me._rb[1] == "change"
    assert not [k for t, k in logged if k.get("status") == "skipped"]


def test_a_value_read_back_waits_for_focus_and_skips_if_still_unknown(monkeypatch):
    from freefall.brain.loop import Brain

    reads, logged = [], []
    me = _focus_brain(monkeypatch, "value", {"now": True}, reads, logged)
    t0 = time.monotonic()
    asyncio.run(Brain._readback_before(me, cmd("press", keys=["right"])))
    assert me._rb is None and reads == []
    assert 0.15 < time.monotonic() - t0 < 1.0  # bounded by READBACK_FOCUS_WAIT_S
    ((t, k),) = logged
    assert (t, k["status"], k["why"]) == ("read_back", "skipped", "focus_due_before")


def test_a_type_with_a_focus_report_due_keeps_its_after_read(monkeypatch):
    from freefall.brain.loop import Brain

    reads, logged = [], []
    me = _focus_brain(monkeypatch, "text", {"now": True}, reads, logged)
    c = cmd("el_type", text="milk", element=dict(FIELD))
    asyncio.run(Brain._readback_before(me, c))
    assert reads == [] and me._rb[0] == id(c) and me._rb[1] == "text" and me._rb[2] is None
    assert [k["status"] for t, k in logged] == ["no_read_before"]


def test_a_report_that_comes_in_time_lets_the_type_read_before(monkeypatch):
    from freefall.brain.loop import Brain

    reads, logged = [], []
    due = {"now": True}
    me = _focus_brain(monkeypatch, "text", due, reads, logged)

    async def report_comes():
        due["now"] = False

    me.await_focus = report_comes
    c = cmd("el_type", text="milk", element=dict(FIELD))
    asyncio.run(Brain._readback_before(me, c))
    assert reads == [1] and me._rb[2] is not None and logged == []


def test_a_stop_ends_the_focus_wait(monkeypatch):
    from freefall.brain import loop
    from freefall.brain.loop import Brain

    reads, logged = [], []
    me = _focus_brain(monkeypatch, "value", {"now": True}, reads, logged)
    monkeypatch.setattr(loop, "READBACK_FOCUS_WAIT_S", 30.0)
    me._stopping = lambda: True
    t0 = time.monotonic()
    asyncio.run(Brain._readback_before(me, cmd("press", keys=["right"])))
    assert time.monotonic() - t0 < 1.0 and me._rb is None


def test_f3_the_before_read_runs_ahead_of_the_refocus_checks():
    src = inspect.getsource(__import__("freefall.brain.loop", fromlist=["Brain"]).Brain._dispatch)
    before = src.index("await self._readback_before(cmd)")
    assert before < src.index("await self._refocus(cmd)") and before < src.index("await self._still_in_front(cmd)")
    assert src.count("await self._readback_before(cmd)") == 1


def test_f4_no_read_back_on_a_line_that_would_have_asked():
    from freefall.brain.loop import _asks_kind
    from freefall.safety.gate import Verdict

    assert _asks_kind(Verdict("confirm", "sends"))
    assert _asks_kind(Verdict("allow", "always asks: pays", force=True))
    assert _asks_kind(Verdict("allow", "the Send button (confirmations off)"))
    assert _asks_kind(Verdict("allow", "x", confirmed=True))
    assert not _asks_kind(Verdict("allow", "low risk"))


def test_the_default_is_on_for_macos_only_and_the_environment_sets_every_platform(monkeypatch, tmp_path):
    from freefall.config import Config, load_config, read_back_flags

    monkeypatch.chdir(tmp_path)
    assert Config().read_back is None and Config().read_back_stop_on_change is None
    cfg = load_config(None)
    assert read_back_flags(cfg, "macos") == (True, True)
    assert read_back_flags(cfg, "windows") == (False, False)
    assert read_back_flags(cfg, "linux") == (False, False)
    monkeypatch.setenv("FREEFALL_READ_BACK", "1")
    monkeypatch.setenv("FREEFALL_READ_BACK_STOP_ON_CHANGE", "1")
    cfg = load_config(None)
    assert read_back_flags(cfg, "windows") == (True, True)
    assert read_back_flags(cfg, "linux") == (True, True)
    monkeypatch.setenv("FREEFALL_READ_BACK", "0")
    monkeypatch.setenv("FREEFALL_READ_BACK_STOP_ON_CHANGE", "0")
    cfg = load_config(None)
    assert read_back_flags(cfg, "macos") == (False, False)
    monkeypatch.delenv("FREEFALL_READ_BACK_STOP_ON_CHANGE")
    assert read_back_flags(load_config(None), "macos") == (False, True)


def test_the_config_file_sets_it_as_a_boolean_only(monkeypatch, tmp_path):
    import pytest

    from freefall.config import ConfigError, load_config, read_back_flags

    monkeypatch.chdir(tmp_path)
    good = tmp_path / "good.toml"
    good.write_text("read_back = true\nread_back_stop_on_change = false\n")
    assert read_back_flags(load_config(good), "windows") == (True, False)
    bad = tmp_path / "bad.toml"
    bad.write_text('read_back = "yes"\n')
    with pytest.raises(ConfigError):
        load_config(bad)


def _session_brain(monkeypatch, platform, **set_cfg):
    from brain_host import as_brain_host
    from test_server import client

    from freefall.server.session import NoModel

    async def run():
        as_brain_host(monkeypatch, platform)
        async with client(platform=platform) as (_, s):
            for k, v in set_cfg.items():
                setattr(s.cfg, k, v)
            planned = s.brain(planning=True).cfg
            instant = s.brain(model=NoModel()).cfg
            routine = s.brain(planning=True, model=NoModel()).cfg
            act = s.brain().cfg
            return planned, [instant, routine, act]

    return asyncio.run(run())


def test_a_macos_session_reads_back_its_planned_lines_and_windows_and_linux_do_not(monkeypatch):
    planned, others = _session_brain(monkeypatch, "macos")
    assert planned.read_back and planned.read_back_stop_on_change
    # Instant commands, routines and act lines never go to a model: no read-back.
    assert not any(c.read_back or c.read_back_stop_on_change for c in others)
    for platform in ("windows", "linux"):
        planned, _ = _session_brain(monkeypatch, platform)
        assert not planned.read_back and not planned.read_back_stop_on_change, platform
        planned, others = _session_brain(monkeypatch, platform, read_back=True, read_back_stop_on_change=True)
        assert planned.read_back and planned.read_back_stop_on_change, platform
        assert not any(c.read_back for c in others), platform
    planned, _ = _session_brain(monkeypatch, "macos", read_back=False)
    assert not planned.read_back and planned.read_back_stop_on_change

    # A platform name resolve_platform does not know stays off (the gate
    # refuses one at session.create, so only the read-back sees this).
    def unknown(platform):
        raise ValueError(f"unknown platform {platform!r}")

    monkeypatch.setattr("freefall.server.session.resolve_platform", unknown)
    planned, _ = _session_brain(monkeypatch, "macos")
    assert not planned.read_back and not planned.read_back_stop_on_change


def test_an_instant_line_runs_with_no_read_back_wait(monkeypatch):
    from freefall.brain.loop import Brain
    from freefall.commands import parse_line
    from freefall.server import session

    # Session.run_instant builds its brain with a NoModel: that brain is off.
    src = inspect.getsource(session.Session.run_instant)
    assert "self.brain(decider=decider, model=NoModel())" in src
    _, others = _session_brain(monkeypatch, "macos")
    assert not others[0].read_back
    # With the switch off the brain never picks a read-back kind: no read, no wait.
    me = SimpleNamespace(cfg=others[0], _rb_said=False, _log=lambda *a, **k: None)
    for line in ("click 10 10", "press return", 'type "hi"', "press right"):
        assert Brain._readback_kind(me, parse_line(line, width=100, height=100)) is None, line


def test_private_mode_drops_a_control_read_from_another_app():
    from freefall.server.dispatch import SessionBrain

    rows = [{"role": "AXTextField", "value": "x"}]

    def me(app, front, shown=None):
        async def ax_query():
            return rows

        s = SimpleNamespace(capabilities=("ax.query",), ax_query=ax_query, ax_app=app, state={"frontmost_app": front})
        store = SimpleNamespace(latest=SimpleNamespace(app=shown)) if shown else None
        return SimpleNamespace(executor=SimpleNamespace(s=s), elements=store)

    read = SessionBrain.read_controls
    assert asyncio.run(read(me("com.apple.Notes", "com.apple.Notes"))) == rows
    # The shared app answered while another app is in front: nothing is read.
    assert asyncio.run(read(me("com.apple.Notes", "com.apple.Safari"))) is None
    # Private mode with nothing bound: the client read no app.
    assert asyncio.run(read(me(None, "com.apple.Safari"))) is None


def _key_brain(monkeypatch, on, logged):
    from freefall.brain import loop
    from freefall.brain.loop import Brain

    monkeypatch.setattr(loop, "READBACK_FOCUS_WAIT_S", 0.5)

    async def no_report():
        pass

    async def read(limit):
        return []

    me = SimpleNamespace(
        _rb="old",
        cfg=BrainConfig(read_back=on, dry_run=False),
        focus_due=lambda: True,
        await_focus=no_report,
        _readback_read=read,
        _stopping=lambda: False,
        _log=lambda t, **k: logged.append((t, k)),
        _rb_said=True,
        ring=SimpleNamespace(changes=0),
        client_focus=lambda: None,
    )
    me._readback_kind = lambda c: Brain._readback_kind(me, c)
    me._readback_arrows = lambda c: Brain._readback_arrows(me, c)
    me._readback_focus_settled = lambda c, k, w, status="skipped": Brain._readback_focus_settled(me, c, k, w, status)
    return me


def test_with_the_switch_off_no_key_line_waits_for_a_focus_report(monkeypatch):
    from freefall.brain.loop import Brain

    for keys in (["return"], ["cmd", "a"], ["tab"], ["right"], ["x"]):
        logged = []
        me = _key_brain(monkeypatch, False, logged)
        t0 = time.monotonic()
        asyncio.run(Brain._readback_before(me, cmd("press", keys=keys)))
        assert time.monotonic() - t0 < 0.1, keys
        assert logged == [] and me._rb is None


def test_with_the_switch_on_only_arrow_keys_wait_for_a_focus_report(monkeypatch):
    from freefall.brain.loop import Brain

    for keys in (["tab"], ["cmd", "c"], ["cmd", "a"], ["shift", "tab"], ["x"], ["escape"], ["shift", "right"]):
        logged = []
        me = _key_brain(monkeypatch, True, logged)
        t0 = time.monotonic()
        asyncio.run(Brain._readback_before(me, cmd("press", keys=keys)))
        assert time.monotonic() - t0 < 0.1, keys
        assert not [k for t, k in logged if k.get("why", "").startswith("focus_due")], keys
    logged = []
    me = _key_brain(monkeypatch, True, logged)
    t0 = time.monotonic()
    asyncio.run(Brain._readback_before(me, cmd("press", keys=["right"])))
    assert 0.4 < time.monotonic() - t0 < 1.5  # an arrow waits for focus, bounded
    assert [k["why"] for t, k in logged] == ["focus_due_before"]


def test_roles_match_whatever_spelling_the_table_and_the_read_use():
    assert rb.role_key("AXCheckBox") == rb.role_key("checkbox") == "checkbox"
    assert rb.role_key("AXRadioButton") == rb.role_key("radiobutton") == rb.role_key("radio") == "radiobutton"
    # real-401: the table wrote "checkbox", the fresh read AXCheckBox.
    read = [{"role": "AXCheckBox", "title": "Do Not Disturb", "value": "1"}]
    assert rb.find(read, {"role": "checkbox", "title": "Do Not Disturb"}) == read[0]


def test_a_toggle_that_moved_tells_the_planner_where_it_is_now():
    before = {"role": "checkbox", "title": "Do Not Disturb", "value": "0"}
    after = {"role": "AXCheckBox", "title": "Do Not Disturb", "value": "1"}
    out = rb.judge_toggle('press "Do Not Disturb"', before, after)
    assert out.status == rb.OK and out.note == ""
    assert out.feedback == 'press "Do Not Disturb": read back, checkbox "Do Not Disturb" is now on.'
    assert "is now off" in rb.judge_toggle("press #1", after, before).feedback
    # A checkbox that did not move still did nothing.
    assert rb.judge_toggle("press #1", before, dict(before)).status == rb.FAILED


def test_a_press_on_a_tab_already_selected_is_no_failed_change():
    # real-404: the Apple Music tab already read on; pressing it changes nothing.
    tab = {"role": "radiobutton", "title": "Apple Music", "value": "1"}
    out = rb.judge_toggle("press #3", tab, {**tab, "role": "AXRadioButton"})
    assert out.status == rb.UNREAD and not out.feedback
    # Judged as a toggle, not by the table signature: no "did nothing".
    ctx = SimpleNamespace(target=tab)
    assert rb._toggle(ctx)


def test_a_one_line_field_that_holds_the_text_twice_fails():
    title = {"role": "AXTextField", "title": "Title"}
    doubled = {**title, "value": "Coffee with SamCoffee with Sam"}
    for checked in (False, True):
        out = rb.judge_text(
            'type "Coffee with Sam"',
            "Coffee with Sam",
            doubled,
            secure=False,
            mail_body=False,
            client_checked=checked,
            field_before={**title, "value": "Coffee with Sam"},
        )
        assert out.status == rb.FAILED and "Coffee with SamCoffee with Sam" in out.feedback, checked
    same = rb.judge_text(
        "type x",
        "Coffee with Sam",
        {**title, "value": "coffee with  sam"},
        secure=False,
        mail_body=False,
        client_checked=False,
    )
    assert same.status == rb.OK
    # A text area may hold it twice on purpose (a list): contains still counts.
    area = {"role": "AXTextArea", "title": "Body", "value": "eggs eggs"}
    assert rb.judge_text("type x", "eggs", area, secure=False, mail_body=False, client_checked=False).status == rb.OK


def test_an_ok_toggle_line_reaches_the_planner_without_a_status_note():
    from freefall.brain.loop import Brain

    me = SimpleNamespace(feedback=[], cfg=BrainConfig(read_back=True), _refused_turn=False)
    line = 'press #1: read back, checkbox "Do Not Disturb" is now on.'
    out = rb.Readback(rb.OK, "change", feedback=line)
    note = asyncio.run(Brain._readback_outcome(me, None, out, None, None))
    assert note == "" and me.feedback == [line] and me._refused_turn is False


def test_a_play_button_that_swaps_its_label_says_its_new_label():
    # real-404: Play/Pause #21 pressed on turn after turn; the label is the state.
    play = {"role": "button", "title": "Play", "x": 495, "y": 567}
    after = [{"role": "AXButton", "title": "Pause", "x": 495, "y": 567}]

    async def read():
        return after

    ctx = rb.Context(
        read=read,
        stopping=lambda: False,
        changes=lambda: 3,  # the screen changed: before, that alone was OK
        before=[{**play, "role": "AXButton"}],
        changes0=1,
        target=play,
        wait_s=0.5,
    )
    out = asyncio.run(rb.read_back("change", "press #21", "", ctx))
    assert out.status == rb.OK and out.feedback == 'press #21: read back, the button now reads "Pause".'
    assert out.note == ""
    # Another button keeps the quick OK on motion, with no read.
    reads = []

    async def counted():
        reads.append(1)
        return after

    other = rb.Context(
        read=counted,
        stopping=lambda: False,
        changes=lambda: 3,
        before=[],
        changes0=1,
        target={"role": "button", "title": "Library", "x": 1, "y": 1},
        wait_s=0.5,
    )
    assert asyncio.run(rb.read_back("change", "press #2", "", other)).status == rb.OK and reads == []


def _settle_rules(monkeypatch, on):
    from freefall.brain import settle

    seen = []
    real = settle.ActOrWait.wait

    async def wait(self, since, **kw):
        seen.append(kw)
        return await real(self, since, **kw)

    monkeypatch.setattr(settle.ActOrWait, "wait", wait)
    brain, provider, backend, reads = _brain(["click 10 10\n", 'done "ok"\n'], read_back=on)
    asyncio.run(brain.run("test"))
    return [kw for kw in seen if kw.get("need_reaction")]


def test_after_a_read_back_the_settle_does_not_trust_the_frame_it_waited_through(monkeypatch):
    # real-310: the read-back's wait ran first, the settle then trusted the
    # frame that had come meanwhile and the next turn saw a half-loaded page.
    on = _settle_rules(monkeypatch, True)
    assert on and on[0]["trust_first"] is False
    off = _settle_rules(monkeypatch, False)
    assert off and off[0]["trust_first"] is True  # read-back off: the settle as before
