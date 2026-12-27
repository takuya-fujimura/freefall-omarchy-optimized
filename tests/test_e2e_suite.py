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
        return tart.Completed(0, "", "")


def test_tart_reset_clones_the_base_boots_headless_and_waits_for_ssh(tmp_path):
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
    assert spawned == [["tart", "run", "freefall-e2e-case", "--no-graphics"]]
    assert vm.ip == "192.168.64.7"
    ssh = vm.commands[-1]
    assert ssh[0] == "ssh" and "tester@" + vm.ip in ssh and "BatchMode=yes" in ssh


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
    fake = FakeRunner({"for f in": tart.Completed(0, logs)})
    vm = tart.TartVM(key=tmp_path / "k", known_hosts=tmp_path / "kh", run=fake, spawn=lambda a: None, ip="10.0.0.2")
    case = BY_ID["calendar-010-queue"]
    vm.setup(case)
    parts = vm.run_agent(case, "fake:scripted", live=False)
    assert parts == [(None, '{"t": 0, "type": "task_start"}\n')]  # one app session log, one clock
    remote = [shlex.split(a[-1])[2] for a in vm.commands if a[0] == "ssh"]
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


def test_local_backend_runs_guest_commands_here_and_resets_from_the_base_copy(tmp_path):
    from e2e import local

    fake = FakeRunner({"pgrep": tart.Completed(1, "", "")})
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=fake)
    vm.reset()
    vm.setup(BY_ID["calendar-010-queue"])
    assert vm.commands[0] == ["/bin/bash", "-c", f"{tart.HELPERS}/local_reset.sh restore"]
    assert vm.commands[1] == ["/bin/bash", "-c", "defaults read ai.freefall.app mode"]
    assert vm.commands[2][:2] == ["/bin/bash", "-c"] and vm.commands[2][2].startswith("open -a Calendar && ")
    assert not any(a[0] == "ssh" for a in vm.commands)
    assert vm.check_leaf({"file_exists": {"path": "~/x"}}) is True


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


def test_agent_service_types_non_ascii_requests_as_unicode_key_events(tmp_path):
    import subprocess

    helpers = Path(__file__).parent / "e2e_macos" / "helpers"
    src = (helpers / "agent_service.sh").read_text()
    assert "type_text.py" in src and "[^ -~]" in src  # ASCII keeps keystroke, the rest goes to type_text.py
    if VM_MARKER_PATH.exists():
        pytest.skip("this machine is the e2e VM")
    r = subprocess.run([sys.executable, str(helpers / "type_text.py"), "Réglages"], capture_output=True, text=True)
    assert r.returncode == 3 and "nothing typed" in r.stderr  # never types outside the test VM


def test_open_app_waits_until_the_app_is_in_front_with_a_window():
    from e2e import vocab

    cmd = vocab.STEPS["open_app"].guest({"app": "Code editor"})
    assert cmd.startswith("open -a 'Visual Studio Code' && for _ in $(seq 1 30); do ")
    assert "count of windows of p" in cmd and "first application process whose frontmost is true" in cmd
    # Never typed over: the last check fails the set-up when the 15 s run out.
    assert cmd.endswith("'Visual Studio Code')\" = true && sleep 1")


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
    bt._verdict("finalize", type("G", (), {})(), cmd, v)  # a gate with no session logs nothing, raises nothing
    typed = type("C", (), {"verb": "type", "args": {"text": "héllo"}, "as_written": "type [typed 5 chars]"})()
    assert bt._typed(typed) == {"typed_chars": 5, "typed_sha256": hashlib.sha256("héllo".encode()).hexdigest()[:16]}
    assert bt._typed(cmd) == {}  # not a type line: nothing added


def test_brain_trace_answers_only_the_cases_expected_asks_yes(tmp_path, monkeypatch):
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
    case_file.write_text(json.dumps({"id": "real-011", "expected_asks": [{"reason": "multiline text presses Return"}]}))
    monkeypatch.setattr(bt, "CASE_FILE", case_file)
    monkeypatch.setattr(bt, "ANSWER_AFTER_S", 0.01)
    monkeypatch.setattr(
        bt, "_expected_ask", lambda case, reason, line, role: any(s["reason"] in reason for s in case["expected_asks"])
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
    assert [(a["reason"], a["ok"], a["expected"], a["role"]) for a in asks] == [
        ("multiline text presses Return", True, True, "AXTextField"),
        ("the focused element is unknown", False, False, "AXTextField"),
    ]
    assert asks[0]["line"] == "type [typed 12 chars]"  # the log keeps typed text masked


def test_brain_trace_refuses_to_start_outside_the_test_vm(tmp_path, capsys):
    import importlib.util

    from freefall.server import session as session_mod

    path = Path(__file__).parent / "e2e_macos" / "helpers" / "brain_trace.py"
    spec = importlib.util.spec_from_file_location("brain_trace", path)
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    assert bt.MARKER == Path("/etc/freefall-e2e-vm") and bt.MARKER_TEXT == "freefall-e2e-vm"  # as local.py
    before = session_mod.Session.request
    for marker in (tmp_path / "missing", _marker(tmp_path, "something else\n")):
        assert bt.main(["serve"], marker=marker) == 3
        assert "refusing to run" in capsys.readouterr().err
    assert session_mod.Session.request is before  # nothing wrapped: no ask can be answered
    if VM_MARKER_PATH.exists():
        pytest.skip("this machine is the e2e VM")
    r = subprocess.run([sys.executable, str(path), "serve"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 3 and "not the Freefall e2e test VM" in r.stderr  # run by hand on a real Mac


def test_local_backend_writes_the_case_for_the_traced_brain(tmp_path):
    from e2e import local

    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=FakeRunner())
    vm.setup(BY_ID["calendar-010-queue"])
    assert json.loads((tmp_path / "E2E" / "current-case.json").read_text())["id"] == "calendar-010-queue"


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
