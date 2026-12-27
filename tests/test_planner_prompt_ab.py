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


# An exported tree's HEAD is the public commit before the export, or git finds
# the dev repo around it: neither has this tree's prompt.py at HEAD.
@pytest.mark.skipif(not DEV_TREE, reason="dev tree only: HEAD must be this tree's commit")
def test_arm_a_is_the_prompt_at_a_git_ref(ab, tmp_path):
    ref = ab.ref_prompt_module("HEAD", tmp_path)
    from freefall.brain.prompt import system_prompt

    kw = dict(elements=True, platform="macos", app_client=True, draw=True)
    assert ref.system_prompt("pixels", **kw) == system_prompt("pixels", **kw)
