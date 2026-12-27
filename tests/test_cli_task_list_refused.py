"""A task of a live task list that the acting lock refuses touches nothing (public #3041)."""

from contextlib import closing

from freefall import cli
from freefall.act.quartz import DryRunBackend
from freefall.brain import loop
from freefall.providers.fake import FakeProvider
from freefall.safety.acting import AgentActing
from freefall.tasks import TaskStore
from test_cli_task_history import pin_cli_platform, run_request
from test_voice_local import _fake_capture


def test_a_refused_second_task_of_a_list_touches_nothing(monkeypatch, tmp_path, capsys):
    run_request(monkeypatch, tmp_path, "job b", 'note "b try"\n', max_turns=1)  # #1 unfinished
    _fake_capture(monkeypatch)
    pin_cli_platform(monkeypatch)
    monkeypatch.setattr("freefall.act.backend.make_input_backend", lambda live: DryRunBackend())
    planner = FakeProvider(script=['done "a ok"\n', 'done "b ok"\n'])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: planner)
    real = loop.acting
    calls = []

    def acting():
        calls.append(1)
        if len(calls) == 2:
            raise AgentActing()  # another agent took the lock between the two tasks
        return real()

    monkeypatch.setattr(loop, "acting", acting)
    cfg = cli.Config(
        provider="ollama:test", decider="fake", data_dir=str(tmp_path), runs_dir=str(tmp_path / "runs"), max_turns=3
    )
    monkeypatch.setattr(cli, "load_config", lambda *_: cfg)
    capsys.readouterr()
    code = cli.main(["run", "--live", "--yes-live", "--no-tap", "--text", "job a", "--text", "job b"])
    cap = capsys.readouterr()
    assert code == 2 and "Another Freefall agent is acting" in cap.err
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        rows = [(t.id, t.title, t.status) for t in store.list()]
        closed = store.db.execute("SELECT task_id FROM history WHERE kind='task_closed'").fetchall()
    assert rows == [(1, "job b", "queued"), (2, "job a", "done")], rows
    assert closed == [] and "task 2/2" not in cap.out
