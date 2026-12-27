"""Exercise the packaged client-only launch with simulated loopback probes."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher")


@pytest.fixture
def launcher(tmp_path, monkeypatch):
    path = tmp_path / "AppRun"
    shutil.copy2(Path(__file__).resolve().parents[1] / "clients/linux/packaging/AppRun", path)
    for name, body in {
        "python/bin/python3": """
case "$*" in *freefall.cli*) touch started; exit 1 ;; esac
echo probe >> probes
[ "$(wc -l < probes)" -ge "${READY_AFTER:-999}" ]
""",
        "usr/bin/freefall-linux": 'echo "$@" > client.args',
        "sleep": "exit 0",
    }.items():
        exe = tmp_path / name
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("#!/bin/sh\n" + body + "\n")
        exe.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + ":/usr/bin:/bin")
    return path


def test_client_waits_for_separately_started_brain(launcher, monkeypatch):
    monkeypatch.setenv("READY_AFTER", "3")
    subprocess.run([launcher, "client", "--max-width", "1024", "--fake", "--text", "hi"], check=True, timeout=5)
    assert Path("probes").read_text().splitlines() == ["probe"] * 3
    assert Path("client.args").read_text().strip() == "--max-width 1024 --fake --text hi"
    assert not Path("started").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--yes", "--show-password-managers"],
        ["--brain", "ws://127.0.0.1:8765/v1/session"],
        ["--brain", "ws://127.0.0.1:9000/v1/session", "--brain", "ws://127.0.0.1:8765/v1/session"],
        ["--text", "--brain"],
    ],
)
def test_client_waits_when_the_line_still_means_the_default_brain(launcher, monkeypatch, args):
    monkeypatch.setenv("READY_AFTER", "2")
    subprocess.run([launcher, "client", *args], check=True, timeout=5)
    assert Path("probes").read_text().splitlines() == ["probe"] * 2
    assert Path("client.args").read_text().strip() == " ".join(args)
    assert not Path("started").exists()


def test_client_timeout_gives_recovery_without_starting_a_brain(launcher):
    result = subprocess.run([launcher, "client", "--fake"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    assert "127.0.0.1:8765" in result.stderr and "freefall brain" in result.stderr
    assert not Path("client.args").exists() and not Path("started").exists()


@pytest.mark.parametrize("args", [["--help"], ["-h"], ["--brain", "ws://127.0.0.1:9000/v1/session"]])
def test_client_does_not_probe_the_default_port_for_help_or_custom_brains(launcher, args):
    subprocess.run([launcher, "client", *args], check=True, timeout=5)
    assert not Path("probes").exists()
    assert Path("client.args").read_text().strip() == " ".join(args)
