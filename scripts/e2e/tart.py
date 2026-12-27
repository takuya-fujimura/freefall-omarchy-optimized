"""The macOS VM backend: Tart (Apple Virtualization), pinned in README.md.

Each case starts from a fresh APFS clone of the base image (instant, and
nothing a case does survives it), boots it headless, and talks to the test
user over ssh with a key of its own (no host ssh config, keys or agent):

  tart clone <base> <vm>; tart run <vm> --no-graphics; tart ip <vm> --wait 120
  ssh tester@<ip> -- <start steps, the agent, the pass check>
  tart stop <vm>; tart delete <vm>

The agent runs inside the VM, on the VM's own screen, never the host's. A
case with one request runs Freefall's CLI there (`helpers/run_agent.sh`
hands it to the agent service in the test user's GUI session). A case with
followups sends every request the way a user does, typed into the app's
input, each at its own time while the earlier ones may still run: the CLI
cannot take a second request, and only a request sent while a task runs
shows whether the build queues it or refuses it as busy.

Not yet run against a real VM: there was no room for one on the machine this
was written on. Command construction is unit-tested.
"""

from __future__ import annotations

import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import vocab

TART_VERSION = "2.43.0"
TART_SHA256 = "5816bc7d7c292bea1255a0f6a394d3765b07fe776ed899cf8e8de4459a2c1411"  # tart.tar.gz of that release
ROOT = Path(__file__).resolve().parents[2]
SSH_KEY = ROOT / ".scratch" / "e2e" / "vm" / "id_ed25519"
KNOWN_HOSTS = ROOT / ".scratch" / "e2e" / "vm" / "known_hosts"
HELPERS = '"$HOME/E2E/helpers"'
APP_RUNS = "$HOME/E2E/app-runs"  # where the app's brain writes its session logs (README)
WAIT_TIMED_OUT = 124  # helpers/wait_app.sh: not every run ended in time


@dataclass
class Completed:
    returncode: int
    stdout: str = ""
    stderr: str = ""


def passed_or_unreadable(node: dict, res: Completed, reads: list | None = None) -> bool:
    """A check leaf's result: exit 0 passes. A page word (real_words.READS_PAGE)
    that exits real_words.UNREADABLE could not read the page: that raises a
    "harness: ..." error, so the case is a harness problem, not a fail. A page
    word that fails says what it read (its `read:` line), kept in `reads`."""
    from . import real_words

    name, _ = vocab.split(node, "check")
    page = name in getattr(real_words, "READS_PAGE", ())
    if res.returncode == getattr(real_words, "UNREADABLE", None) and page:
        why = (res.stderr or "").strip().splitlines()
        last = why[-1][:400] if why else ""
        raise RuntimeError(last if last.startswith("harness:") else f"harness: {name} could not read the page")
    if res.returncode != 0 and page and reads is not None:
        seen = [ln[:700] for ln in (res.stderr or "").splitlines() if ln.startswith("read: ")]
        reads.append({"check": node, "read": seen[-1] if seen else "read: nothing (no read line)"})
    return res.returncode == 0


def run_process(argv: list[str], timeout: float) -> Completed:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return Completed(127, "", f"{argv[0]} not found")
    except subprocess.TimeoutExpired:
        return Completed(124, "", f"{argv[0]} timed out after {timeout:g} s")
    return Completed(p.returncode, p.stdout, p.stderr)


def split_files(text: str) -> dict[str, str]:
    """`=== name` sections (fetch_command) back into {name: content}."""
    out: dict[str, str] = {}
    name = None
    for line in text.splitlines(keepends=True):
        if line.startswith("=== "):
            name = line[4:].strip()
            out[name] = ""
        elif name is not None:
            out[name] += line
    return out


@dataclass
class TartVM:
    base: str = "freefall-e2e-base"
    name: str = "freefall-e2e-case"
    user: str = "tester"
    key: Path = SSH_KEY
    known_hosts: Path = KNOWN_HOSTS
    tart: str = "tart"
    run: Callable[[list[str], float], Completed] = run_process
    spawn: Callable[[list[str]], object] = field(default=lambda argv: subprocess.Popen(argv))
    ip: str | None = None
    commands: list[list[str]] = field(default_factory=list)
    timed_out: bool = False  # the last run_agent: the app did not finish every request in time
    via_app: bool = False  # every request typed into the app, not only a case's followups
    page_reads: list = field(default_factory=list)  # what failed page words read (passed_or_unreadable)

    def _do(self, argv: list[str], timeout: float = 120.0, check: bool = True) -> Completed:
        self.commands.append(argv)
        res = self.run(argv, timeout)
        if check and res.returncode != 0:
            raise RuntimeError(f"{' '.join(argv[:3])} failed ({res.returncode}): {res.stderr.strip()[:300]}")
        return res

    def reset(self) -> None:
        """A fresh clone of the base image, booted, with ssh answering."""
        self.stop()
        self._do([self.tart, "clone", self.base, self.name])
        argv = [self.tart, "run", self.name, "--no-graphics"]
        self.commands.append(argv)
        self.spawn(argv)
        self.ip = self._do([self.tart, "ip", self.name, "--wait", "120"], timeout=150).stdout.strip()
        if not self.ip:
            raise RuntimeError("tart ip returned no address")
        for _ in range(60):
            if self.exec("true", timeout=10, check=False).returncode == 0:
                return
            time.sleep(2)
        raise RuntimeError("ssh to the VM did not answer")

    def stop(self) -> None:
        self._do([self.tart, "stop", self.name], check=False)
        self._do([self.tart, "delete", self.name], check=False)

    def ssh_argv(self, command: str) -> list[str]:
        if not self.ip:
            raise RuntimeError("the VM is not running")
        return [
            "ssh",
            "-F",
            "/dev/null",  # not the host's ssh config
            "-i",
            str(self.key),
            "-o",
            "IdentitiesOnly=yes",  # only this key, never the host's others
            "-o",
            "IdentityAgent=none",  # and never the host's ssh agent
            "-o",
            "ForwardAgent=no",
            "-o",
            f"UserKnownHostsFile={self.known_hosts}",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "BatchMode=yes",
            f"{self.user}@{self.ip}",
            "--",
            "/bin/bash -c " + shlex.quote(command),
        ]

    def exec(self, command: str, timeout: float = 120.0, check: bool = True) -> Completed:
        return self._do(self.ssh_argv(command), timeout=timeout, check=check)

    # ------------------------------------------------------------- a case
    def setup(self, case: dict) -> None:
        for step in case["start"]["steps"]:
            cmd = vocab.guest_step(step)
            if cmd:
                self.exec(cmd)

    @staticmethod
    def requests(case: dict) -> list[tuple[float, str]]:
        return [(0.0, case["goal"])] + [(float(f["after_s"]), f["text"]) for f in case.get("followups", [])]

    def agent_command(self, case: dict, provider: str, live: bool) -> str:
        """One guest command that sends every request at its own time, all in
        flight together, and waits for them: a followup is never held back
        until the task before it ends."""
        runs = f"$HOME/E2E/runs/{case['id']}"
        mode = "app" if case.get("followups") or self.via_app else ("live" if live else "dry-run")
        parts = []
        for i, (after, text) in enumerate(self.requests(case)):
            words = [str(i), str(case["timeout_s"]), provider, mode, f"{after:g}", text]
            parts.append(f'{HELPERS}/run_agent.sh "{runs}" ' + " ".join(shlex.quote(w) for w in words) + " &")
        n = len(parts)
        tail = "wait"
        if mode == "app":
            # The app runs them in its own session: wait for every run to end there.
            tail += f'; {HELPERS}/wait_app.sh "{APP_RUNS}" {n} {int(case["timeout_s"])}'
        return " ".join(parts) + " " + tail

    @staticmethod
    def fetch_command(case: dict) -> str:
        runs = f"$HOME/E2E/runs/{case['id']}"
        return (
            f'for f in "{runs}"/*.jsonl "{runs}"/*.wall "{APP_RUNS}"/*.jsonl; do [ -e "$f" ] || continue; '
            'printf \'=== %s\\n\' "$(basename "$f")"; cat "$f"; printf \'\\n\'; done; true'
        )

    def run_agent(self, case: dict, provider: str, live: bool) -> list[tuple[float | None, str]]:
        """Run the case's requests; returns its run logs as (send time, JSONL)
        in request order, for record.join."""
        n = len(self.requests(case))
        res = self.exec(self.agent_command(case, provider, live), timeout=case["timeout_s"] * n + 120, check=False)
        # wait_app.sh's own code for "the app never finished every request".
        self.timed_out = res.returncode == WAIT_TIMED_OUT
        files = split_files(self.exec(self.fetch_command(case)).stdout)
        logs = sorted(k for k in files if k.endswith(".jsonl"))
        walls = []
        for k in sorted(k for k in files if k.endswith(".wall")):
            try:
                walls.append(float(files[k].strip()))
            except ValueError:
                walls.append(None)
        if len(logs) == len(walls):
            return [(walls[i], files[k]) for i, k in enumerate(logs)]
        return [(None, files[k]) for k in logs]

    def check_leaf(self, node: dict) -> bool:
        """One VM word of a pass check: its guest command exits 0."""
        command = vocab.guest_check(node)
        if command is None:
            raise ValueError(f"{node} reads the agent's record, not the VM")
        return passed_or_unreadable(node, self.exec(command, timeout=60, check=False), self.page_reads)
