"""Write only when it must, on screen only: while a task runs, Freefall's say
lines reach the overlay only when the user must read them (a question, a
blocker, a report). The planner, its prompt and the run's ends are as before:
it is told nothing and decides nothing differently. No TCP, no model, no OS
input: real WebSocket frames to a dry-run session with a scripted planner."""

import asyncio

from test_say_stream import client, recv, send

from freefall.brain.prompt import system_prompt
from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import demo_planner, must_say, question_task


def replies(monkeypatch, *turns):
    """A planner whose n-th call writes turns[n] (the last one again after
    that), a few characters per chunk. Returns what each call was given, as text."""
    seen = []

    class Planner(FakeProvider):
        async def stream(self, *a, **kw):
            seen.append(f"{a} {kw}")
            text = turns[min(len(seen) - 1, len(turns) - 1)]
            for i in range(0, len(text), 6):
                await asyncio.sleep(0.002)
                yield text[i : i + 6]

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
    return seen


async def run_task(ws, text):
    """Every (type, data) until the task ends; acks each command (dry run)."""
    await send(ws, "input.text.append", text=text)
    seen = []
    async with asyncio.timeout(10):
        while True:
            kind, data = await recv(ws)
            seen.append((kind, data))
            if kind == "computer.commands":
                for c in data["cmds"]:
                    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
            if kind == "task.updated" and data.get("state") in ("done", "stopped"):
                return seen


def says(seen):
    return [d["text"] for k, d in seen if k == "say"]


def partials(seen):
    return [d for k, d in seen if k == "say.partial"]


def run(coro_fn):
    asyncio.run(coro_fn())


# ------------------------------------------------------------------ what the user sees


def test_narration_while_the_task_acts_never_reaches_the_overlay(monkeypatch):
    replies(monkeypatch, 'say "Opening the page first."\nclick 4 6\nsay "Clicked it."\ndone "ok"\n')

    async def go():
        async with client() as (ws, s):
            seen = await run_task(ws, "Open the news page")
            assert says(seen) == []
            assert partials(seen) == []  # held lines never stream either
            assert not [d for k, d in seen if k == "error"]

    run(go)


def test_narration_of_earlier_turns_is_dropped_when_the_next_turn_starts(monkeypatch):
    replies(monkeypatch, 'say "Opening Notes."\nclick 4 6\n', 'say "Typing the list."\nclick 5 6\n', 'done "ok"\n')

    async def go():
        async with client() as (ws, _):
            seen = await run_task(ws, "Make a packing list in Notes")
            assert says(seen) == []

    run(go)


def test_a_question_to_the_user_shows_even_in_a_turn_that_acts(monkeypatch):
    replies(monkeypatch, 'click 4 6\nsay "Which Bob do you mean?"\n', 'done "ok"\n')

    async def go():
        async with client() as (ws, _):
            seen = await run_task(ws, "Reply to Bob")
            assert says(seen) == ["Which Bob do you mean?"]

    run(go)


def test_a_say_only_turn_that_needs_the_user_shows_when_the_run_ends_asked(monkeypatch):
    replies(monkeypatch, 'say "I can\'t find a Docs link on this page."\n')

    async def go():
        async with client() as (ws, s):
            seen = await run_task(ws, "Click the Docs link")
            assert says(seen) == ["I can't find a Docs link on this page."]
            assert s.asked  # still a question for the user (needs_input)

    run(go)


def test_a_blockers_last_line_shows_when_the_run_stops(monkeypatch):
    # The same say and wait every turn: the run stops (stuck or out of turns),
    # and the user reads the last line once.
    replies(monkeypatch, 'say "The Send button is greyed out."\nwait 50\n')

    async def go():
        async with client() as (ws, _):
            seen = await run_task(ws, "Send the draft")
            assert says(seen) == ["The Send button is greyed out."]

    run(go)


def test_an_answer_to_a_question_streams_and_shows_as_before(monkeypatch):
    replies(monkeypatch, 'say "It says No search yet."\ndone "answered"\n')

    async def go():
        async with client() as (ws, _):
            seen = await run_task(ws, "What does the label say?")
            assert says(seen) == ["It says No search yet."]
            assert partials(seen)  # the card fills in while it streams

    run(go)


def test_a_task_that_only_reports_shows_its_report_on_done(monkeypatch):
    # No action ran: the say line is the whole reply (a count, a state).
    replies(monkeypatch, 'say "The Downloads folder holds 6 files."\ndone "6 files"\n')

    async def go():
        async with client() as (ws, _):
            seen = await run_task(ws, "Count the files in Downloads")
            assert says(seen) == ["The Downloads folder holds 6 files."]

    run(go)


def test_a_question_in_any_language_is_not_held():
    # Question words in English, or a question mark at the end in any language.
    assert question_task("Where is the Wi-Fi setting?")
    assert question_task("Où est le réglage Wi-Fi ?")
    assert not question_task("Open Safari")


def test_the_demo_models_disclosure_is_never_held():
    # Its say line is the first run's "This is a dry run ... post nothing"
    # (test_protocol_spec checks that frame reaches the client).
    assert demo_planner("fake:demo") and demo_planner("fake:Demo")
    assert not demo_planner("fake") and not demo_planner("openrouter:anthropic/claude-haiku-5.5")


def test_a_question_mark_in_any_script_must_be_said():
    assert must_say("Which one?") and must_say("¿Cuál?") and must_say("どれ？")
    assert not must_say("Opening Safari.")


# ------------------------------------------------------------------ the planner is not changed


def test_the_planner_prompt_is_as_on_main():
    p = system_prompt(app_client=True)
    assert 'say "short reply"         (spoken/printed to the user, keep it brief)' in p
    assert 'If you need the user, use say "...".' in p


def test_the_planner_is_told_nothing_about_held_lines(monkeypatch):
    calls = replies(monkeypatch, 'say "Opening Notes."\nclick 4 6\n', 'click 5 6\ndone "ok"\n')

    async def go():
        async with client() as (ws, _):
            await run_task(ws, "Make a packing list in Notes")
        assert len(calls) == 2
        assert "not shown" not in calls[1] and "Skip say lines" not in calls[1]

    run(go)


def test_a_say_only_narration_gets_one_more_turn(monkeypatch):
    # A turn that only reports a plan is not a question to the user: it gets
    # one more turn (brain/say_turn.py), which acts and finishes. Like any
    # narration in a run that acts, the display holds it.
    calls = replies(monkeypatch, 'say "I\'ll check the mailbox first."\n', 'click 4 6\ndone "ok"\n')

    async def go():
        async with client() as (ws, s):
            seen = await run_task(ws, "Forward the invoice to Dana")
            assert len(calls) == 2
            assert says(seen) == []
            assert not s.asked

    run(go)


def test_a_done_that_says_it_failed_does_not_end_as_done(monkeypatch):
    # It used to end as done, with only the display marking the failure. A
    # screen that looks finished scored such a done 1.00, so the task was
    # reported done; now the summary's own words end it not done, with the
    # model's reason shown (test_done_admits_failure.py).
    replies(monkeypatch, 'click 4 6\ndone "Not completed: could not duplicate budget.csv in Downloads."\n')

    async def go():
        async with client() as (ws, s):
            seen = await run_task(ws, "Duplicate budget.csv")
            assert [d for k, d in seen if k == "task.updated"][-1]["state"] != "done"
            errors = [d.get("message", "") for k, d in seen if k == "error"]
            assert "Not done: Not completed: could not duplicate budget.csv in Downloads." in errors, errors

    run(go)
