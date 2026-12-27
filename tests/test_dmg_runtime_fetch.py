"""Exercise the bundled CPython cache without an external download."""

import hashlib
import runpy
import subprocess
from pathlib import Path

import pytest


def test_runtime_fetch_cleans_up_an_interrupted_download(tmp_path, monkeypatch):
    fetch = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "dmg_brain.py"))["fetch"]

    def interrupted(argv, **kwargs):
        Path(argv[argv.index("-o") + 1]).write_bytes(b"partial")
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(subprocess.CalledProcessError):
        fetch(tmp_path)
    assert not list(tmp_path.iterdir())


def test_runtime_fetch_checks_the_hash_before_publishing_the_cache(tmp_path, monkeypatch):
    module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "dmg_brain.py"))
    fetch = module["fetch"]
    payload = b"verified runtime fixture"
    monkeypatch.setitem(module["RUNTIME"], "sha256", hashlib.sha256(payload).hexdigest())
    dest = tmp_path / module["RUNTIME"]["asset"]
    checked = []

    def download(argv, **kwargs):
        Path(argv[argv.index("-o") + 1]).write_bytes(payload)

    def check(path):
        checked.append(path)
        assert not dest.exists()
        return hashlib.sha256(path.read_bytes()).hexdigest()

    monkeypatch.setattr(subprocess, "run", download)
    monkeypatch.setitem(fetch.__globals__, "sha256", check)
    assert fetch(tmp_path) == dest
    assert checked and checked[0] != dest
    assert dest.read_bytes() == payload
    assert list(tmp_path.iterdir()) == [dest]
