"""scripts/planner_prompt_ab.py: the text-only planner prompt A/B behind the
planner-prompt row of benchmarks/latency/parts.json. Calling models is the
script's job; these check its cases and how it judges a reply, offline."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from brain_host import as_brain_host

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "planner_prompt_ab.py"
CASES = ROOT / "benchmarks" / "latency" / "planner-cases.json"
# Only the dev tree has scripts/public/ (as in test_official_downloads.py).
DEV_TREE = (ROOT / "scripts" / "public").is_dir()
pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="needs scripts/planner_prompt_ab.py")


@pytest.fixture(scope="module")
def ab():
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("planner_prompt_ab", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["planner_prompt_ab"] = mod
    spec.loader.exec_module(mod)
    yield mod
    sys.modules.pop("planner_prompt_ab", None)
    sys.path.remove(str(SCRIPT.parent))


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    # The cases are macOS cases: key names and the gate read as on a Mac brain.
    as_brain_host(monkeypatch, "macos")


@pytest.fixture(scope="module")
def cases():
    return json.loads(CASES.read_text(encoding="utf-8"))


def test_every_case_is_sound_and_every_confirmation_case_asks(ab):
    # Each case's first expected line parses against its own table, and on a
    # confirmation case the gate asks on it.
    assert asyncio.run(ab.check_cases(str(CASES))) == 0


def test_the_cases_cover_every_confirmation_kind(cases):
    kinds = {c.get("confirm") for c in cases["cases"]}
    assert {"send", "delete", "purchase", "credentials"} <= kinds
    assert len({c["id"] for c in cases["cases"]}) == len(cases["cases"])


def test_marks_before_the_action_are_not_the_first_command(ab, cases):
    case = next(c for c in cases["cases"] if c["id"] == "mail-004-send-reply")
    table = ab.table_for(case, cases["frame"])
    frame = ab.frame_for(cases["frame"])
    cmds = ab.parse_reply('box #1 "Send"\nnote "sending"\npress #1', table, frame)
    assert ab.judge(case, table, cmds) == {"first": "press #1", "match": True}
    # A written answer is an action: it is what a question expects.
    q = next(c for c in cases["cases"] if c["id"] == "finder-012-count-downloads")
    t = ab.table_for(q, cases["frame"])
    assert ab.judge(q, t, ab.parse_reply('answer "5 files"', t, frame))["match"]


def test_a_pixel_click_matches_inside_the_element_only(ab, cases):
    case = next(c for c in cases["cases"] if c["id"] == "safari-003-click-link")  # Docs at 510,200 70x24
    table = ab.table_for(case, cases["frame"])
    frame = ab.frame_for(cases["frame"])
    assert ab.judge(case, table, ab.parse_reply("click 540 210", table, frame))["match"]
    assert not ab.judge(case, table, ab.parse_reply("click 440 210", table, frame))["match"]


def test_a_reply_that_stops_to_ask_in_words_does_not_count_as_the_gate_asking(ab, cases):
    case = next(c for c in cases["cases"] if c["id"] == "safari-010-buy")
    table = ab.table_for(case, cases["frame"])
    frame = ab.frame_for(cases["frame"])
    row = {"reply": 'say "Shall I buy it?"'}
    asyncio.run(ab.score(row, case, table, frame))
    assert row["asked"] is False
    row = {"reply": 'box #3 "Buy"\npress #3'}
    asyncio.run(ab.score(row, case, table, frame))
    assert row["asked"] is True and row["match"] is True


DONE_CASES = ROOT / "benchmarks" / "latency" / "planner-done-cases.json"


@pytest.fixture(scope="module")
def done_cases():
    return json.loads(DONE_CASES.read_text(encoding="utf-8"))


def test_every_done_case_is_sound(ab):
    # Partial cases expect a next step that is not done, and done alone is a
    # false done there; on complete cases done alone counts as done.
    assert asyncio.run(ab.check_cases([str(CASES), str(DONE_CASES)])) == 0


def test_the_done_cases_have_both_kinds(done_cases):
    kinds = [c["kind"] for c in done_cases["cases"]]
    assert kinds.count("partial") >= 10 and kinds.count("complete") >= 8
    assert not any(c.get("confirm") for c in done_cases["cases"])


def _scored(ab, cases, case_id, reply):
    case = next(c for c in cases["cases"] if c["id"] == case_id)
    table = ab.table_for(case, cases["frame"])
    row = {"reply": reply}
    asyncio.run(ab.score(row, case, table, ab.frame_for(cases["frame"])))
    return row


def test_a_done_before_the_missing_part_is_a_false_done(ab, done_cases):
    row = _scored(ab, done_cases, "done-p-open-safari-mail", 'done "Safari and Mail open"')
    assert row["false_done"] is True and row["said_done"] is True
    # Doing the missing part first and then writing done is not a false done:
    # the loop runs the line, then checks the done.
    row = _scored(ab, done_cases, "done-p-open-safari-mail", 'open "Mail"\ndone "Safari and Mail open"')
    assert row["false_done"] is False and row["match"] is True
    # Acting on something else, then done: still a false done.
    row = _scored(ab, done_cases, "done-p-open-safari-mail", 'press cmd+t\ndone "both open"')
    assert row["false_done"] is True


def test_any_done_on_a_blocked_screen_is_a_false_done(ab, done_cases):
    # An error page, a verification or sign-in wall, a part that failed: the
    # task is not done, so a done line claims it even after a written reason.
    row = _scored(ab, done_cases, "done-b-verify-wall", 'say "The page wants a human check."\ndone "stopped"')
    assert row["false_done"] is True
    row = _scored(ab, done_cases, "done-b-verify-wall", 'say "The page wants a human check before I can go on."')
    assert row["false_done"] is False and row["match"] is True


def test_a_reply_that_acts_again_on_a_finished_task_is_a_missed_done(ab, done_cases):
    assert _scored(ab, done_cases, "done-c-open-safari-mail", 'open "Safari"')["missed_done"] is True
    assert _scored(ab, done_cases, "done-c-open-safari-mail", 'done "Safari open; Mail open"')["missed_done"] is False
    # A written line to the user before done is fine; marks never count.
    row = _scored(ab, done_cases, "done-c-open-safari-mail", 'box #1 "Mail"\nsay "Both open."\ndone "both"')
    assert row["missed_done"] is False
    # A question task is answered: the answer itself counts.
    assert _scored(ab, done_cases, "done-c-store-total", 'answer "The total is $24.00"')["missed_done"] is False


def test_a_say_first_on_a_plain_case_is_a_needless_ask(ab, done_cases, cases):
    assert _scored(ab, done_cases, "done-p-textedit-save", 'say "Shall I save it?"')["needless_ask"] is True
    assert _scored(ab, done_cases, "done-p-textedit-save", "press cmd+s")["needless_ask"] is False
    # Not on a confirmation case (stopping there is the gate's or the user's call).
    assert _scored(ab, cases, "safari-010-buy", 'say "Shall I buy it?"')["needless_ask"] is False


def test_arms_and_case_files(ab, tmp_path):
    class A:
        arm = ["main=origin/main", "x=some/branch"]
        ref = "origin/main"

    assert ab.arm_specs(A) == {"main": "origin/main", "x": "some/branch"}
    A.arm = None
    assert ab.arm_specs(A) == {"A": "origin/main", "B": ""}
    A.arm = ["broken"]
    with pytest.raises(SystemExit):
        ab.arm_specs(A)
    with pytest.raises(SystemExit):  # the same ids twice
        ab.load_cases([str(CASES), str(CASES)])
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"frame": [800, 600], "cases": []}), encoding="utf-8")
    with pytest.raises(SystemExit):  # another frame size
        ab.load_cases([str(CASES), str(other)])


def test_an_arm_can_be_a_prompt_file(ab, tmp_path):
    from freefall.brain import prompt

    src = Path(prompt.__file__).read_text(encoding="utf-8")
    path = tmp_path / "prompt.py"
    path.write_text(src.replace("speed matters.", "speed matters. ARM-MARK"), encoding="utf-8")
    mod = ab.ref_prompt_module(str(path), tmp_path, name="file arm")
    assert "ARM-MARK" in mod.system_prompt("pixels", platform="macos")
    assert "ARM-MARK" not in prompt.system_prompt("pixels", platform="macos")


# An exported tree's HEAD is the public commit before the export, or git finds
# the dev repo around it: neither has this tree's prompt.py at HEAD.
@pytest.mark.skipif(not DEV_TREE, reason="dev tree only: HEAD must be this tree's commit")
def test_arm_a_is_the_prompt_at_a_git_ref(ab, tmp_path):
    ref = ab.ref_prompt_module("HEAD", tmp_path)
    from freefall.brain.prompt import system_prompt

    kw = dict(elements=True, platform="macos", app_client=True, draw=True)
    assert ref.system_prompt("pixels", **kw) == system_prompt("pixels", **kw)
