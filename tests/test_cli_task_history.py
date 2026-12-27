"""One-shot CLI requests share a database, not a task's notes."""

import sys
from contextlib import closing
from threading import Thread

from freefall import cli
from freefall.act.quartz import DryRunBackend
from freefall.brain.prompt import system_prompt
from freefall.providers.fake import FakeProvider
from freefall.tasks import TaskStore
from test_voice_local import _fake_capture


class _CliSys:
    """sys as cli sees it, with `platform` fixed; everything else is the real sys."""

    def __init__(self, platform):
        self.platform = platform

    def __getattr__(self, name):
        return getattr(sys, name)


def pin_cli_platform(monkeypatch, platform="linux"):
    """cli reads sys.platform as `platform` (as tests/test_windows_policy.py
    pins it). On Windows cli refuses --live with --no-tap, since live input
    there needs the Esc and user-input hooks. These tests check the acting
    lock and the task rows, not that refusal, so they pin a platform cli has
    no special case for and run the same on every host."""
    monkeypatch.setattr(cli, "sys", _CliSys(platform))


def run_request(monkeypatch, tmp_path, title, script, *, max_turns=3):
    _fake_capture(monkeypatch)
    planner = script if isinstance(script, FakeProvider) else FakeProvider(script=script)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: planner)
    cfg = cli.Config(
        provider="fake:scripted",
        decider="fake",
        data_dir=str(tmp_path),
        runs_dir=str(tmp_path / "runs"),
        max_turns=max_turns,
    )
    monkeypatch.setattr(cli, "load_config", lambda *_: cfg)
    assert cli.main(["run", "--text", title, "--no-tap"]) == 0
    return [call["messages"][-1].content for call in planner.calls]


def test_new_request_never_uses_the_previous_task_for_notes(monkeypatch, tmp_path):
    run_request(monkeypatch, tmp_path, "first job", 'note "blue sample"\ndone "finished"\n')
    prompts = run_request(monkeypatch, tmp_path, "second job", 'note "green sample"\ndone "finished"\n')
    assert "blue sample" not in prompts[0] and "first job" not in prompts[0]
    assert "[active] second job" in prompts[0]
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        assert [(t.title, t.status) for t in store.list()] == [("first job", "done"), ("second job", "done")]
        assert store.notes(1) == ["blue sample"]
        assert store.notes(2) == ["green sample"]


def test_another_cli_process_cannot_redirect_a_pending_note(monkeypatch, tmp_path):
    class Overlap(FakeProvider):
        async def stream(self, *args, **kwargs):
            if not self.calls:
                # Another CLI request starts while this one awaits its first response.
                with closing(TaskStore(tmp_path / "tasks.sqlite")) as other:
                    other.add("parallel job", activate=True)
                    other.note("parallel note")
            async for chunk in super().stream(*args, **kwargs):
                yield chunk

    planner = Overlap(script=['note "my note"\n', 'done "ok"\n'])
    prompts = run_request(monkeypatch, tmp_path, "my job", planner)
    assert "my note" in prompts[1] and "parallel note" not in prompts[1]
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        assert store.notes(1) == ["my note"] and store.notes(2) == ["parallel note"]
        assert store.get(1).status == "done" and store.active().id == 2


def test_a_job_that_runs_during_startup_does_not_duplicate_the_request(monkeypatch, tmp_path):
    from freefall.brain import Brain

    run = Brain._run

    async def another_job_takes_and_frees_the_active_slot(self, task):
        # Between this request's registration (under the acting lock) and its first turn.
        with closing(TaskStore(tmp_path / "tasks.sqlite")) as other:
            job = other.add("parallel job", activate=True)
            other.done(job.id)
        return await run(self, task)

    monkeypatch.setattr(Brain, "_run", another_job_takes_and_frees_the_active_slot)
    prompts = run_request(monkeypatch, tmp_path, "my job", 'done "ok"\n')
    assert "[active] my job" in prompts[0]
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        assert [(t.title, t.status) for t in store.list()] == [("my job", "done"), ("parallel job", "done")]


def test_an_unfinished_task_can_be_explicitly_reactivated(monkeypatch, tmp_path):
    run_request(monkeypatch, tmp_path, "unfinished", 'note "old note"\n', max_turns=1)
    prompts = run_request(monkeypatch, tmp_path, "new job", ["task activate 1\n", 'note "follow up"\ndone "ok"\n'])
    assert "[queued] unfinished" in prompts[0] and "old note" not in prompts[0]
    assert "[active] unfinished" in prompts[1] and "old note" in prompts[1]
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        assert store.active().id == 1 and store.get(2).status == "done"
        assert store.notes(1) == ["old note", "follow up"]


def test_a_rerun_of_the_same_request_closes_only_its_own_earlier_attempts(monkeypatch, tmp_path):
    # A run that ends on max_turns leaves its request unfinished (public #3034). Re-running
    # the same --text closes those attempts. Another unfinished task stays resumable.
    run_request(monkeypatch, tmp_path, "other job", 'note "other note"\n', max_turns=1)
    run_request(monkeypatch, tmp_path, "same job", 'note "first try"\n', max_turns=1)
    prompts = run_request(monkeypatch, tmp_path, "same job", 'note "second try"\n', max_turns=1)
    assert "[queued] other job" in prompts[0] and "[active] same job" in prompts[0]
    assert "#2 [" not in prompts[0] and "first try" not in prompts[0]
    prompts = run_request(monkeypatch, tmp_path, "same job", 'done "ok"\n')
    assert "[queued] other job" in prompts[0] and "#3 [" not in prompts[0] and "second try" not in prompts[0]
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        assert [(t.id, t.status) for t in store.list()] == [(1, "queued"), (2, "done"), (3, "done"), (4, "done")]
        # Each closed attempt is in the history as closed, not finished, and keeps its notes.
        rows = store.db.execute("SELECT task_id, text FROM history WHERE kind='task_closed' ORDER BY id").fetchall()
        assert rows == [(2, "superseded by a re-run"), (3, "superseded by a re-run")]
        rows = store.db.execute("SELECT task_id FROM history WHERE kind='task_done' ORDER BY id").fetchall()
        assert rows == [(4,)]
        assert store.notes(1) == ["other note"] and store.notes(2) == ["first try"]
        assert store.notes(3) == ["second try"] and store.notes(4) == []


def test_explicit_task_done_does_not_load_all_notes_or_log_completion_twice(monkeypatch, tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        previous = store.add("previous")
        store.note("old note")
        store.done(previous.id)
    prompts = run_request(monkeypatch, tmp_path, "new job", ["task done 2\n", 'done "finished"\n'])
    assert "old note" not in prompts[1]
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        rows = store.db.execute("SELECT task_id FROM history WHERE kind='task_done' ORDER BY id").fetchall()
        assert rows == [(1,), (2,)]


def test_newly_active_task_gets_its_own_note(monkeypatch, tmp_path):
    script = 'task done 1\ntask add "follow up"\nnote "review later"\ndone "ok"\n'
    run_request(monkeypatch, tmp_path, "new job", script)
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        assert store.active().title == "follow up"
        assert store.notes(1) == [] and store.notes(2) == ["review later"]


def test_the_prompt_says_the_tasks_block_is_context_not_the_task():
    # Public #3034: a small planner saw Tasks: next to task done ID and wrote
    # task done 9 for an id that does not exist instead of doing the Task line.
    prompt = system_prompt("pixels", platform="macos", app_client=True)
    line = next(l for l in prompt.splitlines() if l.startswith("- Your task is the Task line."))
    assert (
        prompt.index("How to work:")
        < prompt.index(line)
        < prompt.index('- When the task is complete, write done "summary".')
    )
    for word in (
        "Tasks: block",
        "unfinished tasks, yours included",
        "#ID [status] title",
        "task activate ID",
        "task done ID",
    ):
        assert word in line


def run_live_with_a_second_run_during_it(monkeypatch, tmp_path, second_args):
    """A live CLI run of "same job"; while it waits for its first model reply, a second
    `cli.main(second_args)` starts in a thread of its own, as another process would.
    Returns the second run's exit code and the task rows it left behind, read before
    the first run goes on. Nothing real is injected: the input backend only records."""
    _fake_capture(monkeypatch)
    pin_cli_platform(monkeypatch)
    monkeypatch.setattr("freefall.act.backend.make_input_backend", lambda live: DryRunBackend())
    seen = []

    class DuringFirstReply(FakeProvider):
        started = False

        async def stream(self, *args, **kwargs):
            if not self.started:
                self.started = True
                codes = []
                second = Thread(target=lambda: codes.append(cli.main(second_args)))
                second.start()
                second.join()
                with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
                    seen.append((codes, [(t.id, t.status) for t in store.list()]))
            async for chunk in super().stream(*args, **kwargs):
                yield chunk

    planner = DuringFirstReply(script=['done "ok"\n'])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: planner)
    cfg = cli.Config(  # a real model's spec: a scripted one is refused before the lock is asked for
        provider="ollama:test",
        decider="fake",
        data_dir=str(tmp_path),
        runs_dir=str(tmp_path / "runs"),
        max_turns=3,
    )
    monkeypatch.setattr(cli, "load_config", lambda *_: cfg)
    assert cli.main(["run", "--live", "--yes-live", "--text", "same job", "--no-tap"]) == 0
    [(code, rows)] = seen
    return code[0], rows


def test_a_second_live_run_of_the_same_text_while_the_first_acts_leaves_its_task_active(monkeypatch, tmp_path):
    # Public #3034 review: the second run is refused by the acting lock and must have
    # touched nothing, neither the acting run's task nor a row of its own.
    code, rows = run_live_with_a_second_run_during_it(
        monkeypatch, tmp_path, ["run", "--live", "--yes-live", "--text", "same job", "--no-tap"]
    )
    assert code == 2 and rows == [(1, "active")]


def test_a_dry_run_of_the_same_text_beside_an_acting_run_does_not_close_its_task(monkeypatch, tmp_path):
    # The dry-run takes no lock and runs beside the acting run. It must not close that run's task.
    code, rows = run_live_with_a_second_run_during_it(monkeypatch, tmp_path, ["run", "--text", "same job", "--no-tap"])
    assert code == 0 and dict(rows)[1] != "done" and 2 in dict(rows)
