"""The suite on this Mac itself: a backend for a machine that is the test VM.

A cloud macOS machine is often a VM with no nested virtualization, so Tart
cannot clone a VM per case inside it. `--backend local` runs the same guest
commands (start steps, the agent, the pass checks) in this machine's own
shell, with the same helpers as the Tart image (tests/e2e_macos/helpers):

  local_reset.sh restore   before each case: the apps quit, the test user's
                           files, app data and settings put back from the
                           base copy saved once after seeding
  agent_service.sh         started here as a child, not as a LaunchAgent
  freefall serve --runs-dir     a brain for the app to use (Settings > Brain with
                           Start the brain automatically off), for the cases
                           that type into the app

It types and clicks as the logged-in user and rewrites that user's files, so
it refuses to start on any machine without the test VM marker
(/etc/freefall-e2e-vm, README "The agent in the VM"), which no host has.

API keys reach only the processes started here, through their environment:
the runner passes the keys it was started with (and nothing else) to the
agent service and the brain, and never writes them anywhere.
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .tart import HELPERS, ROOT, Completed, TartVM, run_process

MARKER = Path("/etc/freefall-e2e-vm")  # fixed on purpose, as in agent_service.sh
CHECKOUT_HELPERS = Path(__file__).resolve().parents[2] / "tests" / "e2e_macos" / "helpers"
MARKER_TEXT = "freefall-e2e-vm"

# The foreground apps now, one name per line (as helpers/local_reset.sh lists
# them), and Problem Reporter: it is background only, but its "... quit
# unexpectedly" dialog stays on screen into the next cases.
FOREGROUND_APPS = (
    "/usr/bin/perl -e 'alarm 10; exec @ARGV' /usr/bin/osascript -e 'set text item delimiters to linefeed' "
    '-e \'tell application "System Events" to set n to name of every process '
    'whose background only is false or name is "Problem Reporter"\' '
    "-e 'return n as text'"
)


# Crash reports that void the case they fall in: the apps whose WebKit GPU
# process stalls on these Macs (Notes on a test Mac three times on 26 Dec, each
# 18 s after launch; Safari on a test Mac earlier) and the WebKit processes.
CRASH_PREFIXES = ("Notes-", "Safari-", "com.apple.WebKit.")


def is_base_app(name: str) -> bool:
    """An app of the base state, as local_reset.sh's is_base_app: Finder,
    Freefall, and Python (the suite itself is never quit)."""
    return name in ("Finder", "Freefall") or name.lower().startswith("python")


WEB_PROBE_S = 10.0  # a local page Safari must load before a web case (check_web_before_reset)


def is_web_case(case: dict | None) -> bool:
    """A case Safari's WebKit runs: the Safari cases and the real-web set. The
    WebKit GPU stall (26 Dec) blanks their pages; Chrome has its own GPU process."""
    if not isinstance(case, dict):
        return False
    return case.get("app") == "Safari" or "real-web" in (case.get("tags") or [])


FRAME_WIDTH = 1280  # the client's frames on the fleet Macs (1280x800 sidecars)


class NotTestVM(RuntimeError):
    pass


def is_test_vm(marker: Path = MARKER) -> bool:
    try:
        return marker.read_text(encoding="utf-8").strip() == MARKER_TEXT
    except OSError:
        return False


def popen(argv: list[str], env: dict[str, str], log: Path) -> subprocess.Popen:
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as fh:
        # Its own process group, so close() also ends the runs it started.
        return subprocess.Popen(
            argv, env=env, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True
        )


BRAIN_PORT = 8765  # the brain's default port (freefall serve), where the app connects
# Quits the Freefall app the way local_reset.sh does: a polite quit with an
# 8 s cap, then a hard stop if it is still running.
QUIT_APP = (
    "/usr/bin/perl -e 'alarm 8; exec @ARGV' /usr/bin/osascript -e "
    '\'if application "Freefall" is running then tell application "Freefall" to quit\' >/dev/null 2>&1; '
    "sleep 1; pkill -9 -x Freefall 2>/dev/null; true"
)


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Something accepts connections on host:port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# --app-mode names and the app's mode setting (InputMode raw values) each one
# means. default is the shipped mode: background, with the Drive card per task.
APP_MODES = {
    "background": "background",
    "default": "background",
    "drive": "drive",
    "dry-run": "dry-run",
    "guide": "guide",
}


@dataclass
class LocalMac(TartVM):
    marker: Path = MARKER
    home: Path = field(default_factory=Path.home)
    # The run's environment additions for the agent service and the brain:
    # its keys and the decider. Never logged, never written to a file.
    env: dict[str, str] = field(default_factory=dict)
    python: str = ""  # the Freefall venv's python (default ~/freefall/.venv/bin/python, as agent_service.sh)
    launch: Callable[[list[str], dict[str, str], Path], object] = popen
    run: Callable[[list[str], float], Completed] = field(default_factory=lambda: run_process)
    port_open: Callable[[str, int], bool] = port_open
    processes: list = field(default_factory=list)
    # --trace-gate: the brain runs through helpers/brain_trace.py, which adds
    # gate verdicts and client.state arrivals to each session's run log.
    trace: bool = False
    # --drive-allow (MODE=default): the traced brain answers each task's first
    # Drive ask card Allow; every reset sets driveConsent false first.
    drive_allow: bool = False
    # The app's mode when the run's first case was reset; None until then.
    app_mode: str | None = None
    # The mode the run asked for (--app-mode, or FREEFALL_E2E_MODE): every
    # case checks the app is in it before and after it runs, so a one-case
    # suite call is guarded too. None: compare with the first case's mode.
    expect_mode: str | None = None
    # The mode put back before this case ({found, wanted, after_case}), None
    # when the app was already in it; the runner records it on the case.
    mode_restored: dict | None = None
    # Do Not Disturb as helpers/focus.py left it at the run's start ({"dnd": true} or {"error": ...}).
    focus: dict | None = None
    _last_case: str | None = None
    _case_t0: float | None = None
    # The case the next reset() is for (the runner sets it): a web case gets the
    # Safari page check first (check_web_before_reset). None: no check.
    next_case: dict | None = None
    # The last web check ({site, loaded, s, title}), recorded on the case.
    web_probe: dict | None = None
    # The SHA-256 of the build under test, as the build script wrote it after building
    # this tree (app/build/Freefall.app.sha256); None: no hash check. Read at start().
    app_sha_file: Path = field(default_factory=lambda: ROOT / "app" / "build" / "Freefall.app.sha256")
    app_expected: str | None = None
    # The installed app's binary hash after the last reset, recorded on the case.
    app_sha: str | None = None

    def __post_init__(self) -> None:
        if not is_test_vm(self.marker):
            raise NotTestVM(
                f"refusing to run: {self.marker} is missing, so this is not the Freefall e2e test VM "
                "(tests/e2e_macos/README.md, The agent in the VM)"
            )
        if not self.python:
            self.python = str(self.home / "freefall" / ".venv" / "bin" / "python")
        self.user = os.environ.get("USER", self.user)
        self.ip = "local"
        # FREEFALL_E2E_VIDEO=<dir>: one screen recording per case (video.py), test VM only.
        from .video import from_env

        self.video = from_env(self, lambda: is_test_vm(self.marker))

    def stale_helpers(self, checkout: Path = CHECKOUT_HELPERS) -> list[str]:
        """The checkout's helpers that ~/E2E/helpers (what every guest command
        runs, a copy or a link to one checkout's helpers) lacks or holds
        another version of. A link to an older checkout ran the old reset:
        Dark mode it did not clear leaked into the next case, and only a
        deliberate wrong run showed it."""
        installed = self.home / "E2E" / "helpers"
        stale = []
        for f in sorted(checkout.iterdir()):
            if f.is_file():
                there = installed / f.name
                if not there.is_file() or there.read_bytes() != f.read_bytes():
                    stale.append(f.name)
        return stale

    # ------------------------------------------------------------ commands
    def ssh_argv(self, command: str) -> list[str]:
        return ["/bin/bash", "-c", command]

    def exec(self, command: str, timeout: float = 120.0, check: bool = True) -> Completed:
        return self._do(self.ssh_argv(command), timeout=timeout, check=check)

    # ------------------------------------------------------------ the run
    def child_env(self) -> dict[str, str]:
        base = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        return {**base, **self.env}

    def start(self) -> None:
        """The agent service and the app's brain, once for the whole run."""
        if self.run(["/usr/bin/pgrep", "-f", "agent_service.sh"], 10).returncode == 0:
            raise RuntimeError(
                "an agent service is already running (a LaunchAgent?): stop it, or two services would take each request"
            )
        # A brain left serving by a run that was killed: this run's brain could not
        # bind (port in use) and the app would use the old one, old Python and all.
        if self.run(["/usr/bin/pgrep", "-f", "serve --runs-dir"], 10).returncode == 0 or self.port_open(
            "127.0.0.1", BRAIN_PORT
        ):
            raise RuntimeError(
                f"a brain is already serving (127.0.0.1:{BRAIN_PORT} or a 'serve --runs-dir' process, left by a "
                "killed run?): stop it, or the app would use that brain instead of this run's"
            )
        # Safari's Allow JavaScript from Apple Events on before the first case's
        # web check, as every reset leaves it (local_reset.sh safari_js_on).
        self.exec("defaults write com.apple.Safari AllowJavaScriptFromAppleEvents -bool true", timeout=30, check=False)
        try:
            self.app_expected = self.app_sha_file.read_text().strip() or None
        except OSError:
            self.app_expected = None
        env = self.child_env()
        logs = self.home / "E2E" / "logs"
        self.processes.append(
            self.launch(
                ["/bin/bash", str(self.home / "E2E" / "helpers" / "agent_service.sh")], env, logs / "service.log"
            )
        )
        entry = [str(self.home / "E2E" / "helpers" / "brain_trace.py")] if self.trace else ["-m", "freefall.cli"]
        brain = [self.python, *entry, "serve", "--runs-dir", str(self.home / "E2E" / "app-runs")]
        self.processes.append(self.launch(brain, env, logs / "brain.log"))
        self.focus = self.set_focus("on")

    def set_focus(self, want: str) -> dict:
        """Do Not Disturb on for the run and off after it (helpers/focus.py), so
        no notification banner appears in a case. Not fatal when it cannot be
        set: the banner check after every reset still fails a case with a banner.
        Control Center's Focus details did not open on 1 call in 8 on a test Mac
        (26 Dec), so a failed call is made once more."""
        for _ in range(2):
            r = self.exec(f"{shlex.quote(self.python)} {HELPERS}/focus.py {want}", timeout=90, check=False)
            try:
                state = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {}
            except ValueError:
                state = {}
            if not isinstance(state, dict) or not state:
                state = {"error": (r.stderr or r.stdout or f"rc {r.returncode}").strip()[-200:]}
            if not state.get("error"):
                break
        if state.get("error") or state.get("dnd") is not (want == "on"):
            print(f"local: Do Not Disturb {want} did not hold: {state}", file=sys.stderr)
        return state

    def close(self) -> None:
        # The app first, then its brain: a brain stopped under a running app
        # reads to the app as a lost connection, and its "Lost the brain.
        # Reconnecting" toast lands on the last case's video right after a
        # correct answer (real-009-multiply, 26 Dec 2026). The next reset quits
        # the app anyway, so nothing a case checks changes.
        if self.processes:
            self.exec(QUIT_APP, timeout=30, check=False)
        if self.focus is not None:
            self.set_focus("off")
            self.focus = None
        for p in self.processes:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (OSError, AttributeError):
                continue
        for p in self.processes:
            try:
                p.wait(timeout=10)
            except (subprocess.TimeoutExpired, AttributeError):
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (OSError, AttributeError):
                    pass
        self.processes = []

    def setup(self, case: dict) -> None:
        """The case's start steps, after writing the case where the traced brain
        reads it (helpers/brain_trace.py answers the case's harness_yes asks yes,
        and with drive_allow the task's first Drive card Allow)."""
        f = self.home / "E2E" / "current-case.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({**case, "drive_allow": self.drive_allow}), encoding="utf-8")
        self._last_case = case.get("id")
        super().setup(case)

    def app_mode_now(self) -> str:
        """The app's mode setting (Dry-run, Background, Drive, Guide), "" when unset."""
        r = self.exec("defaults read ai.freefall.app mode", timeout=30, check=False)
        return r.stdout.strip() if r.returncode == 0 else ""

    def reset(self) -> None:
        """Back to the base state: what a fresh clone of the base image is for Tart.

        Then the mode guard: the app's mode must still be the one the run
        started in. A click on the app's own panel can switch it (in one early Drive
        run, every case from multi-004 on ran in Dry-run). With --app-mode the
        mode is put back and recorded on the case (mode_restored: the mode found
        and the case it followed), and the case fails as harness only when that
        does not hold; without it the case fails here, naming the mode it found."""
        self.web_probe = None
        if is_web_case(self.next_case):
            self.check_web_before_reset()
        self.exec(f"{HELPERS}/local_reset.sh restore", timeout=600)
        self._case_t0 = time.time()
        self.check_finder_after_reset()
        self.check_apps_after_reset()
        self.check_banners_after_reset()
        self.check_freefall_after_reset()
        self.check_app_after_reset()
        if self.drive_allow:
            # MODE=default: no Drive consent carried from the last case.
            self.exec("defaults write ai.freefall.app driveConsent -bool false", timeout=30)
        found = self.app_mode_now()
        self.mode_restored = None
        want = self.wanted_mode()
        if want is None:
            self._mode_before = found
            self.app_mode = found  # the first case of a run with no --app-mode sets it
            return
        if found != want and self.expect_mode:
            # The run asked for this mode (--app-mode): put it back the way the
            # run started (the app keeps its mode in memory, so it is quit,
            # the setting written and the app opened again), and record it, so
            # one flip (the app left in Background after a case timed out) is
            # counted on the case it follows, not on every later case.
            self.mode_restored = {"found": found, "wanted": want, "after_case": self._last_case}
            self.exec(self.restore_mode_command(want), timeout=120, check=False)
            found = self.app_mode_now()
        self._mode_before = found
        if found != want:
            raise RuntimeError(
                f"harness: the app's mode is {found or 'unset'!r}, the run "
                + ("asked for" if self.expect_mode else "started in")
                + f" {want or 'unset'!r} (defaults ai.freefall.app mode); an earlier case or run changed it"
                + (", and putting it back did not hold" if self.mode_restored else "")
            )

    def check_web_before_reset(self) -> None:
        """Safari loads a page of the local e2e site within WEB_PROBE_S
        (helpers/web_probe.py), before a web case's reset, so the reset then
        wipes what the probe left. 26 Dec: the WebKit GPU process on a
        test Mac stalled hours after a reboot; pages stayed blank or took
        about 30 s, and web cases failed for the box, not the build. A page that
        does not load in time, or a site server that does not answer, fails
        the case as harness. A probe that cannot run is not held against it."""
        r = self.exec(
            f"{shlex.quote(self.python)} {HELPERS}/web_probe.py --limit {WEB_PROBE_S:g}",
            timeout=WEB_PROBE_S + 40,
            check=False,
        )
        try:
            state = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
        except ValueError:
            state = {}
        if not isinstance(state, dict) or "site" not in state:
            return
        self.web_probe = state
        if not state.get("site"):
            raise RuntimeError(f"harness: the local e2e site does not answer ({state.get('error') or 'no reply'})")
        if not state.get("loaded"):
            raise RuntimeError(
                f"harness: Safari did not load a local page in {WEB_PROBE_S:g} s "
                f"(WebKit GPU stall; reboot the box): {state.get('page')}"
            )
        if state.get("js") is False:
            # The case's web_probe checks would fail for the box (one test Mac had it off, another on, 26 Dec).
            raise RuntimeError(
                "harness: Safari's Allow JavaScript from Apple Events is off, so the case's page checks cannot "
                "read the page (local_reset.sh sets it on; defaults com.apple.Safari AllowJavaScriptFromAppleEvents)"
            )

    def check_app_after_reset(self) -> None:
        """Exactly one Freefall app LaunchServices can open, ~/Applications/Freefall.app,
        and it is this run's build (helpers/app_registry.py). 26 Dec, a test Mac had 56
        leftover copies and 37 stale registrations, and System Settings listed a second
        Freefall. A second copy, or a binary whose SHA-256 is not the one the build script wrote
        for this tree (app/build/Freefall.app.sha256), fails the case as harness.
        A check that cannot run is not held against the case."""
        self.app_sha = None
        r = self.exec(f"{shlex.quote(self.python)} {HELPERS}/app_registry.py", timeout=90, check=False)
        try:
            state = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
        except ValueError:
            state = {}
        if not isinstance(state, dict) or "registered" not in state:
            return
        self.app_sha = state.get("sha256")
        installed = state.get("installed")
        registered = state.get("registered") or []
        if registered != [installed]:
            others = [p for p in registered if p != installed]
            raise RuntimeError(
                f"harness: {len(registered)} Freefall apps are registered with LaunchServices, not only "
                f"{installed}: {', '.join(others[:3])}{' ...' if len(others) > 3 else ''} "
                "(remove the copies on this box: ff_clean_copies.sh)"
            )
        if self.app_expected and self.app_sha != self.app_expected:
            raise RuntimeError(
                f"harness: {installed} is not this run's build (binary SHA-256 {str(self.app_sha)[:12]}, "
                f"the build under test is {self.app_expected[:12]})"
            )

    def check_finder_after_reset(self) -> None:
        """No Finder sheet and no focused Finder text field after the reset
        (helpers/finder_sheet.py): a Go to Folder sheet left by the case before
        survived "close every window", and the next cases typed into it
        (26 Dec, finder-003 then finder-004 to real-014). The case fails as
        harness; a state that cannot be read is not held against it."""
        r = self.exec(f"{shlex.quote(self.python)} {HELPERS}/finder_sheet.py", timeout=30, check=False)
        try:
            state = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
        except ValueError:
            state = {}
        if not isinstance(state, dict) or not state.get("finder"):
            return
        sheets = [
            f"{w.get('title') or 'untitled'}: {s}" for w in state.get("windows") or [] for s in w.get("sheets") or []
        ]
        if sheets:
            raise RuntimeError(f"harness: Finder still has a sheet open after the reset ({'; '.join(sheets)})")
        if state.get("focus") in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"):
            raise RuntimeError(f"harness: a Finder text field ({state['focus']}) is focused after the reset")
        # Every case starts with no Finder window (26 Dec, a test Mac: "Downloads"
        # and "Recents" were open after a reset, and a Finder case found them).
        titles = [str(w.get("title") or "untitled") for w in state.get("windows") or [] if isinstance(w, dict)]
        if titles:
            raise RuntimeError(f"harness: Finder windows are open after the reset ({', '.join(titles)})")

    def check_freefall_after_reset(self) -> None:
        """Freefall starts every case as on a fresh install, with the pointer at
        the fixed spot (helpers/case_start.py; local_reset.sh clears and parks):
        no task in its Recent list (history.json) or its memory (memory.json,
        sent to the model with each request), and the pointer, which places the
        pill and the command box's screen, within 2 points of the spot (26 Dec,
        a test Mac held a 233 KB history and earlier cases' memory). The case
        then fails as harness. A state that cannot be read is not held against it."""
        r = self.exec(f"{shlex.quote(self.python)} {HELPERS}/case_start.py", timeout=30, check=False)
        try:
            state = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
        except ValueError:
            state = {}
        if not isinstance(state, dict):
            return
        left = []
        if (state.get("history_tasks") or 0) > 0:
            left.append(f"{state['history_tasks']} task(s) in the Recent list")
        if (state.get("memory_entries") or 0) > 0:
            left.append(f"{state['memory_entries']} entr(ies) in the memory")
        park, pointer = state.get("park"), state.get("pointer")
        if (
            isinstance(park, list)
            and isinstance(pointer, list)
            and len(park) == len(pointer) == 2
            and max(abs(float(a) - float(b)) for a, b in zip(park, pointer)) > 2
        ):
            left.append(f"the pointer at {pointer[0]:g},{pointer[1]:g}, not {park[0]:g},{park[1]:g}")
        if left:
            raise RuntimeError(
                f"harness: Freefall's state is left from an earlier case after the reset ({'; '.join(left)})"
            )

    def check_apps_after_reset(self) -> None:
        """Only the base apps run after the reset: Finder, Freefall, and the
        suite's own Python if it shows as a foreground process. Any other
        foreground app is left from the case before (26 Dec: a Chrome window
        from real-031 was in front at the next cases' start). The case then
        fails as harness. A list that cannot be read is not held against it."""
        r = self.exec(FOREGROUND_APPS, timeout=30, check=False)
        if r.returncode != 0:
            return
        left = sorted({n.strip() for n in r.stdout.splitlines() if n.strip() and not is_base_app(n.strip())})
        if left:
            raise RuntimeError(f"harness: apps from an earlier case still run after the reset ({', '.join(left)})")

    def check_banners_after_reset(self) -> None:
        """No notification banner on screen after the reset (helpers/banners.py;
        local_reset.sh closes them). One left on screen covers the top right of
        the case's frames (26 Dec, a test Mac: "Mail Password Required" and a Chrome
        alert stayed up through every case). The case then fails as harness.
        A tree that cannot be read is not held against it."""
        r = self.exec(f"{shlex.quote(self.python)} {HELPERS}/banners.py", timeout=30, check=False)
        try:
            state = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
        except ValueError:
            state = {}
        banners = state.get("banners") if isinstance(state, dict) else None
        if banners:
            texts = "; ".join(str(b.get("text") or b.get("subrole") or "banner")[:80] for b in banners)
            raise RuntimeError(f"harness: a notification banner is on screen after the reset ({texts})")

    def crash_reports_since(self, t0: float) -> list[str]:
        """Notes, Safari and WebKit crash reports written since t0, by file name."""
        folder = self.home / "Library" / "Logs" / "DiagnosticReports"
        try:
            found = [p for p in folder.iterdir() if p.name.startswith(CRASH_PREFIXES) and p.stat().st_mtime >= t0]
        except OSError:
            return []
        return sorted(p.name for p in found)

    def crashes_during_case(self) -> str | None:
        """After a case: a harness error when Notes, Safari or a WebKit process
        crashed while it ran (a crash report written since its reset), None when
        none did. On 26 Dec Notes crashed in two cases on a test Mac when its WebKit
        GPU process stopped answering (a WebKit bug in the cleanup path), and
        what the case saw after that was not the app's doing."""
        if self._case_t0 is None:
            return None
        names = self.crash_reports_since(self._case_t0)
        if not names:
            return None
        return f"harness: an app crashed during the case ({', '.join(names)}, in ~/Library/Logs/DiagnosticReports)"

    def restore_mode_command(self, mode: str) -> str:
        """Quit the app, wait until it is gone, write the mode (and Drive's
        consent, as at run start), open the app again in the background."""
        app = self.home / "Applications" / "Freefall.app"
        consent = "true" if mode == "drive" else "false"
        return (
            "osascript -e 'tell application \"Freefall\" to quit' >/dev/null 2>&1; sleep 2; pkill -x Freefall; "
            "for i in $(seq 1 20); do pgrep -x Freefall >/dev/null || break; sleep 1; done; "
            "pgrep -x Freefall >/dev/null && { pkill -9 -x Freefall; sleep 2; }; "
            f"defaults write ai.freefall.app mode {shlex.quote(mode)}; "
            f"defaults write ai.freefall.app driveConsent -bool {consent}; "
            f"open -g {shlex.quote(str(app))}; sleep 6"
        )

    def wanted_mode(self) -> str | None:
        """The app's mode setting this run must be in, None when unknown yet."""
        if self.expect_mode:
            return APP_MODES[self.expect_mode]
        return self.app_mode

    def mode_drift(self) -> str | None:
        """After a case: a harness error when the app's mode changed while it
        ran (a click on Freefall's own panel), None when it did not."""
        before = getattr(self, "_mode_before", None)
        if before is None:
            return None
        now = self.app_mode_now()
        if now == before:
            return None
        return (
            f"harness: the app's mode changed during the case, {before or 'unset'!r} to {now or 'unset'!r} "
            "(defaults ai.freefall.app mode)"
        )

    def task_mode_mismatch(self, events: list[dict]) -> str | None:
        """After a case: a harness error when its task did not run in the run's
        mode (the brain's task_start `mode`), None when it did or no task
        started. The defaults setting can read right while the app runs in
        another mode (two runs started back to back on a test Mac swapped
        them), so this reads what the task itself ran in. The first task must
        be in the run's mode; with --drive-allow a later one may be in Drive,
        after the card was allowed."""
        want = self.wanted_mode()
        if want is None:
            return None
        modes = [e.get("mode") for e in events if isinstance(e, dict) and e.get("type") == "task_start"]
        for i, m in enumerate(modes):
            if m == want or (i > 0 and self.drive_allow and m == "drive"):
                continue
            return f"harness: the case's task ran in {m!r}, the run asked for {want!r} (task_start mode)"
        return None

    def stop(self) -> None:
        """Nothing to delete: the next reset puts everything back."""

    # ------------------------------------------------- oracle-run frames
    # `--agent oracle` here runs each case's oracle steps as guest commands, with
    # no brain, so brain_trace.py saves nothing. These two save the screen
    # itself (a start and an end frame per case) for the held-out frame set,
    # at the client's frame width, when ~/E2E/frames exists (the run sets it up).
    def frames_root(self) -> Path | None:
        root = self.home / "E2E" / "frames"
        return root if root.is_dir() else None

    def capture_frame(self, path: Path, width: int = FRAME_WIDTH) -> tuple[int, int] | None:
        """The screen as a JPEG at `width` pixels wide; its (width, height), or None."""
        p = shlex.quote(str(path))
        r = self.exec(
            f"screencapture -x -t jpg {p} && sips --resampleWidth {int(width)} -s formatOptions 70 {p} >/dev/null"
            f" && sips -g pixelWidth -g pixelHeight {p}",
            timeout=60,
            check=False,
        )
        size = {}
        for line in r.stdout.splitlines():
            k, _, v = line.strip().partition(": ")
            if k in ("pixelWidth", "pixelHeight") and v.strip().isdigit():
                size[k] = int(v)
        if r.returncode != 0 or len(size) != 2:
            return None
        return size["pixelWidth"], size["pixelHeight"]

    def frontmost_app(self) -> str:
        r = self.exec(
            "osascript -e 'tell application \"System Events\" to get name of first process whose frontmost is true'",
            timeout=30,
            check=False,
        )
        return r.stdout.strip() if r.returncode == 0 else ""
