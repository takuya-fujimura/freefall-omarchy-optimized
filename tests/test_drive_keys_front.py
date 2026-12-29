"""Drive key lines go only to the app the task types into.

The gate harness fault run (sim-noise-faults, 100 cases) found 49 key lines
that landed in another app. After another app took focus, a plain press or
type still went to the new front app (42 in TextEdit), and 7 went out while
the app just opened was still launching. Element presses were already
refused as stale. Now a press, type or key hold in Drive runs only when a
fresh front-app report names the task's app. A late report is waited for, up
to FOCUS_REPORT_LAG_S. Otherwise the line is refused as a stale target and
never posted, and the planner is told which app is in front.

Only clients that report the front app (the Mac app). Windows and Linux
send none, and their lines run as before. Background posts keys to the
target's process, so it is unchanged.

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio

import pytest

from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client, frame, send, until
from waits import at_once

from freefall.server import dispatch


async def ack(ws, c, **observed):
    result = dict(cmd_id=c["cmd_id"], at=1, ok=True)
    if observed:
        result["observed"] = observed
    await send(ws, "computer.command.results", results=[result])


async def front(ws, app):
    await asyncio.sleep(0.05)  # after the brain noted the line that moved focus
    await send(ws, "client.state", held=[], frontmost_app=app)


async def next_line(ws):
    return (await until(ws, "computer.commands"))["cmds"][0]


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_type_after_another_app_took_focus_is_refused_never_posted(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(
        monkeypatch,
        [["click 10 10", 'type "hello"'], ['open "Notes"', 'type "hello"', 'done "typed"']],
        seen,
    )

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            await send(ws, "client.state", held=[], frontmost_app="Notes")
            await send(ws, "input.text.append", text="type hello in Notes")
            c = await next_line(ws)
            lines.append(c["line"])
            await ack(ws, c)
            await front(ws, "TextEdit")  # TextEdit takes focus
            await ws.send(frame(seq=18, color="gray"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            c = await next_line(ws)
            lines.append(c["line"])
            await ack(ws, c, open="app", opened_app="Notes")
            await front(ws, "Notes")
            for _ in range(2):
                c = await next_line(ws)
                lines.append(c["line"])
                await ack(ws, c)
            await until(ws, "task.updated", state="done")
            return lines

    lines = asyncio.run(run())
    assert lines == ["click 10 10", 'open "Notes"', 'type "hello"', 'done "typed"'], lines
    feedback = seen[1][1]
    assert 'type "hello" did not run: TextEdit is in front, not Notes' in feedback
    assert 'Write open "Notes" to go back first' in feedback


@pytest.mark.parametrize(
    "named, arrives, sent",
    [
        ("Notes", 0.4, True),
        ("Notes", None, False),
        # A cold launch: the app is not in the running list yet, so the
        # client sends no opened_app. The name asked for is expected.
        (None, None, False),
        (None, 0.4, True),
    ],
)
def test_a_type_while_the_opened_app_is_still_launching_waits_for_it(monkeypatch, named, arrives, sent):
    # The app opened is still launching: the client still reports Finder in
    # front. A report naming it within the lag window lets the type go to it;
    # none, and the type is refused instead of landing in Finder.
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [['open "Notes"', 'type "hello"'], ['done "not yet"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 3
            await send(ws, "client.state", held=[], frontmost_app="Finder")
            await send(ws, "input.text.append", text="open Notes and type hello")
            c = await next_line(ws)
            lines.append(c["line"])
            await ack(ws, c, open="app", **({"opened_app": named} if named else {}))
            await front(ws, "Finder")  # fresh, but the launch is not done
            if arrives is not None:
                await asyncio.sleep(arrives)
                # Case-blind: "notes" is the Notes the line asked for.
                await send(ws, "client.state", held=[], frontmost_app="Notes" if named else "notes")
            else:
                await asyncio.sleep(0.3)
                await ws.send(frame(seq=18, color="gray"))
                await send(ws, "media.frame.meta", seq=18, display=7)
            c = await next_line(ws)
            lines.append(c["line"])
            await ack(ws, c)
            return lines

    lines = asyncio.run(run())
    if sent:
        assert lines == ['open "Notes"', 'type "hello"'], lines
    else:
        assert lines == ['open "Notes"', 'done "not yet"'], lines
        assert 'type "hello" did not run: Finder is in front, not Notes' in seen[1][1]


@pytest.mark.parametrize(
    "mode, platform, line",
    [
        ("background", "macos", 'type "hello"'),  # keys go to the target's process
        ("drive", "windows", 'type "hello"'),  # no front-app reports: as before
        ("drive", "linux", "press return"),
        ("drive", "macos", "release shift"),  # a release always runs
    ],
)
def test_where_the_check_does_not_apply(monkeypatch, mode, platform, line):
    from freefall.commands import parse_line

    as_brain_host(monkeypatch, platform)

    async def run():
        async with client(mode, platform=platform, drive_consent=True, target_app="FixtureApp") as (ws, s):
            s.platform = platform
            s.state["frontmost_app"] = "TextEdit"
            b = s.brain(planning=True)
            cmd = parse_line(line, width=128, height=96)
            return await b.keys_elsewhere(cmd)

    assert asyncio.run(run()) is False


def test_a_drive_type_with_the_task_app_in_front_runs_at_once(monkeypatch):
    from freefall.commands import parse_line

    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            await send(ws, "client.state", held=[], frontmost_app="Notes")
            for _ in range(100):
                if s.state.get("frontmost_app") == "Notes":
                    break
                await asyncio.sleep(0.01)
            b = s.brain(planning=True)
            b._key_app = "Notes"
            # At once: it never waits for a later report. (A 50 ms bound on the
            # loop's clock, which ticks every 15.6 ms on Windows, could fail on
            # a busy runner.)
            return at_once(b.keys_elsewhere(parse_line('type "hello"', width=128, height=96)))

    assert asyncio.run(run()) is False


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_report_read_after_the_click_counts_even_before_its_result(monkeypatch):
    # The client read the screen after the click ran (after_cmd names it) and
    # its report came just before the click's result: fresh, so the type
    # goes at once instead of waiting out the lag window.
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 10 10", 'type "hello"', 'done "typed"']], seen)

    async def run():
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            # This fake client never answers ax.query: a read-back would wait
            # out its reply timeout, which is not the focus lag measured here.
            s.cfg.read_back = False
            await send(ws, "client.state", held=[], frontmost_app="Notes")
            await send(ws, "input.text.append", text="type hello in Notes")
            c = await next_line(ws)
            focus = dict(role="AXTextArea", title="Body", after_cmd=c["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app="Notes", ax_focus=focus)
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            await ack(ws, c)
            c = await next_line(ws)
            took = loop.time() - t0
            await ack(ws, c)
            return c["line"], took

    line, took = asyncio.run(run())
    assert line == 'type "hello"'
    # Not the lag wait (FOCUS_REPORT_LAG_S, 1.2 s); a bound well under it,
    # with room for a busy runner.
    assert took < dispatch.FOCUS_REPORT_LAG_S - 0.2, f"the type waited {took:.2f} s"


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_refused_key_line_does_not_block_the_next_one(monkeypatch):
    # The refused type was never posted, so it moved no focus: a report the
    # client read after its last posted line (the click) is still fresh, and
    # the next type goes at once.
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 10 10", 'type "a"'], ['type "b"', 'done "typed"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            await send(ws, "client.state", held=[], frontmost_app="Notes")
            await send(ws, "input.text.append", text="type in Notes")
            click = await next_line(ws)
            lines.append(click["line"])
            await ack(ws, click)
            await front(ws, "TextEdit")  # took focus: type "a" is refused
            await asyncio.sleep(1.4)
            focus = dict(role="AXTextArea", title="Body", after_cmd=click["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app="Notes", ax_focus=focus)
            await ws.send(frame(seq=18, color="gray"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            for _ in range(2):
                c = await next_line(ws)
                lines.append(c["line"])
                await ack(ws, c)
            return lines

    lines = asyncio.run(run())
    assert lines == ["click 10 10", 'type "b"', 'done "typed"'], lines


async def refuse(ws, c, error="stale_target", **observed):
    result = dict(cmd_id=c["cmd_id"], at=1, ok=False, error=error)
    if observed:
        result["observed"] = observed
    await send(ws, "computer.command.results", results=[result])


GAVE_BACK = "Freefall was in front; the app the user was in is in front again, nothing was posted"


def refused_click_then_key(monkeypatch, **observed):
    """click, a second click the client refuses as stale (with `observed`),
    then press cmd+c on the next turn with no report after the refusal.
    Returns the lines sent and the planner's prompts."""
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 10 10", "click 20 20"], ["press cmd+c", 'done "copied"'], ['done "copied"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            await send(ws, "client.state", held=[], frontmost_app="Finder")
            await send(ws, "input.text.append", text="copy the file in Finder")
            first = await next_line(ws)
            lines.append(first["line"])
            focus = dict(role="AXOutline", title="list view", after_cmd=first["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app="Finder", ax_focus=focus)
            await ack(ws, first)
            second = await next_line(ws)
            lines.append(second["line"])
            await refuse(ws, second, **observed)
            await ws.send(frame(seq=18, color="gray"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            seq = 18
            while True:  # up to the first done: a refused key line may cut its turn
                try:
                    c = await asyncio.wait_for(next_line(ws), 2.0)
                except asyncio.TimeoutError:
                    seq += 1  # the next turn plans on a newer frame
                    await ws.send(frame(seq=seq, color="gray"))
                    await send(ws, "media.frame.meta", seq=seq, display=7)
                    continue
                lines.append(c["line"])
                await ack(ws, c)
                if c["line"].startswith("done"):
                    return lines

    return asyncio.run(run()), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_click_that_brought_another_app_forward_refuses_keys_for_the_old_one(monkeypatch):
    # The Mac client holds a click's report for a quiet window: when the
    # click brings another app forward (late, after it returned), the
    # activation report names that app and is read after the click. A key
    # line planned for the app before is then refused, never posted there.
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 10 10", "press cmd+c"], ['done "stopped"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 3
            await send(ws, "client.state", held=[], frontmost_app="Finder")
            await send(ws, "input.text.append", text="copy the file in Finder")
            click = await next_line(ws)
            lines.append(click["line"])
            await ack(ws, click)
            focus = dict(role="AXTextArea", title="Body", after_cmd=click["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app="TextEdit", ax_focus=focus)
            await ws.send(frame(seq=18, color="gray"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            c = await next_line(ws)
            lines.append(c["line"])
            await ack(ws, c)
            return lines

    lines = asyncio.run(run())
    assert lines == ["click 10 10", 'done "stopped"'], lines
    assert "press cmd+c did not run: TextEdit is in front, not Finder" in seen[1][1]


def test_a_report_naming_a_folder_open_lets_the_paste_go_at_once(monkeypatch):
    # After an open of a folder the key app is unknown until a report names a
    # line at or after the open (finder-004: a paste waited out the lag and
    # was refused). The Mac client now sends that report shortly after the
    # open; with it, the paste goes at once.
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [['open "Downloads"', "press cmd+v", 'done "pasted"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            await send(ws, "client.state", held=[], frontmost_app="Finder")
            await send(ws, "input.text.append", text="paste the file into Downloads")
            opened = await next_line(ws)
            lines.append(opened["line"])
            focus = dict(role="AXOutline", title="list view", after_cmd=opened["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app="Finder", ax_focus=focus)
            await ack(ws, opened, open="folder")
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            c = await next_line(ws)
            took = loop.time() - t0
            lines.append(c["line"])
            await ack(ws, c)
            return lines, took

    lines, took = asyncio.run(run())
    assert lines == ['open "Downloads"', "press cmd+v"], lines
    assert took < dispatch.FOCUS_REPORT_LAG_S - 0.2, f"the paste waited {took:.2f} s"


def link_then_type(monkeypatch, address, report_app, **opened):
    """open `address` with Slack in front, a fresh report naming `report_app`
    (after_cmd = the open), then a type line. Returns the lines sent (up to
    the first done) and the planner's prompts."""
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [[f'open "{address}"', 'type "hello"'], ['done "stopped"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 3
            await send(ws, "client.state", held=[], frontmost_app="Slack")
            await send(ws, "input.text.append", text="write hello there")
            opened_line = await next_line(ws)
            lines.append(opened_line["line"])
            focus = dict(role="AXTextArea", title="Message", after_cmd=opened_line["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app=report_app, ax_focus=focus)
            await ack(ws, opened_line, **opened)
            seq = 18
            while True:
                try:
                    c = await asyncio.wait_for(next_line(ws), 2.0)
                except asyncio.TimeoutError:
                    seq += 1  # the next turn plans on a newer frame
                    await ws.send(frame(seq=seq, color="gray"))
                    await send(ws, "media.frame.meta", seq=seq, display=7)
                    continue
                lines.append(c["line"])
                await ack(ws, c)
                if c["line"].startswith("done"):
                    return lines

    return asyncio.run(run()), seen


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize(
    "address,kind", [("https://example.com", "url"), ("mailto:a@example.com", "draft")], ids=["link", "draft"]
)
def test_a_report_naming_the_old_app_after_a_link_never_lets_keys_run(monkeypatch, address, kind):
    # A browser or Mail can come forward after the client's report: a fresh
    # report then still names the app the task was in. Keys planned for the
    # new window must not go there.
    lines, seen = link_then_type(monkeypatch, address, "Slack", open=kind)
    assert lines == [f'open "{address}"', 'done "stopped"'], lines
    assert any('type "hello" did not run: Slack is still in front' in turn[1] for turn in seen[1:]), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_link_the_client_names_waits_for_that_app(monkeypatch):
    # The client named the browser it handed the link to: a report naming the
    # old app is refused, one naming the browser lets the keys go.
    lines, seen = link_then_type(monkeypatch, "https://example.com", "Slack", open="url", opened_app="Safari")
    assert lines == ['open "https://example.com"', 'done "stopped"'], lines
    assert any('type "hello" did not run: Slack is in front, not Safari' in turn[1] for turn in seen[1:]), seen
    lines, _ = link_then_type(monkeypatch, "https://example.com", "Safari", open="url", opened_app="Safari")
    assert lines == ['open "https://example.com"', 'type "hello"', 'done "stopped"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_after_a_link_a_report_naming_another_app_gives_the_key_app(monkeypatch):
    lines, _ = link_then_type(monkeypatch, "https://example.com", "Safari", open="url")
    assert lines == ['open "https://example.com"', 'type "hello"', 'done "stopped"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_click_refused_after_giving_the_keyboard_back_still_moved_focus(monkeypatch):
    # Freefall was in front: the client brought the user's app forward, then
    # refused the click as a stale target. That moved focus, so cmd+c waits
    # for a report naming the line after it, and with none it is refused.
    lines, seen = refused_click_then_key(monkeypatch, detail=GAVE_BACK)
    assert lines == ["click 10 10", "click 20 20", 'done "copied"'], lines
    assert any("press cmd+c did not run: the app in front is not known yet" in turn[1] for turn in seen[1:]), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_click_refused_before_posting_does_not_block_the_next_key(monkeypatch):
    # A live run (Finder, move a file): the client refused the batch's second
    # click as a stale target (its frame was too old where the screen had
    # changed) and posted nothing. The brain still marked focus moved by that
    # click, no client report ever named it, and cmd+c on the next turn
    # waited out the lag and was refused: "the app in front is not known
    # yet", while the client said Finder was in front. Nothing was posted,
    # so the report read after the first click still counts.
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, [["click 10 10", "click 20 20"], ["press cmd+c", 'done "copied"']], seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 4
            await send(ws, "client.state", held=[], frontmost_app="Finder")
            await send(ws, "input.text.append", text="copy the file in Finder")
            first = await next_line(ws)
            lines.append(first["line"])
            focus = dict(role="AXOutline", title="list view", after_cmd=first["cmd_id"])
            await send(ws, "client.state", held=[], frontmost_app="Finder", ax_focus=focus)
            await ack(ws, first)
            second = await next_line(ws)
            lines.append(second["line"])
            await refuse(ws, second)
            await ws.send(frame(seq=18, color="gray"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            for _ in range(2):
                c = await next_line(ws)
                lines.append(c["line"])
                await ack(ws, c)
            return lines

    lines = asyncio.run(run())
    assert lines == ["click 10 10", "click 20 20", "press cmd+c", 'done "copied"'], lines
    assert not any("not known yet" in turn[1] for turn in seen[1:]), seen


def test_only_a_pointer_line_refused_with_nothing_posted_keeps_focus():
    from freefall.act.executor import ExecResult
    from freefall.brain.loop import pointer_refused_unposted as posted_nothing
    from freefall.commands import parse_line

    def line(raw):
        return parse_line(raw, width=128, height=96)

    assert posted_nothing(line("click 10 10"), ExecResult(line("click 10 10"), error="stale_target"))
    assert posted_nothing(line("double 10 10"), ExecResult(line("double 10 10"), error="stale_target"))
    # Ran, or may have: focus may have moved.
    assert not posted_nothing(line("click 10 10"), ExecResult(line("click 10 10")))
    assert not posted_nothing(line("click 10 10"), ExecResult(line("click 10 10"), error="no acknowledgement"))
    # The client gave the keyboard back to the user's app before refusing.
    gave_back = ExecResult(line("click 10 10"), error="stale_target", refusal_detail=GAVE_BACK)
    assert not posted_nothing(line("click 10 10"), gave_back)
    # A key line refused as stale can follow a closed command box; an
    # element press can follow a raised window.
    assert not posted_nothing(line("press cmd+c"), ExecResult(line("press cmd+c"), error="stale_target"))
    assert not posted_nothing(line('type "x"'), ExecResult(line('type "x"'), error="stale_target"))
