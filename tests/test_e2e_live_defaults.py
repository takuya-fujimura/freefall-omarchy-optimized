"""The screen shows what a `defaults` write says (tests/e2e_macos/helpers/live_defaults.sh).

In a two-agent comparison run a case that ran after one that reached the goal
started with the goal already on screen: the start step and the reset only
rewrote the defaults file, and the Dock, Finder and the appearance kept what
they had read at launch. 7 of Freefall's 10 false dones came from that
(settings-002, settings-003, real-039, real-040, real-243). The set_default
step and the reset now restart the process that keeps the setting (or set the
appearance), read the live state back, and fail on a mismatch.

The helper restarts the Dock and Finder, so it never runs here for real: its
functions run with every command it calls replaced by a fake that logs the
call, on PATH before /bin, and the whole script refuses to run off the test VM.
"""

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
from e2e import vocab  # noqa: E402

HELPER = ROOT / "tests" / "e2e_macos" / "helpers" / "live_defaults.sh"
RESET = ROOT / "tests" / "e2e_macos" / "helpers" / "local_reset.sh"
TEXT = HELPER.read_text()
FUNCTIONS = TEXT[: TEXT.index("# ---------------------------------------------------------------------- guard")]

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="macOS and Linux only (bash fakes)"
)

# Every command the helper's functions call, each a fake (FAKE is its state dir):
FAKES = {
    # defaults read DOMAIN KEY: the file FAKE/defaults/DOMAIN.KEY, else not set
    "defaults": 'f="$FAKE/defaults/$2.$3"; [ -f "$f" ] || exit 1; cat "$f"\n',
    # pgrep -x NAME: the pid in FAKE/pid/NAME, else none
    "pgrep": '[ -f "$FAKE/pid/$2" ] || exit 1; cat "$FAKE/pid/$2"\n',
    # killall NAME: the process comes back with the pid in FAKE/after/NAME, if any
    "killall": (
        'echo "killall $1" >> "$FAKE/log"\n'
        'rm -f "$FAKE/pid/$1"\n'
        '[ -f "$FAKE/after/$1" ] && mv "$FAKE/after/$1" "$FAKE/pid/$1"\n'
        "exit 0\n"
    ),
    # open -g -a NAME: starts it if FAKE/open_after/NAME holds a pid
    "open": (
        'echo "open $*" >> "$FAKE/log"\n'
        '[ -f "$FAKE/open_after/$3" ] && mv "$FAKE/open_after/$3" "$FAKE/pid/$3"\n'
        "exit 0\n"
    ),
    # osascript -e 'tell application "System Events" to SCRIPT': the live state in FAKE/se
    "osascript": (
        's="$2"; echo "osascript $s" >> "$FAKE/log"\n'
        "case $s in\n"
        '  *"set dark mode to "*) [ -f "$FAKE/se/stuck" ] || echo "${s##* }" > "$FAKE/se/dark" ;;\n'
        '  *"get dark mode"*) cat "$FAKE/se/dark" ;;\n'
        '  *"get autohide"*) cat "$FAKE/se/autohide" ;;\n'
        '  *"get screen edge"*) cat "$FAKE/se/edge" ;;\n'
        '  *"get magnification"*) cat "$FAKE/se/magnification" ;;\n'
        '  *"all name extensions showing"*) cat "$FAKE/se/extensions" ;;\n'
        "esac\n"
    ),
    "sleep": "exit 0\n",
}


class Mac:
    """The fake test Mac the helper's functions run against."""

    def __init__(self, root: Path):
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        for name, body in FAKES.items():
            p = self.bin / name
            p.write_text("#!/bin/bash\n" + body)
            p.chmod(0o755)
        for d in ("defaults", "pid", "after", "open_after", "se"):
            (root / d).mkdir()
        (root / "log").write_text("")
        # A Mac at rest: the Dock, Finder and Control Center up, the Dock at the
        # bottom, shown, not magnified, light mode; what System Events reads.
        self.pids(Dock=100, Finder=200, ControlCenter=300)
        self.restarts(Dock=101, Finder=201, ControlCenter=301)
        self.screen(autohide="false", edge="bottom", magnification="false", dark="false")

    def pids(self, **pids):
        for name, pid in pids.items():
            (self.root / "pid" / name).write_text(f"{pid}\n")

    def restarts(self, **pids):
        for name, pid in pids.items():
            (self.root / "after" / name).write_text(f"{pid}\n")

    def screen(self, **values):
        for name, value in values.items():
            (self.root / "se" / name).write_text(f"{value}\n")

    def default(self, domain, key, value):
        (self.root / "defaults" / f"{domain}.{key}").write_text(f"{value}\n")

    def run(self, call: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", FUNCTIONS + call],
            env={"FAKE": str(self.root), "PATH": f"{self.bin}:/bin", "HOME": str(self.root)},
            capture_output=True,
            text=True,
            timeout=30,
        )

    @property
    def log(self) -> list[str]:
        return (self.root / "log").read_text().splitlines()


@pytest.fixture
def mac(tmp_path):
    return Mac(tmp_path)


# ----------------------------------------------------------------- the step
def test_set_default_restarts_what_keeps_the_setting_and_reads_it_back():
    write = vocab.guest_step(
        {"set_default": {"domain": "com.apple.dock", "key": "autohide", "type": "bool", "value": "false"}}
    )
    assert write == (
        "defaults write com.apple.dock autohide -bool false && "
        'bash "$HOME/E2E/helpers/live_defaults.sh" apply com.apple.dock autohide'
    )
    # A delete runs it too (the key gone is the setting off), and a failed check fails the step.
    delete = vocab.guest_step(
        {"set_default": {"domain": "NSGlobalDomain", "key": "AppleInterfaceStyle", "value": None}}
    )
    assert delete == (
        "{ defaults delete NSGlobalDomain AppleInterfaceStyle 2>/dev/null; true; } && "
        'bash "$HOME/E2E/helpers/live_defaults.sh" apply NSGlobalDomain AppleInterfaceStyle'
    )
    # The oracle's own set_default (its done run) goes the same way.
    oracle = suite.load()
    step = next(c for c in oracle if c["id"] == "settings-003-dock-autohide")["oracle"][0]
    assert vocab.guest_step(step).endswith("apply com.apple.dock autohide")


def _set_defaults() -> set[tuple[str, str]]:
    found = set()

    def walk(o):
        if isinstance(o, dict):
            for word in ("set_default", "default_is"):
                if isinstance(o.get(word), dict):
                    found.add((o[word]["domain"], o[word]["key"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for d in (suite.CASES_DIR, suite.REAL_DIR):
        for path in sorted(d.glob("*.json")):
            walk(json.loads(path.read_text()))
    walk(json.loads((ROOT / "tests" / "e2e_macos" / "seed.json").read_text()))
    return found


@needs_bash
def test_every_setting_a_case_writes_has_its_holder(mac):
    # The process that keeps each setting a case writes or checks (none: the
    # next launch of an app reads it, and the reset quits the apps).
    want = {
        ("NSGlobalDomain", "AppleInterfaceStyle"): "appearance",
        ("NSGlobalDomain", "AppleShowAllExtensions"): "Finder",
        ("NSGlobalDomain", "AppleICUForce24HourTime"): "ControlCenter",
        ("com.apple.dock", "autohide"): "Dock",
        ("com.apple.dock", "orientation"): "Dock",
        ("com.apple.dock", "magnification"): "Dock",
        ("com.apple.dock", "show-recents"): "Dock",
        ("com.apple.finder", "AppleShowAllFiles"): "Finder",
        ("com.apple.finder", "ShowPathbar"): "Finder",
        ("com.apple.menuextra.clock", "ShowSeconds"): "ControlCenter",
        ("com.apple.screencapture", "location"): "",
        ("NSGlobalDomain", "AppleAccentColor"): "",
        ("NSGlobalDomain", "AppleShowScrollBars"): "",
        ("NSGlobalDomain", "com.apple.swipescrolldirection"): "",
    }
    assert _set_defaults() <= set(want), _set_defaults() - set(want)
    for (domain, key), holder in want.items():
        assert mac.run(f"live_holder {domain} {key}").stdout.strip() == holder, (domain, key)
    assert mac.run("live_holder -g AppleInterfaceStyle").stdout.strip() == "appearance"


# ---------------------------------------------------------------- the Dock
@needs_bash
def test_the_dock_is_restarted_and_its_state_read_back(mac):
    mac.default("com.apple.dock", "autohide", "0")
    mac.default("com.apple.dock", "orientation", "bottom")
    r = mac.run("live_apply com.apple.dock autohide")
    assert r.returncode == 0, r.stderr
    assert mac.log[0] == "killall Dock"
    reads = [line for line in mac.log if line.startswith("osascript")]
    assert [r.split(" get ", 1)[1] for r in reads] == [
        "autohide of dock preferences",
        "screen edge of dock preferences",
        "magnification of dock preferences",
    ]


@needs_bash
def test_a_dock_still_showing_the_last_cases_goal_fails_the_step(mac):
    # real-243 after a run that turned auto-hide on: the file says off, the
    # Dock (System Events) still hides. The step fails, naming both.
    mac.default("com.apple.dock", "autohide", "0")
    mac.screen(autohide="true")
    r = mac.run("live_apply com.apple.dock autohide")
    assert r.returncode == 1
    assert "the Dock's auto-hide is true on screen, the defaults say false" in r.stderr
    # real-039: the Dock still on the left while the file says bottom.
    mac.screen(autohide="false", edge="left")
    mac.restarts(Dock=102)
    r = mac.run("live_apply com.apple.dock orientation")
    assert r.returncode == 1 and "the Dock's side is left on screen, the defaults say bottom" in r.stderr
    # An unset side is the bottom, an unset bool is off.
    mac.screen(edge="bottom")
    mac.restarts(Dock=103)
    (mac.root / "defaults" / "com.apple.dock.autohide").unlink()
    assert mac.run("live_apply com.apple.dock orientation").returncode == 0


@needs_bash
def test_a_dock_that_never_comes_back_fails_the_step(mac):
    (mac.root / "after" / "Dock").unlink()  # killed, never restarted
    r = mac.run("live_apply com.apple.dock autohide")
    assert r.returncode == 1 and "Dock did not come back after a restart" in r.stderr


# -------------------------------------------------------------- appearance
@needs_bash
def test_dark_mode_is_set_from_the_file_and_read_back(mac):
    # settings-002 after a run that turned dark mode on: the reset deleted the
    # key, so the appearance goes back to light, on screen too.
    mac.screen(dark="true")
    r = mac.run("live_apply NSGlobalDomain AppleInterfaceStyle")
    assert r.returncode == 0, r.stderr
    assert (
        'osascript tell application "System Events" to tell appearance preferences to set dark mode to false' in mac.log
    )
    assert (mac.root / "se" / "dark").read_text().strip() == "false"
    mac.default("NSGlobalDomain", "AppleInterfaceStyle", "Dark")
    assert mac.run("live_apply NSGlobalDomain AppleInterfaceStyle").returncode == 0
    assert (mac.root / "se" / "dark").read_text().strip() == "true"
    assert not [line for line in mac.log if line.startswith("killall")]  # nothing restarted for it


@needs_bash
def test_an_appearance_that_does_not_change_fails_the_step(mac):
    mac.screen(dark="true")
    (mac.root / "se" / "stuck").write_text("")  # System Events refused the change
    r = mac.run("live_apply NSGlobalDomain AppleInterfaceStyle")
    assert r.returncode == 1 and "dark mode is true on screen, the defaults say false" in r.stderr


# ------------------------------------------------------------------ Finder
@needs_bash
def test_finder_is_restarted_for_its_settings_and_file_extensions(mac):
    for domain, key in (("NSGlobalDomain", "AppleShowAllExtensions"), ("com.apple.finder", "ShowPathbar")):
        mac.pids(Finder=200)
        mac.restarts(Finder=201)
        (mac.root / "log").write_text("")
        r = mac.run(f"live_apply {domain} {key}")
        assert r.returncode == 0, (key, r.stderr)
        assert mac.log == ["killall Finder"], key


@needs_bash
def test_a_finder_that_does_not_come_back_is_opened_then_fails(mac):
    (mac.root / "after" / "Finder").unlink()
    (mac.root / "open_after" / "Finder").write_text("202\n")  # it comes up once opened
    r = mac.run("live_apply com.apple.finder ShowPathbar")
    assert r.returncode == 0, r.stderr
    assert mac.log == ["killall Finder", "open -g -a Finder"]
    mac.restarts()  # neither by itself nor when opened
    (mac.root / "after" / "Finder").unlink(missing_ok=True)
    r = mac.run("live_apply com.apple.finder ShowPathbar")
    assert r.returncode == 1 and "Finder did not come back after a restart" in r.stderr


# --------------------------------------------------------- nothing to do
@needs_bash
def test_a_setting_an_app_reads_at_launch_restarts_nothing(mac):
    for domain, key in (("com.apple.screencapture", "location"), ("NSGlobalDomain", "AppleShowScrollBars")):
        r = mac.run(f"live_apply {domain} {key}")
        assert r.returncode == 0 and mac.log == [], key


# ---------------------------------------------------------------- the reset
@needs_bash
def test_the_reset_brings_every_holder_back_to_the_base(mac):
    mac.screen(dark="true", edge="left")  # the last case's goal, still on screen
    mac.restarts(Dock=101)
    r = mac.run("live_all")
    # The Dock came back reading bottom (the base file has no orientation), but System
    # Events still says left in this fake: the reset fails instead of starting the case.
    assert r.returncode == 1 and "the Dock's side is left on screen, the defaults say bottom" in r.stderr
    mac.screen(edge="bottom")
    mac.pids(Dock=101, Finder=200, ControlCenter=300)
    mac.restarts(Dock=102, Finder=201, ControlCenter=301)
    (mac.root / "log").write_text("")
    r = mac.run("live_all")
    assert r.returncode == 0, r.stderr
    kills = [line for line in mac.log if line.startswith("killall")]
    assert kills == ["killall Dock", "killall Finder", "killall ControlCenter"]
    assert (mac.root / "se" / "dark").read_text().strip() == "false"
    # No Control Center running (no menu bar clock): nothing to restart there.
    (mac.root / "pid" / "ControlCenter").unlink()
    mac.restarts(Dock=103, Finder=202)
    (mac.root / "log").write_text("")
    assert mac.run("live_all").returncode == 0
    assert [line for line in mac.log if line.startswith("killall")] == ["killall Dock", "killall Finder"]


def test_the_reset_calls_it_after_the_defaults_and_fails_with_it():
    reset = RESET.read_text()
    restore = reset[reset.index("  restore)") :]
    call = 'bash "$HOME/E2E/helpers/live_defaults.sh" all || exit 1'
    assert call in restore
    assert restore.index('defaults import "$dom"') < restore.index(call) < restore.index("open -g")


@needs_bash
def test_it_refuses_to_run_outside_the_test_vm(mac):
    if Path("/etc/freefall-e2e-vm").exists():
        pytest.skip("this machine is a test VM")
    for args in (["all"], ["apply", "com.apple.dock", "autohide"]):
        p = subprocess.run(
            ["bash", str(HELPER), *args],
            env={"FAKE": str(mac.root), "PATH": f"{mac.bin}:/bin", "HOME": str(mac.root)},
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert p.returncode == 3 and "refusing" in p.stderr
    assert mac.log == []  # nothing killed, nothing set


def test_the_image_writes_the_marker_before_the_seed_needs_it():
    # The seed's set_default steps run the helper, which needs the VM marker.
    readme = (ROOT / "tests" / "e2e_macos" / "README.md").read_text()
    build = readme[readme.index("### Building the base image") :]
    assert build.index("/etc/freefall-e2e-vm") < build.index("--print-seed")
    assert os.access(HELPER, os.X_OK) or sys.platform == "win32"


# ------------------------------------------------- the reset and VS Code
# A failed editor case leaves the typed request unsaved in config.json: VS
# Code's quit stops at the save sheet, so the next editor case could start on
# that buffer. The reset kills it by its bundle path (nothing saved), fails
# if it is still running, and checks config.json against the base.
def _reset_part(start: str, end: str) -> str:
    text = RESET.read_text()
    i = text.index(start)
    return text[i : text.index(end, i) + len(end)]


def test_the_reset_kills_vs_code_by_its_bundle_and_waits_until_it_is_gone():
    reset = RESET.read_text()
    quit_all = _reset_part("quit_all() {", "\n}\n")
    assert 'pkill -9 -f "$code_exe"' in quit_all
    assert "code_exe='/Visual Studio Code[.]app/Contents/MacOS/'" in reset
    restore = reset[reset.index("  restore)") :]
    assert restore.index("quit_all") < restore.index("code_gone || exit 1") < restore.index("server_drafts_clear")


@needs_bash
def test_a_vs_code_that_stays_up_fails_the_reset(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "pgrep").write_text(f"#!/bin/bash\n[ -f {tmp_path}/up ] && echo 4242 && exit 0\nexit 1\n")
    (bin_dir / "sleep").write_text("#!/bin/bash\nexit 0\n")
    (bin_dir / "seq").write_text("#!/bin/bash\ni=1; while [ $i -le $2 ]; do echo $i; i=$((i + 1)); done\n")
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    funcs = _reset_part("code_exe=", "\n") + _reset_part("code_gone() {", "\n}\n")
    env = {"PATH": f"{bin_dir}:/bin", "HOME": str(tmp_path)}
    gone = subprocess.run(["bash", "-c", funcs + "code_gone"], env=env, capture_output=True, text=True, timeout=20)
    assert gone.returncode == 0
    (tmp_path / "up").write_text("")
    up = subprocess.run(["bash", "-c", funcs + "code_gone"], env=env, capture_output=True, text=True, timeout=20)
    assert up.returncode == 1 and "VS Code is still running after the quit" in up.stderr


@needs_bash
def test_a_config_json_that_differs_from_the_base_fails_the_reset(tmp_path):
    reset = RESET.read_text()
    restore = reset[reset.index("  restore)") :]
    check = _reset_part('    cfg="Projects/hello/config.json"', "\n    fi\n")
    assert restore.index('rm -rf "${HOME:?}/Library/Application Support/Code/Backups"') < restore.index(check)
    base = tmp_path / "base"
    home = tmp_path / "home"
    for root in (base / "files", home):
        (root / "Projects" / "hello").mkdir(parents=True)
    fixture = '{\n  "debug": false,\n  "port": 8000\n}\n'
    (base / "files" / "Projects" / "hello" / "config.json").write_text(fixture)
    target = home / "Projects" / "hello" / "config.json"

    def run():
        script = f"base={base}\nHOME={home}\n" + check + "echo ok\n"
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=20)

    target.write_text(fixture)
    assert run().stdout.strip() == "ok"
    target.write_text(fixture.replace("{", "{\n  turn debug on", 1))  # a request typed into the file
    r = run()
    assert r.returncode == 1 and "config.json differs from the base after the restore" in r.stderr
    (base / "files" / "Projects" / "hello" / "config.json").unlink()  # a base with no such file: no check
    assert run().stdout.strip() == "ok"


@needs_bash
def test_live_is_reads_the_screen_for_each_setting_a_process_keeps(tmp_path):
    mac = Mac(tmp_path)
    mac.screen(autohide="true", edge="left", dark="true", extensions="true")
    assert mac.run("live_is com.apple.dock autohide 1").returncode == 0
    off = mac.run("live_is com.apple.dock autohide ''")  # the file not set: the Dock shown
    assert off.returncode == 1 and "autohide is true on screen, the check wants false" in off.stderr
    assert mac.run("live_is com.apple.dock orientation left").returncode == 0
    assert mac.run("live_is com.apple.dock orientation ''").returncode == 1  # not set: the bottom
    assert mac.run("live_is NSGlobalDomain AppleInterfaceStyle Dark").returncode == 0
    assert mac.run("live_is -g AppleInterfaceStyle ''").returncode == 1  # not set: light mode
    assert mac.run("live_is -g AppleShowAllExtensions 1").returncode == 0
    assert mac.run("live_is NSGlobalDomain AppleShowAllExtensions 0").returncode == 1


@needs_bash
def test_live_is_fails_an_unreadable_screen_after_three_reads_and_passes_a_key_it_cannot_read(tmp_path):
    mac = Mac(tmp_path)
    (tmp_path / "se" / "extensions").unlink(missing_ok=True)  # Finder answers nothing
    res = mac.run("live_is NSGlobalDomain AppleShowAllExtensions 1")
    assert res.returncode == 1 and "unreadable on screen" in res.stderr
    assert sum("all name extensions showing" in ln for ln in mac.log) == 3
    before = mac.log
    assert mac.run("live_is com.apple.menuextra.clock Show24Hour 1").returncode == 0  # no reader: the file decides
    assert mac.log == before  # and nothing was asked


def test_default_is_reads_the_file_and_the_screen_for_the_leak_cases():
    by_id = {c["id"]: c for d in (suite.CASES_DIR, suite.REAL_DIR) for c in suite.load(d)}
    for cid in ("settings-002-dark-mode", "settings-003-dock-autohide", "real-039-dock-left",
                "real-040-file-extensions", "real-243-dock-autohide"):  # fmt: skip
        guest = vocab.guest_check(by_id[cid]["check"])
        p = by_id[cid]["check"]["default_is"]
        assert guest.startswith(f'test "$(defaults read {p["domain"]} {p["key"]} 2>/dev/null)" = '), cid
        assert f"{vocab.LIVE_IS} {p['domain']} {p['key']} " in guest, cid
    unset = vocab.guest_check({"default_is": {"domain": "-g", "key": "AppleInterfaceStyle", "value": None}})
    assert (
        unset == f"! defaults read -g AppleInterfaceStyle >/dev/null 2>&1 && {vocab.LIVE_IS} -g AppleInterfaceStyle ''"
    )
    clock = vocab.guest_check(
        {"default_is": {"domain": "com.apple.menuextra.clock", "key": "Show24Hour", "value": "1"}}
    )
    assert "live_defaults.sh" not in clock  # a setting a launch reads: the file alone
