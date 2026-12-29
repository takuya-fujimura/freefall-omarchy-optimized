"""A key line held back because an earlier line of the same turn moved focus
to a new window is explained to the planner (Brain._focus_mover_feedback).

Found when a copy-into-TextEdit task sent `open "TextEdit"`, `press cmd+n`,
`type ...` three turns running. The client refused each type as a stale target (focus
moved to the new document after the turn's screen), the planner was told
only that the screen changed, and every turn opened another document until
the turn limit.

Fake planner and executor results: no model, screen or input.
"""

import asyncio

from freefall.act.executor import ExecResult
from freefall.brain import loop
from brain_host import as_brain_host
from test_brain import _live

TYPE = 'type "Mount Everest: 8,849 m"'


def run(monkeypatch, script, moved=True):
    as_brain_host(monkeypatch, "macos")
    brain, _, _, _ = _live(script, platform="macos")
    original = brain.executor.execute
    typed = []

    async def execute(cmd, frame):
        if cmd.verb == "press" and "n" in cmd.args.get("keys", ()):
            res = ExecResult(cmd)
            res.observed = {"focus_changed": "true" if moved else "false", "focus_role": "AXTextArea"}
            return res
        if cmd.verb == "type" and not typed:
            typed.append(cmd)
            return ExecResult(cmd, error="stale_target")
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("copy how tall Mount Everest is into a new TextEdit document"))
    # A plain brain stops at the failed line; a session waits for a new frame
    # and plans again with this feedback in the next turn's context.
    return "\n".join(brain.feedback)


def test_a_type_held_back_after_cmd_n_names_the_line_that_moved_focus(monkeypatch):
    told = run(monkeypatch, [f"press cmd+n\n{TYPE}\n", f'{TYPE}\ndone "Typed it."\n'])
    want = loop.FOCUS_MOVER_FEEDBACK.format(line=TYPE, mover="press cmd+n")
    assert want in told
    assert "Do not write press cmd+n again" in told


def test_a_stale_target_with_no_focus_move_before_it_adds_nothing(monkeypatch):
    # cmd+b moves no focus, and its ack does not say focus_changed.
    told = run(monkeypatch, [f"press cmd+b\n{TYPE}\n", f'{TYPE}\ndone "Typed it."\n'])
    assert "moved keyboard focus to a new window" not in told


def test_cmd_n_counts_as_the_mover_even_when_its_ack_does_not_say_so(monkeypatch):
    # set f multi-005 p2: cmd+n acked with no focus_changed, the type after it
    # held back, and only the generic feedback came.
    told = run(monkeypatch, [f"press cmd+n\n{TYPE}\n", f'{TYPE}\ndone "Typed it."\n'], moved=False)
    assert loop.FOCUS_MOVER_FEEDBACK.format(line=TYPE, mover="press cmd+n") in told


def test_an_open_and_the_tab_and_address_keys_count_as_movers(monkeypatch):
    for mover in ('open "TextEdit"', "press cmd+t", "press cmd+l"):
        told = run(monkeypatch, [f"{mover}\n{TYPE}\n", f'{TYPE}\ndone "Typed it."\n'])
        assert loop.FOCUS_MOVER_FEEDBACK.format(line=TYPE, mover=mover) in told, mover


def test_the_last_mover_of_the_turn_is_named(monkeypatch):
    told = run(monkeypatch, [f'open "TextEdit"\npress cmd+n\n{TYPE}\n', f'{TYPE}\ndone "Typed it."\n'], moved=False)
    assert loop.FOCUS_MOVER_FEEDBACK.format(line=TYPE, mover="press cmd+n") in told


def test_the_same_key_held_back_is_told_to_check_the_field_not_never_to_write_it(monkeypatch):
    # set g real-231 p3: the first Return opened Finder's rename field (focus_changed), the
    # type ran, and the Return meant to save it was held back. "Do not write press return
    # again" forbade the line it needed.
    as_brain_host(monkeypatch, "macos")
    brain, _, _, _ = _live(
        ['press return\ntype "final-report.txt"\npress return\n', 'done "Renamed."\n'], platform="macos"
    )
    original = brain.executor.execute
    returns = []

    async def execute(cmd, frame):
        if cmd.verb == "press" and "return" in cmd.args.get("keys", ()):
            returns.append(cmd)
            if len(returns) == 1:
                res = ExecResult(cmd)
                res.observed = {"focus_changed": "true", "focus_role": "AXTextField"}
                return res
            if len(returns) == 2:
                return ExecResult(cmd, error="stale_target")
        return await original(cmd, frame)

    brain.executor.execute = execute
    asyncio.run(brain.run("rename report.txt on my Desktop to final-report.txt"))
    told = "\n".join(brain.feedback)
    assert loop.FOCUS_MOVER_SAME_KEY.format(line="press return") in told
    assert "Do not write press return again" not in told
