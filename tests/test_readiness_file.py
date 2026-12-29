"""The app readiness reader must not block on non-regular files."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from freefall.app_status import read_status


def test_regular_status_and_missing_file(tmp_path):
    path = tmp_path / "readiness.json"
    assert read_status(path) is None
    data = {
        "version": 1,
        "checked_at": "2027-01-15T08:00:00Z",
        "screen_recording": True,
        "accessibility": False,
        "microphone": "allowed",
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert read_status(path) == data


def test_directory_is_not_status(tmp_path):
    assert read_status(tmp_path) is None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipes")
def test_status_named_pipe_does_not_block(tmp_path):
    path = tmp_path / "readiness.json"
    os.mkfifo(path)
    # Bound the subprocess so a regression cannot hang the test suite.
    code = (
        "from pathlib import Path; from freefall.app_status import read_status; "
        "import sys; assert read_status(Path(sys.argv[1])) is None"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    subprocess.run([sys.executable, "-c", code, str(path)], env=env, timeout=5, check=True)
