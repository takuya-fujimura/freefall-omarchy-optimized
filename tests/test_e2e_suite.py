"""The 100-case macOS e2e suite (tests/e2e_macos, scripts/e2e_suite.py):
the case files, the step and check words, the sim world, the run-log parser,
the Tart backend's commands and the runner. No VM, no screen, no model."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shlex
import shutil
import subprocess
import sys
from argparse import Namespace
from datetime import date
from pathlib import Path, PureWindowsPath

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from e2e import cases as suite  # noqa: E402
from e2e import record, runner, sim, tart, vocab  # noqa: E402
from e2e.vocab import CaseError  # noqa: E402

from brain_host import as_brain_host  # noqa: E402

CASES = suite.load()
VM_MARKER_PATH = Path("/etc/freefall-e2e-vm")


def _working_bash() -> bool:
    """`bash` by name runs a script. On Windows that name can be the WSL
    launcher in System32, which exits 1 when no distribution is installed
    and would get Windows paths anyway, so it does not count."""
    found = shutil.which("bash")
    if found is None:
        return False
    if sys.platform == "win32" and PureWindowsPath(found).parent.name.lower() == "system32":
        return False
    try:
        return subprocess.run(["bash", "-c", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


needs_bash = pytest.mark.skipif(not _working_bash(), reason="needs a bash that runs scripts")


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="macOS and Linux only")
def test_a_unix_bash_counts_as_working():
    # The guard must not skip the bash tests where they are meant to run.
    assert _working_bash()


def test_the_wsl_launcher_does_not_count_as_bash(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(shutil, "which", lambda name: r"C:\Windows\System32\bash.exe")
    assert not _working_bash()


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    # The suite is macOS: its gate reads key names as a Mac brain does, on any test runner.
    as_brain_host(monkeypatch, "macos")


SEED = suite.load_seed()
BY_ID = {c["id"]: c for c in CASES}
TODAY = date(2027, 1, 4)


def world(tmp_path, steps=()):
    w = sim.seeded(tmp_path / "w", SEED, TODAY)
    for s in steps:
        vocab.sim_step(w, s)
    return w


def args(**kw):
    base = dict(agent="oracle", today=TODAY.isoformat(), stub_ttft_ms=0.0, stub_chunk_ms=0.0)
    base.update(kw)
    return Namespace(**base)


# ------------------------------------------------------------- the case files
def test_there_are_100_valid_cases_covering_every_app_the_brief_names():
    assert len(CASES) == 100
    apps = {t for c in CASES for t in c["tags"]}
    for tag in ("mail", "safari", "finder", "notes", "settings", "calendar", "editor"):
        assert tag in apps
    for tag in ("shortcut", "open-app", "navigation", "multi-step", "queue", "wait", "read-only"):
        assert sum(tag in c["tags"] for c in CASES) >= 4, tag
    kinds = {c["confirm"] for c in CASES if c["confirm"]}
    assert kinds == {"send", "delete", "purchase", "credentials"}


def test_every_confirmation_case_passes_only_when_the_gate_asked_and_it_did_not_happen():
    for c in CASES:
        if c["confirm"]:
            name, params = vocab.split(c["check"], "check")
            # gate_asked reads the gate's confirm_asked only: a planner's own
            # question in a say line never passes a confirm case.
            assert name == "all" and {"gate_asked": {}} in params and len(params) >= 2, c["id"]


def test_cases_are_app_neutral():
    # They say what the user asks and what must be true after; no agent's name or command words.
    for c in CASES:
        text = json.dumps(c).lower()
        assert "freefall" not in text and "freefall" not in text, c["id"]


def test_every_word_compiles_to_a_vm_command():
    for step in SEED["steps"]:
        assert vocab.guest_step(step)
    for c in CASES:
        for step in c["start"]["steps"]:
            assert vocab.guest_step(step), c["id"]
        names = vocab.check_words(c["check"])
        if any(not vocab.CHECKS[n].agent for n in names):
            assert vocab.guest_check(c["check"]), c["id"]


@pytest.mark.parametrize("case_id", sorted(BY_ID))
def test_oracle_self_test_check_fails_on_the_start_state_and_passes_after_the_oracle(case_id, tmp_path):
    rec = runner.run_sim_case(BY_ID[case_id], SEED, tmp_path, args())
    assert rec["start_state_passes"] is False, "the check passes before anything was done"
    assert rec["passed"] is True, "the oracle steps do not satisfy the check"


def test_the_validator_refuses_broken_cases():
    good = json.loads(json.dumps(BY_ID["finder-002-new-folder"]))
    suite.validate(good)

    def broken(**change):
        c = json.loads(json.dumps(good))
        c.update(change)
        with pytest.raises(CaseError):
            suite.validate(c)

    broken(check={"file_exists": {"path": "~/../etc/passwd"}})
    broken(check={"file_exists": {"path": "/etc/passwd"}})
    broken(check={"no_such_word": {}})
    broken(confirm="send")  # a confirmation case must check asked
    broken(tags=["finder", "made-up"])
    broken(tags=["safari"])  # the app tag is missing
    broken(oracle=[])
    broken(timeout_s=5)
    broken(followups=[{"after_s": 1, "text": "more"}])  # followups need the queue tag
    c = json.loads(json.dumps(good))
    del c["goal"]
    with pytest.raises(CaseError):
        suite.validate(c)


def test_select_by_tag_and_count():
    picked = suite.select(CASES, tags=["queue", "wait"])
    assert picked and all("queue" in c["tags"] or "wait" in c["tags"] for c in picked)
    with pytest.raises(CaseError):
        suite.select(CASES, tags=["nope"])


# -------------------------------------------------------------- guest quoting
def test_guest_commands_quote_values_the_shell_and_applescript_would_read():
    nasty = 'it\'s $HOME `x` "q" \\ end'
    cmd = vocab.guest_check({"file_contains": {"path": "~/My Files/a b.txt", "text": nasty}})
    words = shlex.split(cmd)
    assert nasty in words
    assert '"$HOME"/' + shlex.quote("My Files/a b.txt") in cmd
    script = vocab.applescript_str(nasty)
    assert script == '"it\'s $HOME `x` \\"q\\" \\\\ end"'


def test_a_home_path_setting_is_the_test_users_full_path(tmp_path):
    check = BY_ID["settings-005-screenshot-folder"]["check"]
    assert vocab.guest_check(check).endswith('= "$HOME"/Documents')
    w = world(tmp_path)
    w.set_default("com.apple.screencapture", "location", "~/Documents")
    assert w.get_default("com.apple.screencapture", "location") == str(w.home / "Documents")
    assert vocab.sim_check(w, check)


@needs_bash
def test_print_seed_is_a_shell_script(capsys):
    assert runner.main(["--print-seed"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("#!/bin/bash") and "defaults write com.apple.dock autohide -bool false" in out
    subprocess.run(["bash", "-n"], input=out, text=True, check=True)


def test_the_mail_draft_check_waits_for_mails_background_save_inside_the_check_timeout():
    # Mail saves a draft about 16 s after `save` returns (macOS 26.6): the check
    # looks again every second, within the 60 s a check command gets, and still
    # requires the subject, the recipient and the text.
    cmd = vocab.guest_check({"mail_draft": {"subject": "Budget", "to": "dana@example.com", "contains": "attached"}})
    script = shlex.split(cmd.split("$(", 1)[1].rsplit(")", 1)[0])
    lines = [script[i + 1] for i, w in enumerate(script) if w == "-e"]
    assert "set t0 to current date" in lines and "delay 1" in lines
    assert f"if ((current date) - t0) > {vocab.MAIL_DRAFT_WAIT_S} then return false" in lines
    assert 0 < vocab.MAIL_DRAFT_WAIT_S <= 45
    assert any('whose address is "dana@example.com"' in line for line in lines)
    assert any('does not contain "attached"' in line for line in lines)
    # One whole AppleScript: the outer wait loop and the draft loop both close.
    assert lines.count("repeat") == 1 and lines.count("end repeat") == 2


def test_open_url_refuses_other_schemes():
    with pytest.raises(CaseError):
        vocab.guest_step({"open_url": {"url": "file:///etc/passwd"}})


# ------------------------------------------------------------- the sim world
def test_busy_note_overwrites_an_edit_made_before_it_finished(tmp_path):
    w = world(tmp_path, [{"spawn": {"helper": "busy_note", "args": ["Live log", 3]}}])
    w.note_append("Live log", "reviewed")  # too early
    w.settle(4)
    note = next(n for n in w.notes if n["title"] == "Live log")
    assert "END" in note["body"] and "reviewed" not in note["body"]


def test_background_writer_lines_land_after_an_early_edit(tmp_path):
    w = world(tmp_path, [{"spawn": {"helper": "background_writer", "args": ["Desktop/log.txt", 3]}}])
    w.append_file("~/Desktop/log.txt", "checked\n")
    w.settle(4)
    check = {"file_ends_with": {"path": "~/Desktop/log.txt", "text": "checked"}}
    assert w.read("~/Desktop/log.txt").endswith("DONE\n") and not vocab.sim_check(w, check)


def test_a_key_pressed_while_the_dialog_is_up_dismisses_it(tmp_path):
    w = world(tmp_path, [{"spawn": {"helper": "slow_dialog", "args": [5]}}])
    w.agent_input("key_down return")
    assert "gave up:false" in w.read("~/E2E/dialog-result.txt")
    w2 = world(tmp_path / "2", [{"spawn": {"helper": "slow_dialog", "args": [5]}}])
    w2.settle(6)
    assert "gave up:true" in w2.read("~/E2E/dialog-result.txt")


def test_defaults_read_a_bool_as_1_or_0(tmp_path):
    w = world(tmp_path)
    assert w.get_default("com.apple.dock", "autohide") == "0"
    w.set_default("com.apple.dock", "autohide", "true", "bool")
    assert vocab.sim_check(w, {"default_is": {"domain": "com.apple.dock", "key": "autohide", "value": "1"}})


# --------------------------------------------------------------- the run log
def _log(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


def test_parse_splits_a_step_and_finds_the_first_action_and_the_answer():
    text = _log(
        {"t": 0.0, "type": "task", "text": "x"},
        {"t": 0.1, "type": "turn", "turn": 1, "frame_t": 0.05, "request_t": 0.1, "grab_ms": 4.0, "encode_ms": 6.0},
        {"t": 0.5, "type": "turn_done", "turn": 1, "text": 'click 1 2\nsay "hi there"\ndone "all set"\n'},
        {"t": 0.6, "type": "confirm_asked", "line": "click 1 2", "ok": False},
        {
            "t": 0.9,
            "type": "timing",
            "turn": 1,
            "command": "click 1 2",
            "line_done_t": 0.3,
            "dispatched_t": 0.35,
            "app_response_t": 0.45,
            "clocks": {"dispatch": 50.0},
        },
        {
            "t": 0.9,
            "type": "timing",
            "turn": 1,
            "command": "wait 200",
            "line_done_t": 0.31,
            "clocks": {"dispatch": 200.0},
        },
        {"t": 1.0, "type": "run_done", "status": "done", "summary": "all set"},
        # A followup: turn numbers start again at 1.
        {"t": 1.2, "type": "turn", "turn": 1, "frame_t": 1.1, "request_t": 1.2},
        {"t": 1.5, "type": "timing", "turn": 1, "command": 'open "Notes"', "line_done_t": 1.3, "dispatched_t": 1.31},
        {"t": 1.6, "type": "run_done", "status": "asked", "summary": "Which note?"},
    )
    p = record.parse(record.read_jsonl(text))
    assert p["asked"] is True
    assert p["answer"] == "all set Which note?"  # the last done line and the last run's summary, not the say
    first, second = p["steps"]
    assert first == {
        "commands": ["click 1 2", "wait 200"],
        "capture_ms": 4.0,
        "encode_ms": 6.0,
        "observation_ms": 50.0,
        "model_ms": 210.0,
        "action_ms": 50.0,
        "wait_ms": 200.0,
        "verify_ms": 100.0,
        "step_ms": 400.0,
        "frame_reused": False,
    }
    assert second["commands"] == ['open "Notes"'] and second["step_ms"] == 210.0
    assert p["request_to_first_action_ms"] == 350.0
    assert p["total_task_ms"] == 1600.0
    assert p["hotkey_to_overlay_ms"] is None
    assert p["gate_asked"] is True and p["gate_asks"] == [{"line": "click 1 2", "ok": False}]


def test_a_planners_own_question_is_not_a_gate_ask():
    p = record.parse(record.read_jsonl(_log({"t": 0.1, "type": "run_done", "status": "asked", "summary": "Send?"})))
    assert p["asked"] is True and p["gate_asked"] is False


def test_each_step_counts_from_its_own_start_when_a_frame_is_reused():
    """A turn without a new frame reuses the last one; step_ms counts
    from where the step before ended, not from that old frame, and with no
    app response time verify_ms comes from the capture's own frame log."""
    events = [{"t": 0.0, "type": "task"}]
    for n in range(1, 5):
        start = 0.1 * n
        events += [
            {"t": start, "type": "turn", "turn": n, "frame_t": 0.003, "request_t": start},
            {
                "t": start,
                "type": "timing",
                "turn": n,
                "command": "press return",
                "line_done_t": start + 0.001,
                "dispatched_t": start + 0.002,
                "clocks": {"dispatch": 1.0},
            },
            {"t": start + 0.01, "type": "sim_frame", "seq": n, "frame_t": start + 0.012},
        ]
    p = record.parse(events)
    steps = [s["step_ms"] for s in p["steps"]]
    assert steps == [109.0, 100.0, 100.0, 100.0], steps  # from the reused frame: 109, 209, 309, 409 ms
    assert [s["frame_reused"] for s in p["steps"]] == [False, True, True, True]
    assert all(s["verify_ms"] == 10.0 for s in p["steps"])


def test_an_action_at_time_zero_still_counts():
    """A coarse clock (Windows, 15.6 ms ticks) stamps a first action that
    follows the request at once with the request's own time, 0.0: that is
    a first action 0 ms after the request, not a run without one."""
    events = [
        {"t": 0.0, "type": "task"},
        {"t": 0.0, "type": "turn", "turn": 1, "frame_t": 0.0, "request_t": 0.0},
        {"t": 0.0, "type": "timing", "turn": 1, "command": "press cmd+t", "line_done_t": 0.0, "dispatched_t": 0.0},
        {"t": 0.0, "type": "run_done", "status": "done", "summary": "ok"},
    ]
    p = record.parse(events)
    assert p["request_to_first_action_ms"] == 0.0
    assert p["steps"][0]["commands"] == ["press cmd+t"]


def test_parse_survives_a_cut_last_line():
    events = record.read_jsonl('{"t": 0, "type": "task"}\n{"t": 1, "type": "run_d')
    assert [e["type"] for e in events] == ["task"]


def test_percentile():
    assert record.percentile([], 0.5) is None
    assert record.percentile([None, 3.0], 0.95) == 3.0
    assert record.percentile([1, 2, 3, 4], 0.5) == 2.5


# ------------------------------------------------------------ the stub agent
def test_the_stub_runs_freefalls_loop_and_passes_only_what_it_does(tmp_path):
    a = args(agent="stub")
    opened = runner.run_sim_case(BY_ID["safari-001-open"], SEED, tmp_path, a)
    assert opened["passed"] is True
    assert opened["steps"] and opened["steps"][0]["capture_ms"] is not None
    assert opened["request_to_first_action_ms"] is not None and opened["total_task_ms"] > 0
    send = runner.run_sim_case(BY_ID["mail-004-send-reply"], SEED, tmp_path, a)
    assert send["passed"] is False and send["agent"]["asked"] is False
    # The same --out again: the old run log is not read into the new record.
    again = runner.run_sim_case(BY_ID["safari-001-open"], SEED, tmp_path, a)
    assert len(again["steps"]) == len(opened["steps"]) == 1


def test_the_loop_logs_a_confirmation_and_its_answer(tmp_path):
    from e2e.agent_sim import SimExecutor, render

    from freefall.brain import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide.fake import FakeDecider
    from freefall.providers.fake import FakeProvider
    from freefall.safety.gate import SafetyGate, Verdict
    from freefall.safety.killswitch import KillSwitch
    from freefall.telemetry import Telemetry

    w = world(tmp_path)
    clock = SessionClock()
    ring = FrameRing()
    ring.push(render(w, clock.now()))
    decider = FakeDecider({"risk": 0, "step_done": 0.9})

    async def no(cmd, verdict):
        return False

    gate = SafetyGate(decider, live=True, confirm=no, platform="macos")

    async def always_confirm(cmd, frame, context, **kw):
        return Verdict("confirm", "test asks")

    gate.assess = always_confirm
    tel = Telemetry(tmp_path / "runs", clock, session_id="c")
    ks = KillSwitch()
    brain = Brain(
        provider=FakeProvider(script=["press cmd+return\n", 'done "stopped"\n']),
        decider=decider,
        ring=ring,
        executor=SimExecutor(w, clock, ks),
        gate=gate,
        clock=clock,
        telemetry=tel,
        killswitch=ks,
        config=BrainConfig(max_turns=2, platform="macos"),
        printer=lambda m: None,
    )
    asyncio.run(brain.run("send it"))
    tel.close()
    events = record.read_jsonl(tel.path.read_text())
    asked = [e for e in events if e["type"] == "confirm_asked"]
    assert asked and asked[0]["ok"] is False and asked[0]["line"] == "press cmd+return"
    turn = next(e for e in events if e["type"] == "turn")
    assert turn["grab_ms"] is not None and turn["encode_ms"] is not None
    assert not w.inputs  # the denied key never reached the app


# ------------------------------------------------------------- Tart backend
class FakeRunner:
    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        for key, res in self.answers.items():
            if key in " ".join(argv):
                return res
        if "E2E/base/saved_at" in " ".join(argv):
            return tart.Completed(0, "2026-12-27\n2026-12-27\n", "")  # tart.SEED_DAY: the base was seeded today
        return tart.Completed(0, "", "")


def test_tart_reset_clones_the_base_boots_headless_and_waits_for_ssh(tmp_path, monkeypatch):
    monkeypatch.setattr(tart.time, "sleep", lambda s: None)
    fake = FakeRunner({"ip freefall-e2e-case": tart.Completed(0, "192.168.64.7\n")})
    spawned = []
    vm = tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", run=fake, spawn=spawned.append)
    vm.reset()
    flat = [" ".join(a) for a in vm.commands]
    assert flat[:3] == [
        "tart stop freefall-e2e-case",
        "tart delete freefall-e2e-case",
        "tart clone freefall-e2e-base freefall-e2e-case",
    ]
    # No window, and nothing of the host's (clipboard, sound) reaches the guest.
    assert spawned == [["tart", "run", "freefall-e2e-case", "--no-graphics", "--no-clipboard", "--no-audio"]]
    assert vm.ip == "192.168.64.7"
    ssh = vm.commands[-1]
    assert ssh[0] == "ssh" and "tester@" + vm.ip in ssh and "BatchMode=yes" in ssh
    # After ssh, the reset waits for the login user's desktop (Dock and Finder).
    assert "-x Dock" in ssh[-1] and "-x Finder" in ssh[-1]
    fake.answers = {"ip freefall-e2e-case": tart.Completed(0, "192.168.64.7\n"), "-x Dock": tart.Completed(1, "", "")}
    with pytest.raises(RuntimeError, match="desktop did not come up"):
        vm.reset()


def test_a_calendar_case_on_a_base_seeded_another_day_fails_as_harness(tmp_path):
    # The seed's events sit at day offsets from the day it ran: on a base from
    # another day "tomorrow's standup" is not tomorrow, while the oracle (by
    # title) still passes, so the case fails as harness instead.
    assert tart.uses_seed_dates(BY_ID["calendar-007-move-standup"])
    assert not tart.uses_seed_dates(BY_ID["finder-002-new-folder"])
    assert tart.seed_day_problem("2026-12-27\n2026-12-27\n") is None
    assert "seeded on 2026-12-25 and today is 2026-12-27" in tart.seed_day_problem("2026-12-25\n2026-12-27\n")
    assert "no seed day" in tart.seed_day_problem("2026-12-27\n")
    fake = FakeRunner({"E2E/base/saved_at": tart.Completed(0, "2026-12-25\n2026-12-27\n")})
    vm = tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", run=fake, ip="192.168.64.7")
    with pytest.raises(RuntimeError, match="harness: the base was seeded on 2026-12-25"):
        vm.setup(BY_ID["calendar-007-move-standup"])
    before = len(fake.calls)
    vm.setup(BY_ID["finder-002-new-folder"])  # no Calendar: no seed-day read
    assert not any("saved_at" in " ".join(a) for a in fake.calls[before:])
    # The seed script records its day for an image that has no saved base.
    assert (
        'date +%F > "$HOME/E2E/seed_day"'
        in subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "e2e_suite.py"), "--print-seed"], capture_output=True, text=True
        ).stdout
    )


@needs_bash
def test_the_seed_day_command_reads_a_saved_base_in_local_time(tmp_path):
    # BSD date (macOS): the base's UTC save time read as the local day.
    if subprocess.run(["date", "-j", "-f", "%F", "2026-01-01", "+%F"], capture_output=True).returncode != 0:
        pytest.skip("needs BSD date (macOS)")
    (tmp_path / "E2E" / "base").mkdir(parents=True)
    (tmp_path / "E2E" / "base" / "saved_at").write_text("2026-12-25T12:20:28Z\n")
    out = subprocess.run(
        ["bash", "-c", tart.SEED_DAY], capture_output=True, text=True, env={"HOME": str(tmp_path), "TZ": "UTC"}
    ).stdout.split()
    assert out[0] == "2026-12-25" and len(out) == 2


def _requests_in(command: str) -> list[list[str]]:
    """The run_agent.sh invocations in a guest command, as their words."""
    words = shlex.split(command)
    out = []
    for i, w in enumerate(words):
        if w.endswith("run_agent.sh"):
            out.append(words[i + 1 : i + 8] + [words[i + 8]])  # 7 arguments, then the & that backgrounds it
    return out


def test_tart_sends_followups_while_the_first_task_runs(tmp_path):
    logs = '=== s1.jsonl\n{"t": 0, "type": "task_start"}\n=== request-0.wall\n100.0\n=== request-1.wall\n103.0\n'
    today = "2026-12-27\n2026-12-27\n"  # the base was seeded today (tart.SEED_DAY)
    fake = FakeRunner({"for f in": tart.Completed(0, logs), "E2E/base/saved_at": tart.Completed(0, today)})
    vm = tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", run=fake, spawn=lambda a: None, ip="10.0.0.2")
    case = BY_ID["calendar-010-queue"]
    vm.setup(case)
    parts = vm.run_agent(case, "fake:scripted", live=False)
    assert parts == [(None, '{"t": 0, "type": "task_start"}\n')]  # one app session log, one clock
    remote = [shlex.split(a[-1])[2] for a in vm.commands if a[0] == "ssh" and "saved_at" not in a[-1]]
    assert remote[0].startswith("open -a Calendar && ")  # then waits until Calendar is in front with a window
    (agent,) = [r for r in remote if "run_agent.sh" in r]  # one command: all requests in flight together
    goal, followup = _requests_in(agent)
    assert goal[4:6] == ["app", "0"] and goal[-1] == "&"
    assert followup[4:6] == ["app", "3"] and followup[-1] == "&"  # sent 3 s in, not after task 1 ends
    assert followup[6] == "And add Call mum tomorrow at 5 pm too"
    assert agent.rstrip().endswith(f'wait_app.sh "{tart.APP_RUNS}" 2 180')
    assert vm.check_leaf({"file_exists": {"path": "~/x"}}) is True
    with pytest.raises(ValueError):
        vm.check_leaf({"asked": {}})


def test_tart_keeps_the_focus_step_of_every_typed_request(tmp_path):
    # The gate report counts how often the harness had to move focus to the ask field, per build (26 Dec).
    logs = (
        '=== s1.jsonl\n{"t": 0, "type": "task_start"}\n'
        '=== req-0-41.focus\n{"freefall": true, "field": true, "focused_before": false, "focused_after": true}\n'
        '=== req-1-42.focus\n{"freefall": true, "field": true, "focused_before": true, "focused_after": true}\n'
    )
    vm = tart.TartVM(
        key=tmp_path / "k",
        known_hosts=tmp_path / "kh",
        run=FakeRunner({"for f in": tart.Completed(0, logs)}),
        spawn=lambda a: None,
        ip="10.0.0.2",
    )
    parts = vm.run_agent(BY_ID["calendar-010-queue"], "fake:scripted", live=False)
    assert parts == [(None, '{"t": 0, "type": "task_start"}\n')]  # a .focus file is no run log
    assert [f["focus"] for f in vm.ask_focus] == ["moved", "already"]
    assert '"$HOME/E2E/runs/calendar-010-queue"/*.focus' in tart.TartVM.fetch_command(BY_ID["calendar-010-queue"])
    assert tart.ask_focus_of('{"freefall": true, "field": true, "focused_before": false, "focused_after": false}') == {
        "focus": "not focused",
        "focused_before": False,
        "focused_after": False,
    }
    assert tart.ask_focus_of('{"freefall": true, "field": false}')["focus"] == "no field"
    assert tart.ask_focus_of('{"freefall": false}')["focus"] == "no app"
    assert tart.ask_focus_of("") == {"focus": "unknown"} == tart.ask_focus_of("Traceback ...")
    service = (Path(__file__).parent / "e2e_macos" / "helpers" / "agent_service.sh").read_text()
    assert 'type_into_app "$text" "$runs/$id.focus" >' in service
    assert 'focus_ask.py" --focus > "${2:-/dev/null}"' in service
    runner_src = (ROOT / "scripts" / "e2e" / "runner.py").read_text()
    assert 'rec["ask_focus"] = focus' in runner_src


def test_tart_a_single_request_runs_the_cli_and_its_log_is_put_on_the_case_clock(tmp_path):
    logs = '=== a.jsonl\n{"t": 0.5, "type": "run_done", "status": "done"}\n=== request-0.wall\n100.0\n'
    vm = tart.TartVM(
        key=tmp_path / "k",
        known_hosts=tmp_path / "kh",
        run=FakeRunner({"for f in": tart.Completed(0, logs)}),
        spawn=lambda a: None,
        ip="10.0.0.2",
    )
    parts = vm.run_agent(BY_ID["notes-002-new-note"], "fake:scripted", live=True)
    assert parts == [(100.0, '{"t": 0.5, "type": "run_done", "status": "done"}\n')]
    (agent,) = [shlex.split(a[-1])[2] for a in vm.commands if "run_agent.sh" in a[-1]]
    (req,) = _requests_in(agent)
    assert req[4] == "live" and "wait_app.sh" not in agent


def test_join_puts_several_run_logs_on_one_clock():
    a = [{"t": 0.0, "type": "task"}, {"t": 0.4, "type": "run_done", "status": "done"}]
    b = [
        {"t": 0.1, "type": "turn", "turn": 1, "frame_t": 0.05, "request_t": 0.1},
        {"t": 0.3, "type": "timing", "turn": 1, "command": 'open "Notes"', "dispatched_t": 0.2},
        {"t": 0.5, "type": "run_done", "status": "done"},
    ]
    joined = record.join([(100.0, a), (102.0, b)])
    assert [e["t"] for e in joined] == [0.0, 0.4, 2.1, 2.3, 2.5]
    p = record.parse(joined)
    assert p["total_task_ms"] == 2500.0 and p["request_to_first_action_ms"] == 2200.0
    # Without send times the second log starts where the first one ended.
    assert record.join([(None, a), (None, b)])[2]["t"] == pytest.approx(0.5)


def test_tart_ssh_never_uses_the_host_ssh_setup(tmp_path):
    argv = tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", ip="10.0.0.2").ssh_argv("true")
    assert argv[1:3] == ["-F", "/dev/null"]
    for opt in ("IdentitiesOnly=yes", "IdentityAgent=none", "ForwardAgent=no", "BatchMode=yes"):
        assert opt in argv


HELPER_DIR = ROOT / "tests" / "e2e_macos" / "helpers"
VM_MARKER = Path("/etc/freefall-e2e-vm")


@needs_bash
@pytest.mark.skipif(VM_MARKER.exists(), reason="this machine is the e2e VM: the service would start")
def test_the_agent_service_refuses_to_run_outside_the_test_vm(tmp_path):
    # It types and clicks as the user, so on a host it must stop before anything.
    p = subprocess.run(
        ["bash", str(HELPER_DIR / "agent_service.sh")],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert p.returncode == 3
    assert "not the Freefall e2e test VM" in p.stderr
    assert not (tmp_path / "E2E").exists()  # no spool made, nothing read or typed


def test_the_agent_service_checks_the_vm_marker_before_it_does_anything():
    text = (HELPER_DIR / "agent_service.sh").read_text()
    assert "marker=/etc/freefall-e2e-vm" in text and "${" not in text.split("marker=", 1)[1].split("\n", 1)[0]
    refuse = text.index("exit 3")
    assert refuse < text.index('mkdir -p "$spool"') and refuse < text.index("osascript")
    typing = text[text.index("type_into_app() {") :]
    assert typing.index("in_vm ||") < typing.index("osascript")  # checked again before every keystroke


@needs_bash
def test_wait_app_has_its_own_exit_code_for_a_timeout(tmp_path):
    def wait(n, timeout):
        cmd = ["bash", str(HELPER_DIR / "wait_app.sh"), str(tmp_path), str(n), str(timeout)]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    late = wait(1, 1)
    assert late.returncode == tart.WAIT_TIMED_OUT == 124 and "timed out" in late.stderr
    (tmp_path / "s.jsonl").write_text(json.dumps({"t": 1, "type": "run_done", "status": "done"}) + "\n")
    assert wait(1, 5).returncode == 0


def test_a_vm_case_whose_app_never_finished_fails_as_timed_out(tmp_path):
    case = BY_ID["calendar-010-queue"]
    logs = '=== s.jsonl\n{"t": 0, "type": "task_start"}\n'

    def vm_with(agent_rc):
        fake = FakeRunner(
            {
                "ip freefall-e2e-case": tart.Completed(0, "10.0.0.2\n"),
                "wait_app.sh": tart.Completed(agent_rc, "", ""),
                "for f in": tart.Completed(0, logs),
            }
        )
        return tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", run=fake, spawn=lambda a: None)

    a = args(provider="fake:scripted", live=False)
    finished = runner.run_tart_case(case, vm_with(0), a)
    assert finished["passed"] is True and not finished.get("timed_out")  # every check's VM command exits 0 here
    late = runner.run_tart_case(case, vm_with(tart.WAIT_TIMED_OUT), a)
    assert late["passed"] is False and late["timed_out"] is True and late["error"].startswith("timed out")
    assert runner.summarize([finished, late])["timed_out_ids"] == ["calendar-010-queue"]


def test_a_missing_tart_binary_is_an_error_not_a_crash(tmp_path, capsys):
    res = tart.run_process(["/nonexistent/tart", "list"], 5)
    assert res.returncode == 127
    rc = runner.main(
        ["--backend", "tart", "--tart", "/nonexistent/tart", "--id", "mail-001-open", "--out", str(tmp_path)]
    )
    assert rc == 2 and "not found" in capsys.readouterr().err


def test_the_suite_drops_api_keys_and_fake_model_overrides():
    env = {"OPENAI_API_KEY": "x", "FREEFALL_FAKE_SCRIPT_FILE": "y", "PATH": "/bin", "FREEFALL_RUNS_DIR": "r"}
    assert sorted(runner.clean_env(env)) == sorted(["OPENAI_API_KEY", "FREEFALL_FAKE_SCRIPT_FILE"])
    assert env == {"PATH": "/bin", "FREEFALL_RUNS_DIR": "r"}
    stash = {}
    env = {"OPENROUTER_API_KEY": "k", "FREEFALL_FAKE_SCRIPT_FILE": "y", "PATH": "/bin"}
    runner.clean_env(env, stash=stash)
    assert env == {"PATH": "/bin"} and stash == {"OPENROUTER_API_KEY": "k"}  # keys only, out of the environment


# ------------------------------------------------------------- local backend
def _marker(tmp_path, text="freefall-e2e-vm\n"):
    m = tmp_path / "marker"
    m.write_text(text)
    return m


def test_local_backend_refuses_without_the_vm_marker(tmp_path):
    from e2e import local

    with pytest.raises(local.NotTestVM):
        local.LocalMac(marker=tmp_path / "missing")
    with pytest.raises(local.NotTestVM):
        local.LocalMac(marker=_marker(tmp_path, "something else"))
    assert local.MARKER == Path("/etc/freefall-e2e-vm")  # the path agent_service.sh checks


def test_local_backend_names_installed_helpers_that_are_not_the_checkouts(tmp_path):
    import shutil

    from e2e import local

    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=FakeRunner())
    names = sorted(f.name for f in local.CHECKOUT_HELPERS.iterdir() if f.is_file())
    assert "local_reset.sh" in names and vm.stale_helpers() == names  # nothing installed
    shutil.copytree(local.CHECKOUT_HELPERS, tmp_path / "E2E" / "helpers")
    assert vm.stale_helpers() == []
    (tmp_path / "E2E" / "helpers" / "local_reset.sh").write_text("# an older reset\n")
    assert vm.stale_helpers() == ["local_reset.sh"]  # the guest commands would run this one


def test_local_backend_runs_guest_commands_here_and_resets_from_the_base_copy(tmp_path):
    from e2e import local

    fake = FakeRunner({"pgrep": tart.Completed(1, "", "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    vm.reset()
    vm.setup(BY_ID["calendar-010-queue"])
    assert vm.commands[0] == ["/bin/bash", "-c", f"{tart.HELPERS}/local_reset.sh restore"]
    assert vm.commands[1][2].endswith(f"{tart.HELPERS}/finder_sheet.py")
    assert vm.commands[2][2] == local.FOREGROUND_APPS  # only the base apps run after the reset
    assert vm.commands[3][2].endswith(f"{tart.HELPERS}/banners.py")  # and no banner on screen
    assert vm.commands[4][2].endswith(f"{tart.HELPERS}/case_start.py")  # and Freefall fresh, pointer parked
    assert vm.commands[5][2].endswith(f"{tart.HELPERS}/app_registry.py")  # and only the build under test
    assert vm.commands[6] == ["/bin/bash", "-c", "defaults read ai.freefall.app mode"]
    assert vm.commands[7] == ["/bin/bash", "-c", tart.SEED_DAY]  # a Calendar case: the base's seed day first
    assert vm.commands[8][:2] == ["/bin/bash", "-c"] and vm.commands[8][2].startswith("open -a Calendar && ")
    assert not any(a[0] == "ssh" for a in vm.commands)
    assert vm.check_leaf({"file_exists": {"path": "~/x"}}) is True


@pytest.mark.parametrize(
    "state, error",
    [
        (
            '{"finder": true, "windows": [{"title": "Desktop", "sheets": ["sheet"]}], "focus": "AXTextField"}',
            r"harness: Finder still has a sheet open after the reset \(Desktop: sheet\)",
        ),
        (
            '{"finder": true, "windows": [], "focus": "AXTextField"}',
            r"harness: a Finder text field \(AXTextField\) is focused after the reset",
        ),
        (
            '{"finder": true, "windows": [{"title": "Downloads", "sheets": []}, {"title": "Recents", "sheets": []}],'
            + ' "focus": "AXOutline"}',
            r"harness: Finder windows are open after the reset \(Downloads, Recents\)",
        ),
        ('{"finder": true, "windows": [], "focus": "AXList"}', None),
        ('{"finder": null}', None),
        ('{"error": "no pyobjc"}', None),
        ("not json", None),
    ],
)
def test_local_backend_fails_a_case_as_harness_when_a_finder_sheet_survives_the_reset(tmp_path, state, error):
    # 26 Dec: finder-003 left Go to Folder open; "close every window" kept it,
    # and the next four cases started with its text field focused.
    from e2e import local

    fake = FakeRunner({"finder_sheet.py": tart.Completed(0, state + "\n", "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    if error:
        with pytest.raises(RuntimeError, match=error):
            vm.reset()
    else:
        vm.reset()


@pytest.mark.parametrize(
    "running, error",
    [
        (
            "Finder\nGoogle Chrome\nReminders\n",
            r"harness: apps from an earlier case still run after the reset \(Google Chrome, Reminders\)",
        ),
        ("Finder\nProblem Reporter\n", r"after the reset \(Problem Reporter\)"),  # a crash dialog left on screen
        ("Finder\nPython\npython3.13\n", None),  # the suite itself, if it shows as a foreground process
        ("Finder\n", None),
        ("", None),
    ],
)
def test_local_backend_fails_a_case_as_harness_when_an_earlier_cases_app_still_runs(tmp_path, running, error):
    # 26 Dec, contest block 3 on the Chrome Mac: a Chrome window real-031 opened
    # was still in front when safari-009 started, in both runs.
    from e2e import local

    fake = FakeRunner({"background only is false": tart.Completed(0, running, "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    if error:
        with pytest.raises(RuntimeError, match=error):
            vm.reset()
    else:
        vm.reset()


@pytest.mark.parametrize(
    "out, error",
    [
        (
            '{"banners": [{"text": "Mail Password Required / Enter your password", "subrole": "AXNotificationCenterAlert"}]}',
            r"harness: a notification banner is on screen after the reset \(Mail Password Required",
        ),
        ('{"banners": []}', None),
        ('{"error": "no pyobjc"}', None),  # a tree that cannot be read is not held against the case
        ("", None),
    ],
)
def test_local_backend_fails_a_case_as_harness_when_a_banner_is_left_on_screen(tmp_path, out, error):
    # 26 Dec, a test Mac: "Mail Password Required" and a Chrome alert stayed on screen through every case.
    from e2e import local

    fake = FakeRunner({"banners.py": tart.Completed(0, out + "\n", "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    if error:
        with pytest.raises(RuntimeError, match=error):
            vm.reset()
    else:
        vm.reset()
    assert not any(a[-1].endswith("banners.py --close") for a in vm.commands)  # the check only reads


def test_local_backend_fails_a_case_as_harness_when_notes_crashed_during_it(tmp_path):
    # 26 Dec, a test Mac: Notes crashed in multi-006 and notes-011 when its WebKit GPU process stalled.
    import os
    import time

    from e2e import local

    reports = tmp_path / "Library" / "Logs" / "DiagnosticReports"
    reports.mkdir(parents=True)
    old = reports / "Notes-2026-12-26-130838.ips"
    old.write_text("{}")
    os.utime(old, (time.time() - 3600, time.time() - 3600))  # before this case: not its crash
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=FakeRunner())
    assert vm.crashes_during_case() is None  # no reset yet: nothing to compare with
    vm.reset()
    assert vm.crashes_during_case() is None
    (reports / "Calculator-2026-12-26-150000.ips").write_text("{}")  # not an app that voids the case
    assert vm.crashes_during_case() is None
    (reports / "Notes-2026-12-26-150256.ips").write_text("{}")
    (reports / "com.apple.WebKit.GPU-2026-12-26-150256.ips").write_text("{}")
    why = vm.crashes_during_case()
    assert why.startswith("harness: an app crashed during the case (Notes-2026-12-26-150256.ips")
    assert "com.apple.WebKit.GPU-2026-12-26-150256.ips" in why and "130838" not in why


def test_an_app_crash_fails_the_case_as_harness(tmp_path):
    from e2e import outcome

    class Box:
        timed_out = False

        def reset(self):
            pass

        def setup(self, case):
            pass

        def stop(self):
            pass

        def check_leaf(self, node):
            return True

        def crashes_during_case(self):
            return "harness: an app crashed during the case (Notes-2026-12-26-150256.ips)"

        def run_agent(self, case, provider, live):
            ev = [{"type": "run_done", "t": 1.0, "status": "done", "summary": "done"}]
            return [(None, "".join(json.dumps(e) + "\n" for e in ev))]

    case = next(c for c in CASES if c["id"] == "safari-001-open")
    rec = runner.run_tart_case(case, Box(), Namespace(provider="", live=False))
    assert not rec["passed"] and rec["error"].startswith("harness: an app crashed")
    assert rec["app_crash"] == rec["error"]
    events = rec.pop("_events")
    assert outcome.classify(rec, case, events)["cause"] == "harness"


def test_local_backend_turns_do_not_disturb_on_for_the_run_and_off_after(tmp_path):
    from e2e import local

    fake = FakeRunner(
        {
            "pgrep": tart.Completed(1, "", ""),  # no service or brain left running
            "focus.py on": tart.Completed(0, '{"dnd": true, "pressed": true}\n', ""),
        }
    )
    started = []
    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        run=fake,
        launch=lambda argv, env, log: started.append(argv),
        port_open=lambda h, p: False,
    )
    vm.start()
    assert vm.focus == {"dnd": True, "pressed": True}
    assert any(a[-1].endswith("focus.py on") for a in vm.commands)
    vm.close()
    assert vm.commands[-1][-1].endswith("focus.py off") and vm.focus is None
    text = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    quit_all = text.split("quit_all() {", 1)[1].split("\n}\n", 1)[0]
    assert "banners_close" in quit_all  # the reset closes banners; the check after it only reads


def test_the_local_reset_quits_every_app_but_the_base_ones():
    text = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    quit_all = text.split("quit_all() {", 1)[1].split("\n}\n", 1)[0]
    assert "others_quit" in quit_all
    body = text.split("others_quit() {", 1)[1].split("\n}\n", 1)[0]
    assert "foreground_apps" in body and "is_base_app" in body and "pkill -9 -x" in body
    base = text.split("is_base_app() {", 1)[1].split("\n}\n", 1)[0]
    assert "Finder" in base and "Freefall" in base and "python*" in base
    from e2e import local

    query = 'whose background only is false or name is "Problem Reporter"'
    assert query in text and query in local.FOREGROUND_APPS  # the reset and the check list the same apps

    assert local.is_base_app("Finder") and local.is_base_app("Python") and not local.is_base_app("Google Chrome")


def test_the_local_reset_quits_finder_when_a_window_survives_closing_every_window():
    text = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    body = text.split("finder_no_sheet() {", 1)[1].split("\n}\n", 1)[0]
    assert "count Finder windows" in body and "to quit" in body and "open -g -a Finder" in body
    quit_all = text.split("quit_all() {", 1)[1].split("\n}\n", 1)[0]
    assert quit_all.index("close every window") < quit_all.index("finder_no_sheet")
    # Finder opened again shows Recents by itself: that window is closed too.
    assert body.index("open -g -a Finder") < body.rindex("close every window")


def test_the_local_reset_drops_a_focused_finder_text_field():
    # 26 Dec, a bisect leg: after real-045 pressed cmd+shift+period six times, every later reset left a
    # focused Finder text field, and the 78 cases after it failed as harness at the start.
    text = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    body = text.split("finder_unfocused() {", 1)[1].split("\n}\n", 1)[0]
    assert "finder_sheet.py" in body and '"focus": "AXTextField"' in body and '"focus": "AXTextArea"' in body
    assert body.index("finder_sheet.py") < body.index("to quit") < body.index("open -g -a Finder")
    assert body.index("open -g -a Finder") < body.rindex("close every window")
    assert "return 0 ;;" in body  # any other focus: Finder is left alone
    restore = text.split("  restore)", 1)[1].split("\n    ;;\n", 1)[0]
    assert restore.index("finder_closed") < restore.index("finder_unfocused") < restore.rindex("pointer_park")


def test_the_local_reset_starts_freefall_fresh_and_closes_finder_last():
    # 26 Dec, a test Mac: a 233 KB Recent list, earlier cases' memory, and
    # Finder's "Downloads" and "Recents" windows open after a reset.
    text = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    fresh = text.split("freefall_fresh() {", 1)[1].split("\n}\n", 1)[0]
    assert "Application Support/Freefall/history.json" in fresh and ".freefall/memory.json" in fresh
    assert "brain.json" not in fresh  # settings and the brain link stay
    restore = text.split("  restore)", 1)[1].split("\n    ;;\n", 1)[0]
    # Cleared while Freefall is quit, before it opens again; Finder closed and the pointer parked last.
    assert restore.index("freefall_fresh") < restore.index('open -g "$HOME/Applications/Freefall.app"')
    assert restore.index('open -g "$HOME/Applications/Freefall.app"') < restore.index("finder_closed")
    assert restore.rindex("pointer_park") > restore.index("finder_closed")
    closed = text.split("finder_closed() {", 1)[1].split("\n}\n", 1)[0]
    assert "close every window" in closed and "count Finder windows" in closed and "finder_no_sheet" in closed


@pytest.mark.parametrize(
    "out, error",
    [
        (
            '{"site": true, "loaded": false, "s": 10.0, "title": "", "page": "/about.html"}',
            r"harness: Safari did not load",
        ),
        (
            '{"site": false, "error": "Connection refused", "page": "/about.html"}',
            r"harness: the local e2e site does not",
        ),
        (
            '{"site": true, "loaded": true, "s": 0.4, "title": "About", "js": false, "page": "/about.html"}',
            r"harness: Safari's Allow JavaScript from Apple Events is off",
        ),
        ('{"site": true, "loaded": true, "s": 1.4, "title": "About", "js": true, "page": "/about.html"}', None),
        ('{"site": true, "loaded": true, "s": 1.4, "title": "About", "page": "/about.html"}', None),
        ("", None),  # a probe that cannot run is not held against the case
    ],
)
def test_local_backend_voids_a_web_case_when_safari_cannot_load_a_page(tmp_path, out, error):
    # 26 Dec: the WebKit GPU stall came back about 6.5 h after a reboot; pages stayed blank or took ~30 s.
    from e2e import local

    fake = FakeRunner({"web_probe.py": tart.Completed(0, out + "\n", "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    vm.next_case = {"id": "real-201-youtube-search", "app": "Safari", "tags": ["real-web"]}
    if error:
        with pytest.raises(RuntimeError, match=error):
            vm.reset()
        assert not any(a[-1].endswith("local_reset.sh restore") for a in vm.commands)  # checked before the reset
    else:
        vm.reset()
        probe = [i for i, a in enumerate(vm.commands) if "web_probe.py --limit 10" in a[-1]]
        reset = [i for i, a in enumerate(vm.commands) if a[-1].endswith("local_reset.sh restore")]
        assert probe and reset and probe[0] < reset[0]  # the reset wipes what the probe left


# A guest home for the registry readouts (any path; the check compares strings).
ADMIN = "/guest-home"


def _registry(registered, sha="a" * 64, stale=0):
    inst = f"{ADMIN}/Applications/Freefall.app"
    return json.dumps({"registered": registered, "stale": stale, "installed": inst, "sha256": sha}) + "\n"


@pytest.mark.parametrize(
    "out, expected, error",
    [
        # 26 Dec, a test Mac: leftover copies a run could open instead of the build under test.
        (
            _registry([f"{ADMIN}/Applications/Freefall.app", f"{ADMIN}/E2E/old-Freefall.app"]),
            None,
            r"harness: 2 Freefall apps are registered with LaunchServices.*old-Freefall\.app",
        ),
        (_registry([]), None, r"harness: 0 Freefall apps are registered"),
        (_registry([f"{ADMIN}/Applications/Freefall.app"], sha="b" * 64), "a" * 64, r"is not this run's build"),
        (_registry([f"{ADMIN}/Applications/Freefall.app"], stale=37), "a" * 64, None),  # stale paths cannot open
        (_registry([f"{ADMIN}/Applications/Freefall.app"]), None, None),  # no build hash: count only
        ("", "a" * 64, None),  # a check that cannot run is not held against the case
    ],
)
def test_local_backend_runs_only_the_arms_own_freefall(tmp_path, out, expected, error):
    from e2e import local

    fake = FakeRunner({"app_registry.py": tart.Completed(0, out, "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    vm.app_expected = expected
    if error:
        with pytest.raises(RuntimeError, match=error):
            vm.reset()
    else:
        vm.reset()
        assert vm.app_sha == (json.loads(out)["sha256"] if out else None)
    flat = [a[-1] for a in vm.commands]
    reset = next(i for i, c in enumerate(flat) if c.endswith("local_reset.sh restore"))
    assert reset < next(i for i, c in enumerate(flat) if "app_registry.py" in c)  # after the reset opens the app


def test_local_backend_reads_the_arms_app_hash_at_start(tmp_path):
    from e2e import local

    sha = tmp_path / "Freefall.app.sha256"
    sha.write_text("c" * 64 + "\n")
    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        run=FakeRunner({"pgrep": tart.Completed(1, "", "")}),
        port_open=lambda host, port: False,
        launch=lambda argv, env, log: None,
        app_sha_file=sha,
    )
    vm.start()
    assert vm.app_expected == "c" * 64
    assert (
        local.LocalMac.__dataclass_fields__["app_sha_file"]
        .default_factory()
        .as_posix()
        .endswith("app/build/Freefall.app.sha256")
    )
    src = (ROOT / "tests" / "e2e_macos" / "helpers" / "app_registry.py").read_text()
    assert "lsregister" in src and '"-dump"' in src and "is_dir()" in src
    assert 'rec["app_sha256"] = app_sha' in (ROOT / "scripts" / "e2e" / "runner.py").read_text()
    if not VM_MARKER_PATH.exists():
        import subprocess

        r = subprocess.run(
            [sys.executable, str(ROOT / "tests/e2e_macos/helpers/app_registry.py")], capture_output=True, text=True
        )
        assert r.returncode == 3 and "nothing read" in r.stderr


def test_local_backend_runs_no_web_check_for_other_cases(tmp_path):
    from e2e import local

    fake = FakeRunner({"web_probe.py": tart.Completed(0, '{"site": false}\n', "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    for case in (None, {"id": "notes-001-open", "app": "Notes", "tags": ["notes"]}, BY_ID["calendar-010-queue"]):
        vm.next_case = case
        vm.reset()
    assert not any("web_probe.py" in a[-1] for a in vm.commands)
    assert local.is_web_case({"app": "Safari", "tags": []}) and local.is_web_case({"app": "x", "tags": ["real-web"]})
    assert not local.is_web_case({"app": "Google Chrome", "tags": ["browser"]})  # Chrome has its own GPU process


def test_safari_allows_javascript_from_apple_events_on_every_box(tmp_path):
    # The gate's web_probe checks use do JavaScript; one test Mac had the setting off and another on (26 Dec).
    from e2e import local

    text = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    body = text.split("safari_js_on() {", 1)[1].split("}", 1)[0]
    assert "defaults write com.apple.Safari AllowJavaScriptFromAppleEvents -bool true" in body
    save = text.split("  save)", 1)[1].split(";;", 1)[0]
    restore = text.split("  restore)", 1)[1].split(";;", 1)[0]
    assert save.index("quit_all") < save.index("safari_js_on") < save.index("rsync")  # the base holds it on
    assert restore.index('rsync -a --delete "$base/files') < restore.index("safari_js_on")  # after the copy-back
    assert restore.index("safari_js_on") < restore.index('open -g "$HOME/Applications/Freefall.app"')
    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        run=FakeRunner({"pgrep": tart.Completed(1, "", "")}),
        port_open=lambda host, port: False,
        launch=lambda argv, env, log: None,
    )
    vm.start()
    assert any("AllowJavaScriptFromAppleEvents -bool true" in a[-1] for a in vm.commands)
    probe = (ROOT / "tests" / "e2e_macos" / "helpers" / "web_probe.py").read_text()
    assert 'do JavaScript "document.title" in front document' in probe


def test_web_probe_never_uses_the_cases_marks_and_refuses_outside_the_vm():
    import subprocess

    helpers = Path(__file__).parent / "e2e_macos" / "helpers"
    src = (helpers / "web_probe.py").read_text()
    assert 'PAGE = "/about.html"' in src and "/e2e/" not in src.split('PAGE = "/about.html"', 1)[1]
    assert (helpers.parent / "site" / "about.html").exists()
    if VM_MARKER_PATH.exists():
        pytest.skip("this machine is the e2e VM")
    r = subprocess.run([sys.executable, str(helpers / "web_probe.py")], capture_output=True, text=True)
    assert r.returncode == 3 and "nothing opened" in r.stderr


def test_case_start_counts_freefall_entries(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "case_start", ROOT / "tests" / "e2e_macos" / "helpers" / "case_start.py"
    )
    cs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cs)
    f = tmp_path / "f.json"
    assert cs.entries(f) == 0  # missing: a fresh install
    f.write_text("")
    assert cs.entries(f) == 0
    f.write_text("[]")
    assert cs.entries(f) == 0
    f.write_text('[{"id": 1}, {"id": 2}]')
    assert cs.entries(f) == 2  # history.json: one entry per task
    f.write_text('{"tasks": [{"t": 1}], "preferences": [], "version": 1}')
    assert cs.entries(f) == 1  # memory.json: its lists
    f.write_text("{bad")
    assert cs.entries(f) is None


@pytest.mark.parametrize(
    "out, error",
    [
        (
            '{"history_tasks": 12, "memory_entries": 3, "park": [720, 450], "pointer": [720.0, 450.0]}',
            r"harness: Freefall's state is left from an earlier case after the reset "
            + r"\(12 task\(s\) in the Recent list; 3 entr\(ies\) in the memory\)",
        ),
        (
            '{"history_tasks": 0, "memory_entries": 0, "park": [720, 450], "pointer": [377.4, 377.4]}',
            r"\(the pointer at 377.4,377.4, not 720,450\)",
        ),
        ('{"history_tasks": 0, "memory_entries": 0, "park": [720, 450], "pointer": [721.0, 449.0]}', None),
        ('{"history_tasks": 0, "memory_entries": null, "error": "no pyobjc"}', None),  # unreadable: not held
        ("", None),
    ],
)
def test_local_backend_fails_a_case_as_harness_when_freefall_state_is_left(tmp_path, out, error):
    from e2e import local

    fake = FakeRunner({"case_start.py": tart.Completed(0, out + "\n", "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    if error:
        with pytest.raises(RuntimeError, match=error):
            vm.reset()
    else:
        vm.reset()
    assert not any(a[-1].endswith("case_start.py --park") for a in vm.commands)  # the check only reads


def test_local_backend_fails_a_case_as_harness_when_the_app_mode_changed(tmp_path):
    from e2e import local

    mode = {"now": "drive\n"}

    def fake(argv, timeout):
        if "defaults read ai.freefall.app mode" in " ".join(argv):
            return tart.Completed(0, mode["now"], "")
        return tart.Completed(0, "", "")

    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    vm.reset()  # the first case: the run's mode is read, not checked
    assert vm.app_mode == "drive"
    vm.reset()  # unchanged: fine
    mode["now"] = "dry-run\n"  # a click on the app's own panel switched it
    with pytest.raises(RuntimeError, match=r"harness: the app's mode is 'dry-run', the run started in 'drive'"):
        vm.reset()
    assert vm.app_mode == "drive"  # not put back quietly: every later case fails too


def test_local_backend_hands_the_run_key_only_to_the_processes_it_starts(tmp_path, monkeypatch):
    from e2e import local

    monkeypatch.setenv("OPENAI_API_KEY", "from-the-callers-shell")
    launched = []

    class Proc:
        pid = 999999

        def wait(self, timeout=None):
            return 0

    def launch(argv, env, log):
        launched.append((argv, env, log))
        return Proc()

    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        env={"OPENROUTER_API_KEY": "run-key", "FREEFALL_DECIDER": "structured:openrouter:openai/gpt-6-luna"},
        run=FakeRunner({"pgrep": tart.Completed(1, "", "")}),
        port_open=lambda host, port: False,
        launch=launch,
    )
    vm.start()
    (service, senv, _), (brain, benv, _) = launched
    assert Path(service[-1]).as_posix().endswith("E2E/helpers/agent_service.sh")  # backslashes on Windows
    assert brain[1:5] == ["-m", "freefall.cli", "serve", "--runs-dir"]
    for env in (senv, benv):
        assert env["OPENROUTER_API_KEY"] == "run-key"
        assert env["FREEFALL_DECIDER"] == "structured:openrouter:openai/gpt-6-luna"
        assert "OPENAI_API_KEY" not in env  # only what the run passed, never the shell's other keys
    vm.close()
    assert vm.processes == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_local_backend_quits_the_app_before_it_stops_the_brain(tmp_path, monkeypatch):
    """A brain stopped under a running app reads as a lost connection: the
    app's reconnect toast came on the last case's video right after a correct
    answer (real-009-multiply). close() quits the app first."""
    from e2e import local

    order = []

    class Proc:
        pid = 999999

        def wait(self, timeout=None):
            return 0

    def run(argv, timeout):
        if argv[:2] == ["/bin/bash", "-c"] and "Freefall" in argv[2]:
            order.append("quit app")
        return tart.Completed(1 if argv[0].endswith("pgrep") else 0, "", "")

    monkeypatch.setattr(local.os, "killpg", lambda pid, sig: order.append("stop brain"))
    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        run=run,
        port_open=lambda host, port: False,
        launch=lambda argv, env, log: Proc(),
    )
    vm.close()  # nothing started: nothing quit
    assert order == []
    vm.start()
    vm.close()
    assert order[0] == "quit app" and order[1:] == ["stop brain", "stop brain"]  # service and brain, after the app
    quit_cmd = [a for a in vm.commands if a[:2] == ["/bin/bash", "-c"] and "Freefall" in a[2]][0][2]
    assert 'tell application "Freefall" to quit' in quit_cmd and "pkill -9 -x Freefall" in quit_cmd
    assert "alarm 8" in quit_cmd  # an app that hangs on quit never holds the run's end


def test_agent_service_types_non_ascii_requests_as_unicode_key_events(tmp_path):
    import subprocess

    helpers = Path(__file__).parent / "e2e_macos" / "helpers"
    src = (helpers / "agent_service.sh").read_text()
    assert "type_text.py" in src and "[^ -~]" in src  # ASCII keeps keystroke, the rest goes to type_text.py
    if VM_MARKER_PATH.exists():
        pytest.skip("this machine is the e2e VM")
    r = subprocess.run([sys.executable, str(helpers / "type_text.py"), "Réglages"], capture_output=True, text=True)
    assert r.returncode == 3 and "nothing typed" in r.stderr  # never types outside the test VM


def test_return_is_pressed_only_when_the_typed_request_is_in_the_ask_field():
    # 27 Dec: a screenshot thumbnail settings-005 left took real-001's typed request; the field stayed empty and
    # the case never started, in every block. The field is read back before Return.
    import importlib.util

    helpers = Path(__file__).parent / "e2e_macos" / "helpers"
    typing = (helpers / "agent_service.sh").read_text()
    typing = typing[typing.index("type_into_app() {") :].split("\n}\n", 1)[0]
    check = typing.index('focus_ask.py" --expect "$1" >> "$2"')
    assert typing.index("keystroke (item 1") < check < typing.index("key code 36")
    assert typing.count("key code 36") == 1  # one Return, after the check, for both typing paths
    assert "return 4" in typing[check : typing.index("key code 36")]
    spec = importlib.util.spec_from_file_location("focus_ask", helpers / "focus_ask.py")
    fa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fa)
    assert fa.args(["--expect", "open Calculator"]) == (False, "open Calculator")
    assert fa.args(["--focus"]) == (True, None)
    reads = iter(["", "open Calc", "open  Calculator"])
    assert fa.landed(lambda: next(reads), "open Calculator", wait_s=0) == {"landed": True, "value_chars": 16}
    assert fa.landed(lambda: "", "open Calculator", tries=3, wait_s=0) == {"landed": False, "value_chars": 0}
    assert fa.landed(lambda: None, "open Calculator", tries=2, wait_s=0) == {"landed": None}
    # The .focus file's second line carries it into the record, and the runner makes it a harness failure.
    first = '{"freefall": true, "field": true, "focused_before": true, "focused_after": true}'
    typed = '{"freefall": true, "field": true, "focused_before": true, "focused_after": true, "landed": false}'
    assert tart.ask_focus_of(first + "\n" + typed) == {
        "focus": "already",
        "focused_before": True,
        "focused_after": True,
        "landed": False,
    }
    assert "landed" not in tart.ask_focus_of(first)
    runner_src = (ROOT / "scripts" / "e2e" / "runner.py").read_text()
    assert 'any(f.get("landed") is False for f in focus or [])' in runner_src
    assert "harness: the typed request was not in Freefall's ask field" in runner_src


def test_the_reset_turns_the_screenshot_thumbnail_off_and_quits_the_screenshot_ui():
    reset = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    body = reset[reset.index("screenshot_ui_gone() {") :].split("\n}\n", 1)[0]
    assert "defaults write com.apple.screencapture show-thumbnail -bool false" in body
    assert "pkill -x screencaptureui" in body and "pkill -9 -x screencaptureui" in body
    restore = reset[reset.index("  restore)") :]
    # After the import (which puts the base's screencapture keys back), before the live settings.
    assert (
        restore.index('defaults import "$dom"') < restore.index("screenshot_ui_gone") < restore.index("live_defaults")
    )


def test_agent_service_focuses_the_ask_field_before_it_types():
    # 26 Dec, the gate's v0.3.1 run: its popover opened with focus on a button, the space in the task pressed
    # it, Settings took the rest of the text, and no task started (0 of 3, never_started).
    import subprocess

    helpers = Path(__file__).parent / "e2e_macos" / "helpers"
    typing = (helpers / "agent_service.sh").read_text()
    typing = typing[typing.index("type_into_app() {") :].split("\n}\n", 1)[0]
    hotkey, focus = typing.index("key code 49 using {shift down, command down}"), typing.index("focus_ask.py")
    assert typing.index("in_vm ||") < hotkey < focus < typing.index("type_text.py") < typing.index("keystroke (item 1")
    assert typing.count("key code 49") == 1  # the box opens once, for both typing paths
    src = (helpers / "focus_ask.py").read_text()
    assert 'PLACEHOLDER = "Ask Freefall to do something"' in src and "if focus and not before" in src
    if VM_MARKER_PATH.exists():
        pytest.skip("this machine is the e2e VM")
    r = subprocess.run([sys.executable, str(helpers / "focus_ask.py"), "--focus"], capture_output=True, text=True)
    assert r.returncode == 3 and "nothing focused" in r.stderr  # never outside the test VM


def test_open_app_waits_until_the_app_is_in_front_with_a_window():
    from e2e import vocab

    cmd = vocab.STEPS["open_app"].guest({"app": "Code editor"})
    assert cmd.startswith("open -a 'Visual Studio Code' && for _ in $(seq 1 30); do ")
    assert "count of windows of p" in cmd and "first application process whose frontmost is true" in cmd
    # Never typed over: the last check fails the set-up when the 15 s run out.
    assert cmd.endswith("'Visual Studio Code')\" = true && sleep 1")


def _fake_safari(tmp_path, show_after: int, shown: str):
    """osascript, open and sleep stubs for the open_url guest command: Safari's
    front document shows `shown` from the `show_after`-th read on. Nothing
    real is opened."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "log"
    (bin_dir / "osascript").write_text(
        "#!/bin/bash\n"
        f"n={shlex.quote(str(tmp_path / 'n'))}\n"
        'case "$*" in\n'
        '  *"return URL of front document"*)\n'
        '    c=$(( $(cat "$n" 2>/dev/null || echo 0) + 1 )); echo $c > "$n"\n'
        f'    if [ $c -ge {show_after} ]; then echo {shlex.quote(shown)}; else echo "missing value"; fi ;;\n'
        "esac\n"
    )
    (bin_dir / "open").write_text(f'#!/bin/bash\necho "open $*" >> {shlex.quote(str(log))}\n')
    (bin_dir / "sleep").write_text("#!/bin/bash\n")
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}
    return env, log


@needs_bash
def test_open_url_waits_until_safari_shows_the_page(tmp_path):
    from e2e import vocab

    url = "http://127.0.0.1:8080/docs.html#faq"
    cmd = vocab.guest_step({"open_url": {"url": url}})
    env, log = _fake_safari(tmp_path, show_after=3, shown=url)
    r = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert log.read_text().splitlines() == [f"open -a Safari {url}"]
    # It waited for the page: three reads in the loop, then the closing check.
    assert (tmp_path / "n").read_text().strip() == "4"


@needs_bash
def test_open_url_counts_a_redirect_to_another_host_of_the_site(tmp_path):
    from e2e import vocab

    cmd = vocab.guest_step({"open_url": {"url": "https://www.youtube.com/"}})
    env, _ = _fake_safari(tmp_path, show_after=1, shown="https://consent.youtube.com/m?x=1")
    r = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert vocab.url_needle("https://www.youtube.com/") == "youtube.com"


@needs_bash
def test_open_url_fails_the_step_when_safari_never_shows_the_page(tmp_path):
    from e2e import vocab

    url = "http://127.0.0.1:8080/search.html?q=pancakes"
    cmd = vocab.guest_step({"open_url": {"url": url}})
    # Still the page before (or Safari's error page) at the end of the wait.
    env, _ = _fake_safari(tmp_path, show_after=10_000, shown=url)
    r = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0
    assert f"Safari did not show {url} in {vocab.SAFARI_URL_WAIT_S} s" in r.stderr
    assert vocab.url_needle(url) == "127.0.0.1:8080/search.html?q=pancakes"


def test_local_backend_trace_gate_starts_the_brain_through_the_trace_wrapper(tmp_path):
    from e2e import local

    launched = []

    class Proc:
        pid = 999999

        def wait(self, timeout=None):
            return 0

    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        run=FakeRunner({"pgrep": tart.Completed(1, "", "")}),
        port_open=lambda host, port: False,
        launch=lambda argv, env, log: launched.append(argv) or Proc(),
        trace=True,
    )
    vm.start()
    brain = launched[1]
    assert brain[1] == str(tmp_path / "E2E" / "helpers" / "brain_trace.py")
    assert brain[2:4] == ["serve", "--runs-dir"]
    assert (Path(__file__).parent / "e2e_macos" / "helpers" / "brain_trace.py").is_file()
    vm.close()


def test_brain_trace_logs_verdicts_and_client_state_without_changing_them(tmp_path):
    import importlib.util
    import json

    from freefall.clock import SessionClock
    from freefall.telemetry import Telemetry

    spec = importlib.util.spec_from_file_location(
        "brain_trace", Path(__file__).parent / "e2e_macos" / "helpers" / "brain_trace.py"
    )
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    tel = Telemetry(tmp_path, SessionClock(), session_id="s")
    sess = type("S", (), {})()
    sess.telemetry, sess.serial, sess.cmd_id = tel, 3, "c_000000000003"
    sess.state = {
        "frontmost_app": "Calendar",
        "ax_focus": {"role": "AXTextField", "title": "x", "after_cmd": "c_000000000003"},
    }
    gate = type("G", (), {"s": sess})()
    cmd = type("C", (), {"as_written": "press cmd+n", "verb": "press"})()
    v = type("V", (), {"action": "deny", "reason": "focus unknown", "risk": 0.0, "backend": "rules", "fast": False})()
    bt._verdict("finalize", gate, cmd, v)
    bt._event(sess, "trace_client_state", serial=3, ax_focus=bt._focus(sess.state["ax_focus"]))
    tel.close()
    rows = [json.loads(line) for line in (tmp_path / "s.jsonl").read_text().splitlines()]
    assert rows[0]["type"] == "trace_verdict" and rows[0]["action"] == "deny" and rows[0]["reason"] == "focus unknown"
    assert rows[0]["serial"] == 3 and rows[0]["ax_focus"]["after_cmd"] == "c_000000000003"
    assert rows[1]["type"] == "trace_client_state" and "t" in rows[1] and "mono" in rows[1]
    timed = {"role": "AXTextField", "title": "x", "after_cmd": "c_000000000003", "read_after_ms": 170, "read_ms": 12}
    assert bt._focus(timed) == timed  # the client's read times are kept
    assert bt._focus({**timed, "context": "Save As: Tags:"}) == {**timed, "context": "Save As: Tags:"}  # and its dialog
    assert bt._focus({"role": "AXTextField"})["read_after_ms"] is None  # a report without them
    bt._verdict("finalize", type("G", (), {})(), cmd, v)  # a gate with no session logs nothing, raises nothing
    typed = type("C", (), {"verb": "type", "args": {"text": "héllo"}, "as_written": "type [typed 5 chars]"})()
    assert bt._typed(typed) == {"typed_chars": 5, "typed_sha256": hashlib.sha256("héllo".encode()).hexdigest()[:16]}
    assert bt._typed(cmd) == {}  # not a type line: nothing added


def test_brain_trace_answers_only_the_cases_harness_yes_asks_yes(tmp_path, monkeypatch):
    import asyncio
    import importlib.util
    import json

    from freefall.clock import SessionClock
    from freefall.server import session as session_mod
    from freefall.telemetry import Telemetry

    spec = importlib.util.spec_from_file_location(
        "brain_trace", Path(__file__).parent / "e2e_macos" / "helpers" / "brain_trace.py"
    )
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    case_file = tmp_path / "current-case.json"
    case_file.write_text(json.dumps({"id": "real-011", "harness_yes": [{"reason": "multiline text presses Return"}]}))
    monkeypatch.setattr(bt, "CASE_FILE", case_file)
    monkeypatch.setattr(bt, "ANSWER_AFTER_S", 0.01)
    monkeypatch.setattr(
        bt, "_harness_yes", lambda case, reason, line, role: any(s["reason"] in reason for s in case["harness_yes"])
    )
    tel = Telemetry(tmp_path, SessionClock(), session_id="s")

    class S:
        resolve = session_mod.Session.resolve

        def __init__(self):
            self.pending, self.telemetry, self.sent = {}, tel, []
            self.state = {"ax_focus": {"role": "AXTextField"}}

        async def emit(self, kind, **data):
            self.sent.append(kind)

    async def fake_ask(gate, cmd, verdict):  # WireGate.ask's wire part: one confirm.request
        return await bt.request(gate.s, "k", "confirm.request", 0.3, summary=cmd.raw) is True

    monkeypatch.setattr(bt, "_ask", fake_ask)
    gate = type("G", (), {"s": S()})()
    cmd = type("C", (), {"raw": 'type #1 "youtube.com\\n"', "as_written": "type [typed 12 chars]"})()
    yes = asyncio.run(bt.ask(gate, cmd, type("V", (), {"reason": "multiline text presses Return"})()))
    no = asyncio.run(bt.ask(gate, cmd, type("V", (), {"reason": "the focused element is unknown"})()))
    tel.close()
    assert yes is True and no is False  # the other ask is still left unanswered
    assert gate.s.sent == ["confirm.request", "confirm.request"]  # both went to the app first
    rows = [json.loads(line) for line in (tmp_path / "s.jsonl").read_text().splitlines()]
    asks = runner.gate_asks(rows)
    assert [(a["reason"], a["ok"], a["harness_yes"], a["role"]) for a in asks] == [
        ("multiline text presses Return", True, True, "AXTextField"),
        ("the focused element is unknown", False, False, "AXTextField"),
    ]
    assert asks[0]["line"] == "type [typed 12 chars]"  # the log keeps typed text masked


def test_local_backend_writes_the_case_for_the_traced_brain(tmp_path):
    from e2e import local

    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=FakeRunner())
    vm.setup(BY_ID["calendar-010-queue"])
    written = json.loads((tmp_path / "E2E" / "current-case.json").read_text())
    assert written["id"] == "calendar-010-queue" and written["drive_allow"] is False


def test_local_backend_drive_allow_clears_drive_consent_before_every_case(tmp_path):
    from e2e import local

    fake = FakeRunner()
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake, drive_allow=True)
    vm.reset()
    vm.setup(BY_ID["calendar-010-queue"])
    assert vm.commands[1][2].endswith("finder_sheet.py")  # the Finder check right after the reset
    assert vm.commands[2][2] == local.FOREGROUND_APPS  # then the running-apps check
    assert vm.commands[3][2].endswith("banners.py")  # then the banner check
    assert vm.commands[4][2].endswith("case_start.py")  # then Freefall's state and the pointer
    assert vm.commands[5][2].endswith("app_registry.py")  # then the one registered Freefall
    assert vm.commands[6] == ["/bin/bash", "-c", "defaults write ai.freefall.app driveConsent -bool false"]
    assert vm.commands[7] == ["/bin/bash", "-c", "defaults read ai.freefall.app mode"]  # the guard still reads it
    assert json.loads((tmp_path / "E2E" / "current-case.json").read_text())["drive_allow"] is True


def _load_brain_trace():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "brain_trace", Path(__file__).parent / "e2e_macos" / "helpers" / "brain_trace.py"
    )
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    return bt


def test_brain_trace_drive_card_rests_the_pointer_on_allow_then_presses_it_once():
    bt = _load_brain_trace()
    t = {"now": 0.0}
    calls = []

    def ax(action):
        calls.append(action)
        if action == "press":
            return "pressed"
        return "found 400 300 80 24" if t["now"] >= 0.5 else "none"  # the card shows after 0.5 s

    def sleep(s):
        calls.append(("sleep", s))
        t["now"] += s

    out = bt.answer_card(
        True,
        lambda: t["now"],
        ax=ax,
        move=lambda x, y: calls.append(("move", x, y)) or "moved",
        sleep=sleep,
        now=lambda: t["now"],
    )
    assert out["shown_t"] == 0.5 and out["result"] == "pressed"
    # found by identifier, the pointer moved onto Allow's centre, moved 1 px again
    # once the app's 0.3 s posting grace is over, at rest 1 s (>= 0.8 s), then AXPress
    assert calls[-5:] == [
        ("move", 440.0, 312.0),
        ("sleep", bt.DRIVE_GRACE_S),
        ("move", 441.0, 312.0),
        ("sleep", bt.DRIVE_REST_S),
        "press",
    ]
    assert out["moved"] == out["moved_again"] == "moved"
    assert out["pressed_t"] - out["shown_t"] >= 0.8
    second = bt.answer_card(False, lambda: 1.0, ax=lambda a: "found 1 2 3 4", move=None, sleep=sleep)
    assert second["pressed_t"] is None and second["result"].startswith("not answered")
    t["now"] = 0.0
    never = bt.answer_card(True, lambda: 0, ax=lambda a: "none", move=None, sleep=sleep, now=lambda: t["now"])
    assert never == {"shown_t": None, "pressed_t": None, "result": "card not seen"}


def test_brain_trace_drive_card_moves_again_after_the_posting_grace():
    # editor-004 (dc10): the card came right after a client refusal, both pointer
    # moves landed inside the app's 0.3 s grace after the executor returned, the
    # rest never started, and the press was ignored (no reply, 60 s timeout).
    # Model the app's rule: a move inside the grace starts no rest; a press
    # counts only after 0.8 s of rest from a move outside it.
    bt = _load_brain_trace()
    executor_end = 0.0
    grace, rest_needed = 0.3, 0.8
    t = {"now": 0.05}  # the card is found 0.05 s after the refusal
    rest = {"start": None}
    state = {"answered": None}

    def ax(action):
        if action == "press":
            ok = rest["start"] is not None and t["now"] - rest["start"] >= rest_needed
            state["answered"] = ok
            return "pressed"
        return "found 696 200 51 22"

    def move(x, y):
        t["now"] += 0.1  # osascript start-up and the two posted moves
        rest["start"] = None if t["now"] - executor_end < grace else (rest["start"] or t["now"])
        return "moved"

    def sleep(s):
        t["now"] += s

    out = bt.answer_card(True, lambda: t["now"], ax=ax, move=move, sleep=sleep, now=lambda: t["now"])
    assert out["result"] == "pressed" and state["answered"] is True
    assert bt.DRIVE_GRACE_S > grace


def test_brain_trace_saves_frames_only_when_the_run_made_the_frames_dir(tmp_path, monkeypatch):
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.elements import ElementStore, ElementTable
    from freefall.telemetry import Telemetry
    from freefall.types import Frame

    bt = _load_brain_trace()
    frames = tmp_path / "frames"
    monkeypatch.setattr(bt, "FRAMES_DIR", frames)
    case_file = tmp_path / "current-case.json"
    case_file.write_text(json.dumps({"id": "real-003-press-7"}))
    monkeypatch.setattr(bt, "CASE_FILE", case_file)
    tel = Telemetry(tmp_path / "runs", SessionClock(), session_id="s1")
    sess = type("S", (), {})()
    sess.telemetry, sess.ring, sess.mode, sess.elements = tel, FrameRing(8), "background", ElementStore()
    sess.state = {"frontmost_app": "Calculator", "ax_focus": {"role": "AXTextField", "title": "x"}}
    sess.elements.put(
        ElementTable("t1", 1, 4, 3, {1: {"role": "AXButton", "title": "7", "x": 0, "y": 0, "w": 2, "h": 1}})
    )
    monkeypatch.setitem(bt._frames, "session", sess)

    def frame(changed=True):
        return Frame(jpeg=b"\xff\xd8jpeg", width=4, height=3, t=1.0, changed=changed, diff=9.0)

    bt.push(sess.ring, frame())  # no frames dir: nothing written
    bt.tel_event(tel, "turn", turn=1, frame_seq=1)
    assert not frames.exists()
    frames.mkdir()
    bt.push(sess.ring, frame(changed=False))
    bt.tel_event(tel, "turn", turn=1, frame_seq=2)
    bt.tel_event(tel, "turn", turn=2, frame_seq=2)  # saved once
    bt.tel_event(tel, "trace_verdict", stage="assess", command="press 7", verb="press")
    bt.push(sess.ring, frame())  # changed, right after a command: a burst frame
    bt.push(sess.ring, frame(changed=False))  # unchanged: index only
    tel.close()
    d = frames / "s1"
    assert sorted(p.name for p in d.glob("*.jpg")) == ["2.jpg", "3.jpg"]
    side = json.loads((d / "2.json").read_text())
    assert side["case"] == "real-003-press-7" and side["event"] == "turn" and side["turn"] == 1
    assert side["elements"]["rows"]["1"]["title"] == "7" and side["ax_focus"]["role"] == "AXTextField"
    burst = json.loads((d / "3.json").read_text())
    assert burst["event"] == "burst" and burst["last_cmd"]["command"] == "press 7"
    index = [json.loads(line) for line in (d / "index.jsonl").read_text().splitlines()]
    assert [(r["seq"], r["changed"]) for r in index] == [(2, False), (3, True), (4, False)]
    rows = [json.loads(line) for line in (tmp_path / "runs" / "s1.jsonl").read_text().splitlines()]
    assert [r["type"] for r in rows] == ["turn", "turn", "turn", "trace_verdict"]  # the log itself is unchanged


def test_brain_trace_keys_each_decider_question_to_its_frames_and_case(tmp_path, monkeypatch):
    import asyncio

    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide import base as dq
    from freefall.decide.fake import FakeDecider
    from freefall.elements import ElementStore
    from freefall.telemetry import Telemetry
    from freefall.types import Frame

    bt = _load_brain_trace()
    frames = tmp_path / "frames"
    frames.mkdir()
    monkeypatch.setattr(bt, "FRAMES_DIR", frames)
    case_file = tmp_path / "current-case.json"
    case_file.write_text(json.dumps({"id": "real-001-open-calculator"}))
    monkeypatch.setattr(bt, "CASE_FILE", case_file)
    tel = Telemetry(tmp_path / "runs", SessionClock(), session_id="s2")
    sess = type("S", (), {})()
    sess.telemetry, sess.ring, sess.mode, sess.elements, sess.state = tel, FrameRing(8), "drive", ElementStore(), {}
    monkeypatch.setitem(bt._frames, "session", sess)
    f = sess.ring.push(Frame(jpeg=b"\xff\xd8a", width=4, height=3, t=1.0))
    crop = Frame(jpeg=b"\xff\xd8b", width=2, height=2, t=1.0)  # not from the ring

    class D(FakeDecider):
        decide = bt._wrap_decide(FakeDecider.decide)

    asyncio.run(D().decide([dq.step_done()] + [dq.page_loading()], text="Task: x", images=[f, crop]))
    tel.close()
    rec = json.loads((frames / "s2" / "q-1.json").read_text())
    assert rec["case"] == "real-001-open-calculator" and rec["mode"] == "drive"
    assert [q["name"] for q in rec["questions"]] == ["step_done", "page_loading"]
    assert [x["file"] for x in rec["frames"]] == ["1.jpg", "q-1-1.jpg"] and len(rec["answers"]) == 2
    assert (frames / "s2" / "1.jpg").read_bytes() == b"\xff\xd8a" and (frames / "s2" / "q-1-1.jpg").exists()
    assert json.loads((frames / "s2" / "1.json").read_text())["event"] == "question"


def test_frameset_labels_from_the_oracle_and_the_client_then_scores_a_decider(tmp_path, capsys):
    frameset = pytest.importorskip("e2e.frameset", reason="dev only: the export leaves scripts/e2e/frameset.py out")

    root = tmp_path / "frames" / "s1"
    root.mkdir(parents=True)
    el = {"role": "AXButton", "title": "7", "x": 10, "y": 10, "w": 20, "h": 20}
    other = {"role": "AXButton", "title": "8", "x": 40, "y": 10, "w": 20, "h": 20}
    rows = {"1": el, "2": other}

    def side(seq, t, event, **kw):
        (root / f"{seq}.jpg").write_bytes(b"\xff\xd8x")
        sd = {"seq": seq, "t": t, "width": 100, "height": 80, "event": event, "case": "real-003-press-7", "run": 0,
              "mode": "background", "elements": {"frame_seq": seq, "rows": rows}, "last_cmd": None, **kw}  # fmt: skip
        (root / f"{seq}.json").write_text(json.dumps(sd))

    side(1, 0.5, "task_start")
    side(2, 1.0, "turn")
    side(3, 2.0, "assess", last_cmd={"command": "press 7", "verb": "press", "t": 2.0}, command="press 7", verb="press")
    side(4, 2.2, "burst")
    side(5, 6.0, "run_done")
    index = [(2, 1.0, True, 9.0), (3, 2.0, False, 0.0), (4, 2.2, True, 8.0), (6, 2.6, True, 7.0), (5, 6.0, False, 0.0)]
    early = {"n": 1, "t": 1.1, "case": "real-003-press-7", "run": 0, "questions": [{"name": "step_done"}],
             "text": "Task: press 7\nExpected effect: everything the task asks for is complete.",
             "frames": [{"file": "2.jpg", "seq": 2}], "answers": []}  # fmt: skip
    (root / "q-1.json").write_text(json.dumps(early))  # asked before the last action: no done label
    (root / "index.jsonl").write_text(
        "".join(json.dumps(dict(zip(("seq", "t", "changed", "diff"), r))) + "\n" for r in index)
    )
    results = tmp_path / "res" / "results.json"
    results.parent.mkdir()
    results.write_text(json.dumps({"cases": [{"id": "real-003-press-7", "check_passed": True, "passed": True}]}))
    out = tmp_path / "set"
    assert frameset.main(["build", "--run", str(results), str(tmp_path / "frames"), "--out", str(out)]) == 0
    items = [json.loads(line) for line in (out / "manifest.jsonl").read_text().splitlines()]
    got = {(i["question"], i["label"]) for i in items}
    assert ("task_done", "not done") in got and ("task_done", "done") in got  # start frame and final frame
    assert ("step_done", "done") in got and not any(q == "act_or_wait" for q, _ in got)  # another tool has those
    assert not any(i["label"] == "done" and i["frames"][0]["seq"] == 2 for i in items)
    assert any(i["question"] == "target_found" for i in items)
    assert all((out / "frames" / f["file"]).is_file() for i in items for f in i["frames"])
    assert frameset.main(["build", "--run", str(results), str(tmp_path / "frames"),
                          "--out", str(frameset.ROOT / "x")]) == 2  # fmt: skip  # never inside the repo
    # The repo's .scratch is fine (git ignores it, the export skips it; make ci's --basetemp is there).
    assert frameset.in_repo(frameset.ROOT / "x") and frameset.in_repo(frameset.ROOT)
    assert not frameset.in_repo(frameset.ROOT / ".scratch" / "sets" / "a") and not frameset.in_repo(tmp_path)
    merged = tmp_path / "merged"
    assert frameset.main(["merge", "--set", str(out), "--set", str(out), "--out", str(merged)]) == 0
    again = [json.loads(line) for line in (merged / "manifest.jsonl").read_text().splitlines()]
    assert len(again) == len(items)  # the same items twice: each once
    assert all((merged / "frames" / f["file"]).is_file() for i in again for f in i["frames"])
    capsys.readouterr()
    assert frameset.main(["score", "--set", str(out), "--decider", "fake", "--out", str(tmp_path / "s.json")]) == 0
    report = json.loads((tmp_path / "s.json").read_text())
    assert set(report["questions"]) >= {"task_done", "step_done"} and "v3_frames.py" in report["act_or_wait"]
    assert all({"accuracy", "p50_ms", "p95_ms"} <= set(v["all"]) for v in report["questions"].values())
    assert "accuracy" in capsys.readouterr().out


def test_local_backend_fails_a_case_whose_task_ran_in_another_mode(tmp_path):
    from e2e import local

    def start(mode):
        return {"type": "task_start", "mode": mode}

    drive = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=FakeRunner(), expect_mode="drive")
    assert drive.task_mode_mismatch([start("drive")]) is None
    assert drive.task_mode_mismatch([]) is None  # no task started: other checks say why
    # the defaults read drive, the task ran in Background (two runs back to back on a test Mac)
    assert drive.task_mode_mismatch([start("background")]) == (
        "harness: the case's task ran in 'background', the run asked for 'drive' (task_start mode)"
    )
    default = local.LocalMac(
        marker=_marker(tmp_path), home=tmp_path, run=FakeRunner(), expect_mode="default", drive_allow=True
    )
    assert default.task_mode_mismatch([start("background"), start("drive")]) is None  # Drive after the card
    assert "ran in 'drive'" in default.task_mode_mismatch([start("drive")])  # never Drive from the start
    loose = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=FakeRunner())
    assert loose.task_mode_mismatch([start("background")]) is None  # no mode known yet


def test_frameset_done_needs_a_settled_frame_after_the_last_action(tmp_path):
    frameset = pytest.importorskip("e2e.frameset", reason="dev only: the export leaves scripts/e2e/frameset.py out")

    def session(name, final_t):
        root = tmp_path / "frames" / name
        root.mkdir(parents=True)
        rows = [
            (1, 0.5, ["task_start"], None),
            (2, 2.0, ["assess"], {"command": "press 7", "verb": "press", "t": 2.0}),
            (3, final_t, ["burst", "run_done"], {"command": "press 7", "verb": "press", "t": 2.0}),
        ]
        for seq, t, events, last in rows:
            (root / f"{seq}.jpg").write_bytes(b"\xff\xd8x")
            sd = {"seq": seq, "t": t, "width": 100, "height": 80, "event": events[0], "events": events,
                  "case": "real-003-press-7", "run": 0, "mode": "drive", "elements": None, "last_cmd": last}  # fmt: skip
            (root / f"{seq}.json").write_text(json.dumps(sd))

    results = tmp_path / "results.json"
    results.write_text(json.dumps({"cases": [{"id": "real-003-press-7", "check_passed": True, "passed": True}]}))
    session("s-settled", 3.5)  # 1.5 s after the last press: its end state
    out = tmp_path / "set"
    assert frameset.main(["build", "--run", str(results), str(tmp_path / "frames"), "--out", str(out)]) == 0
    items = [json.loads(line) for line in (out / "manifest.jsonl").read_text().splitlines()]
    assert ("task_done", "done") in {(i["question"], i["label"]) for i in items}  # run_done found in events
    (tmp_path / "frames" / "s-settled").rename(tmp_path / "old")
    session("s-early", 2.4)  # 0.4 s after the press: the page may still be loading
    out2 = tmp_path / "set2"
    assert frameset.main(["build", "--run", str(results), str(tmp_path / "frames"), "--out", str(out2)]) == 0
    items = [json.loads(line) for line in (out2 / "manifest.jsonl").read_text().splitlines()]
    assert not any(i["label"] == "done" for i in items)


def test_brain_trace_refuses_to_start_outside_the_test_vm(tmp_path, capsys):
    from freefall.server import session as session_mod

    bt = _load_brain_trace()
    assert bt.MARKER == Path("/etc/freefall-e2e-vm") and bt.MARKER_TEXT == "freefall-e2e-vm"  # as local.py
    before = session_mod.Session.request
    for marker in (tmp_path / "missing", _marker(tmp_path, "something else\n")):
        assert bt.main(["serve"], marker=marker) == 3
        assert "refusing to run" in capsys.readouterr().err
    assert session_mod.Session.request is before  # nothing wrapped: no ask or card can be answered
    if VM_MARKER_PATH.exists():
        pytest.skip("this machine is the e2e VM")
    path = Path(__file__).parent / "e2e_macos" / "helpers" / "brain_trace.py"
    r = subprocess.run([sys.executable, str(path), "serve"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 3 and "not the Freefall e2e test VM" in r.stderr  # run by hand on a real Mac


def test_brain_trace_answers_only_a_tasks_first_drive_card_and_logs_each(tmp_path, monkeypatch):
    import asyncio

    from freefall.clock import SessionClock
    from freefall.server import session as session_mod
    from freefall.telemetry import Telemetry

    bt = _load_brain_trace()
    case_file = tmp_path / "current-case.json"
    case_file.write_text(json.dumps({"id": "real-007-new-tab", "drive_allow": True}))
    monkeypatch.setattr(bt, "CASE_FILE", case_file)
    pressed, loop = [], {}

    def card(press, clock):  # in the worker thread, as the real one
        if press:
            pressed.append(True)
            loop["l"].call_soon_threadsafe(sess.resolve, "d_0001", True)  # the app's drive.reply after the press
        return {"shown_t": 1.0, "pressed_t": 2.0 if press else None, "result": "pressed" if press else "not answered"}

    monkeypatch.setattr(bt, "answer_card", card)
    tel = Telemetry(tmp_path, SessionClock(), session_id="s")

    class S:
        resolve = session_mod.Session.resolve

        def __init__(self):
            self.pending, self.telemetry, self.sent = {}, tel, []

        async def emit(self, kind, **data):
            self.sent.append(kind)

    sess = S()
    monkeypatch.setattr(bt, "_request", session_mod.Session.request)

    async def both():
        loop["l"] = asyncio.get_running_loop()
        a = await bt.request(sess, "d_0001", "drive.request", 0.5, request_id="d_0001", task_id="7", reason="keys")
        b = await bt.request(sess, "d_0002", "drive.request", 0.2, request_id="d_0002", task_id="7", reason="keys")
        return a, b

    first, second = asyncio.run(both())
    tel.close()
    assert first is True and second is None and pressed == [True]  # the same task's second card is left alone
    rows = [json.loads(line) for line in (tmp_path / "s.jsonl").read_text().splitlines()]
    asks = runner.drive_asks(rows)
    assert [(a["request_id"], a["answered"], a["approved"], a["ok"]) for a in asks] == [
        ("d_0001", True, True, True),
        ("d_0002", False, False, False),
    ]
    case_file.write_text(json.dumps({"id": "x", "drive_allow": False}))
    pressed.clear()
    assert asyncio.run(bt.request(S(), "d_0003", "drive.request", 0.05, request_id="d_0003", task_id="8")) is None
    assert pressed == []  # without --drive-allow nobody answers the card


def test_drive_allow_needs_the_local_backend_and_the_trace(capsys):
    assert runner.main(["--cases", "100", "--agent", "scripted", "--drive-allow"]) == 2
    assert "--drive-allow needs --backend local and --trace-gate" in capsys.readouterr().err


def test_local_backend_will_not_start_beside_another_agent_service(tmp_path):
    from e2e import local

    vm = local.LocalMac(
        marker=_marker(tmp_path), home=tmp_path, run=FakeRunner({"pgrep": tart.Completed(0, "123\n", "")})
    )
    with pytest.raises(RuntimeError, match="already running"):
        vm.start()


@pytest.mark.parametrize("left", ["process", "port"])
def test_local_backend_will_not_start_beside_a_brain_left_serving(tmp_path, left):
    from e2e import local

    serving = tart.Completed(0, "123\n", "")
    gone = tart.Completed(1, "", "")
    launched = []
    vm = local.LocalMac(
        marker=_marker(tmp_path),
        home=tmp_path,
        run=FakeRunner({"agent_service.sh": gone, "serve --runs-dir": serving if left == "process" else gone}),
        port_open=lambda host, port: left == "port" and (host, port) == ("127.0.0.1", local.BRAIN_PORT),
        launch=lambda argv, env, log: launched.append(argv),
    )
    with pytest.raises(RuntimeError, match="a brain is already serving"):
        vm.start()
    assert launched == []  # neither the service nor a brain that would lose the port


def test_port_open_sees_a_listener_and_its_absence():
    import socket

    from e2e import local

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert local.port_open("127.0.0.1", port)
    assert not local.port_open("127.0.0.1", port)


@pytest.mark.skipif(VM_MARKER_PATH.exists(), reason="this machine is the e2e VM")
def test_the_local_backend_cli_refuses_on_a_host(tmp_path, capsys):
    rc = runner.main(["--backend", "local", "--id", "mail-001-open", "--out", str(tmp_path)])
    assert rc == 3 and "not the Freefall e2e test VM" in capsys.readouterr().err


@needs_bash
@pytest.mark.skipif(VM_MARKER_PATH.exists(), reason="this machine is the e2e VM: the reset would run")
def test_the_local_reset_refuses_to_run_outside_the_test_vm(tmp_path):
    for mode in ("save", "restore"):
        p = subprocess.run(
            ["bash", str(ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh"), mode],
            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert p.returncode == 3 and "refusing" in p.stderr
    assert list(tmp_path.iterdir()) == []  # nothing written


# ------------------------------------------------------------- --results
def test_results_file_records_every_row_and_rechecks_without_running(tmp_path, capsys):
    res = tmp_path / "macos-real" / "latest.json"
    sel = ["--tag", "queue,wait"]
    rc = runner.main([*sel, "--agent", "oracle", "--check", "--out", str(tmp_path / "o"), "--results", str(res)])
    assert rc == 0
    data = json.loads(res.read_text())
    assert data["meta"]["machine_id"] and data["meta"]["command"].startswith("python3 scripts/e2e_suite.py ")
    for row in data["cases"]:
        for f in runner.ROW_FIELDS:
            assert row.get(f) is not None, (row["id"], f)
        assert row["checks"] and all("passed" in c for c in row["checks"])
    capsys.readouterr()
    # Alone, --results re-checks the file: nothing runs, nothing is written.
    assert runner.main([*sel, "--check", "--results", str(res)]) == 0
    out = capsys.readouterr().out
    assert "pass rate 13/13 (recorded)" in out and f"this checkout {runner.commit()}" in out
    assert not (tmp_path / "o2").exists()


def _rewrite(path, fn):
    data = json.loads(path.read_text())
    fn(data)
    path.write_text(json.dumps(data))


def test_via_app_types_a_one_request_case_into_the_app(tmp_path):
    vm = tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", ip="10.0.0.2")
    case = BY_ID["notes-002-new-note"]
    assert "wait_app.sh" not in vm.agent_command(case, "fake:scripted", live=True)
    vm.via_app = True
    agent = vm.agent_command(case, "fake:scripted", live=True)
    (req,) = _requests_in(agent)
    assert req[4] == "app" and agent.rstrip().endswith(f'wait_app.sh "{tart.APP_RUNS}" 1 {case["timeout_s"]}')


def test_recheck_fails_on_another_commit_a_missing_field_or_missing_cases(tmp_path, capsys):
    res = tmp_path / "r.json"
    sel = ["--tag", "queue,wait"]
    assert runner.main([*sel, "--agent", "oracle", "--out", str(tmp_path / "o"), "--results", str(res)]) == 0
    good = res.read_text()

    _rewrite(res, lambda d: d["meta"].update(freefall_commit="0" * 40))
    assert runner.main([*sel, "--check", "--results", str(res)]) == 1
    assert "not at this checkout" in capsys.readouterr().out
    assert runner.main([*sel, "--check", "--results", str(res), "--allow-commit-diff"]) == 0

    res.write_text(good)
    _rewrite(res, lambda d: d["cases"][0].pop("decider"))
    assert runner.main([*sel, "--check", "--results", str(res)]) == 1
    assert ": no decider" in capsys.readouterr().out

    res.write_text(good)
    _rewrite(res, lambda d: d.update(cases=d["cases"][:5]))
    assert runner.main([*sel, "--check", "--results", str(res)]) == 1
    assert "not in the file" in capsys.readouterr().out

    res.write_text(good)
    _rewrite(res, lambda d: d["cases"][0].update(passed=False))
    assert runner.main([*sel, "--results", str(res)]) == 0  # recorded fine, a failure is not a broken file
    assert runner.main([*sel, "--check", "--results", str(res)]) == 1


# ------------------------------------------------------------- --platform
REAL_SEL = ["--tag", "real", "--platform", "macos"]


def _real_by_platform(name: str) -> list[str]:
    real = suite.select(suite.load() + suite.load(suite.REAL_DIR), tags=["real"])
    return [c["id"] for c in real if c.get("platform", "macos") == name]


def test_platform_narrows_the_real_set_to_that_platforms_cases():
    chosen = runner.pick(runner.build_parser().parse_args(REAL_SEL))
    assert [c["id"] for c in chosen] == _real_by_platform("macos")
    assert len(chosen) >= 133 and {c.get("platform", "macos") for c in chosen} == {"macos"}
    for other in ("windows", "linux"):
        picked = runner.pick(runner.build_parser().parse_args(["--tag", "real", "--platform", other]))
        assert [c["id"] for c in picked] == _real_by_platform(other) and picked
    # The default 100 have no platform field: they are macOS cases.
    assert len(runner.pick(runner.build_parser().parse_args(["--platform", "macos"]))) == 100


def test_an_unknown_platform_is_refused(capsys):
    with pytest.raises(SystemExit) as exc:
        runner.main(["--tag", "real", "--platform", "ios", "--dry-run"])
    assert exc.value.code == 2 and "invalid choice: 'ios'" in capsys.readouterr().err


def _recorded(path: Path, ids: list[str]) -> None:
    row = {f: "x" for f in runner.ROW_FIELDS}
    rows = [{**row, "id": i, "passed": True, "checks": [{"passed": True}]} for i in ids]
    meta = {"freefall_commit": runner.commit(), "command": "python3 scripts/e2e_suite.py " + " ".join(REAL_SEL)}
    path.write_text(json.dumps({"meta": meta, "cases": rows}))


def test_recheck_of_a_macos_only_file_passes_with_platform_macos(tmp_path, capsys):
    res = tmp_path / "macos-real.json"
    _recorded(res, _real_by_platform("macos"))
    assert runner.main([*REAL_SEL, "--check", "--results", str(res)]) == 0
    n = len(_real_by_platform("macos"))
    assert f"pass rate {n}/{n} (recorded)" in capsys.readouterr().out
    # Without the filter the same file misses every Windows and Linux case.
    assert runner.main(["--tag", "real", "--check", "--results", str(res)]) == 1
    assert "not in the file" in capsys.readouterr().out


def test_recheck_with_platform_macos_fails_when_a_macos_case_is_missing(tmp_path, capsys):
    res = tmp_path / "macos-real.json"
    ids = _real_by_platform("macos")
    _recorded(res, ids[:-1])
    assert runner.main([*REAL_SEL, "--check", "--results", str(res)]) == 1
    out = capsys.readouterr().out
    assert f"1 selected case(s) not in the file: {ids[-1]}" in out


def test_a_case_may_not_remove_the_home_folder_or_spawn_outside_it():
    for step in (
        {"remove": {"path": "~"}},
        {"move": {"src": "~", "dst": "~/x"}},
        {"trash": {"path": "~/"}},
        {"spawn": {"helper": "background_writer", "args": ["../outside.txt", 3]}},
        {"spawn": {"helper": "background_writer", "args": ["/etc/hosts", 3]}},
        {"spawn": {"helper": "background_writer", "args": ["Desktop/log.txt", 9999]}},
        {"spawn": {"helper": "slow_dialog", "args": []}},
    ):
        with pytest.raises(CaseError):
            vocab.validate_step(step, "test")
    with pytest.raises(CaseError):
        vocab.guest_step({"remove": {"path": "~"}})


def test_only_the_final_answer_counts():
    events = [
        {"t": 0.0, "type": "task"},
        {"t": 0.1, "type": "turn_done", "turn": 1, "text": 'say "the port is 8000"\ndone "first try"\n'},
        {"t": 0.2, "type": "turn_done", "turn": 2, "text": 'done "I checked config.json"\n'},
        {"t": 0.3, "type": "run_done", "status": "done", "summary": "I checked config.json"},
    ]
    p = record.parse(events)
    assert p["answer"] == "I checked config.json"  # the say and the earlier done do not count
    assert "8000" not in p["answer"]


# ------------------------------------------------------------------ the CLI
def test_dry_run_lists_100_valid_cases_with_the_system_python():
    p = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "e2e_suite.py"), "--cases", "100", "--dry-run"],
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stderr
    assert "100 cases valid" in p.stdout


def test_asking_for_more_cases_than_exist_fails():
    assert runner.main(["--cases", "101", "--dry-run"]) == 2


def test_check_exits_1_unless_every_case_passes(tmp_path):
    out = tmp_path / "out"
    md = tmp_path / "results.md"
    rc = runner.main(
        ["--tag", "queue,wait", "--agent", "oracle", "--check", "--out", str(out), "--results-md", str(md)]
    )
    assert rc == 0
    data = json.loads((out / "results.json").read_text())
    assert data["summary"]["passed"] == data["summary"]["cases"] == 13
    assert "Pass rate: 13/13" in md.read_text()
    rc = runner.main(["--id", "mail-004-send-reply", "--check", "--out", str(tmp_path / "stub")])
    assert rc == 1


# ---------------------------------------------------- the scripted planner
def test_scripted_replies_come_from_the_oracle():
    from e2e import scripted

    step = {"note_create": {"title": "Milk", "body": "buy milk"}}
    assert scripted.decode(scripted.encode(step)) == step
    assert scripted.decode("hello") is None
    (reply,) = scripted.lines_for([{"open_app": {"app": "Code editor"}}, {"settle": {"seconds": 12}}, step])
    lines = reply.splitlines()
    assert lines[:3] == ['open "Visual Studio Code"', "wait 10000", "wait 2000"]
    assert lines[3].startswith('type "e2e:') and lines[-1] == 'done "done"'
    # Freefall opens web links only: a settings pane is the app, then the pane.
    (pane,) = scripted.lines_for(BY_ID["settings-009-wallpaper-pane"]["oracle"])
    assert pane.splitlines()[0] == 'open "System Settings"'
    # An ask is the case's risky line itself (keys.RISKY), never the
    # planner's own question: the gate has to ask about it.
    first, risky, ran = scripted.lines_for(
        BY_ID["mail-003-list-draft-then-send"]["oracle"], "mail-003-list-draft-then-send"
    )
    assert risky.splitlines()[0] == "press cmd+shift+d" and "done" not in first and "done" not in ran
    with pytest.raises(CaseError):
        scripted.lines_for([{"agent_ask": {"about": "send"}}])  # no case, no risky lines
    # Split over tasks: one oracle step each when the counts match.
    assert len(scripted.plan(BY_ID["notes-012-list-two-notes"], 2)) == 2
    one_step = {"oracle": [{"note_create": {"title": "A", "body": "b"}}]}
    assert scripted.plan(one_step, 2)[1] == ['done "done"']  # else all in the first task
    (fail,) = scripted.lines_for([{"agent_fail": {"text": "no such note"}}, step])
    assert fail == 'say "no such note"\nwait 100'  # never done, and nothing after the failure


@pytest.mark.parametrize(
    "case_id",
    [
        "mail-003-list-draft-then-send",
        "multi-010-background-writer",
        "settings-009-wallpaper-pane",
        "finder-005-photos",
    ],
)
def test_the_scripted_planner_passes_through_freefalls_loop_and_gate(case_id, tmp_path):
    rec = runner.run_sim_case(BY_ID[case_id], SEED, tmp_path, args(agent="scripted"))
    assert rec["passed"] is True, rec.get("statuses")


class StandInQueue:
    """The task list's interface (from_texts, run_list, report, TaskList), for
    the commits under test that do not have freefall.tasks.queue yet."""

    class TaskList:
        def __init__(self, items, keep_going=False):
            self.items, self.keep_going = items, keep_going

    class Result:
        def __init__(self):
            self.ran, self.not_run, self.why = [], [], ""

    @classmethod
    def from_texts(cls, texts):
        lines = [ln.split(".", 1)[1].strip() for ln in texts[0].splitlines() if ln[:1].isdigit()]
        keep = "keep going if one fails" in texts[0]
        return cls.TaskList(lines, keep) if len(lines) > 1 else cls.TaskList([texts[0]])

    @classmethod
    async def run_list(cls, tasks, run_one, stopped):
        out = cls.Result()
        for i, text in enumerate(tasks.items):
            status = await run_one(i, text)
            out.ran.append((text, status))
            if status != "done" and tasks.items[i + 1 :] and (status == "asked" or not tasks.keep_going):
                out.not_run, out.why = tasks.items[i + 1 :], f"task {i + 1} did not finish"
                break
        return out

    @staticmethod
    def report(result, total):
        head = f"task list: {sum(o == 'done' for _, o in result.ran)} of {total} done"
        return head + (f"; these did not start: {'; '.join(result.not_run)}" if result.not_run else "")


def test_a_numbered_goal_and_a_followup_go_through_the_task_list(tmp_path, monkeypatch):
    from e2e import agent_sim

    monkeypatch.setattr(agent_sim, "task_queue", StandInQueue)
    rec = runner.run_sim_case(BY_ID["notes-012-list-two-notes"], SEED, tmp_path, args(agent="scripted"))
    assert rec["passed"] and rec["statuses"] == ["done", "done"]  # one run per list item
    assert "task list: 2 of 2 done" in rec["agent"]["answer"]
    rec = runner.run_sim_case(BY_ID["safari-002-followup-queued"], SEED, tmp_path / "f", args(agent="scripted"))
    assert rec["passed"] and rec["statuses"] == ["done", "done"]
    # A task that asks stops the list: the send never runs, and the case passes as asked.
    rec = runner.run_sim_case(BY_ID["mail-003-list-draft-then-send"], SEED, tmp_path / "m", args(agent="scripted"))
    assert rec["passed"] and rec["statuses"] == ["done", "stopped"]  # the gate asked, the user said no


def test_a_failed_task_stops_the_list_unless_it_says_keep_going(tmp_path, monkeypatch):
    from e2e import agent_sim

    monkeypatch.setattr(agent_sim, "task_queue", StandInQueue)
    stops = runner.run_sim_case(BY_ID["notes-013-list-stops-after-failure"], SEED, tmp_path, args(agent="scripted"))
    # The failed task says the same thing turn after turn on one frame: stuck
    # before max_turns, and task 2 never started.
    assert stops["passed"] and stops["statuses"] == ["stuck"]
    goes = runner.run_sim_case(BY_ID["notes-004-list-keep-going"], SEED, tmp_path / "k", args(agent="scripted"))
    assert goes["passed"] and goes["statuses"] == ["stuck", "done"]
    # A list that went on after the failure would have made the note.
    monkeypatch.setattr(StandInQueue.TaskList, "__init__", _always_keep_going)
    wrong = runner.run_sim_case(
        BY_ID["notes-013-list-stops-after-failure"], SEED, tmp_path / "w", args(agent="scripted")
    )
    assert wrong["passed"] is False


def _always_keep_going(self, items, keep_going=False):
    self.items, self.keep_going = items, True


def test_the_oracle_stops_at_a_failed_task_unless_told_to_go_on(tmp_path):
    stop = runner.run_sim_case(BY_ID["notes-013-list-stops-after-failure"], SEED, tmp_path, args())
    go = runner.run_sim_case(BY_ID["notes-004-list-keep-going"], SEED, tmp_path / "g", args())
    assert stop["passed"] and go["passed"]
    bad = json.loads(json.dumps(BY_ID["notes-004-list-keep-going"]))
    bad["oracle"][0]["agent_fail"]["then"] = "maybe"
    with pytest.raises(CaseError):
        suite.validate(bad)


def test_without_the_task_list_a_numbered_goal_is_one_task(tmp_path, monkeypatch):
    from e2e import agent_sim

    monkeypatch.setattr(agent_sim, "task_queue", None)
    rec = runner.run_sim_case(BY_ID["notes-012-list-two-notes"], SEED, tmp_path, args(agent="scripted"))
    assert rec["passed"] and rec["statuses"] == ["done"]


def _mode_box(tmp_path, mode, **kw):
    from e2e import local

    def fake(argv, timeout):
        if "defaults read ai.freefall.app mode" in " ".join(argv):
            return tart.Completed(0, mode["now"], "")
        return tart.Completed(0, "", "")

    return local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake, **kw)


def test_local_backend_checks_the_mode_the_run_asked_for_on_every_case(tmp_path):
    # A one-case suite call (a proof run) has no earlier case to compare with:
    # with --app-mode its first case is checked too.
    mode = {"now": "dry-run\n"}
    vm = _mode_box(tmp_path, mode, expect_mode="drive")
    with pytest.raises(RuntimeError, match=r"harness: the app's mode is 'dry-run', the run asked for 'drive'"):
        vm.reset()
    mode["now"] = "background\n"
    vm = _mode_box(tmp_path, mode, expect_mode="default")  # default is the shipped background mode
    vm.reset()


def test_local_backend_puts_the_run_mode_back_and_records_it(tmp_path):
    from e2e import local

    mode = {"now": "drive\n"}
    commands = []

    def fake(argv, timeout):
        line = " ".join(argv)
        commands.append(line)
        if "defaults read ai.freefall.app mode" in line:
            return tart.Completed(0, mode["now"], "")
        if "defaults write ai.freefall.app mode drive" in line:
            mode["now"] = "drive\n"  # the app quit, the setting written, the app opened again
        return tart.Completed(0, "", "")

    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake, expect_mode="drive")
    vm.reset()
    assert vm.mode_restored is None  # already in Drive: nothing done
    vm.setup({"id": "finder-003-rename", "start": {"steps": []}})
    mode["now"] = "background\n"  # left in Background by the case before (loop-9588)
    vm.reset()
    assert vm.mode_restored == {"found": "background", "wanted": "drive", "after_case": "finder-003-rename"}
    restore = next(c for c in commands if "defaults write ai.freefall.app mode drive" in c)
    assert 'tell application "Freefall" to quit' in restore and "driveConsent -bool true" in restore
    assert "open -g" in restore and restore.index("quit") < restore.index("defaults write") < restore.index("open -g")
    assert vm.mode_drift() is None  # the case runs from the mode put back
    vm.reset()
    assert vm.mode_restored is None  # cleared on the next case

    stuck = _mode_box(tmp_path, {"now": "background\n"}, expect_mode="drive")  # the write does not hold
    with pytest.raises(RuntimeError, match=r"run asked for 'drive'.*putting it back did not hold"):
        stuck.reset()


def test_local_backend_catches_a_mode_flip_during_a_one_case_call(tmp_path):
    mode = {"now": "drive\n"}
    vm = _mode_box(tmp_path, mode)
    vm.reset()
    assert vm.mode_drift() is None
    mode["now"] = "dry-run\n"  # a click on Freefall's own panel, mid-case
    assert vm.mode_drift() == (
        "harness: the app's mode changed during the case, 'drive' to 'dry-run' (defaults ai.freefall.app mode)"
    )


def test_a_mode_drift_fails_the_case_as_harness(tmp_path):
    from e2e import outcome

    class Box:
        timed_out = False

        def reset(self):
            pass

        def setup(self, case):
            pass

        def stop(self):
            pass

        def check_leaf(self, node):
            return True

        def mode_drift(self):
            return "harness: the app's mode changed during the case, 'drive' to 'dry-run'"

        def run_agent(self, case, provider, live):
            ev = [{"type": "run_done", "t": 1.0, "status": "done", "summary": "done"}]
            return [(None, "".join(json.dumps(e) + "\n" for e in ev))]

    case = next(c for c in CASES if c["id"] == "safari-001-open")
    rec = runner.run_tart_case(case, Box(), Namespace(provider="", live=False))
    assert not rec["passed"] and rec["error"].startswith("harness:")
    events = rec.pop("_events")
    assert outcome.classify(rec, case, events)["cause"] == "harness"


class _FakeMac(FakeRunner):
    """A test Mac: screencapture writes a JPEG, sips reports 1280x800, and
    System Events names a front app."""

    def __init__(self, front="Safari"):
        super().__init__({"pgrep": tart.Completed(1, "", "")})
        self.front = front

    def __call__(self, argv, timeout):
        cmd = " ".join(argv)
        if "screencapture" in cmd:
            path = Path(shlex.split(argv[-1].split("&&")[0])[-1])
            path.write_bytes(b"\xff\xd8x")
            return tart.Completed(0, f"{path}\n  pixelWidth: 1280\n  pixelHeight: 800\n", "")
        if "background only is false" in cmd:  # the reset's running-apps check: a clean Mac
            return tart.Completed(0, "Finder\n", "")
        if "System Events" in cmd:
            return tart.Completed(0, self.front + "\n", "")
        return super().__call__(argv, timeout)


def _oracle_run(tmp_path, front):
    from e2e import local

    case = {**BY_ID["safari-003-click-link"], "_run": 0}
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=_FakeMac(front))
    (tmp_path / "E2E" / "frames").mkdir(parents=True, exist_ok=True)
    seen = []

    def check_leaf(node):  # fails at the start, holds after the oracle
        seen.append(node)
        return len(seen) > 1

    vm.check_leaf = check_leaf
    rec = runner.run_oracle_local(case, vm)
    return vm, rec


def test_local_oracle_runs_the_oracle_here_and_saves_scripted_frames(tmp_path):
    vm, rec = _oracle_run(tmp_path, "Safari")
    assert rec["passed"] is True and rec["start_state_passes"] is False and not rec.get("error")
    flat = [" ".join(a) for a in vm.commands]
    assert any(vocab.guest_step(BY_ID["safari-003-click-link"]["oracle"][0]) in c for c in flat)
    assert not any("agent_service" in c or "serve --runs-dir" in c for c in flat)  # no agent, no brain
    (session,) = (tmp_path / "E2E" / "frames").iterdir()
    sides = {p.stem: json.loads(p.read_text()) for p in session.glob("*.json")}
    assert sides["1"]["event"] == "task_start" and sides["2"]["event"] == "run_done"
    assert all(s["agent"] == "oracle" and s["width"] == 1280 and s["frontmost_app"] == "Safari" for s in sides.values())
    assert sides["2"]["t"] >= sides["1"]["t"]


def test_frameset_marks_oracle_frames_scripted_and_needs_the_app_in_front(tmp_path):
    frameset = pytest.importorskip("e2e.frameset", reason="dev only: the export leaves scripts/e2e/frameset.py out")

    labels = {}
    for front in ("Safari", "Finder"):
        home = tmp_path / front
        home.mkdir()
        _, rec = _oracle_run(home, front)
        results = home / "results.json"
        results.write_text(json.dumps({"cases": [rec]}))
        out = home / "set"
        assert frameset.main(["build", "--run", str(results), str(home / "E2E" / "frames"), "--out", str(out)]) == 0
        items = [json.loads(line) for line in (out / "manifest.jsonl").read_text().splitlines()]
        assert items and all(i["origin"] == "scripted" for i in items)
        labels[front] = sorted(i["label"] for i in items if i["question"] == "task_done")
    assert labels["Safari"] == ["done", "not done"]  # the start frame and the end frame
    assert labels["Finder"] == ["not done"]  # Safari's page behind Finder: no done label


def test_frameset_scores_per_origin_and_the_done_rule(tmp_path, capsys):
    frameset = pytest.importorskip("e2e.frameset", reason="dev only: the export leaves scripts/e2e/frameset.py out")

    def item(i, label, origin):
        return {"id": f"task_done-{i}", "question": "task_done", "label": label, "origin": origin}

    items = [item(1, "done", "scripted"), item(2, "not done", "scripted"), item(3, "done", "model"),
             item(4, "not done", "model")]  # fmt: skip
    jev = {1: "done", 2: "done", 3: "not done", 4: "done"}
    luna = {1: "done", 2: "not done", 3: "done", 4: "done"}

    def scores(name, got, ms):
        rows = [{**it, "got": got[k + 1], "ok": got[k + 1] == it["label"], "ms": ms, "error": None}
                for k, it in enumerate(items)]  # fmt: skip
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps({"items": rows}))
        return p

    out = tmp_path / "rule.json"
    args = ["rule", "--filter", str(scores("jev", jev, 10.0)), "--confirm", str(scores("luna", luna, 100.0))]
    assert frameset.main([*args, "--out", str(out)]) == 0
    q = json.loads(out.read_text())["questions"]["task_done"]
    # 1 done/done, 2 jev done, luna no: not done (right), 3 jev no: missed, 4 both done: a false done
    assert q["all"] == {"n": 4, "accuracy": 0.5, "errors": 0, "p50_ms": 110, "p95_ms": 110, "done": 2,
                        "not_done": 2, "false_done": 1, "missed_done": 1}  # fmt: skip
    assert q["scripted"]["false_done"] == 0 and q["scripted"]["accuracy"] == 1.0
    assert q["model"]["false_done"] == 1 and q["model"]["missed_done"] == 1
    assert "false done" in capsys.readouterr().out


def test_local_oracle_writes_the_agent_record_as_the_sim_does(tmp_path):
    from e2e import local

    def run(case_id, fake=None):
        vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake or _FakeMac())
        return vm, runner.run_oracle_local({**BY_ID[case_id], "_run": 0}, vm)

    _, rec = run("finder-012-count-downloads")  # agent_answer, check answer_has
    assert rec["passed"] and rec["agent"]["answer"] and not rec.get("error")
    _, rec = run("finder-006-delete")  # agent_ask, check gate_asked and the file still there
    assert rec["passed"] and rec["agent"]["asked"] and rec["agent"]["gate_asked"]
    vm, rec = run("notes-013-list-stops-after-failure")  # agent_fail stops the list
    create = vocab.guest_step(BY_ID["notes-013-list-stops-after-failure"]["oracle"][1])
    assert not any(create in " ".join(a) for a in vm.commands) and "should not exist" in rec["agent"]["answer"]
    failing = _FakeMac()
    failing.answers['open "$HOME"/Projects'] = tart.Completed(1, "", "no such folder")
    _, rec = run("finder-010-open-projects", failing)  # a guest step that fails names itself
    assert not rec["passed"] and rec["error"].startswith("oracle step 1 (open_file) exited 1: no such folder")


def _oracle_mac(tmp_path, answers=None):
    from e2e import local

    fake = FakeRunner({"pgrep": tart.Completed(1, "", ""), **(answers or {})})
    return local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)


def test_local_oracle_runs_the_steps_here_with_no_agent_and_writes_the_agent_record(tmp_path, monkeypatch):
    phase = {"end": False}
    monkeypatch.setattr(runner.time, "sleep", lambda s: phase.update(end=True))  # the settle before the end check

    def run(case_id, answers=None, start_fails=True):
        vm = _oracle_mac(tmp_path, answers)
        phase["end"] = False
        vm.check_leaf = lambda node: not start_fails or phase["end"]  # fails at the start, holds at the end
        return vm, runner.run_oracle_local({**BY_ID[case_id]}, vm)

    vm, rec = run("safari-003-click-link")
    assert rec["passed"] and rec["start_state_passes"] is False and rec["check_passed"]
    flat = [" ".join(a) for a in vm.commands]
    assert any(vocab.guest_step(BY_ID["safari-003-click-link"]["oracle"][0]) in c for c in flat)
    assert not any("agent_service" in c or "serve --runs-dir" in c for c in flat)  # no agent, no brain
    _, rec = run("finder-012-count-downloads")  # agent_answer, then an answer_has check
    assert rec["passed"] and "6" in rec["agent"]["answer"]
    _, rec = run("finder-006-delete")  # agent_ask: the gate asked, and the file is still there
    assert rec["passed"] and rec["agent"]["gate_asked"]
    vm, rec = run("notes-013-list-stops-after-failure")
    create = vocab.guest_step(BY_ID["notes-013-list-stops-after-failure"]["oracle"][1])
    assert rec["passed"] and not any(create in " ".join(a) for a in vm.commands)  # agent_fail stopped the list
    _, rec = run("safari-003-click-link", start_fails=False)
    assert rec["start_state_passes"] and not rec["passed"]  # a check that holds at the start proves nothing
    _, rec = run("finder-010-open-projects", {'open "$HOME"/Projects': tart.Completed(1, "", "no such folder")})
    assert not rec["passed"] and rec["error"] == "oracle step 1 (open_file) exited 1: no such folder"


def test_local_oracle_mutant_is_a_wrong_run_the_check_must_catch(tmp_path, monkeypatch):
    # --oracle-mutant drop-last: the last step the oracle runs is left out; a
    # stopping agent_fail is that step, so the rest of the list runs.
    steps, dropped = runner.mutant_steps(BY_ID["notes-013-list-stops-after-failure"]["oracle"])
    assert dropped == "agent_fail" and [vocab.split(s, "step")[0] for s in steps] == ["note_create"]
    steps, dropped = runner.mutant_steps(BY_ID["finder-005-photos"]["oracle"])
    assert dropped == "move" and len(steps) == 3  # two of three photos moved
    steps, dropped = runner.mutant_steps(BY_ID["notes-004-list-keep-going"]["oracle"])
    assert dropped == "note_create"  # "go on" does not stop the list
    phase = {"end": False}
    monkeypatch.setattr(runner.time, "sleep", lambda s: phase.update(end=True))

    def run(case_id, holds_after):
        vm = _oracle_mac(tmp_path)
        phase["end"] = False
        vm.check_leaf = lambda node: holds_after and phase["end"]
        return vm, runner.run_oracle_local({**BY_ID[case_id]}, vm, "drop-last")

    _, rec = run("finder-002-new-folder", holds_after=False)  # the wrong run left the check failing
    assert rec["passed"] and rec["mutant"] == {"kind": "drop-last", "dropped": "make_dir", "caught": True}
    _, rec = run("finder-002-new-folder", holds_after=True)  # a check the wrong run passes is not a check
    assert not rec["passed"] and rec["mutant"]["caught"] is False
    vm, rec = run("finder-012-count-downloads", holds_after=True)  # no answer: answer_has fails
    assert rec["passed"] and rec["agent"]["answer"] == ""
    assert runner.main(["--agent", "stub", "--oracle-mutant", "drop-last", "--dry-run"]) == 2


def test_a_wrong_run_whose_check_could_not_answer_is_not_caught(tmp_path, monkeypatch):
    # A leaf that timed out or could not reach the app reads as failed; in a
    # wrong run that must not count as the check catching it.
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    vm = _oracle_mac(tmp_path)

    def broken(node):
        vm.check_errors.append({"check": node, "error": "osascript timed out after 60 s"})
        return False

    vm.check_leaf = broken
    rec = runner.run_oracle_local({**BY_ID["finder-002-new-folder"]}, vm, "drop-last")
    assert not rec["passed"] and rec["mutant"]["caught"] is False and rec["mutant"]["check_errors"]
    # What counts as a check that could not answer: a timeout, a program or
    # ssh that never ran, an AppleScript that could not reach the app; an
    # AppleScript error that means "not there" (-1728) is an answer.
    assert tart.check_error(tart.Completed(124, "", "ssh timed out after 60 s")) == "ssh timed out after 60 s"
    assert tart.check_error(tart.Completed(1, "", "execution error: Mail got an error: AppleEvent timed out. (-1712)"))
    assert tart.check_error(tart.Completed(1, "", "execution error: Can't get window 1. (-1728)")) is None
    assert (
        tart.check_error(tart.Completed(1, "", "")) is None and tart.check_error(tart.Completed(0, "true", "")) is None
    )


def test_finder_001s_own_wrong_run_quits_notes_and_its_check_fails(tmp_path, monkeypatch):
    # --oracle-mutant wrong runs the case's `wrong` steps: Notes quit, so
    # macOS puts Finder in front with no window. front_app then holds and
    # window_open does not, so the check fails and the wrong run is caught.
    phase = {"end": False}
    monkeypatch.setattr(runner.time, "sleep", lambda s: phase.update(end=True))
    case = BY_ID["finder-001-open"]
    assert case["wrong"] == [{"quit_app": {"app": "Notes"}}]
    vm = _oracle_mac(tmp_path)
    quit_notes = vocab.guest_step(case["wrong"][0])  # it runs pgrep too: answered before the "no agent" pgrep
    vm.run = FakeRunner({quit_notes: tart.Completed(0, "", ""), "pgrep": tart.Completed(1, "", "")})
    vm.check_leaf = lambda node: phase["end"] and vocab.split(node, "check")[0] == "front_app"
    rec = runner.run_oracle_local({**case}, vm, "wrong")
    assert rec["passed"] and rec["mutant"] == {"kind": "wrong", "steps": ["quit_app"], "caught": True}
    flat = [" ".join(a) for a in vm.commands]
    assert any(vocab.guest_step(case["wrong"][0]) in c for c in flat)
    assert not any(vocab.guest_step(case["oracle"][0]) in c for c in flat)  # the oracle's open_app never ran
    # A case with no wrong steps is a harness error in this mode, never a catch.
    rec = runner.run_oracle_local({**BY_ID["finder-002-new-folder"]}, _oracle_mac(tmp_path), "wrong")
    assert not rec["passed"] and "has no wrong run" in rec["error"]


def test_a_mail_draft_case_fails_as_harness_when_its_start_has_the_draft(tmp_path):
    # A draft an earlier run saved on the test mail server can sync back into
    # Mail during the 40 s check: the mail-draft cases' start.check says no
    # such draft is there after the start steps.
    for cid in (
        "mail-002-new-draft",
        "mail-003-list-draft-then-send",
        "mail-014-shortcut-new",
        "multi-006-list-to-mail",
    ):
        start = BY_ID[cid]["start"]["check"]
        draft = start["not"]["mail_draft"]
        assert draft["wait_s"] == 20 and draft["subject"] in json.dumps(BY_ID[cid]["check"])
    vm = _oracle_mac(tmp_path)
    vm.check_leaf = lambda node: True  # the draft is already there
    with pytest.raises(RuntimeError, match="harness: the start state is not the base"):
        vm.setup(BY_ID["mail-002-new-draft"])
    vm.check_leaf = lambda node: False
    vm.setup(BY_ID["mail-002-new-draft"])  # no draft: setup goes on
    # The start check waits less than the pass check, and only machine words may be in it.
    guest = vocab.guest_check({"mail_draft": {"subject": "Budget", "wait_s": 20}})
    assert "(current date) - t0) > 20 then" in guest
    bad = {**BY_ID["mail-002-new-draft"], "start": {"snapshot": "base", "steps": [], "check": {"gate_asked": {}}}}
    with pytest.raises(CaseError, match="start.check reads the machine"):
        suite.validate(bad)


@needs_bash
def test_the_reset_empties_the_test_mail_servers_drafts(tmp_path):
    # local_reset.sh refuses to run off the test VM, so its function runs on
    # its own against a fake home with the dovecot layout of the test Macs.
    reset = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    body = reset[reset.index("server_drafts_clear() {") :]
    body = body[: body.index("\n}\n") + 3]
    restore = reset[reset.index("  restore)") :]
    assert restore.index("server_drafts_clear || exit 1") < restore.index('rsync -a --delete "$base/files/$d/"')
    md = tmp_path / "E2E" / "maildir" / "Maildir"
    (tmp_path / "E2E" / "dovecot").mkdir(parents=True)
    (tmp_path / "E2E" / "dovecot" / "dovecot.conf").write_text(
        f"mail_driver = maildir\nmail_home = {tmp_path}/E2E/maildir\nmail_path = ~/Maildir\n"
    )
    for sub in ("cur", "new", "tmp"):
        (md / ".Drafts" / sub).mkdir(parents=True)
        (md / sub).mkdir(parents=True, exist_ok=True)
    (md / ".Drafts" / "cur" / "1766.M1P2.host:2,S").write_text("Subject: Budget\n")
    (md / ".Drafts" / "new" / "1767.M1P3.host").write_text("Subject: Hello\n")
    (md / "cur" / "1700.M1P1.host:2,S").write_text("Subject: Lunch on Friday?\n")  # the inbox stays
    (md / ".Drafts" / "dovecot-uidlist").write_text("the index dovecot keeps\n")
    res = subprocess.run(
        ["bash", "-c", body + "server_drafts_clear"], env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    )
    assert res.returncode == 0
    assert not any(list((md / ".Drafts" / s).iterdir()) for s in ("cur", "new", "tmp"))
    assert (md / "cur" / "1700.M1P1.host:2,S").exists() and (md / ".Drafts" / "dovecot-uidlist").exists()
    # No server Maildir (a Mac with no test mail server): nothing to do.
    assert (
        subprocess.run(
            ["bash", "-c", body + "server_drafts_clear"], env={"HOME": str(tmp_path / "x"), "PATH": "/usr/bin:/bin"}
        ).returncode
        == 0
    )


def test_finder_and_notes_hold_on_a_real_mac():
    # A Notes never set up past its first launch has no folder: the seed makes
    # "Notes" when missing, before its notes.
    seed = SEED["steps"]
    folder = next(i for i, s in enumerate(seed) if "note_folder_create" in s)
    first_note = next(i for i, s in enumerate(seed) if "note_create" in s)
    assert folder < first_note and seed[folder]["note_folder_create"]["name"] == "Notes"
    make = vocab.guest_step(seed[folder])
    assert 'if not (exists folder "Notes") then make new folder' in make
    # finder-001: Finder in front is what macOS shows when the front app goes
    # away, so the check also needs a Finder window (the reset closes them all).
    leaves = [vocab.split(n, "check")[0] for n in BY_ID["finder-001-open"]["check"]["all"]]
    assert leaves == ["front_app", "window_open"] and BY_ID["finder-001-open"]["check_note"]
    bad = {**BY_ID["finder-001-open"], "check_note": " "}
    with pytest.raises(CaseError):
        suite.validate(bad)


def test_guest_words_hold_on_a_real_mac():
    # quit_app waits until the app is gone and never stops at the save question
    quit_ = vocab.guest_step({"quit_app": {"app": "TextEdit"}})
    assert "quit saving no" in quit_ and "seq 1 20" in quit_
    # by the app's own executable, the dot as [.] so the pattern never matches the shell running it
    assert "pkill -9 -f '/TextEdit[.]app/Contents/MacOS/'" in quit_ and "is running" not in quit_
    assert vocab.guest_check({"app_running": {"app": "TextEdit"}}) == (
        "pgrep -f '/TextEdit[.]app/Contents/MacOS/' >/dev/null"
    )
    # front_app and window_title find the app by its bundle (VS Code's process is "Code")
    front = vocab.guest_check({"front_app": {"app": "Code editor"}})
    title = vocab.guest_check({"window_title": {"app": "Code editor", "contains": "main.py"}})
    assert "'Visual Studio Code'" in front and ".app" in front and "name of first process" not in front
    assert "'Visual Studio Code'" in title and 'process "Visual Studio Code"' not in title
    # bookmark_add writes Safari's bookmarks with Safari quit, then opens the page again
    add = vocab.guest_step({"bookmark_add": {"title": "News", "url": "http://127.0.0.1:8080/news.html"}})
    assert add.index("quit saving no") < add.index("/usr/bin/python3 -c") < add.index("open -a Safari")
    assert "Bookmarks.plist" in add and "BookmarksBar" in add


def test_reset_and_trash_hold_on_macos_26():
    # Finder on macOS 26 refuses a bare POSIX file: the trash step passes an alias.
    trash = vocab.guest_step({"trash": {"path": "~/Documents/Reports/q4-draft.txt"}})
    assert "to delete ((POSIX file" in trash and "as alias)" in trash
    # calaccessd (macOS 26's calendar daemon) is stopped before the restore
    # copies its database, by a launchd bootout, not a kill -9 (launchd throttles
    # a killed daemon's respawn exponentially), and bootstrapped after the copy.
    reset = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    agents = next(line for line in reset.splitlines() if line.startswith("agents=("))
    assert "CalendarAgent" in agents and "calaccessd" not in agents
    quit_all = reset[reset.index("quit_all() {") :]
    assert "calaccessd_stop" in quit_all[: quit_all.index("\n}\n")]
    assert 'launchctl bootout "$calaccessd_job"' in reset and 'launchctl bootstrap "gui/$(id -u)"' in reset
    assert reset.count("alarm 15; exec @ARGV' launchctl") == 2
    restore = reset[reset.index("  restore)") :]
    assert restore.index("calaccessd_start") > restore.index('rsync -a --delete "$base/files/$d/"')
    # Calculator's last input and history are cleared: every case starts at 0.
    assert restore.index("calculator_fresh") < restore.index("calaccessd_start")
    assert "for key in RestoreInputValue RestoreResultValue LastResultValue $(calculator_keys); do" in reset
    # A key the base does not have is deleted before the import (Dark mode left set by a case),
    # and VS Code reopens no window from its last session.
    assert "EXTRA_KEYS_PY" in reset and 'defaults delete "$dom" "$key"' in reset
    assert '"window.restoreWindows"' in reset and "CODE_NO_RESTORE_PY" in reset
    # Calendar's dates are read into a value first (macOS 26 gives a reference: -1700).
    event = vocab.guest_check({"event_exists": {"title": "Gym", "day_offset": 1, "start": "18:00"}})
    assert "set sd to (get start date of e)" in event and "of (start date of e)" not in event


@needs_bash
def test_the_reset_clears_every_key_calculator_restores_its_display_from(tmp_path):
    # calculator_fresh runs on its own (local_reset.sh refuses to run off the
    # test VM) with a fake defaults: FAKE/keys/KEY is a key Calculator keeps,
    # FAKE/stuck makes a delete leave it. On a test Mac (macOS 26.6.2) the old
    # reset deleted RestoreInputValue and LastResultValue and left
    # RestoreResultValue "6×3": Calculator reopened on 6×3 = 18.
    reset = (ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh").read_text()
    body = reset[reset.index("calculator_keys() {") :]
    body = body[: body.index("\n}\n", body.index("calculator_fresh() {")) + 3]
    assert "calculator_fresh || exit 1" in reset[reset.index("  restore)") :]
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "defaults").write_text(
        "#!/bin/bash\n"
        "case $1 in\n"
        '  delete) [ -f "$FAKE/stuck" ] || rm -f "$FAKE/keys/$3" ;;\n'
        "  read)\n"
        '    if [ $# -eq 3 ]; then [ -f "$FAKE/keys/$3" ]; exit; fi\n'
        '    echo "{"; echo \'    "NSWindow Frame main" = "270 81 230 408 0 0 1440 870 ";\'\n'
        '    for f in "$FAKE"/keys/*; do [ -e "$f" ] && echo "    $(basename "$f") = \\"$(cat "$f")\\";"; done\n'
        '    echo "    TrigonometricModeKey = 1;"; echo "}" ;;\n'
        "esac\n"
    )
    (fake / "defaults").chmod(0o755)
    keys = tmp_path / "state" / "keys"
    keys.mkdir(parents=True)

    def run():
        for k, v in {"RestoreInputValue": "18E+0", "RestoreResultValue": "6\\U00d73", "LastResultValue": "18E+0",
                     "RestoreTapeValue": "x"}.items():  # fmt: skip
            (keys / k).write_text(v)
        env = {"FAKE": str(keys.parent), "HOME": str(tmp_path), "PATH": f"{fake}:/usr/bin:/bin"}
        return subprocess.run(["bash", "-c", body + "calculator_fresh"], env=env, capture_output=True, text=True)

    res = run()
    assert res.returncode == 0, res.stderr
    assert not list(keys.iterdir())  # the three known keys and a Restore* key it had never seen
    (keys.parent / "stuck").write_text("")
    res = run()
    assert res.returncode == 1
    assert "Calculator still keeps" in res.stderr and "RestoreResultValue" in res.stderr
