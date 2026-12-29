"""A planned task that ends without `done` says why, in the overlay, in
History and in brain.log (#96)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.brain import RunResult
from freefall.config import Config
from freefall.server.session import Session, failure_message


def finish(result=None, raises=None, monkeypatch=None):
    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        task = session.tasks.add("open my mail", activate=True)
        session.current = task.id

        async def fake_run(_):
            if raises:
                raise raises
            return result

        try:
            await session.plan(SimpleNamespace(run=fake_run, cfg=SimpleNamespace(guide=False), said=[]), task)
            errors = [c.kwargs for c in session.emit.await_args_list if c.args == ("error",)]
            return errors, session.tasks.notes(task.id), session.describe(session.tasks.get(task.id))["state"]
        finally:
            await session.close()

    return asyncio.run(run())


def test_model_error_reaches_the_user_history_and_log(monkeypatch, capsys):
    fake_key = "-".join(["sk", "test", "0123456789abcdef"])  # joined at runtime: not a literal for secret scanners
    monkeypatch.setenv("OPENAI_API_KEY", fake_key)
    result = RunResult("error", error=f"HTTPStatusError: 401 Unauthorized for key {fake_key}")
    errors, notes, state = finish(result)
    message = "Task failed: HTTPStatusError: 401 Unauthorized for key [redacted]"
    assert errors == [{"code": "error", "message": message}]
    assert notes == [message]
    assert state == "stopped"
    err = capsys.readouterr().err
    assert "401 Unauthorized" in err and fake_key not in err


@pytest.mark.parametrize(
    "result, message",
    [
        (RunResult("max_turns", turns=6), "Stopped after 6 turns without finishing"),
        (RunResult("timeout"), "Task exceeded its time limit"),
        (RunResult("max_turns", turns=1), "Stopped after 1 turn without finishing"),
        (
            RunResult("stuck", error="the same actions ran 3 turns in a row without finishing: click 746 519"),
            "Stopped: the same actions kept repeating without progress",
        ),
        (
            RunResult("unverified", summary="opened Mail", error="model said done but step_done p=0.20 < 0.5"),
            "Not finished: the screen did not show the task done",
        ),
    ],
)
def test_each_status_has_its_own_message(result, message):
    errors, notes, _ = finish(result)
    assert errors == [{"code": result.status, "message": message}]
    # History shows the failure message: never the claim of a done that was not accepted.
    assert notes == [message]


def test_unexpected_exception_is_named_not_hidden(capsys):
    errors, notes, state = finish(raises=ValueError("frame ring closed"))
    assert errors == [{"code": "task", "message": "Task failed: ValueError: frame ring closed"}]
    assert notes == ["Task failed: ValueError: frame ring closed"]
    assert state == "stopped"
    assert "frame ring closed" in capsys.readouterr().err


def test_done_is_not_an_error():
    errors, notes, _ = finish(RunResult("done", summary="opened Mail"))
    assert errors == [] and notes == ["opened Mail"]


FAKE_PASS = "-".join(["synthetic", "proxy", "pass"])  # built at runtime, not a literal credential


@pytest.mark.parametrize("sep", ["/", "@", "/c@x:"])
def test_planner_proxy_error_hides_the_password(monkeypatch, capsys, sep):
    # --provider openai-realtime behind a SOCKS proxy: a malformed proxy URL
    # comes back in the task error and must not reach the client, History or
    # brain.log, even where the error quotes the password outside the URL.
    from urllib.parse import quote

    password = "ab" + sep + FAKE_PASS
    monkeypatch.setenv("SOCKS_PROXY", "socks5h://user:" + quote(password, safe="") + "@127.0.0.1:9")
    error = f"InvalidProxy: socks5h://user:{password}@127.0.0.1:9 (password {password} rejected)"
    errors, notes, _ = finish(RunResult("error", error=error))
    shown = errors[0]["message"]
    assert shown.startswith("Task failed: InvalidProxy: socks5h://[redacted]@127.0.0.1:9")
    for text in (shown, notes[0], capsys.readouterr().err):
        assert FAKE_PASS not in text, text


def test_message_is_bounded():
    assert len(failure_message(RunResult("error", error="x" * 2000))) == 300


def test_provider_error_shows_the_providers_words():
    # Public #423: a Gemini planner that answers with nothing ended the task
    # with a generic failure; the reason is now the provider's own sentence.
    result = RunResult("error", error="ProviderError: Gemini blocked the request (SAFETY) and sent no reply")
    errors, notes, _ = finish(result)
    message = "Task failed: Gemini blocked the request (SAFETY) and sent no reply"
    assert errors == [{"code": "error", "message": message}]
    assert notes == [message]


def test_model_failure_names_the_model_not_verification(capsys):
    # A provider error (bad key, rate limit, network, unreadable reply) says
    # the model call failed and why; never "without verification".
    result = RunResult("error", error="HTTP 429 from api.openai.com: Rate limit reached (rate_limit_exceeded)")
    result.failed_model = "openai:gpt-6-luna"
    errors, notes, state = finish(result)
    message = (
        "Model call failed (openai:gpt-6-luna): HTTP 429 from api.openai.com: Rate limit reached (rate_limit_exceeded)"
    )
    assert errors == [{"code": "error", "message": message}]
    assert notes == [message] and state == "stopped"
    assert f"error: {message}" in capsys.readouterr().err


def test_multiline_error_is_one_line():
    message = failure_message(RunResult("error", error="HTTP 500\n<html>\n  oops"))
    assert message == "Task failed: HTTP 500 <html> oops"


@pytest.mark.parametrize("line", ['type "private note"', 'type #3 "private note"', 'type "truncated'])
def test_stuck_never_repeats_typed_text(line, capsys):
    # The repeat guard quotes the repeated lines; typed text stays out of the
    # overlay, History and brain.log (from public #276 by 5aranx).
    result = RunResult("stuck", summary=line, error=f"skipped a third attempt at the same actions: click 10 10; {line}")
    errors, notes, _ = finish(result)
    for text in (errors[0]["message"], notes[0], capsys.readouterr().err):
        assert "private note" not in text and "truncated" not in text


def test_timeout_is_logged(capsys):
    errors, notes, _ = finish(raises=TimeoutError())
    assert errors == [{"code": "timeout", "message": "Task exceeded its time limit"}]
    assert "timeout: Task exceeded its time limit" in capsys.readouterr().err


@pytest.mark.parametrize("reason", ["User stopped the task", "Drive consent was withdrawn", "The session closed"])
def test_explicit_stop_records_fixed_reason_not_request(reason, capsys):
    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        task = session.tasks.add("private request text", activate=True)
        session.current = task.id
        session.job = asyncio.create_task(asyncio.sleep(5))
        try:
            await session.stop(False, reason=reason)
            assert session.current is None and session.job.cancelled()
            assert session.describe(session.tasks.get(task.id))["state"] == "stopped"
            assert session.tasks.notes(task.id) == [reason]
        finally:
            await session.close()

    asyncio.run(run())
    logged = capsys.readouterr().err
    assert f"stopped: {reason}" in logged and "private request text" not in logged


def _client_event(session, kind, **data):
    import json

    return session.receive(json.dumps({"type": kind, "id": "evt_c1", "session": session.id, "ts": 0.1, "data": data}))


@pytest.mark.parametrize(
    ("scope", "reason"),
    [
        ("user-input", "User input interrupted the task"),
        ("escape", "User stopped the task"),
        ("permission", "The app stopped the task"),  # not the user's stop (public #2980)
    ],
)
def test_an_input_nack_names_who_stopped_the_task(scope, reason, capsys):
    """Public #2980: a nack stops the task with a fixed reason in History."""

    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        session.live_stop = AsyncMock()
        task = session.tasks.add("private request text", activate=True)
        session.current = task.id
        session.job = asyncio.create_task(asyncio.sleep(5))
        try:
            await _client_event(session, "computer.input.nack", scope=scope, cmd_ids=[], released=[])
            assert session.current is None and session.tasks.notes(task.id) == [reason]
        finally:
            await session.close()

    asyncio.run(run())
    logged = capsys.readouterr().err
    assert f"stopped: {reason}" in logged and "private request text" not in logged


def test_a_connected_agent_stop_is_not_called_the_users():
    """Public #2980: an MCP client's stop says so in History."""

    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        task = session.tasks.add("open my mail", activate=True)
        session.current = task.id
        session.job = asyncio.create_task(asyncio.sleep(5))
        try:
            assert await session.call("stop") == {"stopped": True}
            assert session.tasks.notes(task.id) == ["A connected agent stopped the task"]
        finally:
            await session.close()

    asyncio.run(run())


@pytest.mark.parametrize("running", [True, False])
def test_a_dismissed_task_says_the_user_dismissed_it(running):
    """Public #2980: dismissing a task, running or not, notes why once."""

    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        task = session.tasks.add("open my mail", activate=True)
        if running:
            session.current = task.id
            session.job = asyncio.create_task(asyncio.sleep(5))
        try:
            await _client_event(session, "task.dismiss", task_id=task.id)
            assert session.tasks.notes(task.id) == ["User dismissed the task"]
            assert session.describe(session.tasks.get(task.id))["state"] == "stopped"
        finally:
            await session.close()

    asyncio.run(run())
