"""Two gate harness bugs on macOS.

1. The "Code editor" front-app check looked for a bundle named Visual Studio
   Code only, so it never matched VS Code, whose process is Code (bundle id
   com.microsoft.VSCode): editor-001-open and editor-002-open-main scored
   false with VS Code open and in front. The check now also takes the
   process name Code or the bundle id; the agent is still told "Visual
   Studio Code".
2. youtube.ready (the start step of real-203 to real-209) gave up after 30 s
   on a logged-out page while a pre-roll ad played. It now presses a shown
   Skip button or lets the ad play out, never says ok on an ad, and waits up
   to 90 s.

No VM, no browser, no network: the AppleScript runs against process records
(macOS only), the page JavaScript runs in node against recorded page states,
and the start step's loop against a fake osascript."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from e2e import cases as suite  # noqa: E402
from e2e import real_words, vocab  # noqa: E402
from test_e2e_real_web import bash_path, find_bash  # noqa: E402

READY = {"web_action": {"app": "Safari", "action": "youtube.ready"}}


# ------------------------------------------------------------- Code editor
def test_the_agent_is_still_told_visual_studio_code():
    assert vocab.app_name(vocab.EDITOR) == "Visual Studio Code"
    opener = real_words.guest_command("macos", {"open_app": {"app": "Code editor"}}, "step")
    assert "Visual Studio Code" in opener
    case = json.loads((suite.CASES_DIR / "editor-001-open.json").read_text(encoding="utf-8"))
    assert case["check"] == {"front_app": {"app": "Code editor"}}


def test_the_front_app_check_also_takes_the_process_code_and_its_bundle_id():
    cmd = real_words.guest_command("macos", {"front_app": {"app": "Code editor"}}, "check")
    assert cmd.endswith("'Visual Studio Code' Code com.microsoft.VSCode)\" = true")
    assert "bundle identifier of p" in cmd and "name of p" in cmd
    title = real_words.guest_command("macos", {"window_title": {"app": "Code editor", "contains": "main.py"}}, "check")
    assert "'Visual Studio Code' Code com.microsoft.VSCode | grep -qF -- main.py" in title
    # Other apps keep their one name.
    assert real_words.guest_command("macos", {"front_app": {"app": "Safari"}}, "check").endswith(' Safari)" = true')


OLD_MATCH = ['set m to POSIX path of (file of p as alias) ends with ("/" & (item 1 of argv) & ".app")']


def _match(proc: str, app: str, lines=None) -> str:
    """Runs the check's process test (vocab._IS_APP) on a process record."""
    script = [
        "on run argv",
        'using terms from application "System Events"',
        f"set p to {proc}",
        "try",
        *(lines or vocab._IS_APP),
        "on error",
        "set m to false",
        "end try",
        "return m",
        "end using terms from",
        "end run",
    ]
    args = [a for line in script for a in ("-e", line)]
    words = [vocab.app_name(app), *vocab.app_also(app)]
    p = subprocess.run(["osascript", *args, *words], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


# The end state reported for editor-001 and editor-002: VS Code in
# front, its process named Code with bundle id com.microsoft.VSCode, and no
# bundle path ending in "/Visual Studio Code.app" for the old test to match.
VSCODE = '{name:"Code", bundle identifier:"com.microsoft.VSCode", file:"/nowhere/Code"}'


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("osascript"), reason="AppleScript")
@pytest.mark.parametrize(
    "proc,app,want",
    [
        (VSCODE, "Code editor", "true"),
        ('{name:"Code", bundle identifier:""}', "Code editor", "true"),
        ('{name:"Electron", bundle identifier:"com.microsoft.VSCode"}', "Code editor", "true"),
        ('{name:"Visual Studio Code", bundle identifier:""}', "Code editor", "true"),
        ('{name:"Finder", bundle identifier:"com.apple.finder"}', "Code editor", "false"),
        ('{name:"Safari", bundle identifier:"com.apple.Safari"}', "Code editor", "false"),
        ('{name:"Code", bundle identifier:"com.microsoft.VSCode"}', "TextEdit", "false"),
        ('{name:"Safari", bundle identifier:"com.apple.Safari"}', "Safari", "true"),
    ],
)
def test_the_process_test_matches_vs_code_and_nothing_else(proc, app, want):
    assert _match(proc, app) == want


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("osascript"), reason="AppleScript")
def test_rescore_editor_end_state_goes_from_false_to_true():
    assert _match(VSCODE, "Code editor", OLD_MATCH) == "false"
    assert _match(VSCODE, "Code editor") == "true"


# ------------------------------------------------------------ YouTube ads
# A recorded page state: #movie_player's classes and player state, and the
# Skip button (absent, hidden or shown). The node script prints what the
# action returned and what it pressed.
NODE_PAGE = r"""
const st = JSON.parse(process.argv[2]); const done = [];
const subs = {getAttribute: () => st.captions ? 'true' : 'false', click() { done.push('subtitles'); st.captions = !st.captions; }};
const skip = st.skip === undefined ? null : {offsetParent: st.skip === 'shown' ? {} : null, click() { done.push('skip'); }};
const player = {
  classList: {contains: c => (st.classes || []).includes(c)},
  getPlayerState: () => st.state, getPlaybackRate: () => st.rate ?? 1,
  setPlaybackRate(r) { done.push('rate'); st.rate = r; }, mute() { done.push('mute'); },
  playVideo() { done.push('play'); st.state = 1; },
};
globalThis.document = {
  getElementById: id => id === 'movie_player' ? player : null,
  querySelector(sel) {
    if (sel.includes('skip')) return skip;
    if (sel === '.ytp-subtitles-button') return subs;
    return null;
  },
};
const out = eval(process.argv[1]);
console.log(JSON.stringify({out, done}));
"""


def _page(state: dict) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    body = real_words.ACTIONS["youtube.ready"][0]
    p = subprocess.run(
        [node, "-e", NODE_PAGE, real_words._js(body), json.dumps(state)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.mark.parametrize(
    "state,out,pressed",
    [
        # Logged out: the pre-roll plays, Skip not offered yet.
        ({"classes": ["ad-showing"], "state": 1, "skip": "hidden"}, "wait: an ad is playing", []),
        # The ad stalled (Safari pauses it): it is played out, not left.
        ({"classes": ["ad-showing", "ad-interrupting"], "state": 2}, "wait: an ad is playing", ["play"]),
        # Skip shown: pressed, and the main video is not touched yet.
        ({"classes": ["ad-showing"], "state": 1, "skip": "shown"}, "wait: pressed Skip on an ad", ["skip"]),
        ({"classes": ["ad-interrupting"], "state": 1, "skip": "shown"}, "wait: pressed Skip on an ad", ["skip"]),
        # The main video, as before.
        ({"classes": [], "state": 1}, "ok", []),
        ({"classes": [], "state": 2, "rate": 2, "captions": True}, "ok", ["rate", "subtitles", "play"]),
    ],
)
def test_youtube_ready_never_says_ok_on_an_ad(state, out, pressed):
    got = _page(state)
    assert got["out"] == out
    assert [x for x in got["done"] if x != "mute"] == pressed


def test_a_logged_out_page_reaches_ready_after_its_ads():
    """Recorded states of one logged-out set-up, a read a second: two ads
    (the second skippable after 5 s), then the main video."""
    reads = (
        [{"classes": ["ad-showing"], "state": 1, "skip": "hidden"}] * 5
        + [{"classes": ["ad-showing"], "state": 1, "skip": "shown"}]
        + [{"classes": ["ad-showing"], "state": 3}] * 2
        + [{"classes": [], "state": 3}]  # the main video, buffering: played
    )
    outs = [_page(s)["out"] for s in reads]
    assert outs.index("ok") == len(reads) - 1
    assert outs[5] == "wait: pressed Skip on an ad"
    assert all(o.startswith("wait") for o in outs[:-1])


# A stateful fake osascript: each call prints the next line of FAKE_SEQ.
FAKE_SEQ_OSASCRIPT = (
    '#!/bin/bash\nn=$(cat "$FAKE_N" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$FAKE_N"\n'
    'line=$(sed -n "${n}p" "$FAKE_SEQ"); [ -n "$line" ] || line=$(tail -n 1 "$FAKE_SEQ")\n'
    'printf "%s" "$line"\n'
)


@pytest.fixture
def seq_osascript(tmp_path):
    bash = find_bash()
    if bash is None:
        pytest.skip("needs bash")
    fake_bin = bash_path(bash, tmp_path)
    if not fake_bin:
        pytest.skip("needs cygpath next to bash on Windows (Git Bash)")
    (tmp_path / "osascript").write_bytes(FAKE_SEQ_OSASCRIPT.encode())
    (tmp_path / "osascript").chmod(0o755)

    def run(lines: list[str]):
        (tmp_path / "seq").write_text("\n".join(lines) + "\n", encoding="utf-8")
        cmd = real_words.guest_command("macos", READY, "step")
        env = {**os.environ, "FAKE_SEQ": str(tmp_path / "seq"), "FAKE_N": str(tmp_path / "n"), "FAKE_BIN": fake_bin}
        p = subprocess.run(
            [bash, "-c", 'PATH="$FAKE_BIN:$PATH"; ' + cmd], capture_output=True, text=True, env=env, timeout=60
        )
        n = int((tmp_path / "n").read_text().strip())
        return p.returncode, p.stderr.strip(), n

    return run


def test_the_start_step_waits_out_the_ads_then_passes(seq_osascript):
    rc, err, n = seq_osascript(["wait: an ad is playing", "wait: pressed Skip on an ad", "wait", "ok"])
    assert (rc, n) == (0, 4), err


def test_an_ad_that_never_ends_is_a_harness_problem_that_says_so(seq_osascript, monkeypatch):
    monkeypatch.setitem(real_words.ACTION_BUDGET, "youtube.ready", 2)
    rc, err, n = seq_osascript(["wait: an ad is playing"])
    assert rc == real_words.UNREADABLE
    assert err.startswith("harness: web_action youtube.ready in Safari did not reach its state in 2 s")
    assert err.endswith("wait: an ad is playing")
    assert 2 <= n <= 4


def test_the_ad_budget_fits_in_a_start_step():
    # host.exec and tart's exec give a step 120 s; the other actions keep 30 s.
    assert 60 <= real_words.ACTION_BUDGET["youtube.ready"] <= 100
    assert real_words.ACTION_BUDGET.get("youtube.not_liked", real_words.ACTION_TRIES) == 30
    cmd = real_words.guest_command("macos", READY, "step")
    assert "end=$((SECONDS+90))" in cmd
